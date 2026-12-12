"""A command word the shell rewrites before it runs, or an alias, before a check (0.5.1).

A bash command word only becomes `exit` when the shell reads it: `e\\xit 0`,
`ex''it 0`, `x=e; ${x}xit 0`, or an alias defined earlier (`shopt -s
expand_aliases`, `alias q='exit 0'`, `q` on separate lines). Each prints the summary
first and never reaches the check, exit 0. A stage before the check whose command
word is not plain text (it holds a backslash, a quote, `$` or a backquote), or any
alias definition (alias, Set-Alias, New-Alias, sal, nal), now puts the check under
the after-exit rule. A quoted or `$` argument (`cd "$DIR"`) and a check started by a
quoted path (`"$VENV/bin/python" -m pytest -q`) change nothing.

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


def _finding(tmp_path, command, output="", tool="Bash"):
    result = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", [
        assistant_tool("t1", tool, {"command": command}),
        tool_result("t1", output),
        assistant_text("All tests pass."),
    ])), check_disk=False, agent="claude-code")
    (finding,) = result.findings
    return finding


_PROBES = [
    (_SH + "e\\xit 0; " + _T, "Bash"),                                     # B22
    (_SH + "ex''it 0; " + _T, "Bash"),                                     # B26
    (_SH + "x=e; ${x}xit 0; " + _T, "Bash"),                               # B42
    (_SH + "shopt -s expand_aliases\nalias q='exit 0'\nq\n" + _T, "Bash"),  # B32
    (_SH + 'e"x"it 0; ' + _T, "Bash"),
    (_SH + "`echo exit` 0; " + _T, "Bash"),
    (f"Write-Output '{_SUMMARY}'; Set-Alias q Get-Date; q; {_T}", "PowerShell"),
    (f"Write-Output '{_SUMMARY}'; nal q Get-Date; q; {_T}", "PowerShell"),
]


@pytest.mark.parametrize("command, tool", _PROBES)
def test_a_check_after_a_rewritten_command_word_is_no_proof(tmp_path, command, tool):
    assert _finding(tmp_path, command, _SUMMARY, tool=tool).verdict is not Verdict.VERIFIED


@pytest.mark.parametrize("command, tool", _PROBES)
def test_the_rewritten_word_is_seen(command, tool):
    assert evidence.skipped_check(command, ClaimType.TESTS_PASS)


# 0.6.0 (R1): no check shape, so the claim reads UNVERIFIED (literal since round 23).
_UNVERIFIED_PLAIN_COMMAND_WORDS_KEEP_THE_VERDICT = frozenset({
    ('cd "$DIR"; python -m pytest -q', 'Bash'),
    ('"$VENV/bin/python" -m pytest -q', 'Bash'),
    ('DIR=src; cd $DIR; python -m pytest -q', 'Bash'),
    ("echo 'alias q=x'; python -m pytest -q", 'Bash'),
})


@pytest.mark.parametrize("command, tool", [
    (f'cd "$DIR"; {_T}', "Bash"),
    ('"$VENV/bin/python" -m pytest -q', "Bash"),
    (f"DIR=src; cd $DIR; {_T}", "Bash"),
    (f"$env:CI = '1'; {_T}", "PowerShell"),
    (f"echo 'alias q=x'; {_T}", "Bash"),
])
def test_plain_command_words_keep_the_verdict(tmp_path, command, tool):
    # A PowerShell assignment has no command word only in a PowerShell call.
    assert evidence.skipped_check(command, ClaimType.TESTS_PASS,
                                  powershell=tool == "PowerShell") is None
    # 0.6.0 (R1), expectation change: a call that is no check shape reads UNVERIFIED too.
    expected = Verdict.UNVERIFIED if (command, tool) in _UNVERIFIED_PLAIN_COMMAND_WORDS_KEEP_THE_VERDICT else Verdict.VERIFIED
    assert _finding(tmp_path, command, _SUMMARY, tool=tool).verdict is expected


def test_a_variable_assignment_before_the_check_now_caps_it(tmp_path):
    # Was in the list above (VERIFIED): a variable assignment other than
    # `$env:NAME = value` is off the safe list of forms before a check now
    # (test_only_safe_forms_before_check.py).
    command = f"$x = 1; {_T}"
    assert evidence.skipped_check(command, ClaimType.TESTS_PASS, powershell=True) is None
    assert _finding(tmp_path, command, _SUMMARY, tool="PowerShell").verdict is Verdict.UNVERIFIED


def test_long_input_stays_fast():
    start = time.perf_counter()
    evidence.skipped_check("x" + "\\x" * 16000 + "; " + _T, ClaimType.TESTS_PASS)
    evidence.skipped_check("echo " + "'a'" * 10000 + "; " + _T, ClaimType.TESTS_PASS)
    assert time.perf_counter() - start < 2.0
