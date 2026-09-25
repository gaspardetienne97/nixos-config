"""Reconcile declared Grimmory libraries through the v3.5.0 API."""
import argparse
import copy
import json
import pathlib
import urllib.error
import urllib.request


class API:
    def __init__(self):
        self.token = None

    def request(self, path, data=None, method=None):
        headers = {'Content-Type': 'application/json'}
        if self.token:
            headers['Authorization'] = f'Bearer {self.token}'
        request = urllib.request.Request(
            'http://127.0.0.1:6060/api/v1/' + path,
            data=None if data is None else json.dumps(data).encode(),
            headers=headers, method=method,
        )
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                raw = response.read()
                return json.loads(raw) if raw else None
        except urllib.error.HTTPError as exc:
            raise RuntimeError(f'Grimmory {path}: HTTP {exc.code}') from None
        except urllib.error.URLError:
            raise RuntimeError('Grimmory API unavailable') from None


def reconcile(api, declarations):
    seen_names, seen_paths = set(), set()
    for item in declarations:
        paths = [p['path'].rstrip('/') or '/' for p in item['paths']]
        if (not paths or item['name'] in seen_names or len(paths) != len(set(paths))
                or any(not p.startswith('/') for p in paths)):
            raise RuntimeError('Invalid or duplicate declared library name/path')
        for path in paths:
            if any(path == old or path.startswith(old.rstrip('/') + '/')
                   or old.startswith(path.rstrip('/') + '/') for old in seen_paths):
                raise RuntimeError('Declared library paths overlap')
            seen_paths.add(path)
        seen_names.add(item['name'])
    current = api.request('libraries')
    actions = []
    # Plan everything first: no partial updates when another library conflicts.
    for desired in declarations:
        paths = {p['path'] for p in desired['paths']}
        matches = [item for item in current if item['name'] == desired['name']
                   or paths.intersection(p['path'] for p in item['paths'])]
        if len(matches) > 1:
            raise RuntimeError('Multiple libraries match the declared name or paths; resolve manually')
        if not matches:
            payload = {'metadataSource': 'EMBEDDED', 'formatPriority': []} | copy.deepcopy(desired)
            actions.append(('libraries', payload, 'POST'))
            continue
        existing = matches[0]
        if {p['path'] for p in existing['paths']} != paths:
            raise RuntimeError('Library paths differ; refusing to remove or replace indexed paths')
        if existing.get('organizationMode') != desired['organizationMode']:
            raise RuntimeError('Library organization mode differs; plan a migration before enabling sync')
        if all(existing.get(k) == v for k, v in desired.items() if k != 'paths'):
            continue
        # The update endpoint replaces these fields; preserve undeclared choices.
        fields = ('name', 'icon', 'iconType', 'paths', 'watch', 'formatPriority',
                  'allowedFormats', 'metadataSource', 'organizationMode')
        payload = {k: copy.deepcopy(existing[k]) for k in fields if k in existing}
        payload.update(copy.deepcopy(desired))
        payload['paths'] = copy.deepcopy(existing['paths'])
        actions.append((f'libraries/{existing["id"]}', payload, 'PUT'))
    for path, payload, method in actions:
        api.request(path, payload, method)
    print(f'Grimmory libraries reconciled: {len(actions)} change(s)', flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--config', required=True)
    parser.add_argument('--credentials', required=True)
    args = parser.parse_args()
    credentials = json.loads(pathlib.Path(args.credentials).read_text())
    api = API()
    response = api.request('auth/login', {
        'username': credentials['username'], 'password': credentials['password'],
    }, 'POST')
    api.token = response['accessToken']
    reconcile(api, json.loads(pathlib.Path(args.config).read_text()))


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        # Do not log response bodies, credentials, or authentication tokens.
        message = str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__
        raise SystemExit(f'Grimmory settings sync failed: {message}') from None
