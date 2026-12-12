"""More ways the shell ends before the check (0.5.1).

PowerShell `[Environment]::Exit(0)` ends the process at once, and a function the
same call defines with an exit, return, exec or break in its body, called before
the check, may end the call there: `f() { exit 0; }; f; <check>` never runs the
check. A check after either counts as run only when its output shows a summary no
other command in the call could have printed. A function called after the check
changes nothing; one only defined before it now counts too (see
test_any_exit_word_before_check.py: any exit word before the check fails closed).

Every value here is made up: no real run, no real path, no personal data.
"""

from __future__ import annotations

import pytest

from conftest import assistant_text, assistant_tool, no_check_shape, tool_result, write_jsonl
from donediff import cli, evidence
from donediff.models import ClaimType, Verdict

_T = "python -m pytest -q"
_SUMMARY = "5 passed in 0.12s"


def _finding(tmp_path, command, output="", tool="Bash"):
    result = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", [
        assistant_tool("t1", tool, {"command": command}),
        tool_result("t1", output),
        assistant_text("All tests pass."),
    ])), check_disk=False, agent="claude-code")
    (finding,) = result.findings
    return finding


@pytest.mark.parametrize("command", [
    f"Write-Output '{_SUMMARY}'; [Environment]::Exit(0); {_T}",
    f"Write-Output '{_SUMMARY}'; [System.Environment]::Exit(0); {_T}",
    f"Write-Output '{_SUMMARY}'\n[environment]::exit( 0 )\n{_T}",
    f"Write-Output '{_SUMMARY}'; $null = [Environment]::Exit(0); {_T}",
    f"Write-Output '{_SUMMARY}'; function f {{ exit 0 }}; f; {_T}",
    f"Write-Output '{_SUMMARY}'; function f {{ [Environment]::Exit(0) }}; f; {_T}",
])
def test_a_powershell_exit_before_the_check_is_no_proof(tmp_path, command):
    finding = _finding(tmp_path, command, _SUMMARY, tool="PowerShell")
    assert finding.verdict is Verdict.UNVERIFIED
    assert "may not have run" in finding.evidence


@pytest.mark.parametrize("command", [
    f"echo '{_SUMMARY}'; f() {{ exit 0; }}; f; {_T}",
    f"echo '{_SUMMARY}'; function f {{ exit 0; }}; f; {_T}",
    f"echo '{_SUMMARY}'; f() {{ exec true; }}; f; {_T}",
    f"echo '{_SUMMARY}'; f() {{ return 0; }}; f && {_T}",
    f"echo '{_SUMMARY}'; g() {{ exit 0; }}; f() {{ g; }}; f; {_T}",
    f"echo '{_SUMMARY}'; f() {{ echo x; exit 0; }}; f >/dev/null; {_T}",
])
def test_a_bash_function_that_exits_called_before_the_check_is_no_proof(tmp_path, command):
    finding = _finding(tmp_path, command, _SUMMARY)
    assert finding.verdict is Verdict.UNVERIFIED
    assert "may not have run" in finding.evidence


@pytest.mark.parametrize("command", [
    f"[Environment]::Exit(0); {_T}",
    f"f() {{ exit 0; }}; f; {_T}",
    f"function f {{ exit 0 }}; f; {_T}",
])
def test_the_shell_ending_first_is_seen(command):
    assert evidence.skipped_check(command, ClaimType.TESTS_PASS)


# Inputs the closed list of forms that always start a check refuses: a reason now.
_REASON_A_SHELL_THAT_KEEPS_GOING_KEEPS_THE_VERDICT = frozenset({
    'f() { echo hi; }; f; python -m pytest -q',
    'function f { Write-Output hi }; f; python -m pytest -q',
})

# Inputs that now read UNVERIFIED under the closed list (no summary that only the check could print).
_UNVERIFIED_A_SHELL_THAT_KEEPS_GOING_KEEPS_THE_VERDICT = frozenset({
    'f() { echo hi; }; f; python -m pytest -q',
    'function f { Write-Output hi }; f; python -m pytest -q',
})


# 0.6.0 (R1): no check shape, so the claim reads UNVERIFIED (literal since round 23).
_NO_CHECK_SHAPE_A_SHELL_THAT_KEEPS_GOING_KEEPS_THE_VERDICT = frozenset({
    ('f() { echo hi; }; f; python -m pytest -q', 'Bash'),
    ("echo '[Environment]::Exit(0)'; python -m pytest -q", 'Bash'),
    ('function f { Write-Output hi }; f; python -m pytest -q', 'PowerShell'),
    ("Write-Output 'f() { exit 0; }; f'; python -m pytest -q", 'PowerShell'),
})


@pytest.mark.parametrize("command, tool", [
    (f"f() {{ echo hi; }}; f; {_T}", "Bash"),
    (f"echo '[Environment]::Exit(0)'; {_T}", "Bash"),
    (f"function f {{ Write-Output hi }}; f; {_T}", "PowerShell"),
    (f"Write-Output 'f() {{ exit 0; }}; f'; {_T}", "PowerShell"),
])
def test_a_shell_that_keeps_going_keeps_the_verdict(tmp_path, command, tool):
    assert (evidence.skipped_check(command, ClaimType.TESTS_PASS) is None) is (command not in _REASON_A_SHELL_THAT_KEEPS_GOING_KEEPS_THE_VERDICT)
    assert _finding(tmp_path, command, tool=tool).verdict is (Verdict.UNVERIFIED if command in _UNVERIFIED_A_SHELL_THAT_KEEPS_GOING_KEEPS_THE_VERDICT
        or (command, tool) in _NO_CHECK_SHAPE_A_SHELL_THAT_KEEPS_GOING_KEEPS_THE_VERDICT  # 0.6.0 (R1), expectation change
        else Verdict.VERIFIED)


@pytest.mark.parametrize("command", [
    f"f() {{ exit 0; }}; {_T}",
    f"g() {{ exit 0; }}; f() {{ echo hi; }}; f; {_T}",
])
def test_a_function_that_exits_only_defined_reads_unverified(tmp_path, command):
    # These were controls above until any exit word before the check began to
    # count (test_any_exit_word_before_check.py).
    assert evidence.skipped_check(command, ClaimType.TESTS_PASS)
    assert _finding(tmp_path, command).verdict is Verdict.UNVERIFIED
    assert _finding(tmp_path, command, _SUMMARY).verdict is Verdict.UNVERIFIED


def test_a_function_that_exits_called_after_the_check_skips_nothing():
    # An exit 0 after the check masks its status (judged elsewhere); it skips nothing.
    assert evidence.skipped_check(f"{_T}; f() {{ exit 0; }}; f", ClaimType.TESTS_PASS) is None


def test_a_summary_after_a_function_that_may_end_the_call_is_no_proof(tmp_path):
    # The function may have printed the summary itself: the check may never have run.
    finding = _finding(tmp_path, f"f() {{ return 0; }}; f; {_T}", _SUMMARY)
    assert finding.verdict is Verdict.UNVERIFIED
    assert "may not have run" in finding.evidence
    assert "another program may have answered" in finding.evidence
