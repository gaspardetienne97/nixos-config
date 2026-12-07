import io
import json
import sys
import tomllib
from pathlib import Path

import pytest

from second_brain import cli, history
from second_brain.common import CONFLICT, INVALID


def run(monkeypatch, capsys, cfg, argv, stdin: bytes | None = None):
    """Run a console script in-process; return (exit code, the one JSON object it printed)."""
    monkeypatch.setenv("SB_VAULT_DIR", str(cfg.vault_dir))
    monkeypatch.setenv("SB_STATE_DIR", str(cfg.state_dir))
    monkeypatch.setenv("SB_DOCUMENT_DIR", str(cfg.document_dir))
    monkeypatch.setattr(sys, "argv", argv)
    if stdin is not None:
        monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(stdin), encoding="utf-8"))
    main = getattr(cli, argv[0].removeprefix("vault-") + "_main")
    code = 0
    try:
        main()
    except SystemExit as e:
        code = e.code
    out = capsys.readouterr().out
    assert out.count("\n") == 1, f"expected exactly one JSON line, got {out!r}"
    return code, json.loads(out)


def log(cfg):
    return history.git(cfg, "log", "--format=%an|%s").stdout.splitlines()


def tracked(cfg):
    out = history.git(cfg, "ls-tree", "-r", "-z", "--name-only", "HEAD").stdout
    return [p for p in out.split("\0") if p]


def test_every_console_script_resolves_to_a_cli_function():
    pyproject = Path(__file__).parent.parent / "pyproject.toml"
    scripts = tomllib.loads(pyproject.read_text())["project"]["scripts"]
    assert len(scripts) == 7
    for name, target in scripts.items():
        module, func = target.split(":")
        assert module == "second_brain.cli", name
        assert callable(getattr(cli, func, None)), f"{name} -> {target} does not exist"


def test_capture_round_trip(monkeypatch, capsys, cfg, tmp_path):
    assert run(monkeypatch, capsys, cfg, ["vault-init"])[1]["created"] is True
    body = tmp_path / "note.md"
    body.write_text("---\nmaintained_by: agent\n---\n# A\n")
    code, out = run(monkeypatch, capsys, cfg, ["vault-write", "create", "Sources/A.md", "--text-file", str(body)])
    assert code == 0 and out["path"] == "Sources/A.md"
    code, out = run(monkeypatch, capsys, cfg, ["vault-read", "Sources/A.md"])
    assert code == 0 and out["maintained_by"] == "agent"
    code, out = run(
        monkeypatch, capsys, cfg,
        ["vault-write", "append", "Sources/A.md", "--bullet", "a fact", "--expect", out["hash"]],
    )  # fmt: skip
    assert code == 0
    code, out = run(monkeypatch, capsys, cfg, ["vault-search", "fact"])
    assert code == 0 and [h["path"] for h in out["results"]] == ["Sources/A.md"]
    code, out = run(monkeypatch, capsys, cfg, ["vault-commit", "Capture: A"])
    assert code == 0 and out["files"] == ["Sources/A.md"]
    sha = out["commit"]
    code, out = run(monkeypatch, capsys, cfg, ["vault-undo", sha])
    assert code == 0 and out["files"] == ["Sources/A.md"]
    assert not (cfg.vault_dir / "Sources/A.md").exists()


def test_thought_and_replace_from_stdin(monkeypatch, capsys, cfg):
    code, out = run(monkeypatch, capsys, cfg, ["vault-write", "thought", "--text-file", "-"], stdin=b"buy milk\n")
    assert code == 0 and out["created"] is True
    assert "buy milk" in (cfg.vault_dir / out["path"]).read_text()

    run(monkeypatch, capsys, cfg, ["vault-init"])  # seeds _meta/index.md (agent-maintained)
    h = run(monkeypatch, capsys, cfg, ["vault-read", "_meta/index.md"])[1]["hash"]
    new = "---\nmaintained_by: agent\n---\n# Index\n\n- [[Sources/A]] — a\n"
    code, out = run(
        monkeypatch, capsys, cfg,
        ["vault-write", "replace", "_meta/index.md", "--text-file", "-", "--expect", h],
        stdin=new.encode(),
    )  # fmt: skip
    assert code == 0
    assert (cfg.vault_dir / "_meta/index.md").read_text() == new


