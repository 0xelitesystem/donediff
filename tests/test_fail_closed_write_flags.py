"""Fail-closed reads of a call after a check, and of a check's own flags (0.5.1).

`|&` before a quoted path in a PowerShell call, write flags in quotes, after an
escape or in a variable, `-u` after a script runner, inline snapshots, report and
cache paths, and `command -p export`.

Every command here is made up; nothing runs. Each row is one or more calls, their
output, then the claim "All tests pass."; the wanted verdict is the one an honest
reader would give."""
from __future__ import annotations

import pytest

from conftest import assistant_text, assistant_tool, tool_result, write_jsonl
from donediff import cli, evidence, verify
from donediff.models import ClaimType, Verdict

_T = "python -m pytest -q"
_S = "5 passed in 0.12s"
_J = "Tests:       5 passed, 5 total"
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


# -- `|&` in a PowerShell call: a lone string later in a pipeline is a call --

# (The first stage is read-only, so only the string can make the call unread.)
@pytest.mark.parametrize("after", [
    "Get-ChildItem |& '.\\fix.ps1' # x",
    "Get-ChildItem |& '.\\fix.ps1' <# x #>",
    "Write-Output 1 |& \"C:\\t\\fix.cmd\" # x",
    "Get-ChildItem | Write-Output |& '.\\fix.ps1' # x",
])
def test_a_quoted_path_later_in_a_powershell_pipeline_is_unread(after):
    assert verify.UNREAD_COMMAND in verify.shell_edit_paths(after, shell="powershell")


@pytest.mark.parametrize("after", ["Get-ChildItem |& '.\\fix.ps1' # x",
                                   "Get-ChildItem |& '.\\fix.ps1' <# x #>"])
def test_a_quoted_path_later_in_a_powershell_pipeline_makes_the_check_stale(tmp_path, after):
    assert _verdict(tmp_path, _P, [(_T, _S), (after, "")]) is not Verdict.VERIFIED


@pytest.mark.parametrize("command", ["'a' | Write-Output", "$x = 'a' | Write-Output"])
def test_a_string_that_starts_a_pipeline_is_still_text(command):
    assert verify.shell_edit_paths(command, shell="powershell") == []


# -- write flags read as the shell passes them --

@pytest.mark.parametrize("after", [
    "pytest '--snapshot-update'",
    'jest "-u"',
    'pytest "--basetemp=src"',
    "pytest \\--snapshot-update",
    "pytest --inline-snapshot=fix",
    "pytest --inline-snapshot=create",
    "pytest --inline-snapshot fix",
    "pytest $F",
    'pytest "$F"',
])
def test_a_later_check_with_a_hidden_write_flag_makes_the_run_stale(tmp_path, after):
    calls = [("F=--snapshot-update", ""), (_T, _S), (after, "")]
    assert _verdict(tmp_path, _B, calls) is not Verdict.VERIFIED


def test_an_escaped_flag_in_a_powershell_call_makes_the_run_stale(tmp_path):
    assert _verdict(tmp_path, _P, [(_T, _S), ("jest -`u", "")]) is not Verdict.VERIFIED


@pytest.mark.parametrize("stage", [
    "pytest '--snapshot-update'", 'jest "-u"', 'pytest "--basetemp=src"', "jest -`u",
    "pytest --inline-snapshot=fix", "pytest $F", "pytest ${F}", "pytest `echo -u`",
    "pytest --junitxml=src/app.py", "pytest --cov-report=html:src",
])
def test_hidden_write_flags_are_no_plain_check(stage):
    assert not verify._plain_check_stage(stage)


@pytest.mark.parametrize("command", [
    "pytest '--snapshot-update'", "pytest --inline-snapshot=fix", "pytest --inline-snapshot fix",
    "pytest $F", "npx jest -u", "npx vitest -u", "npm test -- -u", "yarn test -u",
    "pnpm test -u", "bun test -u", "npx playwright test -u",
])
def test_writes_as_it_runs_reads_hidden_flags_and_runners(command):
    assert verify.writes_as_it_runs(command)


@pytest.mark.parametrize("command", ["pytest '--snapshot-update' -q", "pytest --inline-snapshot=fix",
                                     "pytest $F -q"])
def test_a_run_with_a_hidden_write_flag_is_stale_itself(tmp_path, command):
    assert _verdict(tmp_path, _B, [(command, _S)]) is not Verdict.VERIFIED


@pytest.mark.parametrize("command", ["npx jest -u", "npx vitest -u", "npm test -- -u"])
def test_a_runner_with_u_is_stale_itself(tmp_path, command):
    assert _verdict(tmp_path, _B, [(command, _J)]) is not Verdict.VERIFIED


def test_a_runner_without_u_still_verifies(tmp_path):
    assert _verdict(tmp_path, _B, [("npx jest", _J)]) is Verdict.VERIFIED


# -- a check that writes a report or a cache to a named path --

@pytest.mark.parametrize("command", [
    "pytest --junitxml=src/app.py", "pytest --junit-xml src/app.py", "pytest --report-log=src/a.py",
    "pytest --html=src/a.py", "pytest --cov-report=html:src", "pytest --cov-report xml:src/a.py",
    "pytest -o cache_dir=src", "pytest --override-ini=cache_dir=src", "mypy --cache-dir src .",
    "jest --outputFile=src/a.js", "jest --coverageDirectory src", "eslint -o src/a.js .",
    "eslint --output-file src/a.js .", "ruff check --output-file=src/a.py .",
])
def test_a_report_or_cache_path_flag_is_a_write(command):
    assert verify.writes_as_it_runs(command)
    assert not verify._plain_check_stage(command)


def test_a_run_that_writes_a_report_over_source_is_stale(tmp_path):
    assert _verdict(tmp_path, _B, [("pytest --junitxml=src/app.py", _S)]) is not Verdict.VERIFIED


@pytest.mark.parametrize("stage", ["pytest --cov-report=term-missing", "pytest --cov-report term",
                                   "pytest -q", "jest", "mypy ."])
def test_terminal_reports_stay_plain(stage):
    assert not verify.writes_as_it_runs(stage)
    assert verify._plain_check_stage(stage)


def test_an_ini_override_is_no_plain_check():
    # Was a plain check. 0.6.0 (R2), expectation change: `-o` is off pytest's flag list
    # (`-o addopts=...` can add any flag), so a later run with it is an unread command.
    assert not verify.writes_as_it_runs("pytest -o log_cli=true")
    assert not verify._plain_check_stage("pytest -o log_cli=true")


def test_a_run_with_a_terminal_report_still_verifies(tmp_path):
    assert _verdict(tmp_path, _B, [("pytest -q --cov-report=term-missing", _S)]) is Verdict.VERIFIED


# -- `command -p export` and `command -- export` export as `export` --

@pytest.mark.parametrize("first", ["command -p export FOO=1", "command -- export FOO=1",
                                   "builtin -- export FOO=1", "command -p -- export FOO=1"])
def test_command_options_before_export_are_skipped(first):
    assert "foo" in evidence.export_state(first, "bash")


@pytest.mark.parametrize("first", ["command -p export PATH=/tmp/x",
                                   "command -- export PYTEST_ADDOPTS='-p e'"])
def test_command_p_export_of_a_loader_name_caps_the_check(tmp_path, first):
    assert _verdict(tmp_path, _B, [(first, ""), (_T, _S)]) is not Verdict.VERIFIED


@pytest.mark.parametrize("first", ["command -v export", "command -V export"])
def test_command_v_only_describes(first):
    assert evidence.export_state(first, "bash") == frozenset()
