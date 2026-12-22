"""The output reader reads a long output once: two times the input takes about two times as long.

The reader runs on the output of every tool call, so a line or a list that makes it start again and again would stall
an audit. Two expressions did: the parts of a label were looked for from every character of a lead that two lines share
(a long line with no blank, twice), and the counts after an rspec total were read again from every total on the line.
The shapes below hold those two, long log lines that are JSON objects, and the reader's own steps: many lines that only
look like a failure, many clean totals, many labels, many wrapped lines, long titles, long runs of marks. Four more spots
read the rest of the input again from every start: a count of found errors with no blank before the next one, a list of
links with no blank, many collecting lines on one line, and a call with many statements that print its own log. The last
group holds the steps that ask what a line says and which program of the call printed it.

Each shape is read whole (one audit) or by the reader alone, at one and two times the input, the best of a few runs;
linear work takes about 2 times as long, square work about 4 times, and the bound is 2.2. A try over it is taken again,
up to three times. Every value is made up: no real run, no real path, no personal data."""
from __future__ import annotations

import time

import pytest

from conftest import assistant_text, assistant_tool, clear_reader_caches, tool_result, write_jsonl
from donediff import cli
from donediff.evidence import FAILURE_IN_OUTPUT

PASS = "5 passed in 0.12s"
BOUND = 2.2  # two times the input: linear about 2, square about 4
SQUARE = 3.5  # a ratio this far over the bound is square work: a retry will not change it
SLOW = 1.0  # seconds; no linear reading here takes this long, so a slower one is timed once


def _json_line(k):
    return "{\"level\":30," + ",".join(f"\"metric{i}\":0.{i:03d}" for i in range(k)) + "}\n"


# (name, output at k times the input): one audit of `pytest -q -s` with that output and a clean total
AUDITS = [
    ("two equal lines with no blank", lambda k: ("x" * (6000 * k) + "\n") * 2),
    ("a count of failures and a long word, many times on one line",
     lambda k: "x " + "5 tests, 1 failure, 1 abcdefghijklm, " * (1000 * k) + "!\n"),
    ("three log lines, each one JSON object with no blanks", lambda k: _json_line(400 * k) * 3),
]

