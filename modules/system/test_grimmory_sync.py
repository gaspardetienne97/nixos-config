import copy
import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location('sync', Path(__file__).with_name('grimmory-sync.py'))
sync = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sync)
DESIRED = {'name': 'Books', 'paths': [{'path': '/books'}], 'watch': True,
           'organizationMode': 'BOOK_PER_FOLDER', 'allowedFormats': ['EPUB', 'AUDIOBOOK']}


class API:
    def __init__(self, libraries):
        self.libraries = copy.deepcopy(libraries)
        self.writes = []

    def request(self, path, data=None, method=None):
        if data is None:
            return copy.deepcopy(self.libraries)
        self.writes.append((path, copy.deepcopy(data), method))
        saved = data | {'id': 1}
        self.libraries = [saved]
        return saved


class Tests(unittest.TestCase):
    def test_duplicate_or_overlapping_declarations_do_not_write(self):
        for second in [DESIRED, DESIRED | {'name': 'Nested', 'paths': [{'path': '/books/subdir'}]}]:
            api = API([])
            with self.assertRaises(RuntimeError):
                sync.reconcile(api, [DESIRED, second])
            self.assertEqual(api.writes, [])

    def test_create_then_noop(self):
        api = API([])
        sync.reconcile(api, [DESIRED])
        self.assertEqual(api.writes[0][2], 'POST')
        sync.reconcile(api, [DESIRED])
        self.assertEqual(len(api.writes), 1)

    def test_update_preserves_ids_icons_and_other_libraries(self):
        existing = DESIRED | {'id': 7, 'watch': False, 'icon': 'pi pi-book',
                              'paths': [{'path': '/books', 'id': 10, 'libraryId': 7}]}
        remote = DESIRED | {'id': 8, 'name': 'Other', 'paths': [{'path': '/other'}]}
        api = API([existing, remote])
        sync.reconcile(api, [DESIRED])
        path, data, method = api.writes[0]
        self.assertEqual((path, method), ('libraries/7', 'PUT'))
        self.assertEqual(data['paths'], existing['paths'])
        self.assertEqual(data['icon'], existing['icon'])
        self.assertNotIn('id', data)
        self.assertEqual(len(api.writes), 1)

    def test_conflicts_never_write(self):
        for libraries in [
            [DESIRED | {'id': 1, 'organizationMode': 'BOOK_PER_FILE'}],
            [DESIRED | {'id': 1, 'paths': [{'path': '/old'}]}],
            [DESIRED | {'id': 1}, DESIRED | {'id': 2}],
        ]:
            with self.subTest(libraries=libraries):
                api = API(libraries)
                with self.assertRaises(RuntimeError):
                    sync.reconcile(api, [DESIRED])
                self.assertEqual(api.writes, [])

    def test_conflict_prevents_earlier_planned_creation(self):
        api = API([DESIRED | {'id': 1, 'organizationMode': 'BOOK_PER_FILE'}])
        first = DESIRED | {'name': 'First', 'paths': [{'path': '/first'}]}
        with self.assertRaises(RuntimeError):
            sync.reconcile(api, [first, DESIRED])
        self.assertEqual(api.writes, [])



OIDC = {
    'enabled': True,
    'provider': {'providerName': 'Authentik', 'clientId': 'grimmory',
                 'issuerUri': 'https://auth.example/application/o/grimmory-oidc/',
                 'scopes': 'openid profile email groups offline_access',
                 'claimMapping': {'username': 'preferred_username', 'name': 'name',
                                  'email': 'email', 'groups': 'groups'}},
    'autoProvision': {'enable': True, 'linkLocalAccounts': True,
                      'permissions': ['permissionDownload'], 'libraries': ['Books']},
    'groupSyncMode': 'ON_LOGIN',
    'forceOnly': False,
    'groupMappings': [
        {'group': 'homelab-admin', 'admin': True, 'permissions': [], 'libraries': ['Books']},
        {'group': 'family', 'admin': False, 'permissions': ['permissionSyncKobo', 'permissionDownload'],
         'libraries': ['Books']},
    ],
}


