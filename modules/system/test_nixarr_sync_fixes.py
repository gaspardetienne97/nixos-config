"""Offline tests of the built upstream scripts; pass their executable paths."""
import runpy
import sys
import unittest
import urllib.parse
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

bazarr_path, prowlarr_path = sys.argv[1:3]
del sys.argv[1:3]
bazarr = SimpleNamespace(**runpy.run_path(bazarr_path))
prowlarr = SimpleNamespace(**runpy.run_path(prowlarr_path))


class UpstreamFixTests(unittest.TestCase):
    def test_bazarr_posts_form_data_and_enabled_monitored_flags(self):
        response = MagicMock()
        response.__enter__.return_value.read.return_value = b''
        with patch.object(bazarr.urllib.request, 'urlopen', return_value=response) as request:
            bazarr.sync_sonarr('http://localhost:6767', 'test-key', bazarr.SonarrConfig(
                sync_only_monitored_series=True, sync_only_monitored_episodes=True))
        req = request.call_args.args[0]
        self.assertEqual(req.get_header('Content-type'), 'application/x-www-form-urlencoded')
        body = urllib.parse.parse_qs(req.data.decode())
        self.assertEqual(body['settings-general-use_sonarr'], ['true'])
        self.assertEqual(body['settings-sonarr-sync_only_monitored_episodes'], ['true'])
        self.assertEqual(body['settings-sonarr-sync_only_monitored_series'], ['true'])
        self.assertEqual(body['settings-sonarr-ssl'], ['false'])

    def test_prowlarr_skips_noop_but_applies_changed_indexer(self):
        model = prowlarr.prowlarr.IndexerResource(
            id=1, name='Example', sort_name='example', app_profile_id=1, tags=[1], enable=True, fields=[])
        indexers = MagicMock()
        indexers.list_indexer.return_value = [model]
        indexers.list_indexer_schema.return_value = [model]
        tags = MagicMock()
        tags.list_tag.return_value = [SimpleNamespace(label='public', id=1)]
        profiles = MagicMock()
        profiles.list_app_profile.return_value = [SimpleNamespace(name='Default', id=1)]
        with patch.object(prowlarr.prowlarr, 'IndexerApi', return_value=indexers), \
             patch.object(prowlarr.prowlarr, 'TagApi', return_value=tags), \
             patch.object(prowlarr.prowlarr, 'AppProfileApi', return_value=profiles):
            prowlarr.sync_indexers([prowlarr.Indexer(sort_name='example', tags=['public'])], None)
            indexers.update_indexer.assert_not_called()
            indexers.create_indexer.assert_not_called()
            prowlarr.sync_indexers([prowlarr.Indexer(sort_name='example', tags=['public'], enable=False)], None)
            indexers.update_indexer.assert_called_once()
            self.assertFalse(indexers.update_indexer.call_args.kwargs['indexer_resource'].enable)


if __name__ == '__main__':
    unittest.main()
