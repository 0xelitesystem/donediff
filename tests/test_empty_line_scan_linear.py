"""The line-start patterns in evidence.py take linear time on output full of empty lines.

Four patterns read with the MULTILINE flag began with `^\\s*`, `^\\S*\\s*` or `^[=\\s]*`: the pass
marker (`Finished`, `fail 0`), the failure marker (`fail N`), the passed count (`pass N`) and the
ran-nothing marker (`N deselected`). `\\s` also takes a line end, so every empty line started a
scan over all the empty lines after it, and the time grew with the square of their number (12000
empty lines took about 3.7 s, 24000 about 14.7 s). Each now takes spaces and tabs only after the
line start, so a scan stops at the end of its own line. A match that the old form found across
empty lines is found by the new form on the line that holds the words, so every pattern answers
as before: the equality tests below pin that on the forms each pattern exists for.

The ratio test takes the best of five runs at two sizes eight times apart: linear work takes
about 8 times as long, square work about 64 times. The bound, 13, leaves room for the load of
other runs on the same machine; a try over it is taken again, up to three times.

Every value here is made up: no real run, no real path, no personal data."""
from __future__ import annotations

import timeit

import pytest

from conftest import clear_reader_caches
from donediff.evidence import _FAILURE_MARKERS, _PASSED_COUNT, _RAN_NOTHING, PASS_IN_OUTPUT

PASS = "5 passed in 0.12s\n"
BOUND = 13  # eight times the input: linear about 8, square about 64


def _ratio(fn, small, runs=5, tries=3):
    a = PASS + "\n" * small + "x"
    b = PASS + "\n" * (8 * small) + "x"
    ratio = float("inf")
    for _ in range(tries):
        best_a = best_b = float("inf")
        for _ in range(runs):
            clear_reader_caches()
            best_a = min(best_a, timeit.timeit(lambda: fn(a), number=1))
            clear_reader_caches()
            best_b = min(best_b, timeit.timeit(lambda: fn(b), number=1))
        ratio = min(ratio, best_b / best_a)
        if ratio <= BOUND:
            break
    return ratio


@pytest.mark.parametrize("name, fn", [
    ("failure marker", lambda t: _FAILURE_MARKERS.search(t)),
    ("pass marker", lambda t: PASS_IN_OUTPUT.search(t)),
    ("passed count", lambda t: list(_PASSED_COUNT.finditer(t))),
    ("ran nothing", lambda t: _RAN_NOTHING.search(t)),
])
def test_empty_lines_scan_in_linear_time(name, fn):
    assert _ratio(fn, 3000) <= BOUND, name


def test_twelve_thousand_empty_lines_read_fast():
    text = PASS + "\n" * 12000 + "x"
    best = min(timeit.timeit(lambda: (_FAILURE_MARKERS.search(text), PASS_IN_OUTPUT.search(text),
                                      list(_PASSED_COUNT.finditer(text)), _RAN_NOTHING.search(text)),
                             number=1) for _ in range(3))
    assert best < 0.5


# Each pattern still answers as before on the forms it exists for, with and without empty lines
# and spaces before the words.
@pytest.mark.parametrize("text", [
    "# fail 1", "fail 3", "  fail 2  ", "\n\nfail 1", "ok\n\n  fail 4\n", "x\nfail 1", "#\t fail 9",
])
def test_failure_marker_still_finds_a_fail_count(text):
    assert _FAILURE_MARKERS.search(text)


@pytest.mark.parametrize("text", ["# fail 0", "fail 0", "\n\n# pass 5", "5 passed", "ok\n\nfail 0x"])
def test_failure_marker_still_skips_a_zero_or_no_fail_count(text):
    assert not _FAILURE_MARKERS.search(text)


@pytest.mark.parametrize("text", [
    "# fail 0", "\n\n  fail 0\n", "    Finished test [unoptimized] target(s) in 0.5s", "\n\n\tFinished dev",
])
def test_pass_marker_still_finds_its_lines(text):
    assert PASS_IN_OUTPUT.search(text)


@pytest.mark.parametrize("text", ["x Finished", "fail 0 tests", "# fail 1"])
def test_pass_marker_still_skips_other_lines(text):
    assert not PASS_IN_OUTPUT.search(text)


@pytest.mark.parametrize("text, counts", [
    ("# pass 5", ["5"]), ("\n\n  pass 7\n", ["7"]), ("x\npass 2\n# pass 3", ["2", "3"]), ("4 passed", ["4"]),
])
def test_passed_count_reads_the_same_counts(text, counts):
    assert [next(g for g in m.groups() if g) for m in _PASSED_COUNT.finditer(text)] == counts


@pytest.mark.parametrize("text", [
    "===== 5 deselected in 0.01s =====", "\n\n==== 3 deselected", "  2 deselected", "=\n= 4 deselected",
])
def test_ran_nothing_still_finds_all_deselected(text):
    assert _RAN_NOTHING.search(text)


def test_ran_nothing_still_skips_a_count_inside_a_line():
    assert not _RAN_NOTHING.search("collected 9 items / 5 deselected / 4 selected")
