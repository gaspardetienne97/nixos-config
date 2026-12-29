import io
import json
import os
import pwd
import sys
import tomllib
from pathlib import Path

import pytest

from second_brain import cli, history, proposals, stt_client
from second_brain.common import CONFLICT, INVALID, ToolError


def run(monkeypatch, capsys, cfg, argv, stdin: bytes | None = None):
    """Run a console script in-process; return (exit code, the one JSON object it printed)."""
    monkeypatch.setenv("SB_VAULT_DIR", str(cfg.vault_dir))
    monkeypatch.setenv("SB_STATE_DIR", str(cfg.state_dir))
    monkeypatch.setenv("SB_DOCUMENT_DIR", str(cfg.document_dir))
    monkeypatch.setattr(sys, "argv", argv)
    if stdin is not None:
        monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(stdin), encoding="utf-8"))
    main = getattr(cli, argv[0].removeprefix("sba-").replace("-", "_") + "_main")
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
    assert len(scripts) == 28
    for name, target in scripts.items():
        module, func = target.split(":")
        assert module == "second_brain.cli", name
        assert callable(getattr(cli, func, None)), f"{name} -> {target} does not exist"


def test_capture_round_trip(monkeypatch, capsys, cfg, tmp_path):
    assert run(monkeypatch, capsys, cfg, ["sba-init"])[1]["created"] is True
    body = tmp_path / "note.md"
    body.write_text("---\nmaintained_by: agent\n---\n# A\n")
    code, out = run(monkeypatch, capsys, cfg, ["sba-write", "create", "Sources/A.md", "--text-file", str(body)])
    assert code == 0 and out["path"] == "Sources/A.md"
    code, out = run(monkeypatch, capsys, cfg, ["sba-read", "Sources/A.md"])
    assert code == 0 and out["maintained_by"] == "agent"
    code, out = run(
        monkeypatch, capsys, cfg,
        ["sba-write", "append", "Sources/A.md", "--bullet", "a fact", "--expect", out["hash"]],
    )  # fmt: skip
    assert code == 0
    code, out = run(monkeypatch, capsys, cfg, ["sba-search", "fact"])
    assert code == 0 and [h["path"] for h in out["results"]] == ["Sources/A.md"]
    code, out = run(monkeypatch, capsys, cfg, ["sba-commit", "Capture: A"])
    assert code == 0 and out["files"] == ["Sources/A.md"]
    sha = out["commit"]
    code, out = run(monkeypatch, capsys, cfg, ["sba-undo", sha])
    assert code == 0 and out["files"] == ["Sources/A.md"]
    assert not (cfg.vault_dir / "Sources/A.md").exists()


def test_thought_and_replace_from_stdin(monkeypatch, capsys, cfg):
    code, out = run(monkeypatch, capsys, cfg, ["sba-write", "thought", "--text-file", "-"], stdin=b"buy milk\n")
    assert code == 0 and out["created"] is True
    assert "buy milk" in (cfg.vault_dir / out["path"]).read_text()

    run(monkeypatch, capsys, cfg, ["sba-init"])  # seeds _meta/index.md (agent-maintained)
    h = run(monkeypatch, capsys, cfg, ["sba-read", "_meta/index.md"])[1]["hash"]
    new = "---\nmaintained_by: agent\n---\n# Index\n\n- [[Sources/A]] — a\n"
    code, out = run(
        monkeypatch, capsys, cfg,
        ["sba-write", "replace", "_meta/index.md", "--text-file", "-", "--expect", h],
        stdin=new.encode(),
    )  # fmt: skip
    assert code == 0
    assert (cfg.vault_dir / "_meta/index.md").read_text() == new


def test_errors_are_json_with_exit_codes(monkeypatch, capsys, cfg):
    code, out = run(monkeypatch, capsys, cfg, ["sba-read", "Nope.md"])
    assert code == 1 and "no such note" in out["error"]
    code, out = run(monkeypatch, capsys, cfg, ["sba-write", "append", "Sources/x.md", "--bullet", "b", "--expect", "zz"])
    assert code == CONFLICT
    code, out = run(monkeypatch, capsys, cfg, ["sba-undo", "HEAD"])
    assert code == INVALID and "not a commit hash" in out["error"]


