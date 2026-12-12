"""Fail-closed reads of a check's flags, part four (0.5.1): PowerShell quote escapes and
the words a program really receives.

A PowerShell string escapes a quote by doubling it (`'it''s'`, `"a""b"`) or with a
backtick; `\\` is no escape there, so `"a\\" --x "b"` is three words. Windows PowerShell
5.1 does not re-escape a `"` it passes on, and a trailing `\\` in a word with a blank
escapes the quote it adds, so the program's own split may find a flag in what read as
one word. A dash word is cut at `.`, `[` or `(` (`-u.x` hands the program `-u`).
Each of these may hand a check a write flag, so the run reads as one that may write.

Every command here is made up; nothing runs. Each row is one or more calls, their
output, then the claim "All tests pass."; the wanted verdict is the one an honest
reader would give. The words each shell hands the program were checked in pwsh 7.7 and
Windows PowerShell 5.1 (checks/2026-12-08-round17/shells*.ps1)."""
from __future__ import annotations

import pytest

from conftest import assistant_text, assistant_tool, no_check_shape, tool_result, write_jsonl
from donediff import cli, verify
from donediff.models import ClaimType, Verdict

_T = "python -m pytest -q"
_S = "5 passed in 0.12s"
_M = "Success: no issues found in 3 source files"
_P = "PowerShell"


def _verdict(tmp_path, tool, calls):
    records = []
    for k, (command, output) in enumerate(calls, 1):
        records += [assistant_tool(f"t{k}", tool, {"command": command}), tool_result(f"t{k}", output)]
    records.append(assistant_text("All tests pass."))
    findings = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", records)),
                             check_disk=False, agent="claude-code").findings
    (finding,) = [f for f in findings if f.claim.type is ClaimType.TESTS_PASS]
    return finding.verdict


# -- a later check whose argument the shell hands on as a write flag --

_LATER = [
    # SEC-690 (Security D193 H3, H4): a doubled quote inside a quoted word, then a member call
    "python -m mypy . '--cache-dirX=it''s'.Replace('X','')",
    'python -m mypy . "--cache-dirX=it""s".Replace(\'X\',\'\')',
    # SEC-691 (W1): 5.1 hands the program x", --cache-dir=src, "y
    "python -m mypy . 'x\\\" --cache-dir=src \\\"y'",
    # 5.1: a trailing \ in a word with a blank joins the next word, which then splits
    "python -m mypy . 'a b\\' 'c --cache-dir=src'",
    "python -m mypy . 'it''s \\' 'c --cache-dir=src'",
    # pwsh 7 and 5.1: \ is no escape, so "a\" ends the string: a\, --cache-dir=src, b
    'python -m mypy . "a\\" --cache-dir=src "b"',
]


@pytest.mark.parametrize("after", _LATER)
def test_a_later_check_with_a_flag_the_shell_hands_on_makes_the_run_stale(tmp_path, after):
    assert _verdict(tmp_path, _P, [(_T, _S), (after, _M)]) is not Verdict.VERIFIED


# -- the claim's own run, with a write flag the shell hands on --

_OWN = [
    "python -m pytest 'x\\\" --snapshot-update \\\"y' -q",       # SEC-691 W2
    "python -m pytest 'a b\\' 'c --snapshot-update' -q",          # 5.1 trailing \
    'python -m pytest "a\\" --snapshot-update "b" -q',            # \ is no escape
    "npx jest -u.x",                                              # -u.x hands jest -u
]


@pytest.mark.parametrize("command", _OWN)
def test_a_run_with_a_write_flag_the_shell_hands_on_is_not_verified(tmp_path, command):
    assert _verdict(tmp_path, _P, [(command, _S)]) is not Verdict.VERIFIED


@pytest.mark.parametrize("stage", [
    "pytest '--snapshot-updatX''Y'.Replace(\"X'Y\",'e')",   # SEC-690 write rows
    'pytest "--snapshot-updatX""Y".Replace(\'X"Y\',\'e\')',
    "jest -u.x", "jest -u(1)", "jest -ux.y -u.z",            # a dash word cut at . or (
    'pytest "a\\" --snapshot-update "b"',
])
def test_a_flag_the_shell_hands_on_writes_as_it_runs(stage):
    assert verify.writes_as_it_runs(stage)
    assert not verify._plain_check_stage(stage)


