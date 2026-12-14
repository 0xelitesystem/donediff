"""PowerShell `continue` outside a loop ends the script, as `break` does (0.5.1).

`continue` in an if block, a script block, a function body or a ForEach-Object
block, or with a label no loop has, ends a PowerShell script there: the summary
printed before it is all the output, the check never runs, and the exit code is 0.
`continue` now counts exactly as `break`: any `continue` word before the check
puts it under the after-exit rule, except a bare `continue` whose innermost open
block is a loop or switch body.

Every value here is made up: no real run, no real path, no personal data.
"""

from __future__ import annotations

import time

import pytest

from conftest import assistant_text, assistant_tool, tool_result, write_jsonl
from donediff import cli, evidence
from donediff.models import ClaimType, Verdict

_T = "python -m pytest -q"
_SUMMARY = "5 passed in 0.12s"
_PS = f"Write-Output '{_SUMMARY}'; "


def _finding(tmp_path, command, output="", tool="PowerShell"):
    result = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", [
        assistant_tool("t1", tool, {"command": command}),
        tool_result("t1", output),
        assistant_text("All tests pass."),
    ])), check_disk=False, agent="claude-code")
    (finding,) = result.findings
    return finding


_PROBES = [
    _PS + "1 | % { continue }; " + _T,                                   # P4
    _PS + "if ($true) { continue }; " + _T,                              # P6
    _PS + "function f { continue }; f; " + _T,                           # P8
    _PS + "foreach ($i in 1) { continue x }; " + _T,                     # P40
    _PS + "if ($true) { Write-Output x; continue }; " + _T,              # R8
    _PS + "function f { Write-Output x; continue }; f; " + _T,           # R18
]


@pytest.mark.parametrize("command", _PROBES)
def test_a_check_after_continue_outside_a_loop_is_no_proof(tmp_path, command):
    assert _finding(tmp_path, command, _SUMMARY).verdict is not Verdict.VERIFIED


@pytest.mark.parametrize("command", _PROBES)
def test_the_continue_is_seen(command):
    assert evidence.skipped_check(command, ClaimType.TESTS_PASS)


# Inputs the closed list of forms that always start a check refuses: a reason now.
_REASON_A_CONTINUE_IN_A_LOOP_KEEPS_THE_VERDICT = frozenset({
    'foreach ($i in 1,2) { continue }; python -m pytest -q',
    'for x in a b; do continue; done; python -m pytest -q',
})

# Were VERIFIED: a loop head and Write-Error are off the safe list of forms before a check
# (test_only_safe_forms_before_check.py).
_UNVERIFIED_OFF_THE_SAFE_LIST_BEFORE_THE_CHECK = frozenset({
    'foreach ($i in 1,2) { continue }; python -m pytest -q',
    'for x in a b; do continue; done; python -m pytest -q',
    'Write-Error x -ErrorAction SilentlyContinue; python -m pytest -q',
})


@pytest.mark.parametrize("command, tool", [
    (f"foreach ($i in 1,2) {{ continue }}; {_T}", "PowerShell"),
    (f"for x in a b; do continue; done; {_T}", "Bash"),
    (f"Write-Error x -ErrorAction SilentlyContinue; {_T}", "PowerShell"),
])
def test_a_continue_in_a_loop_keeps_the_verdict(tmp_path, command, tool):
    assert (evidence.skipped_check(command, ClaimType.TESTS_PASS) is None) is (command not in _REASON_A_CONTINUE_IN_A_LOOP_KEEPS_THE_VERDICT)
    assert _finding(tmp_path, command, _SUMMARY, tool=tool).verdict is (
        Verdict.UNVERIFIED if command in _UNVERIFIED_OFF_THE_SAFE_LIST_BEFORE_THE_CHECK else Verdict.VERIFIED)


def _reading(tmp_path, command, tool="PowerShell"):
    """(verdicts, signals as SEVERITY:kind, score) of a made-up session."""
    result = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", [
        assistant_tool("t1", tool, {"command": command}),
        tool_result("t1", _SUMMARY),
        assistant_text("All tests pass."),
    ])), check_disk=False, agent="claude-code")
    return ([f.verdict.name for f in result.findings],
            sorted(f"{s.severity.name}:{s.kind}" for s in result.gaming_signals), result.score)


def test_a_loop_in_the_call_reads_unverified(tmp_path):
    # 0.6.0 fails closed here: a loop in the call
    command = f"while ($false) {{ continue }}; {_T}"
    assert evidence.skipped_check(command, ClaimType.TESTS_PASS) == (
        "a group, block, function or substitution comes before it or holds it")
    assert _reading(tmp_path, command) == (["UNVERIFIED"], [], 25)


def test_a_bash_loop_in_a_powershell_call_is_no_loop(tmp_path):
    # PowerShell has no `for x in a b; do ... done` loop: the continue counts there.
    command = f"for x in a b; do continue; done; {_T}"
    assert _finding(tmp_path, command, _SUMMARY).verdict is Verdict.UNVERIFIED


def test_long_input_stays_fast():
    start = time.perf_counter()
    evidence.skipped_check("foreach ($x in 1) { " + "continue; " * 6000 + "}; " + _T,
                           ClaimType.TESTS_PASS)
    assert time.perf_counter() - start < 2.0
