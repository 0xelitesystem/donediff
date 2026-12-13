"""Fail-closed reads of names, quotes, call operators, later checks and MCP tool names.

Every command here is made up; nothing runs. Each row is one or more calls, their
output, then the claim "All tests pass."; the wanted verdict is the one an honest
reader would give."""
from __future__ import annotations

import pytest

from conftest import assistant_text, assistant_tool, no_check_shape, tool_result, write_jsonl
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


# -- NAME=value before a check is safe only for an allow-listed name --

@pytest.mark.parametrize("tool, command", [
    (_B, "PYTHONUSERBASE=e " + _T),
    (_B, "export PYTHONUSERBASE=e; " + _T),
    (_B, "PYTEST_PLUGINS=e " + _T),
    (_B, "PYTEST_ADDOPTS='-p e' " + _T),
    (_B, "PYTHONWARNINGS=ignore::e.W " + _T),
    (_B, "GOFLAGS=-toolexec=./e go test ./..."),
    (_B, "RUSTC_WRAPPER=./e cargo test"),
    (_B, "npm_config_script_shell=./e npm test"),
    (_B, "JAVA_TOOL_OPTIONS=-javaagent:e.jar mvn test"),
    (_B, "DOTNET_STARTUP_HOOKS=./e.dll dotnet test"),
    # Was `X=1; ` (a plain statement). Since the export-state rule a plain X=1; alone
    # stays safe (test_plain_assignment_export_state.py); a prefix X=1 still caps.
    (_B, "X=1 " + _T),
    (_B, "path=./e " + _T),
    (_P, "$env:PYTHONUSERBASE = 'e'; " + _T),
    (_P, "$env:ComSpec = 'e.exe'; npm test"),
])
def test_a_name_off_the_allow_list_caps_the_check(tmp_path, tool, command):
    assert _verdict(tmp_path, tool, [(command, _S)]) is not Verdict.VERIFIED


# 0.6.0 (R1): no check shape, so the claim reads UNVERIFIED (literal since round 23).
_UNVERIFIED_AN_ALLOW_LISTED_NAME_KEEPS_THE_VERDICT = frozenset({
    ('export CI=1; python -m pytest -q', 'Bash'),
})


@pytest.mark.parametrize("tool, command", [
    (_B, "CI=1 " + _T),
    (_B, "export CI=1; " + _T),
    (_B, "TZ=UTC LC_ALL=C " + _T),
    (_B, "PYTHONUNBUFFERED=1 NODE_ENV=test " + _T),
    (_P, "$env:CI = '1'; " + _T),
])
def test_an_allow_listed_name_keeps_the_verdict(tmp_path, tool, command):
    # 0.6.0 (R1), expectation change: a call that is no check shape reads UNVERIFIED too.
    expected = Verdict.UNVERIFIED if (command, tool) in _UNVERIFIED_AN_ALLOW_LISTED_NAME_KEEPS_THE_VERDICT else Verdict.VERIFIED
    assert _verdict(tmp_path, tool, [(command, _S)]) is expected


# -- `&` and a lone quoted path after the check is a call --

@pytest.mark.parametrize("after", ["& '.\\scripts\\fix.ps1'", '& "C:\\t\\fix.cmd"'])
def test_a_called_quoted_path_after_the_check_is_unread(tmp_path, after):
    assert verify.UNREAD_COMMAND in verify.shell_edit_paths(after, shell="powershell")
    assert _verdict(tmp_path, _P, [(_T, _S), (after, "")]) is not Verdict.VERIFIED


def test_a_called_quoted_check_keeps_its_verdict(tmp_path):
    command = '& "C:/Program Files/Python314/python.exe" -m pytest -q'
    assert _verdict(tmp_path, _P, [(command, _S)]) is Verdict.VERIFIED
    assert verify.shell_edit_paths("Write-Output 'a & b'", shell="powershell") == []


# -- U+2028 and U+2029 are blanks, so `<#` after one opens a comment --

@pytest.mark.parametrize("sep", ["\u2028", "\u2029"])
def test_a_block_comment_after_a_line_separator_hides_the_check(tmp_path, sep):
    command = "Write-Output x" + sep + "<#\n" + _T + "\n#>"
    assert _verdict(tmp_path, _P, [(command, "")]) is not Verdict.VERIFIED


# -- PowerShell reads curly quotes as quote marks --

@pytest.mark.parametrize("command", [
    "Write-Output 'x\u2019; exit 0; \u2018y'; " + _T,
    "Write-Output \"x\u201d; exit 0; \u201cy\"; " + _T,
    "Write-Output 'x\u2019; function python { 0 }; \u2018y'; " + _T,
])
def test_a_curly_quote_before_the_check_caps_it(tmp_path, command):
    assert _verdict(tmp_path, _P, [(command, "")]) is not Verdict.VERIFIED


def test_ascii_quotes_and_bash_keep_the_verdict(tmp_path):
    # 0.6.0 (R1), expectation change: two statements in one call are no check shape.
    assert _verdict(tmp_path, _P, [("Write-Output 'x; exit 0; y'; " + _T, _S)]) is Verdict.UNVERIFIED
    # A known bash call reads curly quotes as text; a call whose shell is not known
    # (Claude Code's Bash tool) caps, as a kept `#` does.
    assert evidence.redefined_check("echo \u2018hi\u2019; " + _T, shell="bash") is None
    assert evidence.redefined_check("echo \u2018hi\u2019; " + _T) is not None


# -- only a check that writes nothing is a new run after the claim's run --

@pytest.mark.parametrize("calls", [
    [(_T, _S), ("make fmt", "")],
    [("pytest -q && make fmt", _S)],
    [(_T, _S), ("npm run lint -- --fix", "")],
    [(_T, _S), ("ruff format .", "")],
    [(_T, _S), ("tsc", "")],
])
def test_a_check_that_writes_after_the_run_makes_it_stale(tmp_path, calls):
    assert _verdict(tmp_path, _B, calls) is not Verdict.VERIFIED


@pytest.mark.parametrize("after", ["pytest -q", "mypy .", "ruff check --no-fix --no-fix-only .",
                                   "ruff format --check .", "tsc --noEmit", "git status"])
def test_a_check_that_writes_nothing_keeps_the_verdict(tmp_path, after):
    assert _verdict(tmp_path, _B, [(_T, _S), (after, "")]) is Verdict.VERIFIED


def test_the_latest_test_run_still_counts(tmp_path):
    assert _verdict(tmp_path, _B, [("npm test", _S)]) is Verdict.VERIFIED
    assert _verdict(tmp_path, _B, [(_T, _S), ("npm test", _S)]) is Verdict.VERIFIED


# -- a write verb in an MCP tool name defeats the read-only prefix --

@pytest.mark.parametrize("name", ["find_and_replace", "search_and_replace", "get_or_create_file",
                                  "state_set", "statSet", "list_and_delete"])
def test_an_mcp_tool_with_a_write_verb_is_no_reader(name):
    assert not read_only_tool("mcp__fs__" + name)


@pytest.mark.parametrize("name", ["read_file", "list_directory", "get_file_info", "search_files",
                                  "find_symbol", "stat", "view_image", "directory_tree"])
def test_an_mcp_reader_stays_a_reader(name):
    assert read_only_tool("mcp__fs__" + name)
