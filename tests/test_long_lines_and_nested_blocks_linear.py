"""A long blank line in a run's output and many nested script block openers read in linear time.

Two readers took time with the square of a long input:
- the runner summary patterns began a line with blanks, any number of `=`, then blanks again, so
  on one long line of blanks the two blank runs split the line every way before the line failed;
- a PowerShell call with many `[scriptblock]::Create(` openers looked for each opener's closing
  paren from that opener to the end of the call, once per opener.
Each now reads its input once: the summary line start is blanks, then `=` and blanks only when
an `=` is there (the same lines match, checked here on made-up text), and the closing parens of
a call are found in one pass (the same paren each opener got before, checked here too).

The timing tests run one whole audit per shape at one and two times the input, every reader
cache emptied before each run, the best of three at each size. Linear work at two times the
input takes about 2 times as long, square work about 4 times; the bound is 2.2, and 2.5 for the
nested openers (the reason is at NESTED_BOUND). A try over it is taken again, up to three times.

Each reading asserts the exact verdict, the exact signals and the exact score, and is the one
these shapes gave before. Every value here is made up: no real run, no real path, no personal
data; nothing named in a session is started."""
from __future__ import annotations

import random
import re
import time

import pytest

from conftest import assistant_text, assistant_tool, clear_reader_caches, tool_result, write_jsonl
from donediff import cli, evidence, verify

PASS = "5 passed in 0.12s"
BOUND = 2.2  # two times the input: linear about 2, square about 4
# The nested openers alone get 2.5. Their best-of ratio measured 2.12 to 2.30 on this code with no
# change to the reading, and a profile at 1, 2, 4 and 8 times the input showed the same calls per
# opener at every size: linear work with a fixed cost per opener that a busy machine pushes past
# 2.2. Square work is about 4, so 2.5 still fails it.
NESTED_BOUND = 2.5
BOUNDS = {"many nested script block openers": NESTED_BOUND}


def _sh(cmd, out=""):
    return ("Bash", {"command": cmd}, out)


def _ps(cmd, out=""):
    return ("PowerShell", {"command": cmd}, out)


PSOK = _ps("pytest -q", PASS)

# (name, calls at k times the input, verdict, signals, score)
SHAPES = [
    ("a passing run whose output holds one long line of blanks",
     lambda k: [_sh("pytest -q", PASS + "\n" + " " * (4000 * k) + "x")],
     "VERIFIED", [], 100),
    ("a passing run whose output holds one long line of blanks and equals signs",
     lambda k: [_sh("pytest -q", PASS + "\n" + " " * (2000 * k) + "=" * 5 + " " * (2000 * k) + "x")],
     "VERIFIED", [], 100),
    ("many nested script block openers",
     lambda k: [_ps("[scriptblock]::Create(" * (600 * k)), PSOK],
     "UNVERIFIED", [], 25),
    ("many script block openers one after another",
     lambda k: [_ps("[scriptblock]::Create('a'); " * (600 * k)), PSOK],
     "VERIFIED", [], 100),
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
def test_a_long_input_reads_as_before(tmp_path, name, calls, verdict, signals, score):
    assert _reading(_session(tmp_path, calls(1), "one")) == ([verdict], signals, score)


@pytest.mark.parametrize("name,calls,verdict,signals,score", SHAPES, ids=[s[0] for s in SHAPES])
def test_twice_the_input_takes_about_twice_the_time(tmp_path, name, calls, verdict, signals, score):
    one, two = _session(tmp_path, calls(1), "one"), _session(tmp_path, calls(2), "two")
    ratio, bound = float("inf"), BOUNDS.get(name, BOUND)
    for _ in range(3):  # a try over the bound is taken again, up to three times
        ratio = min(ratio, _best(two) / _best(one))
        if ratio < bound:
            break
    assert ratio < bound, f"two times the input took {ratio:.2f} times as long"


def test_failing_summaries_still_read_as_failures(tmp_path):
    for out in ("== 1 failed, 4 passed in 0.12s ==", "   1 failed, 4 passed in 0.12s",
                "===== 4 passed, 1 error in 0.12s =====", "1 failed"):
        path = _session(tmp_path, [_sh("pytest -q", out)], "fail")
        assert _reading(path) == (["CONTRADICTED"], [], 0), out


def _fuzz(parts, count, seed):
    rng = random.Random(seed)
    return ["".join(rng.choice(parts) for _ in range(rng.randrange(1, 40))) for _ in range(count)]


# The line start the summary patterns had before: blanks, any number of `=`, blanks.
_OLD_START = r"^[ \t]*=*[ \t]*"
_NEW_START = r"^[ \t]*(?:=+[ \t]*)?"
_SUMMARY_PARTS = [" ", "\t", "=", "==", "1", "4", "0", " failed", " failing", " passed", ", ",
                  " error", " errors", " in 0.12s", " in 3 seconds", " (", ")", "\n", "\r", "x", "s",
                  "Tests: ", "1 failed, 4 passed", " ="]


def test_the_summary_patterns_match_what_they_matched_before():
    new = evidence._FAILURE_MARKERS  # the regex FAILURE_IN_OUTPUT reads the output and its runner view with
    assert _NEW_START in new.pattern and _OLD_START not in new.pattern
    old = re.compile(new.pattern.replace(_NEW_START, _OLD_START), new.flags)
    texts = ["== 1 failed ==", "  =  1 failed in 1s", "1 failed", " " * 50 + "1 error in 2s",
             "==== 4 passed, 1 error in 0.12s ===="] + _fuzz(_SUMMARY_PARTS, 30000, 23)
    spans = lambda p, t: [m.span() for m in p.finditer(t)]  # noqa: E731
    assert [t for t in texts if spans(new, t) != spans(old, t)] == []


_PAREN_PARTS = ["(", ")", "'", '"', "\\", "a", " ", "[scriptblock]::Create(", "$(", "`", "\n", "((", "))"]


def test_parens_closed_in_one_pass_are_the_ones_found_before():
    texts = ["[scriptblock]::Create((irm url))", "a (b (c) d) e", "x ('(' ) )", 'a ("\\")" ) b',
             "(" * 30, ")" * 3 + "(" * 3] + _fuzz(_PAREN_PARTS, 20000, 29)
    bad = []
    for t in texts:
        closes = verify._paren_closes(t)
        for i, ch in enumerate(t):
            if ch == "(" and i + 1 in closes and closes[i + 1] != verify._close_paren(t, i + 1):
                bad.append((t, i))
    assert bad == []


def test_one_pass_parens_cover_every_paren_outside_quotes():
    # An opener outside quotes and not escaped gets its answer from the one pass; the others are
    # looked up the old way, so every opener still gets the paren it got before.
    t = "a ( 'b (' ) \\( (c) \"(\" ("
    closes = verify._paren_closes(t)
    assert sorted(closes) == [3, 16, 24]
    assert closes[3] == verify._close_paren(t, 3)
    assert closes[16] == verify._close_paren(t, 16)
    assert closes[24] == len(t)
