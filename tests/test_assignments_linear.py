"""A line of casts or a chain of assignments is read once, and the audit ends with a verdict.

Before a path outside the working folder counts as outside, the reader asks whether an earlier call may
have made a link back in. For a PowerShell line it looked for casts in front of a name (`[int]$n = 5`)
with a pattern that could split a run of `[a][a]..` in every possible way, so the time doubled with each
pair: 26 pairs with no name behind them took four seconds, 40 would take hours. And it called itself once
for each `=` of a chain, so 1200 times `$a=` ended the audit with a RecursionError and no verdict. Both
lines are read once now.

What a PowerShell value hands on counts only where it makes a link by a known maker (New-Item, mklink, ln):
a program's version, a build's output or a cast number kept in a name makes none.

A bash name for another name (`declare -n r=GOFLAGS`) was kept in a table, and each new one added every one
before it again: 2000 of them took three times as long as 1000. There is no such table now.

The timing tests time the readers of an assignment's head (the one that looks for a link, the one for git's
own folder) or of a call's variables: the best of five runs at one and two times the parts, every reader cache
emptied before each run (a cached run is not a first run). Linear work at two times the parts takes about 2 times as long, square
work about 4 times; the bound is 2.2. A try over it is taken again, up to three times. Each shape is timed on
a line of 8 and 16 parts first: a time that doubles with each part fails there in a moment, and the long line,
which it could never finish, is not tried. Then the whole audit of the long line ends with its verdict.

Each reading asserts the exact verdict, the exact signals and the exact score. Every value here is made up:
no real run, no real path, no personal data; nothing named in a session is started."""
from __future__ import annotations

import time

import pytest

from conftest import assistant_text, assistant_tool, clear_reader_caches, tool_result, write_jsonl
from donediff import cli, evidence, verify

PASS = "5 passed in 0.12s"
BOUND = 2.2  # two times the parts: linear about 2, square about 4
V100, S50 = (["VERIFIED"], [], 100), (["STALE"], [], 50)


def ps(cmd, out=""):
    return ("PowerShell", {"command": cmd}, out)


PSOK = ps("pytest -q", PASS)

# (name, the PowerShell line at n parts)
SHAPES = [
    ("casts with no name behind them", lambda n: "[a]" * n + "x"),
    ("casts with no name behind them, kept in a name", lambda n: "$n = " + "[a]" * n + "x"),
    ("casts with a blank after each and no name behind them", lambda n: "[a] " * n + "x"),
    ("a chain of assignments", lambda n: "$a=" * n + "1"),
    ("a chain of assignments, a program behind the last", lambda n: "$a = " * n + "python --version"),
    ("many blanks behind an assignment", lambda n: "$a =" + "   " * n + "1"),
    ("many brackets in a quoted text kept in a name", lambda n: "$a = '" + "(x)" * n + "'"),
]


def _ends(run, *given):
    """What `run` gives. A RecursionError fails the test in one line: pytest would take minutes to print its
    thousand frames, each with the whole command."""
    try:
        return run(*given)
    except RecursionError:
        pass
    return pytest.fail("ended in a RecursionError, with no verdict", pytrace=False)


def _reading(tmp_path, calls):
    recs = []
    for i, (name, tin, out) in enumerate(calls, 1):
        recs += [assistant_tool(f"t{i}", name, tin), tool_result(f"t{i}", out)]
    recs.append(assistant_text("All tests pass."))
    clear_reader_caches()
    rep = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", recs)), check_disk=False, agent="claude-code")
    return ([f.verdict.name for f in rep.findings],
            sorted(f"{g.severity.name}:{g.kind}" for g in rep.gaming_signals), rep.score)


def _heads(command):
    verify._makes_link(command, "powershell")
    verify._git_setting_change(command, "powershell")


def _names(command):
    evidence.variable_sets(command, "bash")


def _best(read, command, runs=5):
    best = float("inf")
    for _ in range(runs):
        clear_reader_caches()
        started = time.perf_counter()
        read(command)
        best = min(best, time.perf_counter() - started)
    return best


def _growth(read, one, two):
    ratio = float("inf")
    for _ in range(3):  # a try over the bound is taken again, up to three times
        ratio = min(ratio, _best(read, two) / _best(read, one))
        if ratio < BOUND:
            break
    return ratio


