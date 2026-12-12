"""Fail closed on class 2: a `#` the tool keeps as text caps a later check on its line.

In a PowerShell call, or one whose shell is not known, an unquoted `#` that the
scanner keeps as text (inside a word, by its reading of PowerShell's rules) caps
every check after it on the same line at UNVERIFIED: if PowerShell reads a comment
there the check was hidden, and if it reads text the check ran (over-strict, the
safe side). A `#` inside the check's own words after its program word caps
nothing, and the next line starts clean. Under PowerShell rules every character
PowerShell takes as whitespace (tab, space, form feed, vertical tab, U+0085,
U+00A0 and the Unicode space separators) is a blank between words, so a `#` after
one starts a comment. Bash rules are unchanged.

Every value here is made up: no real run, no real path, no personal data.
"""

from __future__ import annotations

import time

import pytest

from conftest import assistant_text, assistant_tool, no_check_shape, tool_result, write_jsonl
from donediff import cli, evidence, shell
from donediff.models import ClaimType, Verdict

_T = "python -m pytest -q"
_SUM = "5 passed in 0.12s"
_PS = f"Write-Output '{_SUM}'; "


def _verdict(tmp_path, command, tool="PowerShell"):
    result = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", [
        assistant_tool("t1", tool, {"command": command}),
        tool_result("t1", _SUM),
        assistant_text("All tests pass."),
    ])), check_disk=False, agent="claude-code")
    (finding,) = result.findings
    return finding.verdict


# The rows of the class 2 finding (a blank PowerShell reads that the scanner did
# not) and the control the rule moves on purpose (KY9: PowerShell runs the check).
_RED = [
    ("Y8", _PS + "Invoke-Command { [int]::MaxValue\u00a0# ; " + _T + "\n}"),
    ("Y9", _PS + "Write-Output x\u00a0# ; " + _T),
    ("Y10", _PS + "Write-Output x\u2003# ; " + _T),
    ("Y11", _PS + "Write-Output x\u3000# ; " + _T),
    ("Y12", _PS + "Write-Output x\u000c# ; " + _T),
    ("Y13", _PS + "Write-Output x\u000b# ; " + _T),
    ("Y14", _PS + "Write-Output x\u0085# ; " + _T),
    ("KY9 (moved)", _PS + "Write-Output x# ; " + _T),
    ("KY10", _PS + "Write-Output x # ; " + _T),
    ("kept after a word", _PS + "Write-Output 5passed# ; " + _T),
    ("kept in an option value", _PS + "Write-Output -k a#b; " + _T),
    ("kept, not a PowerShell blank", _PS + "Write-Output x\u001c# ; " + _T),
    ("kept before a pipe", _PS + "Write-Output a#b | " + _T),
]


@pytest.mark.parametrize("name, command", _RED, ids=[r[0] for r in _RED])
def test_a_kept_hash_before_the_check_caps_it(tmp_path, name, command):
    assert _verdict(tmp_path, command) is Verdict.UNVERIFIED


@pytest.mark.parametrize("name, command", _RED[9:], ids=[r[0] for r in _RED[9:]])
def test_the_reason_names_the_hash(name, command):
    assert evidence.redefined_check(command, ClaimType.TESTS_PASS) == \
        "PowerShell may read the `#` before the check as a comment"


_KEPT = [
    ("hash in the check's own words", _PS + _T + " -k a#b"),
    ("hash on an earlier line", _PS + "Write-Output x#\n" + _T),
    ("hash in quotes", _PS + "Write-Output 'x#'; " + _T),
    ("hash in a braced name", _PS + "Write-Output ${a#b}; " + _T),
    ("no hash", _PS + _T),
]


# 0.6.0 (R1): no check shape, so the claim reads UNVERIFIED (literal since round 23).
_UNVERIFIED_A_CHECK_NOT_AFTER_A_KEPT_HASH_KEEPS_ITS_VERDICT = frozenset({
    "Write-Output '5 passed in 0.12s'; python -m pytest -q -k a#b",
    "Write-Output '5 passed in 0.12s'; Write-Output x#\npython -m pytest -q",
    "Write-Output '5 passed in 0.12s'; Write-Output 'x#'; python -m pytest -q",
    "Write-Output '5 passed in 0.12s'; Write-Output ${a#b}; python -m pytest -q",
    "Write-Output '5 passed in 0.12s'; python -m pytest -q",
})


@pytest.mark.parametrize("name, command", _KEPT, ids=[r[0] for r in _KEPT])
def test_a_check_not_after_a_kept_hash_keeps_its_verdict(tmp_path, name, command):
    assert evidence.redefined_check(command, ClaimType.TESTS_PASS) is None
    # "hash in a braced name" was VERIFIED: `${a#b}` before the check is off the closed list
    # of forms that always start a check, and another command printed the summary.
    assert _verdict(tmp_path, command) is (
        Verdict.UNVERIFIED if name == "hash in a braced name"
        or command in _UNVERIFIED_A_CHECK_NOT_AFTER_A_KEPT_HASH_KEEPS_ITS_VERDICT  # 0.6.0 (R1), expectation change: two statements
        else Verdict.VERIFIED)


def test_bash_rules_are_unchanged():
    command = "echo x#; " + _T
    assert evidence.redefined_check(command, ClaimType.TESTS_PASS, shell="bash") is None
    assert evidence.redefined_check(command, ClaimType.TESTS_PASS, shell="powershell")
    assert evidence.redefined_check(command, ClaimType.TESTS_PASS)  # not known: both readings
    # A no-break space is no blank in bash: the `#` stays text and nothing is hidden.
    (st,) = shell.split_statements("echo x\u00a0#y", "bash")
    assert st.stages == ["echo x\u00a0#y"]


@pytest.mark.parametrize("blank", ["\t", " ", "\u000b", "\u000c", "\u0085", "\u00a0", "\u1680",
                                   "\u2000", "\u2003", "\u200a", "\u202f", "\u205f", "\u3000",
                                   "\u2028", "\u2029"])  # PowerShell 5.1 and 7 read them as blanks
def test_every_powershell_blank_starts_a_comment(blank):
    statements = shell.split_statements("Write-Output x" + blank + "# ; " + _T, "powershell")
    assert [s for st in statements for s in st.stages] == ["Write-Output x"]


@pytest.mark.parametrize("ch", ["\u001c", "\u001f", "\u200b"])
def test_a_character_powershell_reads_as_text_is_no_blank(ch):
    # Python calls some of these whitespace; PowerShell keeps them in the word. The
    # `#` stays text there (a later write or pipe is still seen) and caps the check.
    statements = shell.split_statements("Write-Output x" + ch + "#y | Out-Null", "powershell")
    assert [s for st in statements for s in st.stages] == ["Write-Output x" + ch + "#y", "Out-Null"]
    assert statements[0].marks == [len("Write-Output x" + ch), 0]


def test_marks_follow_the_line():
    statements = shell.split_statements("Write-Output a#b; x\ny; " + _T, "powershell")
    assert [st.marks for st in statements] == [[len("Write-Output a")], [0], [-1], [-1]]


def test_long_lines_read_in_linear_time():
    started = time.perf_counter()
    for text in ("\u00a0" * 32000 + "#", "x#" * 16000, "\u001c#" * 16000, "a\u3000" * 16000):
        shell.split_statements("Write-Output " + text + "; " + _T, "powershell")
        evidence.redefined_check("Write-Output " + text + "; " + _T, ClaimType.TESTS_PASS)
    assert time.perf_counter() - started < 5