@pytest.mark.parametrize(
    "argv",
    [
        ["sba-read"],  # missing positional
        ["sba-write", "append", "Sources/x.md", "--bullet", "b"],  # missing --expect
        ["sba-write"],  # missing subcommand
        ["sba-write", "delete", "Sources/x.md"],  # unknown subcommand
        ["sba-search", "x", "--limit", "abc"],
        ["sba-search", "x", "--limit", "0"],
        ["sba-commit", "msg", "--bogus"],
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
        ["sba-write", "thought", "--text-file", str(body)],
        ["sba-read", "Sources/A.md"],
        ["sba-init"],
    ):
        code, out = run(monkeypatch, capsys, cfg, argv)
        assert (code, out) == (1, {"error": "SB_WHISPER_MAX_SECONDS must be a positive integer, got 'abc'"}), argv
    assert not cfg.state_dir.exists()  # nothing ran


def test_text_file_is_size_limited(monkeypatch, capsys, cfg, tmp_path):
    big = tmp_path / "raw.md"
    big.write_bytes(b"x" * (cli.MAX_TEXT_BYTES + 1))
    code, out = run(monkeypatch, capsys, cfg, ["sba-write", "create", "Sources/A.md", "--text-file", str(big)])
    assert code == INVALID and "larger than" in out["error"]
    code, out = run(
        monkeypatch, capsys, cfg, ["sba-write", "thought", "--text-file", "-"], stdin=b"x" * (cli.MAX_TEXT_BYTES + 1)
    )
    assert code == INVALID and "larger than" in out["error"]
    assert not (cfg.vault_dir / "Sources/A.md").exists()

    exact = tmp_path / "ok.md"
    exact.write_bytes(b"x" * cli.MAX_TEXT_BYTES)
    code, _ = run(monkeypatch, capsys, cfg, ["sba-write", "create", "Sources/A.md", "--text-file", str(exact)])
    assert code == 0


def test_text_file_errors(monkeypatch, capsys, cfg, tmp_path):
    code, out = run(
        monkeypatch, capsys, cfg, ["sba-write", "create", "Sources/A.md", "--text-file", str(tmp_path / "missing")]
    )
    assert code == INVALID
    assert out["error"].startswith("--text-file takes a file path or -, not the text itself (cannot read ")
    latin = tmp_path / "latin.md"
    latin.write_bytes("caf\xe9\n".encode("latin-1"))
    code, out = run(monkeypatch, capsys, cfg, ["sba-write", "create", "Sources/A.md", "--text-file", str(latin)])
    assert code == INVALID and "not UTF-8" in out["error"]


def test_init_snapshots_the_vault_then_commits_the_seeded_meta(monkeypatch, capsys, cfg):
    (cfg.vault_dir / "Welcome.md").write_text("hi\n")
    code, out = run(monkeypatch, capsys, cfg, ["sba-init"])
    assert code == 0
    assert out["created"] is True
    assert out["seeded"] == ["_meta/index.md", "_meta/log.md", "_meta/inbox.md"]
    assert out["commit"]
    assert log(cfg) == ["Hermes|Seed _meta", "Snapshot|Vault before agent v2"]
    root = history.git(cfg, "rev-list", "--max-parents=0", "HEAD").stdout.strip()
    assert history.git(cfg, "ls-tree", "-r", "--name-only", root).stdout.split() == ["Welcome.md"]
    assert sorted(tracked(cfg)) == ["Welcome.md", "_meta/inbox.md", "_meta/index.md", "_meta/log.md"]
    assert not (cfg.state_dir / "pending-paths").exists()

    code, out = run(monkeypatch, capsys, cfg, ["sba-init"])
    assert (code, out) == (0, {"created": False, "seeded": [], "commit": None})
    assert len(log(cfg)) == 2


def test_init_keeps_an_existing_meta(monkeypatch, capsys, cfg):
    (cfg.vault_dir / "_meta").mkdir()
    (cfg.vault_dir / "_meta/index.md").write_text("mine\n")
    code, out = run(monkeypatch, capsys, cfg, ["sba-init"])
    assert code == 0 and out["seeded"] == ["_meta/log.md", "_meta/inbox.md"]
    assert (cfg.vault_dir / "_meta/index.md").read_text() == "mine\n"
    assert history.git(cfg, "show", "--name-only", "--format=", "HEAD").stdout.split() == ["_meta/inbox.md", "_meta/log.md"]


def test_text_file_stdin_without_a_pipe_is_refused(monkeypatch, capsys, cfg):
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(b"")))
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    code, out = run(monkeypatch, capsys, cfg, ["sba-write", "thought", "--text-file", "-"])
    assert code == INVALID
    assert out["error"].startswith("--text-file - reads stdin, but nothing was piped in; use a heredoc")
    assert not cfg.state_dir.exists()


