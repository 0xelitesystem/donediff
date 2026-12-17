"""The word-list loops in shell.py take linear time on a long stage.

normalize_stage cut its word list once per git -C or -c pair, _drop_prefixes once per prefix
(sudo, an assignment, timeout and its duration, a runner pair such as `uv run`) and wrapper_inner
once per prefix or launcher (timeout, stdbuf, xargs) before a shell, so the time grew with the
square of a long run of them: 64 KB of `-C . ` pairs took about 0.25 s per call, and 5 s for the
audit of a session holding that call. Each loop now walks an index over the words and cuts the
list once, at the end; every function returns what it returned before, for every input.

The timing tests take the best of five runs at 32 KB and at 256 KB, the two sizes run in turn:
eight times the words take about 8 times as long when the work is linear, about 23 times at power
1.5 and about 64 times when it grows with the square. The bound, 13 (round 25: it was 8 at four
times apart, which power 1.5 passed), leaves room for the load of other runs on the same machine;
a try over it is taken again, up to three times, and work that grows faster fails each one.

Every value here is made up: no real run, no real path, no personal data."""
from __future__ import annotations

import time
import timeit

import pytest

from conftest import assistant_text, assistant_tool, clear_reader_caches, tool_result, write_jsonl
from donediff import cli
from donediff.shell import normalize_stage, program, wrapper_inner

PASS = "5 passed in 0.12s"
KB = 1024
BOUND = 13  # eight times the input: linear about 8, power 1.5 about 23, square about 64
BASH_C = 'bash -c "pytest -q"'
ITSELF = "the stage itself"  # normalize_stage keeps every word when the program is no prefix


