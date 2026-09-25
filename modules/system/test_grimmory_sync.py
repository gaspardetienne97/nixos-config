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


if __name__ == '__main__':
    unittest.main()
