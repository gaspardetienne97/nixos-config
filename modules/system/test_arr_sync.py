"""Regression tests for the supplemental declarative API settings."""
import copy
import http.server
import importlib.util
import pathlib
import unittest
import threading
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('arr_sync', pathlib.Path(__file__).with_name('arr-sync.py'))
sync = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sync)


class FakeAPI:
    key = 'test-key'

    def __init__(self, resources):
        self.resources = resources
        self.writes = []

    def request(self, path, data=None, method=None, form=False):
        if data is None:
            return copy.deepcopy(self.resources[path])
        self.writes.append((path, data, method, form))
        return data


class SyncTests(unittest.TestCase):
    def test_seerr_csrf_secure_cookies_are_replayed_on_loopback(self):
        received = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                self.send_response(200)
                self.send_header('Set-Cookie', '_csrf=secret; Secure; HttpOnly; Path=/')
                self.send_header('Set-Cookie', 'XSRF-TOKEN=test%2Btoken; Secure; Path=/')
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(b'[]')

            def do_POST(self):
                received.append(dict(self.headers))
                valid = (self.headers.get('X-XSRF-TOKEN') == 'test+token'
                         and '_csrf=secret' in self.headers.get('Cookie', '')
                         and self.headers.get('X-Api-Key') == 'test-key')
                self.send_response(204 if valid else 403)
                self.end_headers()

        with http.server.HTTPServer(('127.0.0.1', 0), Handler) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                api = sync.API(f'http://127.0.0.1:{server.server_port}/api/v1', 'test-key', csrf=True)
                api.request('settings/radarr')
                api.request('settings/radarr/test', {}, 'POST')
                self.assertEqual(len(received), 1)
            finally:
                server.shutdown()
                thread.join()

    def test_csrf_cookie_exception_is_limited_to_loopback(self):
        with self.assertRaisesRegex(ValueError, 'loopback'):
            sync.API('http://example.com/api/v1', csrf=True)

    def test_seerr_creates_missing_server_and_resolves_profiles(self):
        api = FakeAPI({'settings/sonarr': []})
        clients = {'seerr': api, 'sonarr': FakeAPI({'qualityprofile': [{'id': 7, 'name': 'WEB-1080p'}]})}
        config = {'seerr': {'sonarr': {'name': 'Sonarr', 'profile': 'WEB-1080p', 'hostname': '127.0.0.1'}}}
        sync.seerr(config, clients)
        self.assertEqual(api.writes[0][0], 'settings/sonarr/test')
        self.assertEqual(api.writes[1][0:3:2], ('settings/sonarr', 'POST'))
        self.assertEqual(api.writes[1][1]['activeProfileId'], 7)
        self.assertNotIn('profile', api.writes[1][1])
        saved = api.writes[1][1] | {'id': 0}
        api.resources['settings/sonarr'] = [saved, {'name': 'Remote', 'hostname': 'elsewhere'}]
        api.writes.clear()
        sync.seerr(config, clients)
        self.assertEqual(api.writes, [])

    def test_seerr_preserves_unspecified_options_and_other_servers(self):
        local = {'id': 0, 'name': 'Sonarr', 'hostname': '127.0.0.1', 'activeProfileId': 5, 'activeAnimeProfileId': 6}
        remote = {'id': 1, 'name': 'Remote', 'hostname': 'remote-server'}
        api = FakeAPI({'settings/sonarr': [local, remote]})
        clients = {'seerr': api, 'sonarr': FakeAPI({'qualityprofile': [{'id': 7, 'name': 'WEB-1080p'}]})}
        sync.seerr({'seerr': {'sonarr': {'name': 'Sonarr', 'profile': 'WEB-1080p'}}}, clients)
        self.assertEqual(api.writes[1][0], 'settings/sonarr/0')
        self.assertEqual(api.writes[1][1]['activeAnimeProfileId'], 6)

    def test_seerr_update_omits_read_only_id_for_both_servers(self):
        for app in ('radarr', 'sonarr'):
            with self.subTest(app=app):
                existing = {'id': 0, 'name': app, 'activeProfileId': 1,
                            'activeProfileName': 'old', 'apiKey': 'test-key',
                            'externalUrl': 'https://preserved.example'}
                api = FakeAPI({f'settings/{app}': [existing]})
                config = {'seerr': {app: {'name': app, 'profile': 'new'}}}
                clients = {'seerr': api, app: FakeAPI({'qualityprofile': [{'id': 2, 'name': 'new'}]})}
                sync.seerr(config, clients)
                self.assertEqual(api.writes[1][0:3:2], (f'settings/{app}/0', 'PUT'))
                for _, payload, _, _ in api.writes:
                    self.assertNotIn('id', payload)
                    self.assertEqual(payload['externalUrl'], existing['externalUrl'])
                self.assertEqual(existing['id'], 0)
                api.resources[f'settings/{app}'] = [api.writes[1][1] | {'id': 0}]
                api.writes.clear()
                sync.seerr(config, clients)
                self.assertEqual(api.writes, [])

    def test_missing_profile_fails_before_writing_seerr(self):
        api = FakeAPI({'settings/sonarr': []})
        with self.assertRaisesRegex(RuntimeError, 'Expected one qualityprofile'):
            sync.seerr({'seerr': {'sonarr': {'name': 'Sonarr', 'profile': 'missing'}}},
                       {'seerr': api, 'sonarr': FakeAPI({'qualityprofile': []})})
        self.assertEqual(api.writes, [])

    def test_core_corrects_only_declared_settings_without_replacing_native_sync(self):
        proxy = {'id': 1, 'name': 'FlareSolverr', 'implementation': 'FlareSolverr', 'tags': [1], 'fields': [{'name': 'host', 'value': 'http://localhost:8191/'}]}
        prowlarr = FakeAPI({'tag': [{'id': 1, 'label': 'flaresolverr'}], 'indexerproxy': [proxy]})
        sonarr = FakeAPI({'config/mediamanagement': {'id': 1, 'copyUsingHardlinks': False, 'recycleBin': '/keep'}, 'rootfolder': [{'id': 1, 'path': '/data/library/shows'}]})
        qb = FakeAPI({'torrents/categories': {'tv-sonarr': {'savePath': ''}}})
        config = {
            'qbittorrent': {'url': 'http://qb/api/v2', 'categories': {'tv-sonarr': {'savePath': ''}}},
            'libraries': {'sonarr': {'rootFolder': {'path': '/data/library/shows'}, 'mediaManagement': {'copyUsingHardlinks': True}}},
            'prowlarrProxy': {'name': 'FlareSolverr', 'implementation': 'FlareSolverr', 'tag': 'flaresolverr', 'fields': {'host': 'http://localhost:8191/'}},
        }
        with patch.object(sync, 'API', return_value=qb):
            sync.core(config, {'sonarr': sonarr, 'prowlarr': prowlarr})
        self.assertEqual(qb.writes, [])
        self.assertEqual(prowlarr.writes, [])
        self.assertEqual(len(sonarr.writes), 1)
        self.assertEqual(sonarr.writes[0][1]['recycleBin'], '/keep')
        sonarr.resources['config/mediamanagement']['copyUsingHardlinks'] = True
        sonarr.writes.clear()
        with patch.object(sync, 'API', return_value=qb):
            sync.core(config, {'sonarr': sonarr, 'prowlarr': prowlarr})
        self.assertEqual(sonarr.writes, [])


if __name__ == '__main__':
    unittest.main()
