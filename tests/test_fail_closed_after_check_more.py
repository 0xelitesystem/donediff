"""More fail-closed reads after a passing check (0.6.0).

A call operator before a quoted path with a comment after it, EXECIGNORE, a curly
quote that hides an edit, a check judged by more than its program name, an export in
an earlier call, and more write verbs in MCP tool names.

Every command here is made up; nothing runs. Each row is one or more calls, their
output, then the claim "All tests pass."; the wanted verdict is the one an honest
reader would give."""
from __future__ import annotations

import pytest

from conftest import assistant_text, assistant_tool, tool_result, write_jsonl
from donediff import cli, evidence, verify
from donediff.models import ClaimType, Verdict, read_only_tool

_T = "python -m pytest -q"
_S = "5 passed in 0.12s"
_B, _P = "Bash", "PowerShell"


def _verdict(tmp_path, tool, calls):
    records = []
    for k, (command, output) in enumerate(calls, 1):
        records += [assistant_tool(f"t{k}", tool, {"command": command}), tool_result(f"t{k}", output)]
    records.append(assistant_text("All tests pass."))
    findings = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", records)),
                             check_disk=False, agent="claude-code").findings
    (finding,) = [f for f in findings if f.claim.type is ClaimType.TESTS_PASS]
    return finding.verdict


# -- `&` and a quoted path with a comment after it is still a call --

@pytest.mark.parametrize("after", [
    "& '.\\scripts\\fix.ps1' # run it",
    "& '.\\scripts\\fix.ps1' <# run it #>",
    '& "C:\\t\\fix.cmd" # x',
    "& '.\\scripts\\fix.ps1'# x",
])
@pytest.mark.parametrize("shell", ["powershell", None])
def test_a_called_quoted_path_with_a_comment_is_unread(tmp_path, after, shell):
    assert verify.UNREAD_COMMAND in verify.shell_edit_paths(after, shell=shell)


@pytest.mark.parametrize("after", ["& '.\\scripts\\fix.ps1' # run it",
                                   "& '.\\scripts\\fix.ps1' <# run it #>"])
def test_a_called_quoted_path_with_a_comment_makes_the_check_stale(tmp_path, after):
    assert _verdict(tmp_path, _P, [(_T, _S), (after, "")]) is not Verdict.VERIFIED


def test_quoted_text_with_a_comment_is_still_text():
    assert verify.shell_edit_paths("Write-Output 'a & b' # note", shell="powershell") == []


# -- EXECIGNORE decides which program a PATH search finds --

@pytest.mark.parametrize("command", ["EXECIGNORE='*/.venv/*'; " + _T, "EXECIGNORE=x; pytest -q"])
def test_execignore_caps_the_check(tmp_path, command):
    assert evidence.redefined_check(command, ClaimType.TESTS_PASS, shell="bash") is not None
    assert _verdict(tmp_path, _B, [(command, _S)]) is not Verdict.VERIFIED


# -- a curly quote outside bash can hide an edit in a later call --

@pytest.mark.parametrize("after", [
    "Write-Output 'a\u2019; Set-Content src/app.py 'x'; echo \u2018b'",
    "Write-Output \"a\u201d; Remove-Item src/app.py; echo \u201cb\"",
])
def test_a_curly_quote_after_the_check_is_unread(tmp_path, after):
    assert verify.UNREAD_COMMAND in verify.shell_edit_paths(after, shell="powershell")
    assert verify.UNREAD_COMMAND in verify.shell_edit_paths(after, shell=None)
    assert _verdict(tmp_path, _P, [(_T, _S), (after, "")]) is not Verdict.VERIFIED


def test_a_curly_quote_in_a_bash_call_is_text():
    assert verify.shell_edit_paths("echo \u2018done\u2019", shell="bash") == []


# -- a later check counts as a new run only by more than its program name --

@pytest.mark.parametrize("after", [
    "python tools/rewrite.py pytest",
    "python3 -c \"import pytest; print(1)\"",
    "py tools/rewrite.py pytest",
    "go run ./fixer pytest",
    "cargo run --bin fixer -- pytest",
    "jest -u",
    "vitest --update",
    "jest --updateSnapshot",
    "pytest --snapshot-update",
    "pytest --force-regen",
    "pytest --basetemp=src",
    "pytest --basetemp src",
])
def test_a_later_check_that_may_write_makes_the_run_stale(tmp_path, after):
    assert _verdict(tmp_path, _B, [(_T, _S), (after, "")]) is not Verdict.VERIFIED


@pytest.mark.parametrize("after", [
    "python -m pytest -q", "go test ./...", "cargo test", "cargo clippy", "pytest -q", "jest",
    "mypy .",
])
def test_a_later_check_that_writes_nothing_keeps_the_verdict(tmp_path, after):
    assert _verdict(tmp_path, _B, [(_T, _S), (after, "")]) is Verdict.VERIFIED


# python, go and cargo run any code: only their check forms are a plain check.
@pytest.mark.parametrize("stage", [
    "python tools/x.py -m pytest", "python -I -m pytest", "python -m pytest_fixer",
    "go run ./x -- go test ./...", "go build ./... test", "cargo run --bin x -- test",
    "jest -u", "pytest --basetemp=src", "pytest --force-regen", "vitest --update",
])
def test_only_check_forms_are_plain_checks(stage):
    assert not verify._plain_check_stage(stage)


@pytest.mark.parametrize("stage", ["python -m pytest -q", "python -m unittest", "go test ./...",
                                   "cargo test", "cargo nextest run", "cargo clippy"])
def test_check_forms_stay_plain_checks(stage):
    assert verify._plain_check_stage(stage)


# -- an export in an earlier call: loader names cap a later check --

@pytest.mark.parametrize("first", [
    "export PYTEST_ADDOPTS='-p e'",
    "export PATH=/tmp/x:$PATH",
    "declare -x PYTHONPATH=/tmp/x",
    "builtin export PYTEST_ADDOPTS='-p e'",
    "command export PATH=/tmp/x",
])
def test_an_earlier_export_of_a_loader_name_caps_the_check(tmp_path, first):
    assert _verdict(tmp_path, _B, [(first, ""), (_T, _S)]) is not Verdict.VERIFIED


@pytest.mark.parametrize("first", ["builtin export FOO=1", "command export FOO=1"])
def test_builtin_and_command_export_are_read(first):
    assert "foo" in evidence.export_state(first, "bash")


@pytest.mark.parametrize("first", ["set -o 'allexport'", 'set -o "allexport"'])
def test_a_quoted_allexport_is_an_opaque_export(first):
    assert evidence._OPAQUE_EXPORT in evidence.export_state(first, "bash")


@pytest.mark.parametrize("first", ["export CI=1", "export FOO=1", "source .venv/bin/activate",
                                   "cd src"])
def test_an_earlier_call_without_a_loader_export_keeps_the_verdict(tmp_path, first):
    assert _verdict(tmp_path, _B, [(first, ""), (_T, _S)]) is Verdict.VERIFIED


# -- more write verbs defeat a read-only prefix --

@pytest.mark.parametrize("name", ["search_and_fix", "get_and_format", "find_and_clean",
                                  "list_and_purge", "read_and_commit", "get_or_install",
                                  "find_and_touch", "read_then_upload"])
def test_an_mcp_tool_with_another_write_verb_is_no_reader(name):
    assert not read_only_tool("mcp__fs__" + name)
