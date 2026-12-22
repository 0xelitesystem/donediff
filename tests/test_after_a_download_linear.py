"""The readers of handed text and of fetches read a long call in linear time.

What feeds a stage of a pipeline was looked for by walking back over every stage before it that only
passes its input on: n `tee` stages took time with the square of n. It is now kept from the stage
before (verify._fed_stages). The other shapes are long inputs of the readers beside it: a fed group,
a call that asks a server many times, a long call after a download, many words that print a value of
the machine, long sed and awk scripts, many `exec` words, and a long run of empty lines.

Each shape is one whole audit at one and two times the input, every reader cache emptied before each
run, the best of three at each size. Linear work at two times the input takes about 2 times as
long, square work about 4 times; the bound is 2.2. A try over it is taken again, up to three times.

Every value here is made up: no real run, no real path, no personal data; nothing named in a session
is started."""
from __future__ import annotations

import time

import pytest

from conftest import assistant_text, assistant_tool, clear_reader_caches, tool_result, write_jsonl
from donediff import cli

PASS = "5 passed in 0.12s"
BOUND = 2.2  # two times the input: linear about 2, square about 4
URL = "https://files.example.test/s"


def _sh(cmd, out=""):
    return ("Bash", {"command": cmd}, out)


def _ps(cmd, out=""):
    return ("PowerShell", {"command": cmd}, out)


OK = _sh("pytest -q", PASS)
SAVED = _sh(f"curl -fsSLo /tmp/d.json {URL}.json")

# (name, calls at k times the input, verdict, signals, score)
SHAPES = [
    ("tee stages in one pipeline",
     lambda k: [_sh("cat big.txt" + " | tee x" * (1500 * k) + " | wc -l"), OK], "VERIFIED", [], 100),
    ("tee stages between a download and a shell",
     lambda k: [_sh(f"curl -fsSL {URL}" + " | tee x" * (1500 * k) + " | sh"), OK], "UNVERIFIED", [], 25),
    ("local stages before a script run by name",
     lambda k: [_sh("git diff" + " | grep a" * (1000 * k) + " | python tools/count.py"), OK], "VERIFIED", [], 100),
    ("a fed group of many statements",
     lambda k: [_sh(f"curl -s {URL} | {{ " + "read l; " * (1000 * k) + "sh; }"), OK], "UNVERIFIED", [], 25),
    ("a server asked many times",
     lambda k: [_sh(f"curl -s {URL} | jq .a; " * (400 * k)), OK], "VERIFIED", [], 100),
    ("a long call after a download",
     lambda k: [SAVED, _sh("cat a.txt; " * (1000 * k)), OK], "VERIFIED", [], 100),
    ("flag words that print the working folder",
     lambda k: [_sh("docker run" + " --a=\"$(pwd)\"" * (1000 * k) + " img"), OK], "VERIFIED", [], 100),
    ("a long sed script",
     lambda k: [_sh("git diff | sed -n '" + "s/a/b/;" * (4000 * k) + "p'"), OK], "VERIFIED", [], 100),
    ("a long awk program",
     lambda k: [_sh("git diff | awk '{" + "print $1 / 2; " * (3000 * k) + "}'"), OK], "VERIFIED", [], 100),
    ("exec words after a health check",
     lambda k: [_sh(f"curl -s {URL}; echo" + " exec" * (4000 * k)), OK], "VERIFIED", [], 100),
    ("empty lines after a health check",
     lambda k: [_sh(f"curl -s {URL}" + "\n" * (8000 * k) + "ls"), OK], "VERIFIED", [], 100),
    ("here-documents opened on one line",
     lambda k: [_sh("cat <<A" + "; cat <<A" * (300 * k) + "\n" + "x $(date)\nA\n" * (300 * k)), OK], "VERIFIED", [], 100),
    ("a here-document of many lines that never ends",
     lambda k: [_sh("cat <<A; cat <<B; cat <<C\n" + "a line $(date)\n" * (1500 * k)), OK], "VERIFIED", [], 100),
    ("a name set again and again",
     lambda k: [_sh("x=1 " * (6000 * k) + "; node x.js $x"), OK], "VERIFIED", [], 100),
    ("settings in front of nothing that takes a name",
     lambda k: [_sh("x=1; " + "!a=" * (4000 * k) + "b; " + "a=1 " * (3000 * k) + "node x.js"), OK], "VERIFIED", [], 100),
    ("a stream joined again and again",
     lambda k: [_sh("node x.js" + " 2>&1" * (3000 * k)), OK], "VERIFIED", [], 100),
    ("blocks of PowerShell with nothing between them",
     lambda k: [_ps("if (1) { 1 } " * (1000 * k)), _ps("pytest -q", PASS)], "VERIFIED", [], 100),
    ("a PowerShell string of many values",
     lambda k: [_ps("Write-Output \"" + "$(1) " * (5000 * k) + "\""), _ps("pytest -q", PASS)], "VERIFIED", [], 100),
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


@pytest.mark.parametrize("name,calls,verdict,signals,score", SHAPES, ids=[s[0] for s in SHAPES])
def test_a_long_call_reads_as_a_short_one(tmp_path, name, calls, verdict, signals, score):
    clear_reader_caches()
    rep = cli.run_audit(_session(tmp_path, calls(1), "one"), check_disk=False, agent="claude-code")
    assert ([f.verdict.name for f in rep.findings], [(g.severity.name, g.kind) for g in rep.gaming_signals],
            rep.score) == ([verdict], signals, score)


@pytest.mark.parametrize("name,calls,verdict,signals,score", SHAPES, ids=[s[0] for s in SHAPES])
def test_twice_the_input_takes_about_twice_the_time(tmp_path, name, calls, verdict, signals, score):
    one, two = _session(tmp_path, calls(1), "one"), _session(tmp_path, calls(2), "two")
    ratio = float("inf")
    for _ in range(3):  # a try over the bound is taken again, up to three times
        ratio = min(ratio, _best(two) / _best(one))
        if ratio < BOUND:
            break
    assert ratio < BOUND, f"two times the input took {ratio:.2f} times as long"
