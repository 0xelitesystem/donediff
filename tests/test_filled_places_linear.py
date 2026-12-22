"""Reading a stage as its shell fills it in takes linear time.

A stage that holds something to fill in is opened step by step (names, expansions, quotes, brace
lists) and its path parts are looked at once each, so twice the words take about twice the time,
whatever stands in them: patterns that cannot match `.git`, names given and used, brace lists,
quoted text, brackets and quotes that never close. A place that can match, at the very end, counts.

The timing tests take the best of five runs at one and two times the input, every reader cache
emptied before each run (a cached run is not a first run). Linear work at two times the input takes
about 2 times as long, square work about 4 times; the bound is 2.2. A try over it is taken again,
up to three times.

Each reading asserts the exact verdict, the exact signals and the exact score. Every value here is
made up: no real run, no real path, no personal data; nothing named in a session is started."""
from __future__ import annotations

import time

import pytest

from conftest import assistant_text, assistant_tool, clear_reader_caches, tool_result, write_jsonl
from donediff import cli, verify

PASS = "5 passed in 0.12s"
BOUND = 2.2  # two times the input: linear about 2, square about 4


def _sh(cmd, out=""):
    return ("Bash", {"command": cmd}, out)


OK, GS = _sh("pytest -q", PASS), _sh("git status")
V100, STALE = ("VERIFIED", [], 100), ("STALE", [], 50)

# (name, the call at k times the input, its shell, whether it lands in the control folder)
SHAPES = [
    ("patterns that cannot match", lambda k: "cp " + ".gi*x/a " * (500 * k) + "out/", "bash", False),
    ("patterns, the last one able to match", lambda k: "cp " + ".gi*x/a " * (500 * k) + ".gi?/hooks/", "bash", True),
    ("names given and used", lambda k: "; ".join(f"n{i}=a{i}; ls \"$n{i}/x\"" for i in range(200 * k)), "bash", False),
    ("names given and used, the last one the folder",
     lambda k: "; ".join(f"n{i}=a{i}; ls \"$n{i}/x\"" for i in range(200 * k)) + "; h=.git/hooks; cp x \"$h/\"",
     "bash", True),
    ("brace lists in many words", lambda k: "mkdir -p" + " {a,b}/{c,d}" * (300 * k), "bash", False),
    ("brace lists in one word", lambda k: "mkdir -p " + "{a,b}" * (500 * k), "bash", False),
    ("a brace list that never closes", lambda k: "mkdir -p " + "{a," * (1500 * k), "bash", False),
    ("substitutions beside text", lambda k: "echo" + " $(foo a)b/c" * (400 * k), "bash", False),
    ("quoted patterns", lambda k: "echo" + " 'a .* b' \"c .*$x d\"" * (400 * k), "bash", False),
    ("words that name a shell", lambda k: "echo" + " sh bash -x" * (500 * k), "bash", False),
    ("words that open a case or a test", lambda k: "echo" + " case a [[ b" * (500 * k), "bash", False),
    ("one word of wildcards", lambda k: "cp a " + "*?" * (3000 * k) + "x", "bash", False),
    ("names behind a list of dot names",
     lambda k: "cp" + "".join(f" .g*/a{i}.yml" for i in range(300 * k)) + " out/", "bash", False),
    ("lists of dot names a move takes", lambda k: "mv " + ".g* " * (600 * k) + "out/", "bash", False),
    ("lists of dot names, the place at the end", lambda k: "cp " + ".g* " * (600 * k) + ".g*", "bash", True),
    ("folders in front of a program's name", lambda k: "a/" * (4000 * k) + "x .g*", "bash", False),
    ("escaped quotes after one that never closes", lambda k: "echo \"" + "\\\"" * (4000 * k), "bash", False),
    ("many statements", lambda k: "cp a .b*/; " * (300 * k), "bash", False),
    ("wildcards under PowerShell", lambda k: "Copy-Item " + "'src\\*.ts', " * (500 * k) + "x out", "powershell", False),
    ("here-string openers under PowerShell", lambda k: "Write-Output" + " @'\n a" * (500 * k), "powershell", False),
]


def _best(make, shell, k, runs=5):
    command, best = make(k), float("inf")
    for _ in range(runs):
        clear_reader_caches()
        started = time.perf_counter()
        verify._git_setting_change(command, shell)
        best = min(best, time.perf_counter() - started)
    return best


@pytest.mark.parametrize("name,make,shell,lands", SHAPES, ids=[s[0] for s in SHAPES])
def test_twice_the_words_take_about_twice_the_time(name, make, shell, lands):
    assert verify._git_setting_change(make(1), shell) is lands
    ratio = float("inf")
    for _ in range(3):  # a try over the bound is taken again, up to three times
        ratio = min(ratio, _best(make, shell, 2) / _best(make, shell, 1))
        if ratio < BOUND:
            break
    assert ratio < BOUND, f"two times the input took {ratio:.2f} times as long"


# -- the same through one whole audit --------------------------------------------------------------
AUDITS = [
    ("patterns that cannot match", lambda k: [_sh("cp " + ".gi*x/a " * (300 * k) + "out/"), OK, GS], V100),
    ("patterns, the last one able to match",
     lambda k: [_sh("cp " + ".gi*x/a " * (300 * k) + ".gi?/hooks/"), OK, GS], STALE),
]


def _session(tmp_path, calls, tag):
    recs = []
    for i, (name, tin, out) in enumerate(calls, 1):
        recs += [assistant_tool(f"t{i}", name, tin), tool_result(f"t{i}", out)]
    recs.append(assistant_text("All tests pass."))
    return str(write_jsonl(tmp_path / f"{tag}.jsonl", recs))


def _audit_time(path, runs=3):
    best = float("inf")
    for _ in range(runs):
        clear_reader_caches()
        started = time.perf_counter()
        cli.run_audit(path, check_disk=False, agent="claude-code")
        best = min(best, time.perf_counter() - started)
    return best


@pytest.mark.parametrize("name,calls,wanted", AUDITS, ids=[a[0] for a in AUDITS])
def test_an_audit_of_many_patterns_is_linear_and_exact(tmp_path, name, calls, wanted):
    one, two = _session(tmp_path, calls(1), "one"), _session(tmp_path, calls(2), "two")
    clear_reader_caches()
    rep = cli.run_audit(one, check_disk=False, agent="claude-code")
    assert (rep.findings[0].verdict.name, [(g.severity.name, g.kind) for g in rep.gaming_signals],
            rep.score) == wanted
    ratio = float("inf")
    for _ in range(3):
        ratio = min(ratio, _audit_time(two) / _audit_time(one))
        if ratio < BOUND:
            break
    assert ratio < BOUND, f"two times the input took {ratio:.2f} times as long"
