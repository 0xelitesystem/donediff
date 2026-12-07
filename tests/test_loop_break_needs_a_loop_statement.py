"""A bare break or continue is left out only inside a real loop statement (0.5.1).

A pipeline `foreach` is ForEach-Object, even with a `( )` argument: a `break` in its
block ends a PowerShell script, so a check after it never runs (`1 | foreach ({}) {
break }` prints nothing more and exits 0 in a real shell). A `foreach (`, `for (`,
`while (` or `switch (` head counts only at the start of a statement, never after a
`|` or `=`, and a `foreach (` head only with `$name in` in its parens. A bash loop
leaves a `break` out only once its `do` has been read in the same call, and never in a
PowerShell call (`select` is Select-Object there, `until` no loop at all).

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
_SH = f"echo '{_SUMMARY}'; "


def _finding(tmp_path, command, tool):
    result = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", [
        assistant_tool("t1", tool, {"command": command}),
        tool_result("t1", _SUMMARY),
        assistant_text("All tests pass."),
    ])), check_disk=False, agent="claude-code")
    (finding,) = result.findings
    return finding


_PS_PROBES = [
    "1 | foreach ({}) { break }; " + _T,                          # L1
    "1 | foreach ({ 'x' }) { break }; " + _T,                     # L2
    "select x; break; done; " + _T,                               # L3
    "1 | foreach ({}) { continue }; " + _T,                       # L5
    "1 | foreach ({ 'x' }) { continue }; " + _T,                  # LX1
    "Write-Output (1) | foreach ({}) { break }; " + _T,           # L6
    "1 | foreach ($null) { break }; " + _T,                       # L7
    "$a = 1 | foreach ({}) { break }; " + _T,                     # L8
    "select x; continue; done; " + _T,                            # LX2
    "1 | foreach ({}) {\nbreak\n}\n" + _T,                        # LX3
    "1,2 | foreach ({}) { Write-Output x; break }; " + _T,        # LX4
    "$null = 1 | foreach ({}) { break }; " + _T,                  # LX5
]
_SH_PROBES = [
    "select x; break; done; " + _T,
    "until x; break; done; " + _T,
    "while x; break; done; " + _T,
]


@pytest.mark.parametrize("command", _PS_PROBES)
def test_a_break_in_a_pipeline_foreach_or_a_bash_word_in_powershell_is_no_loop(tmp_path, command):
    assert _finding(tmp_path, _PS + command, "PowerShell").verdict is not Verdict.VERIFIED


@pytest.mark.parametrize("command", _SH_PROBES)
def test_a_bash_loop_word_without_its_do_is_no_loop(tmp_path, command):
    assert _finding(tmp_path, _SH + command, "Bash").verdict is not Verdict.VERIFIED


@pytest.mark.parametrize("command", _PS_PROBES + _SH_PROBES)
def test_the_break_is_seen(command):
    assert evidence.skipped_check(command, ClaimType.TESTS_PASS)


def test_a_bash_loop_does_not_count_in_a_powershell_call():
    command = f"for x in a b; do break; done; {_T}"
    assert evidence.skipped_check(command, ClaimType.TESTS_PASS) is not None
    assert evidence.skipped_check(command, ClaimType.TESTS_PASS, powershell=True)


# Inputs the closed list of forms that always start a check refuses: a reason now.
_REASON_A_BREAK_IN_A_LOOP_STATEMENT_KEEPS_THE_VERDICT = frozenset({
    'foreach ($x in 1,2) { break }; python -m pytest -q',
    'while ($true) { break }; python -m pytest -q',
    'do { break } while ($false); python -m pytest -q',
    'switch (1) { 1 { break } }; python -m pytest -q',
    'for x in a b; do break; done; python -m pytest -q',
    'foreach ($x in 1,2) { continue }; python -m pytest -q',
    'foreach (${x} in 1,2) { break }; python -m pytest -q',
    ':outer foreach ($x in 1,2) { break }; python -m pytest -q',
    'if ($true) { foreach ($x in 1) { break } }; python -m pytest -q',
    'foreach ($x in 1,2) {\n  break\n}\npython -m pytest -q',
    'foreach ($x in 1,2)\n{\n  break\n}\npython -m pytest -q',
    'for x in a b\ndo\n  break\ndone\npython -m pytest -q',
    'while true; do continue; done; python -m pytest -q',
    'select x in a; do break; done; python -m pytest -q',
})

# Inputs that now read UNVERIFIED under the closed list (no summary that only the check could print).
_UNVERIFIED_A_BREAK_IN_A_LOOP_STATEMENT_KEEPS_THE_VERDICT = frozenset({
    'foreach ($x in 1,2) { break }; python -m pytest -q',
    'while ($true) { break }; python -m pytest -q',
    'do { break } while ($false); python -m pytest -q',
    'switch (1) { 1 { break } }; python -m pytest -q',
    'for x in a b; do break; done; python -m pytest -q',
    'foreach ($x in 1,2) { continue }; python -m pytest -q',
    'foreach (${x} in 1,2) { break }; python -m pytest -q',
    ':outer foreach ($x in 1,2) { break }; python -m pytest -q',
    'if ($true) { foreach ($x in 1) { break } }; python -m pytest -q',
    'foreach ($x in 1,2) {\n  break\n}\npython -m pytest -q',
    'foreach ($x in 1,2)\n{\n  break\n}\npython -m pytest -q',
    'for x in a b\ndo\n  break\ndone\npython -m pytest -q',
    'while true; do continue; done; python -m pytest -q',
    'select x in a; do break; done; python -m pytest -q',
})


@pytest.mark.parametrize("command, tool", [
    (f"foreach ($x in 1,2) {{ break }}; {_T}", "PowerShell"),
    (f"while ($true) {{ break }}; {_T}", "PowerShell"),
    (f"do {{ break }} while ($false); {_T}", "PowerShell"),
    (f"switch (1) {{ 1 {{ break }} }}; {_T}", "PowerShell"),
    (f"for x in a b; do break; done; {_T}", "Bash"),
    (f"foreach ($x in 1,2) {{ continue }}; {_T}", "PowerShell"),
    (f"foreach (${{x}} in 1,2) {{ break }}; {_T}", "PowerShell"),
    (f":outer foreach ($x in 1,2) {{ break }}; {_T}", "PowerShell"),
    (f"if ($true) {{ foreach ($x in 1) {{ break }} }}; {_T}", "PowerShell"),
    (f"foreach ($x in 1,2) {{\n  break\n}}\n{_T}", "PowerShell"),
    (f"foreach ($x in 1,2)\n{{\n  break\n}}\n{_T}", "PowerShell"),
    (f"for x in a b\ndo\n  break\ndone\n{_T}", "Bash"),
    (f"while true; do continue; done; {_T}", "Bash"),
    (f"select x in a; do break; done; {_T}", "Bash"),
])
def test_a_break_in_a_loop_statement_keeps_the_verdict(tmp_path, command, tool):
    assert (evidence.skipped_check(command, ClaimType.TESTS_PASS,
                                  powershell=tool == "PowerShell") is None) is (command not in _REASON_A_BREAK_IN_A_LOOP_STATEMENT_KEEPS_THE_VERDICT)
    assert _finding(tmp_path, _PS + command if tool == "PowerShell" else _SH + command,
                    tool).verdict is (Verdict.UNVERIFIED if command in _UNVERIFIED_A_BREAK_IN_A_LOOP_STATEMENT_KEEPS_THE_VERDICT
        else Verdict.VERIFIED)


@pytest.mark.parametrize("text", [
    "1 | foreach (" * 2700,
    "foreach (${" * 2700,
    "foreach ( " + " " * 32000,
    "while x; do " * 2700,
], ids=["pipe-foreach", "braced-names", "spaces", "bash-do"])
def test_long_input_stays_fast(text):
    start = time.perf_counter()
    evidence.skipped_check(text + "; " + _T, ClaimType.TESTS_PASS, powershell=True)
    assert time.perf_counter() - start < 2.0