def test_errors_are_json_with_exit_codes(monkeypatch, capsys, cfg):
    code, out = run(monkeypatch, capsys, cfg, ["vault-read", "Nope.md"])
    assert code == 1 and "no such note" in out["error"]
    code, out = run(monkeypatch, capsys, cfg, ["vault-write", "append", "Sources/x.md", "--bullet", "b", "--expect", "zz"])
    assert code == CONFLICT
    code, out = run(monkeypatch, capsys, cfg, ["vault-undo", "HEAD"])
    assert code == INVALID and "not a commit hash" in out["error"]


@pytest.mark.parametrize(
    "argv",
    [
        ["vault-read"],  # missing positional
        ["vault-write", "append", "Sources/x.md", "--bullet", "b"],  # missing --expect
        ["vault-write"],  # missing subcommand
        ["vault-write", "delete", "Sources/x.md"],  # unknown subcommand
        ["vault-search", "x", "--limit", "abc"],
        ["vault-search", "x", "--limit", "0"],
        ["vault-commit", "msg", "--bogus"],
    ],
)
def test_usage_errors_are_json(monkeypatch, capsys, cfg, argv):
    code, out = run(monkeypatch, capsys, cfg, argv)
    assert code == INVALID
    assert out["error"].startswith(argv[0])
    assert out["usage"].startswith("usage: ")
    assert "\x1b" not in out["error"] + out["usage"]


def test_bad_config_is_a_json_error(monkeypatch, capsys, cfg, tmp_path):
    monkeypatch.setenv("SB_WHISPER_MAX_SECONDS", "abc")
    body = tmp_path / "t.txt"
    body.write_text("x\n")
    for argv in (
        ["vault-write", "thought", "--text-file", str(body)],
        ["vault-read", "Sources/A.md"],
        ["vault-init"],
    ):
        code, out = run(monkeypatch, capsys, cfg, argv)
        assert (code, out) == (1, {"error": "SB_WHISPER_MAX_SECONDS must be an integer, got 'abc'"}), argv
    assert not cfg.state_dir.exists()  # nothing ran


def test_text_file_is_size_limited(monkeypatch, capsys, cfg, tmp_path):
    big = tmp_path / "raw.md"
    big.write_bytes(b"x" * (cli.MAX_TEXT_BYTES + 1))
    code, out = run(monkeypatch, capsys, cfg, ["vault-write", "create", "Sources/A.md", "--text-file", str(big)])
    assert code == INVALID and "larger than" in out["error"]
    code, out = run(
        monkeypatch, capsys, cfg, ["vault-write", "thought", "--text-file", "-"], stdin=b"x" * (cli.MAX_TEXT_BYTES + 1)
    )
    assert code == INVALID and "larger than" in out["error"]
    assert not (cfg.vault_dir / "Sources/A.md").exists()

    exact = tmp_path / "ok.md"
    exact.write_bytes(b"x" * cli.MAX_TEXT_BYTES)
    code, _ = run(monkeypatch, capsys, cfg, ["vault-write", "create", "Sources/A.md", "--text-file", str(exact)])
    assert code == 0


def test_text_file_errors(monkeypatch, capsys, cfg, tmp_path):
    code, out = run(
        monkeypatch, capsys, cfg, ["vault-write", "create", "Sources/A.md", "--text-file", str(tmp_path / "missing")]
    )
    assert code == INVALID
    assert out["error"].startswith("--text-file takes a file path or -, not the text itself (cannot read ")
    latin = tmp_path / "latin.md"
    latin.write_bytes("caf\xe9\n".encode("latin-1"))
    code, out = run(monkeypatch, capsys, cfg, ["vault-write", "create", "Sources/A.md", "--text-file", str(latin)])
    assert code == INVALID and "not UTF-8" in out["error"]