def test_options_are_not_abbreviated(monkeypatch, capsys, cfg, tmp_path):
    body = tmp_path / "note.md"
    body.write_text("# A\n")
    code, out = run(monkeypatch, capsys, cfg, ["sba-write", "create", "Sources/A.md", "--text", str(body)])
    assert code == INVALID and "usage" in out
    assert not (cfg.vault_dir / "Sources/A.md").exists()


HINT = "(if a value starts with '-', write --opt=VALUE, or put -- before positional arguments)"


@pytest.mark.parametrize(
    ("argv", "hint"),
    [
        (["sba-write", "append", "Sources/x.md", "--bullet", "-x", "--expect", "h"], True),  # expected one argument
        (["sba-read"], True),  # required
        (["sba-search", "x", "--limit", "abc"], False),
    ],
)
def test_usage_errors_hint_at_dash_values(monkeypatch, capsys, cfg, argv, hint):
    code, out = run(monkeypatch, capsys, cfg, argv)
    assert code == INVALID
    assert out["error"].endswith(HINT) is hint


def test_a_dash_value_works_the_way_the_hint_says(monkeypatch, capsys, cfg, tmp_path):
    body = tmp_path / "note.md"
    body.write_text("# A\n")
    run(monkeypatch, capsys, cfg, ["sba-write", "create", "Sources/A.md", "--text-file", str(body)])
    h = run(monkeypatch, capsys, cfg, ["sba-read", "Sources/A.md"])[1]["hash"]
    code, _ = run(monkeypatch, capsys, cfg, ["sba-write", "append", "Sources/A.md", "--bullet=-x", "--expect", h])
    assert code == 0
    assert "- -x" in (cfg.vault_dir / "Sources/A.md").read_text()


def help_text(monkeypatch, capsys, argv):
    monkeypatch.setattr(sys, "argv", [*argv, "--help"])
    with pytest.raises(SystemExit) as e:
        getattr(cli, argv[0].removeprefix("sba-") + "_main")()
    assert e.value.code == 0
    return capsys.readouterr().out


@pytest.mark.parametrize(
    "argv",
    [
        ["sba-extract"], ["sba-read"], ["sba-search"], ["sba-write"], ["sba-write", "create"],
        ["sba-write", "append"], ["sba-write", "replace"], ["sba-write", "thought"], ["sba-write", "add-line"],
        ["sba-commit"], ["sba-undo"], ["sba-init"],
    ],
)  # fmt: skip
def test_help_explains_exit_codes(monkeypatch, capsys, argv):
    text = help_text(monkeypatch, capsys, argv)
    assert "4 conflict (sba-read again, redo the edit)" in text
    assert "2 bad input (fix and retry)" in text


def test_help_describes_every_argument(monkeypatch, capsys):
    seen = []
    original = cli._Parser.add_argument

    def record(self, *args, **kwargs):
        seen.append((self.prog, args[0], kwargs.get("help")))
        return original(self, *args, **kwargs)

    monkeypatch.setattr(cli._Parser, "add_argument", record)
    for name in ("extract", "read", "search", "write", "commit", "undo", "init"):
        help_text(monkeypatch, capsys, [f"sba-{name}"])
    undocumented = [(prog, arg) for prog, arg, text in seen if not text and arg != "-h"]
    assert undocumented == []
    assert {prog for prog, *_ in seen} >= {"sba-write create", "sba-write add-line", "sba-undo"}
    helps = {(prog, arg): text for prog, arg, text in seen}
    assert helps[("sba-undo", "commit")] == "short hash from sba-commit's `commit` field"
    for op in ("create", "append", "replace", "add-line"):
        assert "vault-relative path" in helps[(f"sba-write {op}", "path")]


