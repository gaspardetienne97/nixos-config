import json

import pytest

from second_brain.common import ToolError, config, run_cli


def test_config_reads_env(monkeypatch):
    monkeypatch.setenv("SB_VAULT_DIR", "/v")
    monkeypatch.setenv("SB_STATE_DIR", "/s")
    cfg = config()
    assert str(cfg.git_dir) == "/s/vault.git"
    assert str(cfg.scan_request) == "/s/nextcloud-scan-request"


def test_run_cli_maps_tool_error(capsys):
    def fail():
        raise ToolError("nope", code=4, hash="abc")

    with pytest.raises(SystemExit) as e:
        run_cli(fail)
    assert e.value.code == 4
    assert json.loads(capsys.readouterr().out) == {"error": "nope", "hash": "abc"}
