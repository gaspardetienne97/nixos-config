"""Reconcile declared Grimmory libraries and OIDC login through the v3.5.0 API."""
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


# PUT /settings takes AppSettingKey enum names; GET returns these AppSettings
# fields (v3.5.0: AppSettingController, AppSettings).
OIDC_SETTINGS = {
    'OIDC_PROVIDER_DETAILS': 'oidcProviderDetails',
    'OIDC_AUTO_PROVISION_DETAILS': 'oidcAutoProvisionDetails',
    'OIDC_GROUP_SYNC_MODE': 'oidcGroupSyncMode',
    'OIDC_FORCE_ONLY_MODE': 'oidcForceOnlyMode',
}
MANAGED = 'Managed by NixOS (modules/system/grimmory.nix)'


def _normalized(value):
    """Order-insensitive comparison for permission and library lists."""
    if isinstance(value, dict):
        return {k: _normalized(v) for k, v in value.items() if v is not None}
    if isinstance(value, list):
        return sorted((_normalized(v) for v in value), key=json.dumps)
    return value


def reconcile_oidc(api, desired):
    library_ids = {lib['name']: lib['id'] for lib in api.request('libraries')}

    def ids(names):
        missing = [n for n in names if n not in library_ids]
        if missing:
            raise RuntimeError(f'OIDC config names unknown libraries: {missing}')
        return sorted(library_ids[n] for n in names)

    auto = desired['autoProvision']
    wanted = {
        'OIDC_PROVIDER_DETAILS': desired['provider'],
        'OIDC_AUTO_PROVISION_DETAILS': {
            'enableAutoProvisioning': auto['enable'],
            'allowLocalAccountLinking': auto['linkLocalAccounts'],
            'defaultPermissions': sorted(auto['permissions']),
            'defaultLibraryIds': ids(auto['libraries']),
        },
        'OIDC_GROUP_SYNC_MODE': desired['groupSyncMode'],
        'OIDC_FORCE_ONLY_MODE': desired['forceOnly'],
    }

    # Group mappings: exactly the declared set, matched by group claim. Resolve
    # every body first so a bad declaration writes nothing (as for libraries).
    bodies = [{
        'oidcGroupClaim': group['group'],
        'isAdmin': group['admin'],
        'permissions': sorted(group['permissions']),
        'libraryIds': ids(group['libraries']),
        'description': MANAGED,
    } for group in desired['groupMappings']]
    existing = {m['oidcGroupClaim']: m for m in api.request('admin/oidc-group-mappings')}
    mapping_writes = 0
    for body in bodies:
        current = existing.pop(body['oidcGroupClaim'], None)
        if current is None:
            api.request('admin/oidc-group-mappings', body, 'POST')
            mapping_writes += 1
        else:
            seen = {k: current.get(k) for k in body} | {'isAdmin': current.get('isAdmin', current.get('admin'))}
            if _normalized(seen) != _normalized(body):
                api.request(f'admin/oidc-group-mappings/{current["id"]}', body | {'id': current['id']}, 'PUT')
                mapping_writes += 1
    for stale in existing.values():
        api.request(f'admin/oidc-group-mappings/{stale["id"]}', None, 'DELETE')
        mapping_writes += 1

    current = api.request('settings')
    changes = [{'name': key, 'value': value} for key, value in wanted.items()
               if _normalized(current.get(OIDC_SETTINGS[key])) != _normalized(value)]
    if changes:
        api.request('settings', changes, 'PUT')

    # Turn the login on only once the provider is proven reachable, so a typo
    # or a missing Authentik provider cannot lock users out of a working setup.
    # The settings above are saved either way, so the UI shows what failed.
    toggled = desired['enabled'] != bool(current.get('oidcEnabled'))
    if toggled:
        if desired['enabled']:
            result = api.request('settings/oidc/test', desired['provider'], 'POST')
            if not result or not result.get('success'):
                failed = [c.get('name') for c in (result or {}).get('checks', []) if c.get('status') == 'FAIL']
                raise RuntimeError(f'OIDC connection test failed ({failed}); login left disabled')
        api.request('settings', [{'name': 'OIDC_ENABLED', 'value': desired['enabled']}], 'PUT')
    print(f'Grimmory OIDC reconciled: {len(changes) + toggled} setting(s), '
          f'{mapping_writes} group mapping change(s)', flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--config', required=True)
    parser.add_argument('--oidc', help='OIDC settings JSON (optional)')
    parser.add_argument('--credentials', required=True)
    args = parser.parse_args()
    credentials = json.loads(pathlib.Path(args.credentials).read_text())
    api = API()
    response = api.request('auth/login', {
        'username': credentials['username'], 'password': credentials['password'],
    }, 'POST')
    api.token = response['accessToken']
    reconcile(api, json.loads(pathlib.Path(args.config).read_text()))
    if args.oidc:
        reconcile_oidc(api, json.loads(pathlib.Path(args.oidc).read_text()))


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        # Do not log response bodies, credentials, or authentication tokens.
        message = str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__
        raise SystemExit(f'Grimmory settings sync failed: {message}') from None