class OidcAPI:
    """Just enough of /libraries, /settings, /settings/oidc/test and mappings."""

    def __init__(self, test_ok=True, mappings=()):
        self.settings = {'oidcEnabled': False, 'oidcGroupSyncMode': 'DISABLED'}
        self.mappings = {m['id']: copy.deepcopy(m) for m in mappings}
        self.test_ok = test_ok
        self.writes = []

    def request(self, path, data=None, method=None):
        if method in ('POST', 'PUT', 'DELETE') and path != 'settings/oidc/test':
            self.writes.append((method, path))
        if path == 'libraries':
            return [{'id': 3, 'name': 'Books'}]
        if path == 'settings/oidc/test':
            return {'success': self.test_ok, 'checks': [{'name': 'discovery', 'status': 'PASS' if self.test_ok else 'FAIL'}]}
        if path == 'settings':
            if method == 'PUT':
                fields = sync.OIDC_SETTINGS | {'OIDC_ENABLED': 'oidcEnabled'}
                for item in data:
                    self.settings[fields[item['name']]] = copy.deepcopy(item['value'])
                return None
            return copy.deepcopy(self.settings)
        if path == 'admin/oidc-group-mappings':
            if method == 'POST':
                new_id = max(self.mappings, default=0) + 1
                self.mappings[new_id] = data | {'id': new_id}
                return self.mappings[new_id]
            return copy.deepcopy(list(self.mappings.values()))
        mapping_id = int(path.rsplit('/', 1)[1])
        if method == 'DELETE':
            del self.mappings[mapping_id]
        else:
            self.mappings[mapping_id] = copy.deepcopy(data)
        return None


class OidcTests(unittest.TestCase):
    def test_first_run_configures_then_second_run_is_a_noop(self):
        api = OidcAPI()
        sync.reconcile_oidc(api, OIDC)
        self.assertTrue(api.settings['oidcEnabled'])
        self.assertEqual(api.settings['oidcAutoProvisionDetails']['defaultLibraryIds'], [3])
        self.assertEqual({m['oidcGroupClaim'] for m in api.mappings.values()}, {'homelab-admin', 'family'})
        writes = len(api.writes)
        sync.reconcile_oidc(api, OIDC)
        self.assertEqual(len(api.writes), writes, 'second run must not write')

    def test_failed_connection_test_leaves_login_off_but_saves_settings(self):
        api = OidcAPI(test_ok=False)
        with self.assertRaises(RuntimeError):
            sync.reconcile_oidc(api, OIDC)
        self.assertFalse(api.settings['oidcEnabled'])
        self.assertEqual(api.settings['oidcProviderDetails']['clientId'], 'grimmory')

    def test_undeclared_mappings_are_removed_and_changed_ones_updated(self):
        api = OidcAPI(mappings=[
            {'id': 1, 'oidcGroupClaim': 'family', 'isAdmin': True, 'permissions': [], 'libraryIds': [3]},
            {'id': 2, 'oidcGroupClaim': 'guests', 'isAdmin': False, 'permissions': [], 'libraryIds': []},
        ])
        sync.reconcile_oidc(api, OIDC)
        self.assertNotIn(2, api.mappings)
        self.assertFalse(api.mappings[1]['isAdmin'])
        self.assertIn(('DELETE', 'admin/oidc-group-mappings/2'), api.writes)

    def test_unknown_library_names_fail_before_writing(self):
        api = OidcAPI()
        bad = copy.deepcopy(OIDC)
        bad['groupMappings'][1]['libraries'] = ['Comics']
        with self.assertRaises(RuntimeError):
            sync.reconcile_oidc(api, bad)
        self.assertEqual(api.writes, [])


if __name__ == '__main__':
    unittest.main()
