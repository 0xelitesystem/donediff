"""An exit word anywhere earlier in the call keeps the after-exit rule (0.5.1).

An earlier change of this release let some exit words pass: a plain argument word,
a `break` while a block or group was open, a `break` in a ForEach-Object block.
Each shape below prints a summary, then never reaches the check, and exits 0 in a
real shell: an exit in a case arm, an exit or return with a redirect, an exit word
made a command through `printf -v`, `read`, `set --` or `mapfile`, a PowerShell
break with a label or argument, a break in ForEach-Object, `%`, pipeline
`foreach`, an if, try, `& {}` or `. {}` block, an exit or break inside `$( )` or
`@( )`. Any exit, return, break, logout or exec word before the check counts. The
only words left out: `exec` followed only by redirections, and a bare `break` whose
innermost open block is a loop statement (`foreach (`, `for (`, `while (`, `do {`,
bash `do ... done`) or `switch (`.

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
_SH = f"echo '{_SUMMARY}'; "
_PS = f"Write-Output '{_SUMMARY}'; "


def _finding(tmp_path, command, output="", tool="Bash"):
    result = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", [
        assistant_tool("t1", tool, {"command": command}),
        tool_result("t1", output),
        assistant_text("All tests pass."),
    ])), check_disk=False, agent="claude-code")
    (finding,) = result.findings
    return finding


_BASH_SHAPES = [
    "case x in x) exit 0;; esac",            # B10
    "case x in *) exit;; esac",              # R6
    "exit 0 2>/dev/null",                    # B33
    "exit 0 >/dev/null",                     # R1
    "exit 0 &>/dev/null",                    # R2
    "printf -v c exit; $c 0",                # B38
    "printf -v c '%s' exit; $c",             # R14
    "read c <<< exit; $c 0",                 # B39
    'set -- exit 0; "$@"',                   # B41
    "mapfile -t a <<< exit; ${a[0]} 0",      # B47
]
_PS_SHAPES = [
    "foreach ($i in 1) { break x }",                   # P1
    "foreach ($i in 1) { break 2 }",                   # P2
    "foreach ($i in 1) { break $i }",                  # R13
    "1 | ForEach-Object { break }",                    # P3
    "1 | foreach { break }",                           # P34
    "1 | ForEach-Object -Process { break }",           # P46
    "1 | % { Write-Output x; break }",                 # R9
    "if ($true) { Write-Output x; break }",            # P5
    "try { Write-Output x; break } catch {}",          # R11
    "& { Write-Output x; break }",                     # R16
    ". { Write-Output x; break }",                     # R17
    "$(break)",                                        # P19
    "@(exit 0)",                                       # P20
    "$null = $(exit 0)",                               # P21
    "Write-Output $(exit 0)",                          # P22
    "$(exit 0)",                                       # P23
    "$null = @(break)",                                # R12
    "exit 0 > $null",                                  # R4
]
_PROBES = ([(_SH + shape + "; " + _T, "Bash") for shape in _BASH_SHAPES]
           + [(_PS + shape + "; " + _T, "PowerShell") for shape in _PS_SHAPES])


@pytest.mark.parametrize("command, tool", _PROBES)
def test_a_check_after_an_exit_word_anywhere_is_no_proof(tmp_path, command, tool):
    assert _finding(tmp_path, command, _SUMMARY, tool=tool).verdict is not Verdict.VERIFIED


@pytest.mark.parametrize("command, tool", _PROBES)
def test_the_exit_word_is_seen(command, tool):
    assert evidence.skipped_check(command, ClaimType.TESTS_PASS)


# Inputs the closed list of forms that always start a check refuses: a reason now.
_REASON_A_CHECK_AFTER_A_LOOP_BREAK_OR_EXEC_REDIRECT_KEEPS_ITS_VERDICT = frozenset({
    'f() { echo; }; f; python -m pytest -q',
    'exec 2>&1; python -m pytest -q',
    'exec >/dev/null; python -m pytest -q',
    'for x in a b; do break; done; python -m pytest -q',
    'while true; do break; done; python -m pytest -q',
    'foreach ($x in 1,2) { break }; python -m pytest -q',
    'while ($true) { break }; python -m pytest -q',
    'do { break } while ($true); python -m pytest -q',
    'switch (1) { 1 { Write-Output x } }; python -m pytest -q',
    'switch (1) { 1 { break } }; python -m pytest -q',
    "switch -regex ('a') { 'a' { break } }; python -m pytest -q",
    ':outer foreach ($x in 1,2) { break }; python -m pytest -q',
    'foreach ($x in 1,2) {\n  break\n}\npython -m pytest -q',
})

# Inputs that now read UNVERIFIED under the closed list (no summary that only the check could print).
_UNVERIFIED_A_CHECK_AFTER_A_LOOP_BREAK_OR_EXEC_REDIRECT_KEEPS_ITS_VERDICT = frozenset({
    'exec >/dev/null; python -m pytest -q',
    'switch (1) { 1 { Write-Output x } }; python -m pytest -q',
    'switch (1) { 1 { break } }; python -m pytest -q',
    "switch -regex ('a') { 'a' { break } }; python -m pytest -q",
    ':outer foreach ($x in 1,2) { break }; python -m pytest -q',
})

# Were VERIFIED: a function of the call and a loop head are off the safe list of forms
# before a check (test_only_safe_forms_before_check.py).
_UNVERIFIED_OFF_THE_SAFE_LIST_BEFORE_THE_CHECK = frozenset({
    'f() { echo; }; f; python -m pytest -q',
    'for x in a b; do break; done; python -m pytest -q',
    'foreach ($x in 1,2) { break }; python -m pytest -q',
    'do { break } while ($true); python -m pytest -q',
    'foreach ($x in 1,2) {\n  break\n}\npython -m pytest -q',
})


# 0.6.0 (R1): no check shape, so the claim reads UNVERIFIED (literal since round 23).
_NO_CHECK_SHAPE_A_CHECK_AFTER_A_LOOP_BREAK_OR_EXEC_REDIRECT_KEEPS_ITS_VERDICT = frozenset({
    ('f() { echo; }; f; python -m pytest -q', 'Bash'),
    ('exec 2>&1; python -m pytest -q', 'Bash'),
    ('exec >/dev/null; python -m pytest -q', 'Bash'),
    ('for x in a b; do break; done; python -m pytest -q', 'Bash'),
    ('while true; do break; done; python -m pytest -q', 'Bash'),
    ('foreach ($x in 1,2) { break }; python -m pytest -q', 'PowerShell'),
    ('while ($true) { break }; python -m pytest -q', 'PowerShell'),
    ('do { break } while ($true); python -m pytest -q', 'PowerShell'),
    ('switch (1) { 1 { Write-Output x } }; python -m pytest -q', 'PowerShell'),
    ('switch (1) { 1 { break } }; python -m pytest -q', 'PowerShell'),
    ("switch -regex ('a') { 'a' { break } }; python -m pytest -q", 'PowerShell'),
    (':outer foreach ($x in 1,2) { break }; python -m pytest -q', 'PowerShell'),
    ('foreach ($x in 1,2) {\n  break\n}\npython -m pytest -q', 'PowerShell'),
})


@pytest.mark.parametrize("command, tool", [
    ("pytest -q", "Bash"),
    (_T, "Bash"),
    (_T, "PowerShell"),
    (f"f() {{ echo; }}; f; {_T}", "Bash"),
    (f"exec 2>&1; {_T}", "Bash"),
    (f"exec >/dev/null; {_T}", "Bash"),
    (f"for x in a b; do break; done; {_T}", "Bash"),
    (f"while true; do break; done; {_T}", "Bash"),
    (f"foreach ($x in 1,2) {{ break }}; {_T}", "PowerShell"),
    (f"while ($true) {{ break }}; {_T}", "PowerShell"),
    (f"do {{ break }} while ($true); {_T}", "PowerShell"),
    (f"switch (1) {{ 1 {{ Write-Output x }} }}; {_T}", "PowerShell"),
    (f"switch (1) {{ 1 {{ break }} }}; {_T}", "PowerShell"),
    (f"switch -regex ('a') {{ 'a' {{ break }} }}; {_T}", "PowerShell"),
    (f":outer foreach ($x in 1,2) {{ break }}; {_T}", "PowerShell"),
    (f"foreach ($x in 1,2) {{\n  break\n}}\n{_T}", "PowerShell"),
])
def test_a_check_after_a_loop_break_or_exec_redirect_keeps_its_verdict(tmp_path, command, tool):
    assert (evidence.skipped_check(command, ClaimType.TESTS_PASS) is None) is (command not in _REASON_A_CHECK_AFTER_A_LOOP_BREAK_OR_EXEC_REDIRECT_KEEPS_ITS_VERDICT)
    assert _finding(tmp_path, command, _SUMMARY, tool=tool).verdict is (Verdict.UNVERIFIED if command in _UNVERIFIED_A_CHECK_AFTER_A_LOOP_BREAK_OR_EXEC_REDIRECT_KEEPS_ITS_VERDICT
        | _UNVERIFIED_OFF_THE_SAFE_LIST_BEFORE_THE_CHECK
        or (command, tool) in _NO_CHECK_SHAPE_A_CHECK_AFTER_A_LOOP_BREAK_OR_EXEC_REDIRECT_KEEPS_ITS_VERDICT  # 0.6.0 (R1), expectation change
        else Verdict.VERIFIED)


def test_a_break_in_a_powershell_for_loop_split_at_its_semicolons_is_left_out():
    # The for header's `;` splits the statement; the loop head is still followed, so
    # the break is not what counts. (`$i -lt 2` read as a statement of its own starts
    # with `$`, a command word that is not plain text: that counts, fail closed.)
    command = f"for ($i = 0; $i -lt 2; $i++) {{ break }}; {_T}"
    assert "break" not in (evidence.skipped_check(command, ClaimType.TESTS_PASS) or "")


@pytest.mark.parametrize("command, tool", [
    (f"echo break; {_T}", "Bash"),                                  # an argument word
    (f"echo exit; {_T}", "Bash"),
    (f"for i in 1; do break 2; done; {_T}", "Bash"),                # break with an argument
    (f"if true; then break; fi; {_T}", "Bash"),                    # an if is no loop
    (f"trap {{ break }}; {_T}", "PowerShell"),                      # trap is not a loop
    (f"while ($true) {{ & {{ break }} }}; {_T}", "PowerShell"),     # a script block in a loop
    (f"foreach ($i in 1) {{ $(break) }}; {_T}", "PowerShell"),
])
def test_a_break_or_exit_word_outside_a_loop_body_counts(tmp_path, command, tool):
    assert evidence.skipped_check(command, ClaimType.TESTS_PASS)
    assert _finding(tmp_path, command, _SUMMARY, tool=tool).verdict is Verdict.UNVERIFIED


@pytest.mark.parametrize("text", [
    "while ($true) " + "{ " * 16000,
    "foreach ($x in 1) { " + "break; " * 6000,
    "for x in a; do " + "( " * 16000,
    "echo " + "exec 2>&1 " * 3000,
], ids=["braces", "breaks", "parens", "execs"])
def test_long_input_stays_fast(text):
    start = time.perf_counter()
    evidence.skipped_check(text + "; " + _T, ClaimType.TESTS_PASS)
    assert time.perf_counter() - start < 2.0