# (name, text of about n characters, size, reads per timing): the reader alone
READS = [
    ("two equal lines with no blank before a count", lambda n: ("x" * (n // 2) + " 1 failed\n") * 2, 12000, 10),
    ("many doubts then one clean total", lambda n: "job FAILED\n" * (n // 11) + PASS, 80000, 1),
    ("many doubts, each behind its own label", lambda n: "".join(f"p{i}:   1 failed\n" for i in range(n // 16)), 80000, 1),
    ("many clean totals after one doubt", lambda n: "1 failed\n" + "web:   4 passed (1.2s)\n" * (n // 23), 80000, 1),
    ("many mocha counts behind one label", lambda n: "web:   1 failing\n" * (n // 17), 80000, 1),
    ("many lines wrapped at a comma", lambda n: "1 failed,\n" * (n // 10), 80000, 1),
    ("many titles of passed tests", lambda n: "\u2713 maps FAIL to red\n" * (n // 19), 80000, 1),
    ("one long title with many marks", lambda n: "\u2713 1 failed " * (n // 11) + "\u2717", 80000, 1),
    ("one long title that ends as passed", lambda n: "a::b FAILED " * (n // 12) + "PASSED", 80000, 1),
    ("captured blocks", lambda n: "--- Captured stdout call ---\n1 failed, 2 passed in 0.10s\n" * (n // 57), 80000, 1),
    ("one long run of rules", lambda n: "=" * (n // 2) + " ERRORS " + "=" * (n // 2) + "x", 80000, 1),
    ("one long run of underscores", lambda n: "_ ERROR collecting " + "_" * n + "x", 80000, 1),
    ("control openers in the wrong code page", lambda n: "\u009d" * n + " 1 failed", 80000, 1),
    ("many found counts with a place that never ends", lambda n: "Found 1 errors in x " * (n // 20), 80000, 1),
    ("one long file name after fail", lambda n: "FAIL " + "test" * (n // 4), 80000, 1),
    ("many messages in JSON lines", lambda n: "{\"msg\":\"Tests: 1 failed\"}\n" * (n // 26), 80000, 1),
    ("many stamps on one line", lambda n: "10:00:00 " * (n // 9) + "1 failed", 80000, 1),
    ("one long blank run after a count", lambda n: "1 failing" + " " * n + "x", 80000, 1),
    ("one long blank run behind a label", lambda n: "web:" + " " * n + "x 1 failed", 80000, 1),
    ("a summary with a list that never ends", lambda n: "Summary [1s] 5 tests run: " + "1 passed (a), " * (n // 14), 80000, 1),
    ("many found counts parted by a semicolon", lambda n: "Found 1 errors in x;" * (n // 20), 40000, 1),
    ("many found counts parted by a tab", lambda n: "Found 1 errors in x\t" * (n // 20), 40000, 1),
    ("a ruler of slashes and the word", lambda n: "/" * n + " FAILED", 40000, 1),
    ("a list of links with no blank and the word", lambda n: "\"https://a.io/b\"," * (n // 17) + " FAILED", 40000, 1),
    ("many collecting lines on one line", lambda n: "_ ERROR collecting x " * (n // 21) + "y", 40000, 1),
    ("many zero counts", lambda n: "FAILED: 0 " * (n // 10), 40000, 1),
    ("one long blank run after the word", lambda n: "FAILED" + " " * n + "x", 40000, 1),
    ("one long blank run after a list", lambda n: "4 passed, 1 failed in" + " " * n + "x", 40000, 1),
    ("many colons after the word", lambda n: "FAILED" + ":" * n + " x y", 40000, 1),
    ("many counts and no end", lambda n: "Results: " + "4 passed, 1 failed, " * (n // 20) + "x", 40000, 1),
    ("open brackets after a list", lambda n: "4 passed 1 failed " + "(" * n, 40000, 1),
    ("many test names with no parameter", lambda n: "a.py::" * (n // 6) + " FAILED", 40000, 1),
    ("a bar of blocks before a count", lambda n: "\u2588" * n + " 1 failed", 40000, 1),
    ("many lists, each behind its own label", lambda n: "".join(f"p{i}: 4 passed, 1 failed\n" for i in range(n // 26)), 40000, 1),
    ("many failed builds, tries and clean ends", lambda n: "Build failed\nRetrying\nbuilt in 1s\n" * (n // 35), 40000, 1),
    ("many JSON details", lambda n: "FAILED x {\"a\":1}\n" * (n // 17) + PASS, 40000, 1),
]

TWO = "Tests:       1 failed, 4 passed, 5 total\nTests:       5 passed, 5 total"
OPEN = "unit: FAILED\n" + PASS
# (name, output and command of about n characters): the reader with the call that printed the output
CALLS = [
    ("a call that prints its own log many times", lambda n: (TWO, "npm test > o.txt; " + "cat o.txt; " * (n // 11))),
    ("a call of many searches", lambda n: (TWO, "grep x f.txt; " * (n // 14) + "npm test")),
    ("a call of many echoes", lambda n: ("FAILED\n" + TWO, "echo a b c; " * (n // 12) + "npm test")),
    ("a call of many runners", lambda n: (OPEN, "npx jest && " * (n // 12) + "npx jest")),
    ("many script heads", lambda n: ("> a@1 test\n> jest\n" * (n // 18) + OPEN, "npm test")),
    ("one long script line", lambda n: ("\n> a@1 test\n> " + "jest && " * (n // 8) + "jest\n\n" + OPEN, "npm test")),
    ("many options of a launcher", lambda n: ("\n> a@1 test\n> npx " + "--a=b " * (n // 6) + "jest\n\n" + OPEN, "npm test")),
]


def _session(tmp_path, output, tag):
    recs = [assistant_tool("t1", "Bash", {"command": "pytest -q -s"}), tool_result("t1", output + PASS),
            assistant_text("All tests pass.")]
    return str(write_jsonl(tmp_path / f"{tag}.jsonl", recs))


def _ratio(best, one, two):
    ratio = float("inf")
    for _ in range(3):  # a try over the bound is taken again, up to three times
        ratio = min(ratio, best(two) / best(one))
        if ratio < BOUND or ratio > SQUARE:
            break
    return ratio


def _best(work, runs):
    best = float("inf")
    for _ in range(runs):
        clear_reader_caches()
        started = time.perf_counter()
        work()
        best = min(best, time.perf_counter() - started)
        if best > SLOW:
            break
    return best


@pytest.mark.parametrize("name,make", AUDITS, ids=[s[0] for s in AUDITS])
def test_a_long_output_reads_as_the_pass_it_is(tmp_path, name, make):
    rep = cli.run_audit(_session(tmp_path, make(1), "one"), check_disk=False, agent="claude-code")
    assert ([f.verdict.name for f in rep.findings], [g.kind for g in rep.gaming_signals], rep.score) == (["VERIFIED"], [], 100)


@pytest.mark.parametrize("name,make", AUDITS, ids=[s[0] for s in AUDITS])
def test_an_audit_of_a_long_output_takes_linear_time(tmp_path, name, make):
    one, two = _session(tmp_path, make(1), "one"), _session(tmp_path, make(2), "two")
    ratio = _ratio(lambda path: _best(lambda: cli.run_audit(path, check_disk=False, agent="claude-code"), 3), one, two)
    assert ratio < BOUND, f"two times the input took {ratio:.2f} times as long"


@pytest.mark.parametrize("name,make", CALLS, ids=[s[0] for s in CALLS])
def test_the_reader_takes_linear_time_in_the_call_too(name, make):
    ratio = _ratio(lambda texts: _best(lambda: FAILURE_IN_OUTPUT.search(*texts), 5), make(20000), make(40000))
    assert ratio < BOUND, f"two times the input took {ratio:.2f} times as long"


@pytest.mark.parametrize("name,make,size,reads", READS, ids=[s[0] for s in READS])
def test_the_reader_takes_linear_time(name, make, size, reads):
    def read(text):
        for _ in range(reads):
            FAILURE_IN_OUTPUT.search(text)
    ratio = _ratio(lambda text: _best(lambda: read(text), 5), make(size), make(2 * size))
    assert ratio < BOUND, f"two times the input took {ratio:.2f} times as long"
