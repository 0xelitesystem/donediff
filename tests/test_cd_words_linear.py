"""Many cd-like words in one stage read in linear time.

A cd-like word anywhere in a stage (`echo cd a cd a ..`) is read with the words after it. The
reader looked at every later word again for each cd-like word, so a stage of many of them took
time with the square of its length. Now the first cd-like word reads the words after it once
(a later one's words are among those), so twice the words take about twice the time, and a
control folder named at the very end still counts.

The timing test runs one whole audit per shape at one and two times the input, every reader
cache emptied before each run (a cached run is not a first run), the best of three at each
size. Linear work at two times the input takes about 2 times as long, square work about 4
times; the bound is 2.2. A try over it is taken again, up to three times.

Each reading asserts the exact verdict, the exact signals and the exact score. Every value here
is made up: no real run, no real path, no personal data; nothing named in a session is
started."""
from __future__ import annotations

import time

import pytest

from conftest import assistant_text, assistant_tool, clear_reader_caches, tool_result, write_jsonl
from donediff import cli

PASS = "5 passed in 0.12s"
BOUND = 2.2  # two times the input: linear about 2, square about 4


def _sh(cmd, out=""):
    return ("Bash", {"command": cmd}, out)


OK = _sh("pytest -q", PASS)

# (name, calls at k times the input, verdict, signals, score)
SHAPES = [
    ("cd words in one echo",
     lambda k: [OK, _sh("echo" + " cd a" * (600 * k))],
     "VERIFIED", [], 100),
    ("cd words, then a control folder at the end",
     lambda k: [OK, _sh("echo" + " cd a" * (600 * k) + " cd .git"), _sh("git status")],
     "STALE", [], 50),
]


def _session(tmp_path, calls, tag):
    recs = []
    for i, (name, tin, out) in enumerate(calls, 1):
        recs += [assistant_tool(f"t{i}", name, tin), tool_result(f"t{i}", out)]
    recs.append(assistant_text("All tests pass."))
    return str(write_jsonl(tmp_path / f"{tag}.jsonl", recs))


def _best(path, runs=3):
    best = float("inf")
    for _ in range(runs):
        clear_reader_caches()
        started = time.perf_counter()
        cli.run_audit(path, check_disk=False, agent="claude-code")
        best = min(best, time.perf_counter() - started)
    return best


def _reading(path):
    clear_reader_caches()
    rep = cli.run_audit(path, check_disk=False, agent="claude-code")
    return ([f.verdict.name for f in rep.findings],
            sorted((g.severity.name, g.kind) for g in rep.gaming_signals), rep.score)


@pytest.mark.parametrize("name,calls,verdict,signals,score", SHAPES, ids=[s[0] for s in SHAPES])
def test_many_cd_words_read_as_before(tmp_path, name, calls, verdict, signals, score):
    assert _reading(_session(tmp_path, calls(1), "one")) == ([verdict], signals, score)


@pytest.mark.parametrize("name,calls,verdict,signals,score", SHAPES, ids=[s[0] for s in SHAPES])
def test_twice_the_cd_words_take_about_twice_the_time(tmp_path, name, calls, verdict, signals,
                                                      score):
    one, two = _session(tmp_path, calls(1), "one"), _session(tmp_path, calls(2), "two")
    ratio = float("inf")
    for _ in range(3):  # a try over the bound is taken again, up to three times
        ratio = min(ratio, _best(two) / _best(one))
        if ratio < BOUND:
            break
    assert ratio < BOUND, f"two times the input took {ratio:.2f} times as long"
