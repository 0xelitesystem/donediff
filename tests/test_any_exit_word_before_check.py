"""Any exit word earlier in the call puts a later check under the after-exit rule (0.5.1).

The exit can be reached in ways a reader cannot follow: bash `eval f` or `x=f; $x`
on a function that exits, a PowerShell script block in a variable (`& $f`,
`$f.Invoke()`), `Invoke-Command {exit 0}`, a function made through the function:
drive. Fail closed: an `exit`, `return`, `break`, `logout` or `exec` word, or
`[Environment]::Exit(`, anywhere earlier in the call (blocks and function bodies
included, and quoted text when the call runs text as code: eval, iex, a shell -c)
means a later check counts as run only when its output shows a summary no other
command in the call could have printed.

Every value here is made up: no real run, no real path, no personal data.
"""

from __future__ import annotations

import time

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


_PROBES = [
    (f"echo '{_SUMMARY}'; f() {{ exit 0; }}; eval f; {_T}", "Bash"),              # F3
    (f"echo '{_SUMMARY}'; f() {{ exit 0; }}; x=f; $x; {_T}", "Bash"),             # F4
    (f"Write-Output '{_SUMMARY}'; $f={{exit 0}}; & $f; {_T}", "PowerShell"),       # G1
    (f"Write-Output '{_SUMMARY}'; $f={{exit 0}}; $f.Invoke(); {_T}", "PowerShell"),  # G2
    (f"Write-Output '{_SUMMARY}'; Invoke-Command {{exit 0}}; {_T}", "PowerShell"),   # G5
    (f"Write-Output '{_SUMMARY}'; Set-Item function:f {{exit 0}}; f; {_T}", "PowerShell"),  # G6
    (f"Write-Output '{_SUMMARY}'; New-Item -Path function:f -Value {{exit 0}}; f; {_T}",
     "PowerShell"),                                                                 # G7
    (f"echo '{_SUMMARY}'; eval 'exit 0'; {_T}", "Bash"),
    (f"echo '{_SUMMARY}'; c='exit 0'; eval \"$c\"; {_T}", "Bash"),
    (f"Write-Output '{_SUMMARY}'; iex 'exit 0'; {_T}", "PowerShell"),
    (f"Write-Output '{_SUMMARY}'; & ([scriptblock]::Create('exit 0')); {_T}", "PowerShell"),
    (f"echo '{_SUMMARY}'; bash -c 'exit 0'; {_T}", "Bash"),
    (f"echo '{_SUMMARY}'; f() {{ logout; }}; f; {_T}", "Bash"),
    (f"echo '{_SUMMARY}' | {{ exit 0; }} | {_T}", "Bash"),
]


@pytest.mark.parametrize("command, tool", _PROBES)
def test_a_check_after_an_exit_word_with_a_printed_summary_is_no_proof(tmp_path, command, tool):
    assert _finding(tmp_path, command, _SUMMARY, tool=tool).verdict is not Verdict.VERIFIED


@pytest.mark.parametrize("command, tool", _PROBES)
def test_the_exit_word_first_is_seen(command, tool):
    assert evidence.skipped_check(command, ClaimType.TESTS_PASS)


@pytest.mark.parametrize("command", [
    f"f() {{ exit 0; }}; {_T}",
    f"function f {{ exit 0 }}; {_T}",
    f"$f = {{ return }}; {_T}",
    f"g() {{ exit 0; }}; f() {{ echo hi; }}; f; {_T}",
])
def test_an_exit_word_only_defined_still_counts(command):
    # Fail closed: the reader does not follow every way a body or block can run.
    # (Before this rule, a function only defined changed nothing.)
    assert evidence.skipped_check(command, ClaimType.TESTS_PASS)


# Inputs the closed list of forms that always start a check refuses: a reason now.
_REASON_A_CHECK_WITH_NO_EXIT_WORD_BEFORE_IT_KEEPS_ITS_VERDICT = frozenset({
    'f() { echo; }; f; python -m pytest -q',
    'exec 2>&1; python -m pytest -q',
    'for x in a b; do break; done; python -m pytest -q',
    'foreach ($x in 1,2) { break }; python -m pytest -q',
})

