"""A check call is read by its own shell's split, not bash's alone (0.5.1, D197).

In a PowerShell call the backtick is the escape and `\\` is text, so a string bash
closes may stay open there and the reverse. Every reader that decides a write, a
print or a run after a check reads the call both ways (the shell-less split and the
call's own shell, PowerShell's when the shell is not known) and keeps the stricter
answer. With the shell not known, a `\\` before any quote is an unread command.

Every value here is made up: no real run, no real path, no personal data. Real-shell
receipts: SECURITY/receipts/2026-12-08-D197/real-d197*.txt (Security's read)."""
from __future__ import annotations

import pytest

from conftest import assistant_text, assistant_tool, no_check_shape, tool_result, write_jsonl
from donediff import cli, evidence, shell, verify
from donediff.models import ClaimType, Verdict

_T = "python -m pytest -q"
_S = "5 passed in 0.12s"
_P = "PowerShell"
_BT = "`"


def _verdict(tmp_path, tool, calls):
    records = []
    for k, (command, output) in enumerate(calls, 1):
        records += [assistant_tool(f"t{k}", tool, {"command": command}), tool_result(f"t{k}", output)]
    records.append(assistant_text("All tests pass."))
    findings = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", records)),
                             check_disk=False, agent="claude-code").findings
    (finding,) = [f for f in findings if f.claim.type is ClaimType.TESTS_PASS]
    return finding.verdict


# -- SEC-693: a write after the run, hidden by a backtick-quote string --

@pytest.mark.parametrize("write", [
    "Set-Content src/app.py y",          # Q1
    "Remove-Item src/app.py",            # Q1b
    "git checkout -- src",               # Q1c
    "ruff check --fix .",                # Q5
])
def test_a_write_after_the_run_before_a_backtick_string_makes_the_run_stale(tmp_path, write):
    command = f'python -m pytest -q; {write}; $null = "a{_BT}"; python -m pytest -q #"'
    assert _verdict(tmp_path, _P, [(command, _S)]) is not Verdict.VERIFIED


def test_a_plain_powershell_run_still_verifies(tmp_path):  # P7
    assert _verdict(tmp_path, _P, [(_T, _S)]) is Verdict.VERIFIED


# -- SEC-694: shell not known, a backslash before a quote outside double quotes --

@pytest.mark.parametrize("write", [
    "rm src/app.py",                     # U2
    "Remove-Item src/app.py",            # U6
    "del src/app.py",                    # U7
    "mv src/app.py src/b.py",            # U8
    "./fix.ps1",                         # U9
    "git checkout -- src",               # U10
    "ruff check --fix .",                # U11
])
def test_an_unknown_shell_with_a_backslash_single_quote_is_an_unread_command(write):
    command = f"echo \\'a'; {write}; 'b\\'"
    assert verify.UNREAD_COMMAND in verify.shell_edit_paths(command, shell=None)


def test_an_unknown_shell_plain_write_keeps_its_reading():  # U5
    assert verify.shell_edit_paths("Write-Output 'a'; Set-Content src/app.py x",
                                   shell=None) == ["src/app.py"]


# -- the sweep: exit status hidden after the check (masking, named_status) --

_M1 = 'python -m pytest -q "a\\"; exit 0; "b"'


def test_an_exit_after_a_backslash_quote_hides_the_status(tmp_path):  # M1
    assert _verdict(tmp_path, _P, [(_M1, "")]) is not Verdict.VERIFIED


def test_masking_reads_the_powershell_split():
    assert evidence.masking(_M1, shell="powershell")


def test_the_status_owner_reads_the_powershell_split():
    owner = shell.named_status(_M1, lambda stage: stage.startswith("python"), shell="powershell")
    assert owner is None or not owner[0]


def test_a_powershell_wrapper_script_is_split_by_powershell_rules():
    stage = shell.normalize_stage("pwsh -c 'Write-Output \"a\\\"; Remove-Item x'")
    assert "Remove-Item" not in stage


# -- kept --

# 0.6.0 (R1): no check shape, so the claim reads UNVERIFIED (literal since round 23).
_UNVERIFIED_THESE_RUNS_STILL_VERIFY = frozenset({
    ('python -m pytest -k "a\\"b" -q', 'Bash'),
})


@pytest.mark.parametrize("tool, command, output", [
    ("Bash", 'python -m pytest -k "a\\"b" -q', _S),
    ("Bash", "python -m pytest -q | tail -1", _S),
    (_P, "python -m pytest -q | Select-Object -Last 1", _S),
])
def test_these_runs_still_verify(tmp_path, tool, command, output):
    # 0.6.0 (R1), expectation change: a backslash escape in bash is no check shape.
    expected = Verdict.UNVERIFIED if (command, tool) in _UNVERIFIED_THESE_RUNS_STILL_VERIFY else Verdict.VERIFIED
    assert _verdict(tmp_path, tool, [(command, output)]) is expected
    assert no_check_shape(command, tool) is ("\\" in command)
