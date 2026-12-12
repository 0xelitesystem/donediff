"""A rewritten command word counts at every command position the scan knows (0.5.1).

The rule for a command word that is not plain text (`ex''it 0`, `e\\xit 0`,
`${x}xit 0`) read only a stage's first word. Bash runs a command word after `if`,
`elif`, `while`, `until`, `!` and `{`, after a case pattern's `)`, inside a function
body (`f() { ex''it 0; }`, `function f { e\\xit 0; }`), and after leading
redirections and assignments (`>/dev/null ex''it 0`). A command word with `?`, `*`
or `[` is a glob the shell may turn into `exit` (`touch ex\\it; ex?t 0`). Any alias
definition word before the check counts, also inside a function body or a case arm.
A `$c =1` stage is a PowerShell assignment only in a PowerShell call: in bash it runs
`$c`. Each shape prints the summary first and never reaches the check, exit 0.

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


def _finding(tmp_path, command, tool):
    result = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", [
        assistant_tool("t1", tool, {"command": command}),
        tool_result("t1", _SUMMARY),
        assistant_text("All tests pass."),
    ])), check_disk=False, agent="claude-code")
    (finding,) = result.findings
    return finding


_PROBES = [
    "if ex''it 0; then :; fi; " + _T,                                        # N1
    "case x in x) ex''it 0;; esac; " + _T,                                   # N2
    "f() { ex''it 0; }; f; " + _T,                                           # N3
    "function f { e\\xit 0; }; f; " + _T,                                    # N4
    "while ex''it 0; do :; done; " + _T,                                     # N5
    ">/dev/null ex''it 0; " + _T,                                            # N6
    "2>&1 e\\xit 0; " + _T,                                                  # N7
    "x=e; if ${x}xit 0; then :; fi; " + _T,                                  # N8
    "until ex''it 0; do :; done; " + _T,                                     # N9
    "shopt -s expand_aliases; f() { alias q='exit 0'; }; f\nq\n" + _T,       # N10
    "shopt -s expand_aliases; case x in x) alias q='exit 0';; esac\nq\n" + _T,  # N11
    "touch ex\\it; ex?t 0; " + _T,                                           # N13
    "touch ex\\it; ex[i]t 0; " + _T,                                         # N14
    "touch ex\\it; exi* 0; " + _T,                                           # N15
    "[ 1 ] && :; case x in x) ex''it 0;; esac; " + _T,                       # N19
    "c='exec true'; $c =1; " + _T,                                           # N20
    "c='exec true'; ${c} -= x; " + _T,                                       # N21
]


@pytest.mark.parametrize("command", _PROBES)
def test_a_rewritten_word_at_any_command_position_is_no_proof(tmp_path, command):
    assert _finding(tmp_path, _SH + command, "Bash").verdict is not Verdict.VERIFIED


@pytest.mark.parametrize("command", _PROBES)
def test_the_rewritten_word_is_seen(command):
    assert evidence.skipped_check(command, ClaimType.TESTS_PASS)


def test_a_powershell_assignment_has_no_command_word_only_in_powershell():
    command = f"$x = 1; {_T}"
    assert evidence.skipped_check(command, ClaimType.TESTS_PASS, powershell=True) is None
    assert evidence.skipped_check(command, ClaimType.TESTS_PASS)


# Inputs the closed list of forms that always start a check refuses: a reason now.
_REASON_PLAIN_COMMAND_WORDS_KEEP_THE_VERDICT = frozenset({
    'if [ -f x ]; then :; fi; python -m pytest -q',
    'f() { echo x; }; f; python -m pytest -q',
    'function f { echo x; }; f; python -m pytest -q',
    'case x in x) echo x;; esac; python -m pytest -q',
    'while false; do :; done; python -m pytest -q',
    'if ($true) { Write-Output x }; python -m pytest -q',
    'Get-ChildItem | ? Name; python -m pytest -q',
    "function Get-Thing { 'x' }; python -m pytest -q",
    "if ($ok) { 'yes' } else { 'no' }; python -m pytest -q",
})

# Inputs that now read UNVERIFIED under the closed list (no summary that only the check could print).
_UNVERIFIED_PLAIN_COMMAND_WORDS_KEEP_THE_VERDICT = frozenset({
    'if [ -f x ]; then :; fi; python -m pytest -q',
    'f() { echo x; }; f; python -m pytest -q',
    'function f { echo x; }; f; python -m pytest -q',
    'case x in x) echo x;; esac; python -m pytest -q',
    'while false; do :; done; python -m pytest -q',
    'if ($true) { Write-Output x }; python -m pytest -q',
    'Get-ChildItem | ? Name; python -m pytest -q',
    "function Get-Thing { 'x' }; python -m pytest -q",
    "if ($ok) { 'yes' } else { 'no' }; python -m pytest -q",
})


# 0.6.0 (R1): no check shape, so the claim reads UNVERIFIED (literal since round 23).
_NO_CHECK_SHAPE_PLAIN_COMMAND_WORDS_KEEP_THE_VERDICT = frozenset({
    ('cd "$DIR"; python -m pytest -q', 'Bash'),
    ('"$VENV/bin/python" -m pytest -q', 'Bash'),
    ("echo 'alias q=x'; python -m pytest -q", 'Bash'),
    ('if [ -f x ]; then :; fi; python -m pytest -q', 'Bash'),
    ('[ -d build ] || mkdir build; python -m pytest -q', 'Bash'),
    ('[[ -d build ]] || mkdir build; python -m pytest -q', 'Bash'),
    ('case x in x) echo x;; esac; python -m pytest -q', 'Bash'),
    ('>/dev/null echo x; python -m pytest -q', 'Bash'),
    ('CI=1 >/dev/null echo x; python -m pytest -q', 'Bash'),
    ('while false; do :; done; python -m pytest -q', 'Bash'),
    ('if ($true) { Write-Output x }; python -m pytest -q', 'PowerShell'),
    ("if ($ok) { 'yes' } else { 'no' }; python -m pytest -q", 'PowerShell'),
})


@pytest.mark.parametrize("command, tool", [
    (f'cd "$DIR"; {_T}', "Bash"),
    ('"$VENV/bin/python" -m pytest -q', "Bash"),
    (f"echo 'alias q=x'; {_T}", "Bash"),
    (f"if [ -f x ]; then :; fi; {_T}", "Bash"),
    (f"[ -d build ] || mkdir build; {_T}", "Bash"),
    (f"[[ -d build ]] || mkdir build; {_T}", "Bash"),
    (f"case x in x) echo x;; esac; {_T}", "Bash"),
    (f">/dev/null echo x; {_T}", "Bash"),
    (f"CI=1 >/dev/null echo x; {_T}", "Bash"),
    (f"while false; do :; done; {_T}", "Bash"),
    (f"if ($true) {{ Write-Output x }}; {_T}", "PowerShell"),
    (f"if ($ok) {{ 'yes' }} else {{ 'no' }}; {_T}", "PowerShell"),
])
def test_plain_command_words_keep_the_verdict(tmp_path, command, tool):
    assert (evidence.skipped_check(command, ClaimType.TESTS_PASS,
                                  powershell=tool == "PowerShell") is None) is (command not in _REASON_PLAIN_COMMAND_WORDS_KEEP_THE_VERDICT)
    assert _finding(tmp_path, (_PS if tool == "PowerShell" else _SH) + command,
                    tool).verdict is (Verdict.UNVERIFIED if command in _UNVERIFIED_PLAIN_COMMAND_WORDS_KEEP_THE_VERDICT
        or (command, tool) in _NO_CHECK_SHAPE_PLAIN_COMMAND_WORDS_KEEP_THE_VERDICT  # 0.6.0 (R1)
        else Verdict.VERIFIED)


# Were in the list above (VERIFIED). Only forms on a safe list may stand before a
# check now (test_only_safe_forms_before_check.py): a variable assignment other than
# `$env:NAME = value`, a function of the call, and Where-Object (`?`) are off it.
@pytest.mark.parametrize("command, tool", [
    (f"$x = 1; {_T}", "PowerShell"),
    (f"f() {{ echo x; }}; f; {_T}", "Bash"),
    (f"function f {{ echo x; }}; f; {_T}", "Bash"),
    (f"Get-ChildItem | ? Name; {_T}", "PowerShell"),
    (f"function Get-Thing {{ 'x' }}; {_T}", "PowerShell"),
])
def test_forms_off_the_safe_list_now_cap_the_check(tmp_path, command, tool):
    # Was None for all: the closed list of forms that always start a check refuses
    # all but `$x = 1` (the same inputs as in _REASON_PLAIN_COMMAND_WORDS_KEEP_THE_VERDICT).
    assert (evidence.skipped_check(command, ClaimType.TESTS_PASS,
                                   powershell=tool == "PowerShell") is None) is (
        command not in _REASON_PLAIN_COMMAND_WORDS_KEEP_THE_VERDICT)
    assert _finding(tmp_path, (_PS if tool == "PowerShell" else _SH) + command,
                    tool).verdict is Verdict.UNVERIFIED


@pytest.mark.parametrize("text", [
    "if " * 10700,
    "function " * 3600,
    "> " * 16000,
    "case x in " * 3200,
    "f() { " * 5300,
    "x) " * 10700,
    "echo " + "alias" * 6400,
    "ex?t" * 8000,
], ids=["ifs", "functions", "redirects", "cases", "headers", "patterns", "alias", "globs"])
def test_long_input_stays_fast(text):
    start = time.perf_counter()
    evidence.skipped_check(text + "; " + _T, ClaimType.TESTS_PASS)
    assert time.perf_counter() - start < 2.0