def test_the_seed_commit_of_vault_init_cannot_be_undone(monkeypatch, capsys, cfg):
    sha = run(monkeypatch, capsys, cfg, ["sba-init"])[1]["commit"]
    code, out = run(monkeypatch, capsys, cfg, ["sba-undo", sha])
    assert (code, out) == (INVALID, {"error": "the _meta seed cannot be undone"})
    assert (cfg.vault_dir / "_meta/index.md").exists() and (cfg.vault_dir / "_meta/log.md").exists()


def test_add_line(monkeypatch, capsys, cfg):
    run(monkeypatch, capsys, cfg, ["sba-init"])
    before = (cfg.vault_dir / "_meta/log.md").read_text()
    code, out = run(monkeypatch, capsys, cfg, ["sba-write", "add-line", "_meta/log.md", "--line=- 10:00 captured A"])
    assert code == 0 and out["path"] == "_meta/log.md"
    assert (cfg.vault_dir / "_meta/log.md").read_text() == before + "- 10:00 captured A\n"
    code, out = run(monkeypatch, capsys, cfg, ["sba-commit", "Capture: A"])
    assert out["files"] == ["_meta/log.md"]

    (cfg.vault_dir / "Sources").mkdir()
    (cfg.vault_dir / "Sources/Mine.md").write_text("# Mine\n")
    code, out = run(monkeypatch, capsys, cfg, ["sba-write", "add-line", "Sources/Mine.md", "--line", "x"])
    assert code == INVALID and "use append for the owner's notes" in out["error"]
    code, out = run(monkeypatch, capsys, cfg, ["sba-write", "add-line", "_meta/log.md"])
    assert code == INVALID and "--line" in out["error"]


def _fake_stt(monkeypatch, reply=None, error=None):
    def transcribe(cfg, audio, language):
        assert language is None  # voice notes: the service detects the language
        if error:
            raise error
        return reply

    monkeypatch.setattr(stt_client, "transcribe", transcribe)


def test_transcribe_writes_the_text(monkeypatch, capsys, cfg, tmp_path):
    audio, out_file = tmp_path / "v.ogg", tmp_path / "t.txt"
    audio.write_bytes(b"OGG")
    _fake_stt(monkeypatch, {"ok": True, "engine": "parakeet-tdt-0.6b-v3", "device": "cpu",
                            "language": "en", "cues": [[0, "hello"], [1, "world"]]})
    code, out = run(monkeypatch, capsys, cfg, ["sba-transcribe", str(audio), "--out", str(out_file)])
    assert code == 0 and out == {"engine": "parakeet-tdt-0.6b-v3", "device": "cpu", "language": "en", "chars": 11}
    assert out_file.read_text() == "hello world\n"


@pytest.mark.parametrize("reason", ["unusable transcript (no speech); nothing to save",
                                    "audio is over the 45-min cap"])
def test_transcribe_refusal_is_a_note_for_the_agent(monkeypatch, capsys, cfg, tmp_path, reason):
    # Exit 0 with the note as the transcript: a failing exit would make Hermes re-transcribe
    # with its own local Whisper, unchecked, and the owner would never see why.
    audio, out_file = tmp_path / "v.ogg", tmp_path / "t.txt"
    audio.write_bytes(b"OGG")
    _fake_stt(monkeypatch, error=stt_client.Refused(reason))
    code, out = run(monkeypatch, capsys, cfg, ["sba-transcribe", str(audio), "--out", str(out_file)])
    assert code == 0 and out["refused"] == reason and out["chars"] == 0
    assert out_file.read_text() == f"[Voice note not transcribed: {reason}]\n"


@pytest.mark.parametrize("error", [ToolError("transcription service unavailable (No such file or directory)"),
                                   ToolError("transcription failed: internal: RuntimeError: x")])
def test_transcribe_failure_writes_nothing(monkeypatch, capsys, cfg, tmp_path, error):
    audio, out_file = tmp_path / "v.ogg", tmp_path / "t.txt"
    audio.write_bytes(b"OGG")
    _fake_stt(monkeypatch, error=error)
    code, out = run(monkeypatch, capsys, cfg, ["sba-transcribe", str(audio), "--out", str(out_file)])
    assert code == 1 and out["error"] == str(error) and "refused" not in out and not out_file.exists()