def test_init_snapshots_the_vault_then_commits_the_seeded_meta(monkeypatch, capsys, cfg):
    (cfg.vault_dir / "Welcome.md").write_text("hi\n")
    code, out = run(monkeypatch, capsys, cfg, ["vault-init"])
    assert code == 0
    assert out["created"] is True
    assert out["seeded"] == ["_meta/index.md", "_meta/log.md"]
    assert out["commit"]
    assert log(cfg) == ["Hermes|Seed _meta", "Snapshot|Vault before agent v2"]
    root = history.git(cfg, "rev-list", "--max-parents=0", "HEAD").stdout.strip()
    assert history.git(cfg, "ls-tree", "-r", "--name-only", root).stdout.split() == ["Welcome.md"]
    assert sorted(tracked(cfg)) == ["Welcome.md", "_meta/index.md", "_meta/log.md"]
    assert not (cfg.state_dir / "pending-paths").exists()

    code, out = run(monkeypatch, capsys, cfg, ["vault-init"])
    assert (code, out) == (0, {"created": False, "seeded": [], "commit": None})
    assert len(log(cfg)) == 2


def test_init_keeps_an_existing_meta(monkeypatch, capsys, cfg):
    (cfg.vault_dir / "_meta").mkdir()
    (cfg.vault_dir / "_meta/index.md").write_text("mine\n")
    code, out = run(monkeypatch, capsys, cfg, ["vault-init"])
    assert code == 0 and out["seeded"] == ["_meta/log.md"]
    assert (cfg.vault_dir / "_meta/index.md").read_text() == "mine\n"
    assert history.git(cfg, "show", "--name-only", "--format=", "HEAD").stdout.split() == ["_meta/log.md"]


def test_text_file_stdin_without_a_pipe_is_refused(monkeypatch, capsys, cfg):
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(b"")))
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    code, out = run(monkeypatch, capsys, cfg, ["vault-write", "thought", "--text-file", "-"])
    assert code == INVALID
    assert out["error"].startswith("--text-file - reads stdin, but nothing was piped in; use a heredoc")
    assert not cfg.state_dir.exists()


def test_options_are_not_abbreviated(monkeypatch, capsys, cfg, tmp_path):
    body = tmp_path / "note.md"
    body.write_text("# A\n")
    code, out = run(monkeypatch, capsys, cfg, ["vault-write", "create", "Sources/A.md", "--text", str(body)])
    assert code == INVALID and "usage" in out
    assert not (cfg.vault_dir / "Sources/A.md").exists()


HINT = "(if a value starts with '-', write --opt=VALUE, or put -- before positional arguments)"


@pytest.mark.parametrize(
    ("argv", "hint"),
    [
        (["vault-write", "append", "Sources/x.md", "--bullet", "-x", "--expect", "h"], True),  # expected one argument
        (["vault-read"], True),  # required
        (["vault-search", "x", "--limit", "abc"], False),
    ],
)
def test_usage_errors_hint_at_dash_values(monkeypatch, capsys, cfg, argv, hint):
    code, out = run(monkeypatch, capsys, cfg, argv)
    assert code == INVALID
    assert out["error"].endswith(HINT) is hint


def test_a_dash_value_works_the_way_the_hint_says(monkeypatch, capsys, cfg, tmp_path):
    body = tmp_path / "note.md"
    body.write_text("# A\n")
    run(monkeypatch, capsys, cfg, ["vault-write", "create", "Sources/A.md", "--text-file", str(body)])
    h = run(monkeypatch, capsys, cfg, ["vault-read", "Sources/A.md"])[1]["hash"]
    code, _ = run(monkeypatch, capsys, cfg, ["vault-write", "append", "Sources/A.md", "--bullet=-x", "--expect", h])
    assert code == 0
    assert "- -x" in (cfg.vault_dir / "Sources/A.md").read_text()


