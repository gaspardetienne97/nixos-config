"""Idempotent local API setup; credentials are supplied by systemd at runtime."""

import argparse
import copy
import http.cookiejar
import json
import pathlib
import urllib.error
import urllib.parse
import urllib.request


class API:
    def __init__(self, url, key=None, csrf=False):
        self.url = url.rstrip('/')
        self.key = key
        self.cookies = None
        self.opener = urllib.request.build_opener()
        if csrf:
            # Seerr marks CSRF cookies Secure even on its local HTTP listener.
            # Permit them only for this explicitly loopback-only client.
            parsed = urllib.parse.urlsplit(self.url)
            if parsed.scheme != 'http' or parsed.hostname not in ('127.0.0.1', '::1'):
                raise ValueError('CSRF sync requires an HTTP loopback URL')
            self.cookies = http.cookiejar.CookieJar(
                http.cookiejar.DefaultCookiePolicy(secure_protocols=('https', 'http'))
            )
            self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.cookies))

    def request(self, path, data=None, method=None, form=False):
        headers = {'X-Api-Key': self.key} if self.key else {}
        if self.cookies is not None:
            for cookie in self.cookies:
                if cookie.name == 'XSRF-TOKEN':
                    headers['X-XSRF-TOKEN'] = urllib.parse.unquote(cookie.value)
        body = None
        if data is not None:
            if form:
                body = urllib.parse.urlencode(data, doseq=True).encode()
                headers['Content-Type'] = 'application/x-www-form-urlencoded'
            else:
                body = json.dumps(data).encode()
                headers['Content-Type'] = 'application/json'
        request = urllib.request.Request(
            self.url + '/' + path, data=body, headers=headers, method=method
        )
        try:
            with self.opener.open(request, timeout=60) as response:
                raw = response.read()
                if not raw:
                    return None
                if response.headers.get_content_type() == 'application/json':
                    return json.loads(raw)
                return raw.decode()
        except urllib.error.HTTPError as exc:
            # Error bodies and request payloads can contain credentials.
            raise RuntimeError(f'{self.url}/{path}: HTTP {exc.code}') from None


def patch_resource(api, path, changes):
    current = api.request(path)
    if any(current.get(k) != v for k, v in changes.items()):
        api.request(path, current | changes, 'PUT')
        print(f'Updated {path}', flush=True)


def set_fields(resource, values):
    result = copy.deepcopy(resource)
    fields = {field['name']: field for field in result['fields']}
    for name, value in values.items():
        if name not in fields:
            raise RuntimeError(f'Unsupported field: {name}')
        fields[name]['value'] = value
    return result


def upsert(api, endpoint, resource, existing):
    if existing is None:
        resource.pop('id', None)
        api.request(endpoint, resource, 'POST')
    elif resource != existing:
        api.request(f'{endpoint}/{existing["id"]}', resource, 'PUT')
    else:
        return
    print(f'Configured {endpoint}: {resource.get("name", "")}', flush=True)


def profile_id(api, endpoint, name):
    matches = [p['id'] for p in api.request(endpoint) if p['name'] == name]
    if len(matches) != 1:
        raise RuntimeError(f'Expected one {endpoint} named {name}; found {len(matches)}')
    return matches[0]