def test_transcribe_empty_text_is_an_error(monkeypatch, capsys, cfg, tmp_path):
    # An empty --out makes Hermes read stdout (this JSON) as the transcript.
    audio, out_file = tmp_path / "v.ogg", tmp_path / "t.txt"
    audio.write_bytes(b"OGG")
    _fake_stt(monkeypatch, {"ok": True, "engine": "e", "device": "cpu", "language": "en", "cues": []})
    code, out = run(monkeypatch, capsys, cfg, ["sba-transcribe", str(audio), "--out", str(out_file)])
    assert (code, out) == (1, {"error": "empty transcript"}) and not out_file.exists()


def test_transcribe_missing_file(monkeypatch, capsys, cfg, tmp_path):
    code, _ = run(monkeypatch, capsys, cfg, ["sba-transcribe", str(tmp_path / "nope"), "--out", str(tmp_path / "t")])
    assert code == INVALID


def _is_hook_failure_block(out):
    return out["action"] == "block" and out["message"].startswith("Proposal hook failed (") and out[
        "message"
    ].endswith("); the change was not applied or recorded. Do not retry; tell the owner.")


def test_propose_hook(monkeypatch, capsys, cfg):
    event = {"tool_name": "skill_manage", "session_id": "s", "tool_input": {"action": "patch", "name": "capture"}}
    code, out = run(monkeypatch, capsys, cfg, ["sba-propose-hook"], stdin=json.dumps(event).encode())
    assert code == 0 and out["action"] == "block" and "proposal #1" in out["message"]
    code, out = run(monkeypatch, capsys, cfg, ["sba-propose-hook"], stdin=b'{"tool_name": "terminal"}')
    assert code == 0 and out == {}
    # Hermes blocks a pre_tool_call on exit 2 or on a block directive; this gives both.
    for bad, reason in ((b"not json", "hook payload is not JSON"), (b"[1]", "hook payload is not an object")):
        code, out = run(monkeypatch, capsys, cfg, ["sba-propose-hook"], stdin=bad)
        assert code == cli.HOOK_BLOCK == 2
        assert _is_hook_failure_block(out) and f"({reason})" in out["message"]


def test_propose_hook_fails_closed_on_an_unexpected_error(monkeypatch, capsys, cfg):
    def hook(cfg, event, now):
        raise PermissionError(13, "Permission denied", "proposals.jsonl")

    monkeypatch.setattr(proposals, "hook", hook)
    event = {"tool_name": "skill_manage", "tool_input": {"action": "edit", "name": "capture", "content": "x"}}
    monkeypatch.setenv("SB_STATE_DIR", str(cfg.state_dir))
    monkeypatch.setattr(sys, "argv", ["sba-propose-hook"])
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(json.dumps(event).encode()), encoding="utf-8"))
    with pytest.raises(SystemExit) as e:
        cli.propose_hook_main()
    assert e.value.code == 2
    captured = capsys.readouterr()
    out = json.loads(captured.out)
    assert captured.out.count("\n") == 1 and _is_hook_failure_block(out)
    assert "PermissionError" in out["message"]
    assert "Traceback" in captured.err


def test_proposals_review(monkeypatch, capsys, cfg):
    event = {"tool_name": "skill_manage", "tool_input": {"action": "edit", "name": "capture", "content": "x"}}
    run(monkeypatch, capsys, cfg, ["sba-propose-hook"], stdin=json.dumps(event).encode())
    code, out = run(monkeypatch, capsys, cfg, ["sba-proposals"])
    assert code == 0 and [p["id"] for p in out["pending"]] == [1]
    code, _ = run(monkeypatch, capsys, cfg, ["sba-proposals", "reject", "1"])
    assert code == INVALID  # rejecting needs a reason
    code, out = run(monkeypatch, capsys, cfg, ["sba-proposals", "done", "1"])
    assert code == 0 and out == {"decided": [1], "decision": "done"}


