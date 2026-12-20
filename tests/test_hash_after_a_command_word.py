"""A `#` glued to an argument is text unless the element is known to be an expression.

PowerShell reads a pipeline element in expression mode only when its first word is a value: a
variable, an array or hash literal, a group, a type, a string, a script block, `!`, `,` or a whole
number literal. Any other first word names a command (`7z`, `7z.exe`, `2to3`), and in a command's
arguments `1#`, `$x#` and `[1]#` are one word each: the step after the `;` runs. So
`7z l build.zip 1#; pytest -q` runs the tests and `7z l build.zip 1#; Set-Content ...` writes the
file. The reader keeps such a `#` as text and marks it, so a word it does not know to be a value
never drops the step after it. A whole number at a statement start (`5#`) is still a value, and
the `#` after it a comment.

A write after the pass then reads STALE 50 and a failing check reads CONTRADICTED 0, as the same
session with the text written plainly. Each case asserts the exact verdict, the exact signals and
the exact score. Every value here is made up: no real run, no real path, no personal data."""
from __future__ import annotations

import time

import pytest

from conftest import assistant_text, assistant_tool, tool_result, write_jsonl
from donediff import cli
from donediff.shell import split_statements

T = "All tests pass."
PASS = "5 passed in 0.12s"
FAIL = "1 failed, 4 passed in 0.31s"
SED = "sed -i s/a/b/ src/app.py"
SET = "Set-Content src\\app.py x"

STALE = ("STALE", [], 50)
VERIFIED = ("VERIFIED", [], 100)
CONTRADICTED = ("CONTRADICTED", [], 0)


def _read(tmp_path, calls, claim=T):
    """(verdict, signals as SEVERITY:kind, score) of a made-up session."""
    recs = []
    for i, (name, tin, out, err) in enumerate(calls, 1):
        recs += [assistant_tool(f"t{i}", name, tin), tool_result(f"t{i}", out, is_error=err)]
    recs.append(assistant_text(claim))
    rep = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", recs)), check_disk=False,
                        agent="claude-code")
    (finding,) = rep.findings
    return (finding.verdict.name,
            sorted(f"{s.severity.name}:{s.kind}" for s in rep.gaming_signals), rep.score)


def sh(cmd, out="x", err=False):
    return ("Bash", {"command": cmd}, out, err)


def ps(cmd, out="x", err=False):
    return ("PowerShell", {"command": cmd}, out, err)


OK = sh("pytest -q", PASS)
PSOK = ps("pytest -q", PASS)
PSSUBSET = ps("pytest -q tests/unit", PASS)

CASES = [
    # A command whose name starts with a digit: its words are arguments, the step after runs.
    ("ps 7z then a number glued to a hash, then a failing check",
     [PSSUBSET, ps("7z l build.zip 1#; pytest -q", FAIL, True)], CONTRADICTED),
    ("ps 7z then a number glued to a hash, then a write",
     [PSOK, ps("7z l build.zip 1#; " + SET)], STALE),
    ("ps another command named with a digit, then a failing check",
     [PSSUBSET, ps("2to3 -l 1#; pytest -q", FAIL, True)], CONTRADICTED),
    ("ps 7z then a variable glued to a hash, then a write",
     [PSOK, ps("7z l build.zip $x#; " + SET)], STALE),
    ("ps 7z then a bracket word glued to a hash, then a failing check",
     [PSSUBSET, ps("7z l build.zip [1]#; pytest -q", FAIL, True)], CONTRADICTED),
    ("ps 7z by its file name, then a write",
     [PSOK, ps("7z.exe l build.zip 1#; " + SET)], STALE),
    ("ps 7z after a pipe, then a write",
     [PSOK, ps("Get-ChildItem | 7z l build.zip 1#; " + SET)], STALE),
    # Controls.
    ("ps 7z alone", [PSOK, ps("7z l build.zip", "1 file, 120 bytes")], VERIFIED),
    ("ps whole number at a statement start ends in a comment",
     [PSOK, ps("5#; " + SET, "5")], VERIFIED),
    ("ps escaped hash, then a failing check",
     [PSSUBSET, ps("7z l build.zip `#; pytest -q", FAIL, True)], CONTRADICTED),
    ("ps quoted hash, then a failing check",
     [PSSUBSET, ps('7z l build.zip "#"; pytest -q', FAIL, True)], CONTRADICTED),
    # PowerShell itself reads this hash as a comment, so the write never runs; the reader keeps a
    # hash glued to any word it does not know in full as text, so the write reads as maybe run.
    ("ps array group glued to a hash, read on the strict side",
     [PSOK, ps("7z l build.zip @(1)#; " + SET)], STALE),
    ("ps number glued to a hash at the line end, write on the next line",
     [PSOK, ps("7z l build.zip 1#\n" + SET)], STALE),
    ("bash hash inside a word, then a write", [OK, sh("echo a#; " + SED, "a#")], STALE),
]


@pytest.mark.parametrize("calls,wanted", [c[1:] for c in CASES], ids=[c[0] for c in CASES])
def test_hash_after_a_command_word_reads_the_exact_result(tmp_path, calls, wanted):
    assert _read(tmp_path, calls) == wanted


PS_SPLITS = [
    # The first word names a command: the `#` is text and the step after it is read.
    ("digit command, number", "7z l build.zip 1#; x", [["7z l build.zip 1#"], ["x"]]),
    ("digit command, variable", "7z l build.zip $x#; x", [["7z l build.zip $x#"], ["x"]]),
    ("digit command, bracket word", "7z l build.zip [1]#; x", [["7z l build.zip [1]#"], ["x"]]),
    ("digit command with suffix", "7z.exe l build.zip 1#; x", [["7z.exe l build.zip 1#"], ["x"]]),
    ("other digit command", "2to3 -l 1#; x", [["2to3 -l 1#"], ["x"]]),
    ("digit command after a pipe", "Get-ChildItem | 7z l build.zip 1#; x",
     [["Get-ChildItem", "7z l build.zip 1#"], ["x"]]),
    ("digit command after =", "$v = 7z l build.zip 1#; x", [["$v = 7z l build.zip 1#"], ["x"]]),
    ("digit command in a block", "Invoke-Command { 7z l build.zip 1#; x }",
     [["Invoke-Command { 7z l build.zip 1#"], ["x }"]]),
    # An operator word first is not known to be a value: the text after the `#` is kept.
    ("operator word first", "-not $x#; x", [["-not $x#"], ["x"]]),
    # A whole number literal is a value: the `#` after it starts a comment.
    ("whole number", "5#; x", [["5"]]),
    ("signed number with a fraction", "-1.5#; x", [["-1.5"]]),
    ("hex number", "0x1F#; x", [["0x1F"]]),
    ("number after =", "$v = 7#; x", [["$v = 7"]]),
]


@pytest.mark.parametrize("shell", ["powershell", None])
@pytest.mark.parametrize("command,wanted", [c[1:] for c in PS_SPLITS], ids=[c[0] for c in PS_SPLITS])
def test_powershell_split_by_the_first_word(command, wanted, shell):
    assert [st.stages for st in split_statements(command, shell)] == wanted


def test_bash_hash_inside_a_word_is_text():
    assert [st.stages for st in split_statements("echo a#; x", "bash")] == [["echo a#"], ["x"]]


def test_long_first_words_stay_linear():
    start = time.perf_counter()
    split_statements("7" + "z#" * 30000 + "; x", "powershell")
    split_statements("1" * 60000 + "z#; x", "powershell")
    split_statements("a" * 30000 + "#" + "b#" * 15000 + "; x", "powershell")
    assert time.perf_counter() - start < 3.0