def core(config, clients):
    """Only settings without equivalents in the pinned nixarr options."""
    qb = API(config['qbittorrent']['url'])
    categories = qb.request('torrents/categories')
    for name, desired in config['qbittorrent']['categories'].items():
        if name not in categories:
            qb.request('torrents/createCategory', {'category': name} | desired, 'POST', form=True)
        elif any(categories[name].get(k) != v for k, v in desired.items()):
            qb.request('torrents/editCategory', {'category': name} | desired, 'POST', form=True)

    for app, settings in config['libraries'].items():
        api = clients[app]
        patch_resource(api, 'config/mediamanagement', settings['mediaManagement'])
        root = copy.deepcopy(settings['rootFolder'])
        for name, endpoint, field in [
            ('qualityProfile', 'qualityprofile', 'defaultQualityProfileId'),
            ('metadataProfile', 'metadataprofile', 'defaultMetadataProfileId'),
        ]:
            if name in root:
                root[field] = profile_id(api, endpoint, root.pop(name))
        existing = next((r for r in api.request('rootfolder') if r['path'] == root['path']), None)
        if existing is None:
            api.request('rootfolder', root, 'POST')
        elif any(existing.get(k) != v for k, v in root.items()):
            api.request(f'rootfolder/{existing["id"]}', existing | root, 'PUT')
        # Sonarr/Radarr download clients remain entirely managed by nixarr.
        if 'downloadClient' in settings:
            desired = settings['downloadClient']
            existing = next((c for c in api.request('downloadclient') if c['name'] == desired['name']), None)
            if existing and existing['implementation'] != desired['implementation']:
                raise RuntimeError('Refusing to change an existing download client implementation')
            schema = existing or next(c for c in api.request('downloadclient/schema') if c['implementation'] == desired['implementation'])
            client = set_fields(schema, desired['fields'])
            client.update({k: v for k, v in desired.items() if k != 'fields'})
            upsert(api, 'downloadclient', client, existing)

    # nixarr manages Prowlarr applications/indexers/tags, but not proxies.
    api = clients['prowlarr']
    desired = config['prowlarrProxy']
    tags = api.request('tag')
    tag = next((t for t in tags if t['label'] == desired['tag']), None)
    if tag is None:
        tag = api.request('tag', {'label': desired['tag']}, 'POST')
    existing = next((p for p in api.request('indexerproxy') if p['name'] == desired['name']), None)
    if existing and existing['implementation'] != desired['implementation']:
        raise RuntimeError('Refusing to change an existing proxy implementation')
    schema = existing or next(p for p in api.request('indexerproxy/schema') if p['implementation'] == desired['implementation'])
    proxy = set_fields(schema, desired['fields'])
    proxy.update({'name': desired['name'], 'tags': [tag['id']]})
    upsert(api, 'indexerproxy', proxy, existing)


def seerr(config, clients):
    """Resolve declarative profile names to the IDs allocated by the arr apps."""
    api = clients['seerr']
    for app, settings in config['seerr'].items():
        existing = next((s for s in api.request(f'settings/{app}') if s['name'] == settings['name']), None)
        desired = copy.deepcopy(settings)
        name = desired.pop('profile')
        desired['activeProfileName'] = name
        desired['activeProfileId'] = profile_id(clients[app], 'qualityprofile', name)
        if 'animeProfile' in desired:
            name = desired.pop('animeProfile')
            desired['activeAnimeProfileName'] = name
            desired['activeAnimeProfileId'] = profile_id(clients[app], 'qualityprofile', name)
        desired['apiKey'] = clients[app].key
        # Preserve unspecified options and any other named servers.
        updated = (existing or {'tags': [], 'animeTags': []}) | desired
        if updated != existing:
            # Seerr's schema marks id read-only: it belongs in the URL, not
            # the request body. Compare first so an unchanged server stays a no-op.
            updated.pop('id', None)
            api.request(f'settings/{app}/test', updated, 'POST')
            upsert(api, f'settings/{app}', updated, existing)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--config', required=True)
    parser.add_argument('--credentials', required=True)
    parser.add_argument('--phase', choices=['core', 'seerr'], required=True)
    args = parser.parse_args()
    config = json.loads(pathlib.Path(args.config).read_text())
    required = {
        'core': ['sonarr', 'radarr', 'lidarr', 'prowlarr'],
        'seerr': ['sonarr', 'radarr', 'seerr'],
    }[args.phase]
    clients = {
        name: API(url, (pathlib.Path(args.credentials) / f'{name}.api-key').read_text().strip(), csrf=name == 'seerr')
        for name, url in config['urls'].items()
        if name in required
    }
    try:
        {'core': core, 'seerr': seerr}[args.phase](config, clients)
    except Exception as exc:
        # Do not include remote response bodies, config, or locals in logs.
        raise SystemExit(f'{args.phase} setup failed: {type(exc).__name__}: {exc}') from None
    print(f'{args.phase} setup complete', flush=True)


if __name__ == '__main__':
    main()