def test_proposals_reminder_is_plain_text(monkeypatch, capsys, cfg):
    monkeypatch.setenv("SB_STATE_DIR", str(cfg.state_dir))
    monkeypatch.setattr(sys, "argv", ["sba-proposals", "reminder"])
    cli.proposals_main()
    assert capsys.readouterr().out == ""
    event = {"tool_name": "skill_manage", "tool_input": {"action": "create", "name": "new"}}
    run(monkeypatch, capsys, cfg, ["sba-propose-hook"], stdin=json.dumps(event).encode())
    monkeypatch.setattr(sys, "argv", ["sba-proposals", "reminder"])
    cli.proposals_main()
    assert capsys.readouterr().out == "1 Hermes proposal is waiting for review (sba-proposals).\n"


def test_proposals_refuses_another_user(monkeypatch, capsys, cfg):
    # Files root creates (plain sudo) would be unwritable for the hook, which runs as Hermes.
    cfg.state_dir.mkdir()
    owner = pwd.getpwuid(cfg.state_dir.stat().st_uid).pw_name
    monkeypatch.setattr(os, "geteuid", lambda: cfg.state_dir.stat().st_uid + 1)
    for argv in (["sba-proposals"], ["sba-proposals", "done", "1"], ["sba-proposals", "reject", "1", "no"]):
        code, out = run(monkeypatch, capsys, cfg, argv)
        assert (code, out) == (INVALID, {"error": f"run as the state directory's owner: sudo -u {owner} sba-proposals ..."}), argv
    monkeypatch.setattr(sys, "argv", ["sba-proposals", "reminder"])
    with pytest.raises(SystemExit) as e:
        cli.proposals_main()
    captured = capsys.readouterr()
    assert e.value.code == INVALID and captured.out == ""
    assert captured.err == f"sba-proposals: run as the state directory's owner: sudo -u {owner} sba-proposals ...\n"
    assert list(cfg.state_dir.iterdir()) == []  # nothing created


def test_proposals_without_a_state_dir_skips_the_owner_check(monkeypatch, capsys, cfg):
    monkeypatch.setattr(os, "geteuid", lambda: 12345)
    code, out = run(monkeypatch, capsys, cfg, ["sba-proposals"])
    assert (code, out) == (0, {"pending": []})


# --- Phase 2 CLIs ---------------------------------------------------------------


def test_inbox_cli(monkeypatch, capsys, cfg):
    from second_brain import inbox, vault

    vault.seed_meta(cfg)
    code, out = run(monkeypatch, capsys, cfg, ["sba-inbox", "add", "--kind", "fact", "--scope", "personal",
                                               "--topic", "music", "--text-file", "-"], stdin=b"Plays a Telecaster.\n")  # fmt: skip
    assert code == 0 and out["commit"] and history.commit_client(cfg, out["commit"]) == "hermes"
    vault.write(cfg, "Sources/pending.md", "a librarian edit, not committed yet\n")
    code, out = run(monkeypatch, capsys, cfg, ["sba-inbox", "list"])
    assert [i["text"] for i in out["items"]] == ["Plays a Telecaster."]
    item = out["items"][0]["id"]
    monkeypatch.setattr(sys, "argv", ["sba-inbox", "list", "--ids-only"])
    cli.inbox_main()
    assert capsys.readouterr().out == f"{item}\n"
    code, out = run(monkeypatch, capsys, cfg, ["sba-inbox", "done", item, "--outcome", "-> [[About me]]"])
    assert code == 0 and out["done"] == [item]
    assert "Sources/pending.md" not in out["files"]  # the inbox journal only
    assert inbox.pending(cfg) == []
    code, out = run(monkeypatch, capsys, cfg, ["sba-inbox", "done", "0123456789", "--outcome", "x"])
    assert code == INVALID


def test_access_cli(monkeypatch, capsys, cfg):
    from second_brain import vault

    vault.create(cfg, "30-Resources/n.md", "# n\n")
    h = vault.read(cfg, "30-Resources/n.md")["hash"]
    code, out = run(monkeypatch, capsys, cfg, ["sba-access", "set", "30-Resources/n.md", "shared", "--expect", h])
    assert code == 0 and vault.frontmatter(vault.current(cfg, "30-Resources/n.md"))["access"] == "shared"