def help_text(monkeypatch, capsys, argv):
    monkeypatch.setattr(sys, "argv", [*argv, "--help"])
    with pytest.raises(SystemExit) as e:
        getattr(cli, argv[0].removeprefix("vault-") + "_main")()
    assert e.value.code == 0
    return capsys.readouterr().out


@pytest.mark.parametrize(
    "argv",
    [
        ["vault-extract"], ["vault-read"], ["vault-search"], ["vault-write"], ["vault-write", "create"],
        ["vault-write", "append"], ["vault-write", "replace"], ["vault-write", "thought"], ["vault-write", "add-line"],
        ["vault-commit"], ["vault-undo"], ["vault-init"],
    ],
)  # fmt: skip
def test_help_explains_exit_codes(monkeypatch, capsys, argv):
    text = help_text(monkeypatch, capsys, argv)
    assert "4 conflict (vault-read again, redo the edit)" in text
    assert "2 bad input (fix and retry)" in text


def test_help_describes_every_argument(monkeypatch, capsys):
    seen = []
    original = cli._Parser.add_argument

    def record(self, *args, **kwargs):
        seen.append((self.prog, args[0], kwargs.get("help")))
        return original(self, *args, **kwargs)

    monkeypatch.setattr(cli._Parser, "add_argument", record)
    for name in ("extract", "read", "search", "write", "commit", "undo", "init"):
        help_text(monkeypatch, capsys, [f"vault-{name}"])
    undocumented = [(prog, arg) for prog, arg, text in seen if not text and arg != "-h"]
    assert undocumented == []
    assert {prog for prog, *_ in seen} >= {"vault-write create", "vault-write add-line", "vault-undo"}
    helps = {(prog, arg): text for prog, arg, text in seen}
    assert helps[("vault-undo", "commit")] == "short hash from vault-commit's `commit` field"
    for op in ("create", "append", "replace", "add-line"):
        assert "vault-relative path" in helps[(f"vault-write {op}", "path")]


def test_the_seed_commit_of_vault_init_cannot_be_undone(monkeypatch, capsys, cfg):
    sha = run(monkeypatch, capsys, cfg, ["vault-init"])[1]["commit"]
    code, out = run(monkeypatch, capsys, cfg, ["vault-undo", sha])
    assert (code, out) == (INVALID, {"error": "the _meta seed cannot be undone"})
    assert (cfg.vault_dir / "_meta/index.md").exists() and (cfg.vault_dir / "_meta/log.md").exists()


def test_add_line(monkeypatch, capsys, cfg):
    run(monkeypatch, capsys, cfg, ["vault-init"])
    before = (cfg.vault_dir / "_meta/log.md").read_text()
    code, out = run(monkeypatch, capsys, cfg, ["vault-write", "add-line", "_meta/log.md", "--line=- 10:00 captured A"])
    assert code == 0 and out["path"] == "_meta/log.md"
    assert (cfg.vault_dir / "_meta/log.md").read_text() == before + "- 10:00 captured A\n"
    code, out = run(monkeypatch, capsys, cfg, ["vault-commit", "Capture: A"])
    assert out["files"] == ["_meta/log.md"]

    (cfg.vault_dir / "Sources").mkdir()
    (cfg.vault_dir / "Sources/Mine.md").write_text("# Mine\n")
    code, out = run(monkeypatch, capsys, cfg, ["vault-write", "add-line", "Sources/Mine.md", "--line", "x"])
    assert code == INVALID and "use append for the owner's notes" in out["error"]
    code, out = run(monkeypatch, capsys, cfg, ["vault-write", "add-line", "_meta/log.md"])
    assert code == INVALID and "--line" in out["error"]
