"""The once-per-word loops in evidence.py take linear time on a long stage.

_exec_replaces_shell, _exec_only_redirects and _stage_words cut their word list once per leading
word they skip (`do`, `then`, `{`, an assignment ...), and _ps_unsafe cut its text once per flow
word and once per condition group, and for each `(` with no close it scanned the whole rest of the
text again: the time grew with the square of a long run of such words (16 KB of open groups took
about 16 s, 64 KB of leading words about 0.5 s per call). Each loop now walks an index and cuts
once, and _ps_unsafe finds every close in one pass. Every function returns what it returned
before, for every input.

The ratio tests take the best of five runs at two sizes eight times apart, the two run in turn:
eight times the words take about 8 times as long when the work is linear, about 23 times at power
1.5 and about 64 times when it grows with the square. The bound, 13 (round 25: it was 8 at four
times apart, which power 1.5 passed), leaves room for the load of other runs on the same machine;
a try over it is taken again, up to three times, and work that grows faster fails each one. The
open-group test holds an absolute bound instead, the
best of three runs under 0.5 s: the old loop took seconds at its sizes, the new one milliseconds.

Every value here is made up: no real run, no real path, no personal data."""
from __future__ import annotations

import timeit

import pytest

from conftest import assistant_text, assistant_tool, clear_reader_caches, tool_result, write_jsonl
from donediff import cli
from donediff.evidence import _exec_only_redirects, _exec_replaces_shell, _ps_unsafe, _stage_words

PASS = "5 passed in 0.12s"
KB = 1024
BOUND = 13  # eight times the input: linear about 8, power 1.5 about 23, square about 64