def test_search_keeps_exact_results_and_adds_related(monkeypatch, capsys, cfg):
    from second_brain import search_index, vault

    vault.create(cfg, "Sources/2026-12-01 Video.md", "# v\nsource_url: https://youtu.be/abc123XYZ00\n")
    vault.create(cfg, "30-Resources/Guitars.md", "# Guitars\nTelecaster notes.\n")
    code, out = run(monkeypatch, capsys, cfg, ["sba-search", "--", "zzzNoSuchId"])
    assert code == 0 and out["results"] == [] and "related" not in out
    search_index.refresh(cfg, None)
    code, out = run(monkeypatch, capsys, cfg, ["sba-search", "--", "zzzNoSuchId"])
    assert out["results"] == []  # exact stays exact: no false "already captured"
    code, out = run(monkeypatch, capsys, cfg, ["sba-search", "telecaster"])
    assert [r["path"] for r in out["results"]] == ["30-Resources/Guitars.md"]
    assert [r["path"] for r in out["related"]] == ["30-Resources/Guitars.md"]


def test_task_cli_through_the_local_socket(monkeypatch, capsys, cfg, tmp_path):
    import threading
    import time

    import uvicorn

    from second_brain import mcp_server
    from tests.test_tasks import FakeStore

    sock = tmp_path / "mcp.sock"
    store = FakeStore()
    app = mcp_server.local_app(cfg, store=lambda: store)
    server = mcp_server._Server(uvicorn.Config(app, uds=str(sock), log_level="warning"))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    try:
        monkeypatch.setenv("SB_MCP_SOCKET", str(sock))
        code, out = run(monkeypatch, capsys, cfg, ["sba-task", "add", "Call the luthier", "--due", "2026-12-19"])
        assert code == 0 and out["title"] == "Call the luthier" and out["scope"] == "personal", out
        code, out = run(monkeypatch, capsys, cfg, ["sba-task", "list"])
        assert [x["title"] for x in out["tasks"]] == ["Call the luthier"]
        tid = out["tasks"][0]["id"]
        code, out = run(monkeypatch, capsys, cfg, ["sba-task", "update", tid, "--due", "2026-12-21", "--note", "moved"])
        assert code == 0 and out["due"] == "2026-12-21" and out["notes"].endswith("moved"), out
        code, out = run(monkeypatch, capsys, cfg, ["sba-task", "update", tid, "--clear-due"])
        assert code == 0 and out["due"] is None, out
        code, out = run(monkeypatch, capsys, cfg, ["sba-task", "done", tid, "--note", "booked"])
        assert code == 0 and out["done"] is True
        code, out = run(monkeypatch, capsys, cfg, ["sba-task", "add", "x", "--due", "tomorrow"])
        assert code == 1 and "YYYY-MM-DD" in out["error"]
    finally:
        server.should_exit = True
        t.join(5)


def test_task_cli_without_a_socket(monkeypatch, capsys, cfg):
    monkeypatch.delenv("SB_MCP_SOCKET", raising=False)
    code, out = run(monkeypatch, capsys, cfg, ["sba-task", "list"])
    assert code == 1 and "SB_MCP_SOCKET" in out["error"]


def test_write_list(monkeypatch, capsys, cfg):
    from second_brain import vault

    code, out = run(monkeypatch, capsys, cfg, ["sba-write", "list", "Date places", "Bar Mercurio", "--note", "tiny"])
    assert code == 0 and out["created"] is True and out["list"] == "Date places"
    code, out = run(monkeypatch, capsys, cfg, ["sba-write", "list", "date places", "bar mercurio"])
    assert out["duplicate"] is True
    text = vault.current(cfg, "30-Resources/Lists/Date places.md")
    assert "- [ ] Bar Mercurio — tiny (" in text and ", hermes)" in text