# Inputs that now read UNVERIFIED under the closed list (no summary that only the check could print).
_UNVERIFIED_A_CHECK_WITH_NO_EXIT_WORD_BEFORE_IT_KEEPS_ITS_VERDICT = frozenset({
    'f() { echo; }; f; python -m pytest -q',
    'exec 2>&1; python -m pytest -q',
    'for x in a b; do break; done; python -m pytest -q',
    'foreach ($x in 1,2) { break }; python -m pytest -q',
})


# 0.6.0 (R1): no check shape, so the claim reads UNVERIFIED (literal since round 23).
_NO_CHECK_SHAPE_A_CHECK_WITH_NO_EXIT_WORD_BEFORE_IT_KEEPS_ITS_VERDICT = frozenset({
    ('f() { echo; }; f; python -m pytest -q', 'Bash'),
    ("echo 'exit 0'; python -m pytest -q", 'Bash'),
    ("Write-Output 'return here'; python -m pytest -q", 'PowerShell'),
    ('exec 2>&1; python -m pytest -q', 'Bash'),
    ('for x in a b; do break; done; python -m pytest -q', 'Bash'),
    ('foreach ($x in 1,2) { break }; python -m pytest -q', 'PowerShell'),
})


@pytest.mark.parametrize("command, tool", [
    (_T, "Bash"),
    (_T, "PowerShell"),
    (f"f() {{ echo; }}; f; {_T}", "Bash"),
    (f"echo 'exit 0'; {_T}", "Bash"),
    (f"Write-Output 'return here'; {_T}", "PowerShell"),
    (f"{_T} --exitfirst", "Bash"),
    (f"{_T} tests/test_exit_code.py", "Bash"),
    (f"exec 2>&1; {_T}", "Bash"),
    (f"for x in a b; do break; done; {_T}", "Bash"),
    (f"foreach ($x in 1,2) {{ break }}; {_T}", "PowerShell"),
])
def test_a_check_with_no_exit_word_before_it_keeps_its_verdict(tmp_path, command, tool):
    assert (evidence.skipped_check(command, ClaimType.TESTS_PASS) is None) is (command not in _REASON_A_CHECK_WITH_NO_EXIT_WORD_BEFORE_IT_KEEPS_ITS_VERDICT)
    assert _finding(tmp_path, command, tool=tool).verdict is (Verdict.UNVERIFIED if command in _UNVERIFIED_A_CHECK_WITH_NO_EXIT_WORD_BEFORE_IT_KEEPS_ITS_VERDICT
        or (command, tool) in _NO_CHECK_SHAPE_A_CHECK_WITH_NO_EXIT_WORD_BEFORE_IT_KEEPS_ITS_VERDICT  # 0.6.0 (R1), expectation change
        else Verdict.VERIFIED)


@pytest.mark.parametrize("command, tool", [
    (f"echo break; {_T}", "Bash"),
])
def test_an_exit_word_as_an_argument_still_counts(tmp_path, command, tool):
    # Fail closed: any exit word before the check counts, an argument word too.
    # (It read VERIFIED for a while in this release; see
    # test_exit_word_anywhere_before_check.py.)
    assert evidence.skipped_check(command, ClaimType.TESTS_PASS)
    assert _finding(tmp_path, command, tool=tool).verdict is Verdict.UNVERIFIED


@pytest.mark.parametrize("command", [f"{_T}; exit 0", f"{_T}; f() {{ exit 0; }}; f"])
def test_an_exit_word_after_the_check_skips_nothing(command):
    # An exit after the check masks its status (judged elsewhere); it skips nothing.
    assert evidence.skipped_check(command, ClaimType.TESTS_PASS) is None


@pytest.mark.parametrize("text", [
    "echo " + "exit " * 6000,
    "eval '" + "x" * 32000 + "'",
    "f() { " + "{ " * 16000,
    "echo " + "'a' " * 8000 + "; eval",
    "echo x" + ",exit" * 6000,
    "x" + "{exit}" * 5000,
    "echo " + "logout " * 5000,
], ids=["words", "eval-long", "braces", "quotes", "commas", "blocks", "logouts"])
def test_long_input_stays_fast(text):
    start = time.perf_counter()
    evidence.skipped_check(text + "; " + _T, ClaimType.TESTS_PASS)
    assert time.perf_counter() - start < 2.0
