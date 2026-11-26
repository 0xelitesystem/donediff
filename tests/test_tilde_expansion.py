"""The CLI expands a leading ~ in path arguments itself.

Windows PowerShell 5.1 and cmd pass "~/.claude/..." through as typed, so the
docs' example only worked in shells that expand it (bash, pwsh 7). Only "~"
alone, "~/" and "~\\" expand, to the current user's home; a tilde anywhere
else and "~user" forms stay as typed. Every test uses a monkeypatched home,
never the real one.
"""

from __future__ import annotations

import json
import os

import pytest

import donediff.cli as cli
from conftest import assistant_text, assistant_tool, tool_result, write_jsonl

FAKE_HOME = "C:/Users/example" if os.name == "nt" else "/home/example"


@pytest.fixture
def fake_home(monkeypatch):
    monkeypatch.setenv("HOME", FAKE_HOME)
    monkeypatch.setenv("USERPROFILE", FAKE_HOME)
    return FAKE_HOME


def _expand(value: str) -> str:
    return cli.expand_leading_tilde(value)


def test_windows_style_path_expands(fake_home):
    value = "~\\.claude\\projects\\x.jsonl"
    assert _expand(value) == fake_home + "\\.claude\\projects\\x.jsonl"


def test_posix_style_path_expands(fake_home):
    value = "~/.claude/projects/x.jsonl"
    assert _expand(value) == fake_home + "/.claude/projects/x.jsonl"


def test_tilde_alone_is_home(fake_home):
    assert _expand("~") == fake_home


@pytest.mark.parametrize("value", [
    "a/~/b", "x~y", "a\\~\\b", "./~/x.jsonl", "latest", "abc123", "", "C:/logs/~x.jsonl",
])
def test_tilde_not_at_start_is_unchanged(fake_home, value):
    assert _expand(value) == value


@pytest.mark.parametrize("value", ["~other/x", "~other\\x", "~other", "~~/x", "~.claude/x"])
def test_tilde_user_forms_are_unchanged(fake_home, value):
    assert _expand(value) == value


def test_home_with_trailing_separator_does_not_double(monkeypatch):
    home = FAKE_HOME + "/"
    monkeypatch.setenv("HOME", home)
    monkeypatch.setenv("USERPROFILE", home)
    assert _expand("~/x.jsonl") == FAKE_HOME + "/x.jsonl"


def _session_under(home):
    folder = home / ".claude" / "projects" / "demo-project"
    folder.mkdir(parents=True)
    records = [
        assistant_tool("t1", "Bash", {"command": "python -m pytest tests/ -q"}),
        tool_result("t1", "3 passed in 0.10s"),
        assistant_text("All tests pass."),
    ]
    write_jsonl(folder / "session.jsonl", records)


@pytest.fixture
def home_with_session(tmp_path, monkeypatch):
    home = tmp_path / "home"
    _session_under(home)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    # run from elsewhere, so a relative lookup could not find the file by accident
    monkeypatch.chdir(tmp_path)
    return home


def test_cli_audit_finds_posix_tilde_path(home_with_session, capsys):
    code = cli.main(["audit", "~/.claude/projects/demo-project/session.jsonl",
                     "--json", "--no-disk-check"])
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["counts"]["verified"] >= 1


@pytest.mark.skipif(os.name != "nt", reason="a backslash separates folders only on Windows")
def test_cli_audit_finds_windows_tilde_path(home_with_session, capsys):
    code = cli.main(["audit", "~\\.claude\\projects\\demo-project\\session.jsonl",
                     "--json", "--no-disk-check"])
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["counts"]["verified"] >= 1


def test_cli_md_report_path_expands(home_with_session, capsys):
    code = cli.main(["audit", "~/.claude/projects/demo-project/session.jsonl",
                     "--no-disk-check", "--no-color", "--md", "~/report.md"])
    assert code == 0
    assert (home_with_session / "report.md").is_file()
    assert "donediff audit" in (home_with_session / "report.md").read_text(encoding="utf-8")


def test_cli_tilde_user_target_is_left_as_typed(home_with_session, capsys):
    code = cli.main(["audit", "~nobody/.claude/projects/demo-project/session.jsonl",
                     "--no-disk-check"])
    assert code == 2
    assert "~nobody" in capsys.readouterr().err
