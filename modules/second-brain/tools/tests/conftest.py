import pytest

from second_brain.common import Config


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    # git must not read the builder's or the user's config.
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    vault = tmp_path / "vault"
    vault.mkdir()
    return Config(
        vault_dir=vault,
        state_dir=tmp_path / "state",
        whisper_model="tiny",
        whisper_max_seconds=60,
    )