def _stage(unit, tail, size):
    return unit * (size // len(unit)) + tail


def _ps(stage):
    return _ps_unsafe(stage, set())


def _best(fn, stage, runs):
    """The best of `runs` timings; timeit turns the garbage collector off while it times."""
    return min(timeit.timeit(lambda: fn(stage), number=1) for _ in range(runs))


def _ratio(fn, unit, tail, small, runs=5, tries=3):
    """The best time at eight times `small` over the best time at `small`; a try over BOUND is
    taken again, up to `tries` times, and the smallest is returned."""
    a, b = _stage(unit, tail, small), _stage(unit, tail, 8 * small)
    ratio = float("inf")
    for _ in range(tries):
        best_a = best_b = float("inf")
        for _ in range(runs):
            clear_reader_caches()  # a cached run shows no growth
            best_a = min(best_a, timeit.timeit(lambda: fn(a), number=1))
            clear_reader_caches()
            best_b = min(best_b, timeit.timeit(lambda: fn(b), number=1))
        ratio = min(ratio, best_b / best_a)
        if ratio < BOUND:
            break
    return ratio


LEADS = [(_exec_replaces_shell, "do ", "exec pytest"), (_exec_replaces_shell, "A=1 ", "exec pytest"),
         (_exec_only_redirects, "do ", "exec 2>&1"), (_stage_words, "do ", "pytest -q"),
         (_stage_words, "then ", "pytest -q")]


@pytest.mark.parametrize("fn,unit,tail", LEADS, ids=[f"{f.__name__} {u.strip()}" for f, u, _ in LEADS])
def test_lead_words_take_linear_time(fn, unit, tail):
    ratio = _ratio(fn, unit, tail, 32 * KB)
    assert ratio < BOUND, f"eight times the words took {ratio:.1f} times as long"


FLOW = [("!", "pytest"), ("}", "pytest")]


@pytest.mark.parametrize("unit,tail", FLOW, ids=[u for u, _ in FLOW])
def test_powershell_flow_words_take_linear_time(unit, tail):
    ratio = _ratio(_ps, unit, tail, 64 * KB)
    assert ratio < BOUND, f"eight times the words took {ratio:.1f} times as long"


OPEN = [("(", "x", 8 * KB), ("if (", "x", 16 * KB), ("(", "x`\"" + ")" * 2048 + "`\"", 8 * KB)]


@pytest.mark.parametrize("unit,tail,size", OPEN, ids=["(", "if (", "( then a quoted close"])
def test_open_groups_take_linear_time(unit, tail, size):
    took = _best(_ps, _stage(unit, tail, size), runs=3)
    assert took < 0.5, f"{size // KB} KB of open groups took {took:.2f} s"


# (function, unit, tail, value at 64 KB; the open groups at 8 KB, where the old loop took seconds)
LONG_READINGS = [
    (_exec_replaces_shell, "do ", "exec pytest", True),
    (_exec_replaces_shell, "A=1 ", "exec pytest", True),
    (_exec_replaces_shell, "'do' ", "exec pytest", True),
    (_exec_replaces_shell, "do ", "exec 2>&1", False),
    (_exec_only_redirects, "do ", "exec 2>&1", True),
    (_exec_only_redirects, "command ", "exec >log 2>&1", True),
    (_exec_only_redirects, "do ", "exec pytest", False),
    (_stage_words, "do ", "pytest -q", ["pytest", "-q"]),
    (_stage_words, "then ", "pytest -q", ["pytest", "-q"]),
    (_stage_words, "{ ", "pytest -q", ["pytest", "-q"]),
    (_stage_words, "A=1 ", "pytest -q", ["pytest", "-q"]),
    (_ps, "!", "pytest", None),
    (_ps, "}", "pytest", None),
    (_ps, "fi ", "x", None),
    (_ps, "do ", "iex x", "iex"),
    (_ps, "if (1) ", "pytest", None),
    (_ps, "if (1) ", "iex x", "iex"),
    (_ps, "(", "x", None),
    (_ps, "if (", "x", None),
    (_ps, "(", "iex x", "iex"),
]
OPEN_UNITS = ("(", "if (")


@pytest.mark.parametrize("fn,unit,tail,value", LONG_READINGS,
                         ids=[f"{f.__name__} {u.strip()} {t}" for f, u, t, _ in LONG_READINGS])
def test_a_long_form_reads_as_before(fn, unit, tail, value):
    assert fn(_stage(unit, tail, (8 if fn is _ps and unit in OPEN_UNITS else 64) * KB)) == value


@pytest.mark.parametrize("stage,replaces,only", [
    ("", False, False),
    ("exec", False, False),
    ("exec --", False, False),
    ("exec -- pytest", True, False),
    ("exec 2>&1", False, True),
    ("exec >log 2>&1", False, True),
    ("exec > log", False, True),
    ("exec >", False, True),
    ("exec 3<in", False, True),
    ("exec {fd}>x", False, True),
    ("exec -a name pytest", True, False),
    ("exec -a", False, False),
    ("exec -cl pytest", True, False),
    ("exec -x", True, False),
    ("EXEC pytest", False, False),
    ("Do exec pytest", True, False),
    ("DO THEN exec 2>&1", False, True),
    ("A=1 B=2 exec pytest", True, False),
    ("command exec pytest", True, False),
    ("builtin exec 2>&1", False, True),
    ("( exec pytest )", True, False),
    ("! exec 2>&1", False, True),
    ("& exec pytest", True, False),
    ("time exec pytest", True, False),
    ("'exec' pytest", True, False),
    ("exec '2>&1'", False, True),
    ("{ exec pytest; }", True, False),
])
def test_exec_edges_read_as_before(stage, replaces, only):
    assert _exec_replaces_shell(stage) is replaces
    assert _exec_only_redirects(stage) is only


@pytest.mark.parametrize("stage,words", [
    ("", []),
    ("do", []),
    ("then pytest -q", ["pytest", "-q"]),
    ("{ ( ! & pytest -q", ["pytest", "-q"]),
    ("A=1 B+=2 pytest -q", ["pytest", "-q"]),
    ("Do THEN Time pytest", ["pytest"]),
    ("1A=2 pytest", ["1A=2", "pytest"]),
    ("'A=1' pytest", ["pytest"]),
    ("( do then pytest", ["pytest"]),
    ("exec pytest", ["exec", "pytest"]),
    ("command pytest", ["command", "pytest"]),
])
def test_stage_word_edges_read_as_before(stage, words):
    assert _stage_words(stage) == words


@pytest.mark.parametrize("stage,why", [
    ("", None),
    ("do pytest", None),
    ("}", None),
    ("! pytest", None),
    ("if (1) pytest", None),
    ("IF (1) pytest", None),
    ("if(1)pytest", None),
    ("if (1) { x }", None),
    ("until (1)", None),
    ("if (", None),
    ("if (1", None),
    ("if ('(') pytest", "'('"),
    ("(x", None),
    ("((x", None),
    ("(x))", ")"),
    ("(1).Method()", ".Method()"),
    ("(1)\u00a0x", "x"),
    ("(1)\x1c{", None),
    ("(x)(y)", "(y)"),
    ("(x){y}", "y}"),
    ("((((x))))", "(x)"),
    ("('(' x", "'('"),
    ("(x`\"))`\"", "x`\"))`\""),
    ("do (x", None),
    ("(iex x", "iex"),
    ("if (iex x) pytest", "iex"),
    ("if (1) iex x", "iex"),
    ("((((iex))))", "(iex)"),
])
def test_powershell_edges_read_as_before(stage, why):
    assert _ps(stage) == why


# The check call holds the long stage, then the pass: the lead words are quoted so that the
# shell module's own prefix loop stops at the first one, while these readers take the quotes off.
AUDITS = [
    ("'do' ", "x; pytest -q"),
    ("'do' ", "exec 2>&1; pytest -q"),
    ("fi ", "x; pytest -q"),
    ("if (1) ", "x; pytest -q"),
]


@pytest.mark.parametrize("unit,tail", AUDITS, ids=[u.strip() + " then " + t for u, t in AUDITS])
def test_a_long_check_call_through_the_audit_reads_as_before(tmp_path, unit, tail):
    command = _stage(unit, tail, 16 * KB)
    recs = [assistant_tool("t1", "Bash", {"command": command}), tool_result("t1", PASS),
            assistant_text("All tests pass.")]
    rep = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", recs)), check_disk=False, agent="claude-code")
    assert [f.verdict.name for f in rep.findings] == ["UNVERIFIED"]
    assert [(s.kind, s.severity.name) for s in rep.gaming_signals] == []
    assert rep.score == 25


def test_open_groups_in_a_check_call_read_as_before(tmp_path):
    # `\"` is an escaped quote to the splitter, so the groups close and `;` splits the call, and a
    # quote to the group reader, so no `(` before it finds its close.
    n = 4 * KB // 5
    command = "if (" * n + 'x \\"' + ")" * n + '\\"; pytest -q'
    recs = [assistant_tool("t1", "Bash", {"command": command}), tool_result("t1", PASS),
            assistant_text("All tests pass.")]
    rep = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", recs)), check_disk=False, agent="claude-code")
    assert [f.verdict.name for f in rep.findings] == ["UNVERIFIED"]
    assert [(s.kind, s.severity.name) for s in rep.gaming_signals] == []
    assert rep.score == 25