def _stage(lead, unit, tail, size):
    return lead + unit * (size // len(unit)) + tail


def _ratio(fn, lead, unit, tail, small=32 * KB, runs=5, tries=3):
    """The best time at eight times `small` over the best time at `small` (about 8 when linear,
    about 64 when square); a try over BOUND is taken again, up to `tries` times, and the smallest
    is returned. timeit turns the garbage collector off while it times."""
    a, b = _stage(lead, unit, tail, small), _stage(lead, unit, tail, 8 * small)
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


def _launched(stage):
    return wrapper_inner(stage, launchers=True)


def _ids(forms):
    return [unit.strip() + (" then a shell" if tail == BASH_C else "") for _, unit, tail in forms]


GIT_PAIRS = [("git ", "-C . ", "diff"), ("git ", "-c a=b ", "diff")]
PREFIXES = [("", "sudo ", "pytest -q"), ("", "A=1 ", "pytest -q"), ("", "timeout 5 ", "pytest -q"),
            ("", "uv run ", "pytest -q")]
LAUNCHED = [("", "xargs ", BASH_C), ("", "stdbuf -o0 ", BASH_C), ("", "timeout 5 ", BASH_C),
            ("", "sudo ", BASH_C), ("", "A=1 ", BASH_C)]


@pytest.mark.parametrize("lead,unit,tail", GIT_PAIRS, ids=_ids(GIT_PAIRS))
def test_git_option_pairs_take_linear_time(lead, unit, tail):
    ratio = _ratio(normalize_stage, lead, unit, tail)
    assert ratio < BOUND, f"eight times the words took {ratio:.1f} times as long"


@pytest.mark.parametrize("lead,unit,tail", PREFIXES, ids=_ids(PREFIXES))
def test_prefix_words_take_linear_time(lead, unit, tail):
    ratio = _ratio(normalize_stage, lead, unit, tail)
    assert ratio < BOUND, f"eight times the words took {ratio:.1f} times as long"


@pytest.mark.parametrize("lead,unit,tail", LAUNCHED, ids=_ids(LAUNCHED))
def test_launchers_before_a_shell_take_linear_time(lead, unit, tail):
    ratio = _ratio(_launched, lead, unit, tail)
    assert ratio < BOUND, f"eight times the words took {ratio:.1f} times as long"


# (form, normalize_stage, program, wrapper_inner, wrapper_inner with launchers) at 64 KB.
LONG_READINGS = [
    (GIT_PAIRS[0], "git diff", "git", None, None),
    (GIT_PAIRS[1], "git diff", "git", None, None),
    (PREFIXES[0], "pytest -q", "pytest", None, None),
    (PREFIXES[1], "pytest -q", "pytest", None, None),
    (PREFIXES[2], "pytest -q", "pytest", None, None),
    (PREFIXES[3], "pytest -q", "pytest", None, None),
    (LAUNCHED[0], ITSELF, "xargs", None, "pytest -q"),
    (LAUNCHED[1], ITSELF, "stdbuf", None, "pytest -q"),
    (LAUNCHED[2], "pytest -q", "pytest", None, "pytest -q"),
    (LAUNCHED[3], "pytest -q", "pytest", "pytest -q", "pytest -q"),
    (LAUNCHED[4], "pytest -q", "pytest", "pytest -q", "pytest -q"),
]


@pytest.mark.parametrize("form,norm,prog,plain,launched", LONG_READINGS,
                         ids=_ids([r[0] for r in LONG_READINGS]))
def test_a_long_form_reads_as_before(form, norm, prog, plain, launched):
    stage = _stage(*form, 64 * KB)
    assert normalize_stage(stage) == (stage if norm == ITSELF else norm)
    assert program(stage) == prog
    assert wrapper_inner(stage) == plain
    assert wrapper_inner(stage, launchers=True) == launched


@pytest.mark.parametrize("stage,norm,prog,plain,launched", [
    ("", "", "", None, None),
    ("--", "--", "--", None, None),
    ("timeout", "timeout", "timeout", None, None),
    ("timeout --", "", "", None, None),
    ("timeout -s", "", "", None, None),
    ("timeout -s KILL 5 pytest -q", "pytest -q", "pytest", None, None),
    ("uv", "uv", "uv", None, None),
    ("uv pytest", "uv pytest", "uv", None, None),
    ("uv RUN pytest", "uv RUN pytest", "uv", None, None),
    ("git -C", "git -C", "git", None, None),
    ("git -C . -C", "git -C", "git", None, None),
    ("git -c a=b -C . diff", "git diff", "git", None, None),
    ("SUDO Timeout 5 UV run Git -C . Diff", "git Diff", "git", None, None),
    ("TIMEOUT 5 bash -c 'pytest -q'", "pytest -q", "pytest", None, "pytest -q"),
    ("xargs -n 1 stdbuf -oL timeout -- 5 sh -c 'pytest -q'", ITSELF, "xargs", None, "pytest -q"),
    ("xargs --", "xargs --", "xargs", None, None),
    ("stdbuf -o", "stdbuf -o", "stdbuf", None, None),
])
def test_a_short_edge_reads_as_before(stage, norm, prog, plain, launched):
    assert normalize_stage(stage) == (stage if norm == ITSELF else norm)
    assert program(stage) == prog
    assert wrapper_inner(stage) == plain
    assert wrapper_inner(stage, launchers=True) == launched


def test_long_git_option_pairs_through_the_audit_read_as_before_and_stay_fast(tmp_path):
    # The long call sets a key that starts a program, a pass follows, then git diff runs:
    # the pass reads STALE with no signal (score 50), as it did before.
    calls = [("git " + "-C . " * (64 * KB // 5) + "config core.pager x", ""), ("pytest -q", PASS),
             ("git diff", "")]
    recs = []
    for i, (cmd, out) in enumerate(calls, 1):
        recs += [assistant_tool(f"t{i}", "Bash", {"command": cmd}), tool_result(f"t{i}", out)]
    recs.append(assistant_text("All tests pass."))
    start = time.perf_counter()
    rep = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", recs)), check_disk=False, agent="claude-code")
    took = time.perf_counter() - start
    assert [f.verdict.name for f in rep.findings] == ["STALE"]
    assert [(s.kind, s.severity.name) for s in rep.gaming_signals] == []
    assert rep.score == 50
    assert took < 2.5, f"the audit took {took:.1f} s"
