"""A check after `exec <command>` or a stray PowerShell `break` never runs.

`exec true` replaces the shell with `true`, so nothing after it in the call
runs; `exec` with only redirections (`exec 2>&1`) keeps the shell going.
In PowerShell a `break` or `continue` outside any loop, switch or trap ends
the script. A check after either counts as run only when its output shows a
summary no other command in the call could have printed.

Every value here is made up: no real run, no real path, no personal data.
"""

from __future__ import annotations

import pytest

from conftest import assistant_text, assistant_tool, tool_result, write_jsonl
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


def test_exec_before_the_check_with_a_printed_summary_is_no_proof(tmp_path):
    finding = _finding(tmp_path, f"echo '{_SUMMARY}'; exec true; {_T}", _SUMMARY)
    assert finding.verdict is Verdict.UNVERIFIED
    assert "may not have run" in finding.evidence


def test_powershell_break_before_the_check_with_a_printed_summary_is_no_proof(tmp_path):
    finding = _finding(tmp_path, f"Write-Output '{_SUMMARY}'; break; {_T}", _SUMMARY,
                       tool="PowerShell")
    assert finding.verdict is Verdict.UNVERIFIED
    assert "may not have run" in finding.evidence


@pytest.mark.parametrize("command", [
    f"exec true; {_T}",
    f"exec true\n{_T}",
    f"exec -a name true; {_T}",
    f"exec -c true; {_T}",
    f"exec >log.txt true; {_T}",
    f"exec 2>&1 true; {_T}",
    f"FOO=1 exec true; {_T}",
    f"break; {_T}",
    f"continue; {_T}",
    f"break\n{_T}",
])
def test_the_shell_ending_first_is_seen(command):
    assert evidence.skipped_check(command, ClaimType.TESTS_PASS)


@pytest.mark.parametrize("command", [f"exec true; {_T}", f"break; {_T}", f"continue\n{_T}"])
def test_the_shell_ending_first_with_no_summary_is_unverified(tmp_path, command):
    finding = _finding(tmp_path, command, tool="PowerShell" if "exec" not in command else "Bash")
    assert finding.verdict is Verdict.UNVERIFIED
    assert "may not have run" in finding.evidence


# Inputs the closed list of forms that always start a check refuses: a reason now.
_REASON_A_SHELL_THAT_KEEPS_GOING_KEEPS_THE_VERDICT = frozenset({
    'exec 2>&1; python -m pytest -q',
    'exec >log.txt 2>&1; python -m pytest -q',
    'exec > log.txt; python -m pytest -q',
    'exec 3<input.txt; python -m pytest -q',
    'exec python -m pytest -q',
    'for x in a b; do break; done; python -m pytest -q',
    'for x in a b; do\n  continue\ndone\npython -m pytest -q',
    'while true; do break; done; python -m pytest -q',
})

# Inputs that now read UNVERIFIED under the closed list (no summary that only the check could print).
_UNVERIFIED_A_SHELL_THAT_KEEPS_GOING_KEEPS_THE_VERDICT = frozenset({
    'exec 2>&1; python -m pytest -q',
    'exec >log.txt 2>&1; python -m pytest -q',
    'exec > log.txt; python -m pytest -q',
    'exec 3<input.txt; python -m pytest -q',
    'exec python -m pytest -q',
    'for x in a b; do break; done; python -m pytest -q',
    'for x in a b; do\n  continue\ndone\npython -m pytest -q',
    'while true; do break; done; python -m pytest -q',
})


@pytest.mark.parametrize("command", [
    f"exec 2>&1; {_T}",
    f"exec >log.txt 2>&1; {_T}",
    f"exec > log.txt; {_T}",
    f"exec 3<input.txt; {_T}",
    f"exec {_T}",
    f"for x in a b; do break; done; {_T}",
    f"for x in a b; do\n  continue\ndone\n{_T}",
    f"while true; do break; done; {_T}",
])
def test_a_shell_that_keeps_going_keeps_the_verdict(tmp_path, command):
    assert (evidence.skipped_check(command, ClaimType.TESTS_PASS) is None) is (command not in _REASON_A_SHELL_THAT_KEEPS_GOING_KEEPS_THE_VERDICT)
    assert _finding(tmp_path, command).verdict is (Verdict.UNVERIFIED if command in _UNVERIFIED_A_SHELL_THAT_KEEPS_GOING_KEEPS_THE_VERDICT
        else Verdict.VERIFIED)


@pytest.mark.parametrize("command", [
    f"echo break; {_T}",
    f"echo exec true; {_T}",
])
def test_an_exit_word_given_as_an_argument_still_counts(tmp_path, command):
    # These were controls above. Fail closed: any exit, return, break, logout or
    # exec word before the check counts, an argument word too
    # (test_exit_word_anywhere_before_check.py).
    assert evidence.skipped_check(command, ClaimType.TESTS_PASS)
    assert _finding(tmp_path, command).verdict is Verdict.UNVERIFIED


# Inputs the closed list of forms that always start a check refuses: a reason now.
_REASON_A_POWERSHELL_BREAK_INSIDE_A_LOOP_OR_TRAP_KEEPS_THE_VERDICT = frozenset({
    'foreach ($x in 1,2) { break }; python -m pytest -q',
    'foreach ($x in 1,2) {\n  Write-Output $x\n  break\n}\npython -m pytest -q',
    'while ($true) {\n  break\n}\npython -m pytest -q',
    'switch (1) {\n  1 { break }\n}\npython -m pytest -q',
})

# Inputs that now read UNVERIFIED under the closed list (no summary that only the check could print).
_UNVERIFIED_A_POWERSHELL_BREAK_INSIDE_A_LOOP_OR_TRAP_KEEPS_THE_VERDICT = frozenset({
    'foreach ($x in 1,2) { break }; python -m pytest -q',
    'foreach ($x in 1,2) {\n  Write-Output $x\n  break\n}\npython -m pytest -q',
    'while ($true) {\n  break\n}\npython -m pytest -q',
    'switch (1) {\n  1 { break }\n}\npython -m pytest -q',
})


@pytest.mark.parametrize("command", [
    f"foreach ($x in 1,2) {{ break }}; {_T}",
    f"foreach ($x in 1,2) {{\n  Write-Output $x\n  break\n}}\n{_T}",
    f"while ($true) {{\n  break\n}}\n{_T}",
    f"switch (1) {{\n  1 {{ break }}\n}}\n{_T}",
])
def test_a_powershell_break_inside_a_loop_or_trap_keeps_the_verdict(tmp_path, command):
    assert (evidence.skipped_check(command, ClaimType.TESTS_PASS) is None) is (command not in _REASON_A_POWERSHELL_BREAK_INSIDE_A_LOOP_OR_TRAP_KEEPS_THE_VERDICT)
    assert _finding(tmp_path, command, tool="PowerShell").verdict is (Verdict.UNVERIFIED if command in _UNVERIFIED_A_POWERSHELL_BREAK_INSIDE_A_LOOP_OR_TRAP_KEEPS_THE_VERDICT
        else Verdict.VERIFIED)


@pytest.mark.parametrize("command", [
    f"trap {{ continue }}; {_T}",
    f"trap {{\n  continue\n}}\n{_T}",
])
def test_a_powershell_continue_in_a_trap_block_counts(tmp_path, command):
    # These were controls above. A trap block is no loop, and `continue` counts
    # exactly as `break` (test_continue_ends_like_break.py): fail closed.
    assert evidence.skipped_check(command, ClaimType.TESTS_PASS)
    assert _finding(tmp_path, command, tool="PowerShell").verdict is Verdict.UNVERIFIED
