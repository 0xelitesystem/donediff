"""The statement splitter reads PowerShell's escapes in a PowerShell call (0.5.1).

PowerShell's escape is the backtick, inside and outside double quotes; `\\` is plain
text. So in a PowerShell call `Write-Output "a\\"; Set-Content x; "b"` runs three
statements (pwsh 7.7 and Windows PowerShell 5.1 both wrote the file), while bash reads
one string. And `Write-Output "a`"; Set-Content x; `"b"` is one string that runs
nothing. When the shell is not known, a double-quoted part that holds `\\"` may be read
either way, so the call is an unread command (fail closed).

Every value here is made up: no real run, no real path, no personal data. Real-shell
receipts: checks/2026-12-08-round17/shells6.ps1 and its two -out.txt files."""
from __future__ import annotations

import pytest

from conftest import assistant_text, assistant_tool, no_check_shape, tool_result, write_jsonl
from donediff import cli, verify
from donediff.models import ClaimType, Verdict
from donediff.shell import split_statements

_T = "python -m pytest -q"
_S = "5 passed in 0.12s"
_M = "Success: no issues found in 3 source files"
_P, _B = "PowerShell", "Bash"


def _verdict(tmp_path, tool, calls):
    records = []
    for k, (command, output) in enumerate(calls, 1):
        records += [assistant_tool(f"t{k}", tool, {"command": command}), tool_result(f"t{k}", output)]
    records.append(assistant_text("All tests pass."))
    findings = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", records)),
                             check_disk=False, agent="claude-code").findings
    (finding,) = [f for f in findings if f.claim.type is ClaimType.TESTS_PASS]
    return finding.verdict


# -- a statement after a bash-style \" in a PowerShell call runs --

@pytest.mark.parametrize("command, output", [
    ('Write-Output "a\\"; Set-Content src/app.py x; "b"', ""),            # Z1
    ('Write-Output "a\\" | Set-Content src/app.py; "b"', ""),              # Z2
    ('python -m mypy . "a\\"; python -m mypy . --cache-dir=src; "b"', _M),  # Z3
])
def test_a_powershell_statement_after_a_backslash_quote_makes_the_run_stale(tmp_path, command, output):
    assert _verdict(tmp_path, _P, [(_T, _S), (command, output)]) is not Verdict.VERIFIED


def test_the_splitter_reads_backslash_as_text_in_a_powershell_call():
    command = 'Write-Output "a\\"; Set-Content src/app.py x; "b"'
    assert len(split_statements(command, "powershell")) == 3
    assert len(split_statements(command, "bash")) == 1


def test_the_splitter_reads_a_backtick_quote_in_a_powershell_call():
    command = 'Write-Output "a`"; Set-Content src/app.py x; `"b"'
    assert len(split_statements(command, "powershell")) == 1


def test_an_unknown_shell_with_a_backslash_quote_is_an_unread_command():
    command = 'echo "a\\"; rm src/app.py; \\"b"'
    assert verify.UNREAD_COMMAND in verify.shell_edit_paths(command, shell=None)


# -- kept --

@pytest.mark.parametrize("tool, command, output", [
    (_P, "Write-Output a\\; Set-Content src/app.py x", ""),                # Z4: \; is no escape
    (_B, 'echo "a\\"; rm src/app.py; \\"b"', ""),                          # bash: one echo
])
def test_these_writes_keep_their_reading(tmp_path, tool, command, output):
    verdict = _verdict(tmp_path, tool, [(_T, _S), (command, output)])
    assert (verdict is Verdict.VERIFIED) is (tool == _B)


@pytest.mark.parametrize("command, printed", [
    ('Write-Output "x`"; python -m pytest -q; `"5 passed in 0.12s"',      # F1
     'x"; python -m pytest -q; "5 passed in 0.12s'),
    ("Write-Output x`; python -m pytest -q`; 5 passed in 0.12s",          # F2
     "x; python -m pytest -q; 5 passed in 0.12s"),
])
def test_a_run_printed_as_text_is_no_run(tmp_path, command, printed):
    assert _verdict(tmp_path, _P, [(command, printed)]) is not Verdict.VERIFIED


@pytest.mark.parametrize("command", [
    'python -m pytest -k "a\\"b" -q',          # bash: \" inside double quotes
    "python -m pytest -k a\\;b -q",
])
def test_a_bash_run_with_an_escaped_quote_is_no_check_shape(tmp_path, command):
    # 0.6.0 (R1), expectation change: a backslash escape is no check shape: UNVERIFIED.
    assert no_check_shape(command)
    assert _verdict(tmp_path, _B, [(command, _S)]) is Verdict.UNVERIFIED