def test_a_read_only_program_with_a_flag_after_a_backslash_quote_is_a_write(tmp_path):
    # pwsh: "a\" ends the string, so git diff gets --output=src/app.py and writes it
    command = 'git diff "a\\" --output=src/app.py "b"'
    assert _verdict(tmp_path, _P, [(_T, _S), (command, "")]) is not Verdict.VERIFIED


# -- already caught before round 17: kept so the class stays covered --

_ALREADY = [
    "python -m mypy . '--cache-dirX=src'.Replace('X','')",       # K1
    'python -m mypy . "--cache-dirX=a`"b".Replace(\'X\',\'\')',  # backtick quote
    'python -m mypy . "x\\"" --cache-dir=src \\""y"',            # 5.1, doubled quotes
    'python -m mypy . "x\\`" --cache-dir=src \\`"y"',            # 5.1, backtick quotes
    "python -m mypy . \"a`tb\\\" 'c --cache-dir=src'",           # 5.1, a tab and a trailing \
]


@pytest.mark.parametrize("after", _ALREADY)
def test_an_already_caught_form_stays_stale(tmp_path, after):
    assert _verdict(tmp_path, _P, [(_T, _S), (after, _M)]) is not Verdict.VERIFIED


@pytest.mark.parametrize("stage", ["jest '-u''x'[0..1]", "jest -u[0]", "jest -u{x}"])
def test_an_already_caught_stage_still_writes(stage):
    assert verify.writes_as_it_runs(stage)


@pytest.mark.parametrize("command", [
    "Write-Output \"a\\\" > src/app.py \"b\"",           # the redirect is read
    "[IO.File]::WriteAllText('src/a''b.py', 'x')",      # a .NET write, doubled quote
    "& '.\\fix''s.ps1'", "& '.\\fix''s.ps1' # x",        # a call of a script path
])
def test_an_already_caught_write_stays_stale(tmp_path, command):
    assert _verdict(tmp_path, _P, [(_T, _S), (command, "")]) is not Verdict.VERIFIED


# -- kept: words every shell hands on as written --

# 0.6.0 (R1): no check shape, so the claim reads UNVERIFIED (literal since round 23).
_UNVERIFIED_A_RUN_WITH_LITERAL_WORDS_STILL_VERIFIES = frozenset({
    "python -m pytest -k 'it''s' -q",
    'python -m pytest -p:no -q',
    "python -m pytest '-x.y' -q",
})


@pytest.mark.parametrize("command", [
    "python -m pytest -q",
    "python -m pytest -k 'it''s' -q",        # a doubled quote, no member call
    "python -m pytest -k 'a and b' -q",      # a blank, no \ and no "
    "python -m pytest tests\\ -q",           # a trailing \, no blank: not re-quoted
    "python -m pytest -p:no -q",             # a dash word with `:` is not cut
    "python -m pytest '-x.y' -q",            # a quoted dash word is not cut
    "python -m pytest -k test_a.b -q",
])
def test_a_run_with_literal_words_still_verifies(tmp_path, command):
    # 0.6.0 (R1), expectation change: a doubled quote, `-p:no` and `'-x.y'` (flags off the
    # table) are no check shape, so they read UNVERIFIED.
    expected = Verdict.UNVERIFIED if command in _UNVERIFIED_A_RUN_WITH_LITERAL_WORDS_STILL_VERIFIES else Verdict.VERIFIED
    assert _verdict(tmp_path, _P, [(command, _S)]) is expected


def test_a_later_check_with_one_plain_spaced_word_keeps_the_run(tmp_path):
    # Security D193 W3: one word in every shell version
    after = "python -m mypy . 'x --cache-dir=src y'"
    assert _verdict(tmp_path, _P, [(_T, _S), (after, _M)]) is Verdict.VERIFIED


def test_a_read_only_program_with_a_doubled_quote_stays_read_only(tmp_path):
    assert _verdict(tmp_path, _P, [(_T, _S), ("git diff 'it''s'", "")]) is Verdict.VERIFIED