def test_docs_cli_maps_to_the_tools(monkeypatch, capsys, cfg):
    from second_brain import mcp_local

    calls = []
    monkeypatch.setenv("SB_MCP_SOCKET", "/run/sba/mcp/hermes.sock")
    monkeypatch.setattr(mcp_local, "call", lambda sock, tool, args: calls.append((tool, args)) or {"ok": tool})
    code, out = run(monkeypatch, capsys, cfg, ["sba-docs", "search", "passport", "--tag", "Identity", "--after", "2025-01-01"])
    assert code == 0 and out == {"documents": {"ok": "docs_search"}}
    assert calls[-1] == ("docs_search", {"query": "passport", "limit": 10, "tag": "Identity", "after": "2025-01-01"})
    run(monkeypatch, capsys, cfg, ["sba-docs", "read", "12", "--page", "2"])
    assert calls[-1] == ("docs_read", {"id": 12, "page": 2})
    run(monkeypatch, capsys, cfg, ["sba-docs", "update", "12", "--tags", "Tax, IRS ,", "--access", "shared"])
    assert calls[-1] == ("docs_update", {"id": 12, "access": "shared", "tags": ["Tax", "IRS"]})
    run(monkeypatch, capsys, cfg, ["sba-docs", "file", "/var/lib/hermes/.hermes/cache/images/x.jpg", "--title", "Lease"])
    assert calls[-1] == ("docs_file", {"path": "/var/lib/hermes/.hermes/cache/images/x.jpg", "title": "Lease", "access": "personal"})


def test_links_cli_maps_to_the_tools(monkeypatch, capsys, cfg):
    from second_brain import mcp_local

    calls = []
    monkeypatch.setenv("SB_MCP_SOCKET", "/run/sba/mcp/hermes.sock")
    monkeypatch.setattr(mcp_local, "call", lambda sock, tool, args: calls.append((tool, args)) or {"ok": tool})
    url = "https://example.com/a"
    code, _ = run(monkeypatch, capsys, cfg, ["sba-links", "save", url, "--title", "A", "--tags", "home-lab, nix ,"])
    assert code == 0 and calls[-1] == ("links_save", {"url": url, "title": "A", "tags": ["home-lab", "nix"]})
    run(monkeypatch, capsys, cfg, ["sba-links", "save", url])
    assert calls[-1] == ("links_save", {"url": url})
    run(monkeypatch, capsys, cfg, ["sba-links", "queue-new"])
    assert calls[-1] == ("links_queue_new", {})
    _, out = run(monkeypatch, capsys, cfg, ["sba-links", "search", "nix"])
    assert out == {"links": {"ok": "links_search"}} and calls[-1] == ("links_search", {"query": "nix", "limit": 10})


def test_money_cli_maps_to_the_tools(monkeypatch, capsys, cfg):
    from second_brain import mcp_local

    calls = []
    monkeypatch.setenv("SB_MCP_SOCKET", "/run/sba/mcp/hermes.sock")
    monkeypatch.setattr(mcp_local, "call", lambda sock, tool, args: calls.append((tool, args)) or {"ok": tool})
    code, _ = run(monkeypatch, capsys, cfg, ["sba-money", "overview"])
    assert code == 0 and calls[-1] == ("finance_overview", {})
    run(monkeypatch, capsys, cfg, ["sba-money", "transactions", "uber", "--category", "Travel", "--kind", "expense"])
    assert calls[-1] == ("finance_transactions", {"query": "uber", "limit": 20, "category": "Travel", "kind": "expense"})
    run(monkeypatch, capsys, cfg, ["sba-money", "spending", "2026-11-01", "2026-11-30", "--by", "merchant"])
    assert calls[-1] == ("finance_spending", {"after": "2026-11-01", "before": "2026-11-30", "by": "merchant"})
    run(monkeypatch, capsys, cfg, ["sba-money", "update", "abc", "--category", "Dining"])
    assert calls[-1] == ("finance_update", {"id": "abc", "category": "Dining"})


def test_money_cli_sure_tools(monkeypatch, capsys, cfg):
    from second_brain import mcp_local

    calls = []
    monkeypatch.setenv("SB_MCP_SOCKET", "/run/sba/mcp/hermes.sock")
    monkeypatch.setattr(mcp_local, "call", lambda sock, tool, args: calls.append((tool, args)) or {"ok": tool})
    run(monkeypatch, capsys, cfg, ["sba-money", "sure", "get_budget", "--args", '{"month": "2026-12"}'])
    assert calls[-1] == ("finance_sure", {"tool": "get_budget", "arguments": {"month": "2026-12"}})
    code, _ = run(monkeypatch, capsys, cfg, ["sba-money", "sure", "get_budget", "--args", "nope"])
    assert code != 0