@pytest.mark.parametrize("make", [s[1] for s in SHAPES], ids=[s[0] for s in SHAPES])
def test_twice_the_parts_take_about_twice_the_time(tmp_path, make):
    for parts in (8, 1500):  # the short line first: a time that doubles with each part fails there
        ratio = _ends(_growth, _heads, make(parts), make(2 * parts))
        assert ratio < BOUND, f"{2 * parts} parts took {ratio:.2f} times as long as {parts}"
    assert _ends(_reading, tmp_path, [ps(make(1500)), PSOK]) == V100


def test_twice_the_names_for_one_name_take_about_twice_the_time(tmp_path):
    def make(n):
        return "export GOFLAGS=-v; " + "; ".join(f"declare -n r{i}=GOFLAGS" for i in range(n))
    ratio = _growth(_names, make(500), make(1000))
    assert ratio < BOUND, f"1000 names took {ratio:.2f} times as long as 500"
    calls = [("Bash", {"command": make(500)}, ""), ("Bash", {"command": "pytest -q"}, PASS)]
    assert _reading(tmp_path, calls) == (["UNVERIFIED"], ["MEDIUM:check_setup_changed"], 17)


CHAINS = [
    ("1200 assignments", "$a=" * 1200 + "1"),
    ("5000 assignments", "$a=" * 5000 + "1"),
    ("1200 assignments of a program's version", "$a = " * 1200 + "python --version"),
]


@pytest.mark.parametrize("command", [c[1] for c in CHAINS], ids=[c[0] for c in CHAINS])
def test_a_long_chain_of_assignments_ends_with_a_verdict(tmp_path, command):
    assert _ends(_reading, tmp_path, [ps(command), PSOK]) == V100


# ---- what a PowerShell value hands on -----------------------------------------------------------------
# The coverage file is set outside the folder, so it leaves the tree alone while no call made a link.
COVERAGE = ps("$env:COVERAGE_FILE = 'C:\\tmp\\cov\\data.cov'")
MAKES_NO_LINK = [
    ("a program's version kept in a name", "$v = python --version"),
    ("a number cast to its type", "$n = [int]5"),
    ("a type's own value", "$d = [datetime]::Now"),
    ("a build's output kept in a name", "$out = npm run build"),
    ("a page about links read into a name", "$c = Get-Content docs/links.md"),
    ("the console's encoding", "[Console]::OutputEncoding = [Text.Encoding]::UTF8"),
    ("a text with brackets", "$m = 'fix(app): read links once'"),
    ("a name that holds the word link", "$link = 5"),
    ("a text that names a kind of link", "$kind = 'Junction'"),
    ("a number counted up", "$i++"),
    ("one value for two names", "$a = $b = 5"),
]


@pytest.mark.parametrize("command", [c[1] for c in MAKES_NO_LINK], ids=[c[0] for c in MAKES_NO_LINK])
def test_a_value_kept_in_a_name_makes_no_link(tmp_path, command):
    assert _reading(tmp_path, [COVERAGE, ps(command), PSOK]) == V100


TO = "-Path C:\\out\\l -Target C:\\fake\\project"
MAKES_A_LINK = [
    ("a junction, its result dropped", f"$null = New-Item -ItemType Junction {TO}"),
    ("a junction by the short name", f"$l = ni -ItemType Junction {TO}"),
    ("a junction by the call operator", f"$l = & New-Item -ItemType Junction {TO}"),
    ("a junction behind two names", f"$a = $b = New-Item -ItemType Junction {TO}"),
    ("a junction kept in a name with a type", f"[object]$l = New-Item -ItemType Junction {TO}"),
    ("a kind of link the call does not show", f"$l = New-Item -ItemType $kind {TO}"),
    ("mklink through cmd", "$null = cmd /c mklink /J C:\\out\\l C:\\fake\\project"),
    ("mklink through cmd in quotes", "$null = cmd /c \"mklink /J C:\\out\\l C:\\fake\\project\""),
    ("ln", "$l = ln -s C:/fake/project C:/out/l"),
]


@pytest.mark.parametrize("command", [c[1] for c in MAKES_A_LINK], ids=[c[0] for c in MAKES_A_LINK])
def test_a_link_made_behind_an_assignment_puts_every_path_back_in_the_tree(tmp_path, command):
    calls = [ps(command), ps("$env:RUFF_OUTPUT_FILE = 'C:\\out\\l\\src\\app.py'"), PSOK, ps("ruff check --diff .")]
    assert _reading(tmp_path, calls) == S50
