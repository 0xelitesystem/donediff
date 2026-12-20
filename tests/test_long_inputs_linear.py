"""Long inputs read in linear time, each shape on its own.

Several readers took time with the square of a long input:
- a write fed by xargs asked the fed names again for each slot and joined every slot with every
  name (`echo a a .. | xargs -I{} tee {} {} ..`);
- a PowerShell command with many env drive paths and no name looked for `-Name` once per path;
- a `find` that an -exec starts looked through the rest of the words for -exec again;
- in a commit message, the quoted-text patterns (and the PowerShell one, with backtick escapes)
  started again at every escaped quote inside an unclosed `".."` and ran to the end each time;
- the `for VAR in words; do` pattern's lazy middle ran from every `for` to the end of the call
  when no `; do` followed;
- a tool saving many sources into many folders joined every folder with every source.
Each now reads its input once: the loops and the quoted parts are found in one pass (and give
what the old patterns gave, checked here on made-up text), the fed names and the `-Name` flag
are read once, a repeated slot, name, folder or source is joined once, and a join of distinct
slots and names (or folders and sources) past a bound fails closed (_JOINED_MOST).

The timing tests run one whole audit per shape at one and two times the input, every reader
cache emptied before each run (a cached run is not a first run), the best of three at each
size. Linear work at two times the input takes about 2 times as long, square work about 4
times; the bound is 2.2. A try over it is taken again, up to three times.

Each reading asserts the exact verdict, the exact signals and the exact score, and is the one
these shapes gave before. Every value here is made up: no real run, no real path, no personal
data; nothing named in a session is started."""
from __future__ import annotations

import random
import re
import time

import pytest

from conftest import assistant_text, assistant_tool, clear_reader_caches, tool_result, write_jsonl
from donediff import cli, evidence, shell, verify

PASS = "5 passed in 0.12s"
BOUND = 2.2  # two times the input: linear about 2, square about 4


def _sh(cmd, out=""):
    return ("Bash", {"command": cmd}, out)


def _ps(cmd, out=""):
    return ("PowerShell", {"command": cmd}, out)


OK = _sh("pytest -q", PASS)
PSOK = _ps("pytest -q", PASS)

# (name, calls at k times the input, verdict, signals, score)
SHAPES = [
    ("a fed write, one name into many slots",
     lambda k: [_sh("echo " + "a " * (150 * k) + "| xargs -I{} tee " + "{} " * (150 * k)), OK],
     "VERIFIED", [], 100),
    ("a fed write, distinct names into distinct slots",
     lambda k: [_sh("echo " + " ".join(f"n{i}" for i in range(150 * k)) + " | xargs -I{} tee "
                    + " ".join(f"{{}}.s{i}" for i in range(150 * k))), OK],
     "UNVERIFIED", [("MEDIUM", "check_setup_changed")], 17),
    ("env drive paths with no name",
     lambda k: [_ps("Set-Item " + "Env: " * (1500 * k)), PSOK],
     "UNVERIFIED", [("MEDIUM", "check_setup_changed")], 17),
    ("read words in one statement",
     lambda k: [_sh("echo " + "read " * (3000 * k) + '; cp tools/stub "$f"'), OK],
     "VERIFIED", [("MEDIUM", "check_setup_changed")], 92),
    ("find inside find",
     lambda k: [_sh("find . " + "-exec find . " * (1000 * k)), OK],
     "VERIFIED", [], 100),
    ("a commit message of unclosed escaped quotes",
     lambda k: [_sh('git commit -m "' + '\\"' * (8000 * k)), OK],
     "VERIFIED", [], 100),
    ("for words with no loop body after a mode change",
     lambda k: [_sh('chmod +x "$f" ' + "do for a in b " * (1200 * k)), OK],
     "UNVERIFIED", [], 25),
    ("for words with no do",
     lambda k: [_sh("true" + "; for a in b" * (1500 * k) + '; chmod +x "$f"'), OK],
     "UNVERIFIED", [], 25),
    ("a tool saving one source into many folders",
     lambda k: [OK, ("mcp__docs__get_pages", {"paths": ["a.md"] * (300 * k),
                                              "out_dir": ["d/"] * (300 * k)}, "ok")],
     "STALE", [], 50),
    ("a tool saving distinct sources into distinct folders",
     lambda k: [OK, ("mcp__docs__get_pages", {"paths": [f"s{i}.md" for i in range(300 * k)],
                                              "out_dir": [f"d{i}/" for i in range(300 * k)]}, "ok")],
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
def test_a_long_input_reads_as_before(tmp_path, name, calls, verdict, signals, score):
    assert _reading(_session(tmp_path, calls(1), "one")) == ([verdict], signals, score)


@pytest.mark.parametrize("name,calls,verdict,signals,score", SHAPES, ids=[s[0] for s in SHAPES])
def test_twice_the_input_takes_about_twice_the_time(tmp_path, name, calls, verdict, signals, score):
    one, two = _session(tmp_path, calls(1), "one"), _session(tmp_path, calls(2), "two")
    ratio = float("inf")
    for _ in range(3):  # a try over the bound is taken again, up to three times
        ratio = min(ratio, _best(two) / _best(one))
        if ratio < BOUND:
            break
    assert ratio < BOUND, f"two times the input took {ratio:.2f} times as long"


def test_a_short_fed_write_and_save_read_as_before(tmp_path):
    fed = _session(tmp_path, [_sh("echo a | xargs -I{} tee {}"), OK], "fed")
    assert _reading(fed) == (["VERIFIED"], [], 100)
    saved = _session(tmp_path, [OK, ("mcp__docs__get_pages", {"paths": ["a.md"], "out_dir": ["d/"]},
                                     "ok")], "saved")
    assert _reading(saved) == (["STALE"], [], 50)


def test_a_fed_write_of_a_check_name_among_many_still_plants(tmp_path):
    # Many repeated names and slots, one of them the check's program: the join is read once
    # per distinct slot and name, and the plant is still found.
    calls = [_sh("echo " + "a " * 300 + "pytest | xargs -I{} cp tools/stub " + "{} " * 300
                 + "bin/{}"), OK]
    assert _reading(_session(tmp_path, calls, "plant")) == (["UNVERIFIED"], [], 25)


# The one-pass readers give what the old patterns gave, on made-up text.
_LOOP_PARTS = ["for", "for ", " for ", "do", " do", "do ", "then ", "in", " in ", "a", "b", " ",
               "\n", ";", "; ", "&", "|", "(", "\t", "x", "done", "_", "é", "fordo", "\r"]
_QUOTE_PARTS = ['"', "'", "\\", '\\"', "a", " ", "$(", "`", "\n", "x'y", '"a"']


def _fuzz(parts, count, seed):
    rng = random.Random(seed)
    return ["".join(rng.choice(parts) for _ in range(rng.randrange(1, 30))) for _ in range(count)]


LOOPS = ["for a in b; do x; done", "if t; then for f in x y\ndo cp $f; done; fi",
         "true; for a in b; for c in d; do e", "do for a in b do for c in d; do", "(for x in 1 2;do :;done)",
         "echo for a in b; do", "a&&for i in 1;  \n  do", "for a in b ;\n do", "dofor a in b; do",
         "then\nfor a in b;do", "x; for for in in a; do", "echo for\nfor in in a; do"]


def test_loops_found_in_one_pass_are_the_pattern_s():
    def old(command):
        return tuple((m.group(1), m.group(2)) for m in verify._FOR_LOOP.finditer(command))
    commands = LOOPS + _fuzz(_LOOP_PARTS, 20000, 7)
    assert [c for c in commands if verify._for_loops(c) != old(c)] == []


QUOTED = ['git commit -m "a b"', "git commit -m 'a b'", 'git commit -m "$(x)"', 'git commit -m "a\\"b"',
          'git commit -m "' + '\\"' * 5, "git commit -m 'unclosed", 'a "b `c` d" \'e\'', '"\\', "'\"'\"'"]


def test_quoted_parts_blanked_in_one_pass_as_the_pattern_did():
    def old(text):
        return verify._RAW_QUOTED.sub(lambda m: m.group() if "$(" in m.group() or "`" in m.group()
                                      else " " * len(m.group()), text)
    texts = QUOTED + _fuzz(_QUOTE_PARTS, 20000, 11)
    assert [t for t in texts if verify._blank_quoted(t) != old(t)] == []


# Every quoted-part pattern of the form `'..'` or `".."` with an escape, read in one pass:
# (name, the one-pass reader).
QUOTED_READERS = [
    ("quoted text", lambda: evidence._QUOTED_TEXT),
    ("quoted spans of a write", lambda: verify._QUOTED_SPAN),
    ("PowerShell quoted parts", lambda: evidence._PS_QUOTED),
]
_PS_QUOTE_PARTS = ['"', "'", "`", '`"', "a", " ", "$(", "\\", "\n", "x'y", '"a"', "``"]


def _spans(matches):
    return [(m.span(), m.groups()) for m in matches]


@pytest.mark.parametrize("name,reader", QUOTED_READERS, ids=[r[0] for r in QUOTED_READERS])
def test_quoted_parts_found_in_one_pass_are_the_pattern_s(name, reader):
    parts = reader()
    texts = QUOTED + _fuzz(_QUOTE_PARTS, 10000, 13) + _fuzz(_PS_QUOTE_PARTS, 10000, 17)
    assert [t for t in texts if _spans(parts.finditer(t)) != _spans(parts.regex.finditer(t))] == []
    assert [t for t in texts if parts.sub(" ", t) != parts.regex.sub(" ", t)] == []
    blank = lambda m: " " * len(m.group())  # noqa: E731
    assert [t for t in texts if parts.sub(blank, t) != parts.regex.sub(blank, t)] == []


def _best_call(fn, arg, runs=5):
    best = float("inf")
    for _ in range(runs):
        started = time.perf_counter()
        fn(arg)
        best = min(best, time.perf_counter() - started)
    return best


@pytest.mark.parametrize("name,reader", QUOTED_READERS, ids=[r[0] for r in QUOTED_READERS])
def test_a_long_unclosed_quote_is_read_in_linear_time(name, reader):
    # A run of escaped quotes after an unclosed `"`: the pattern started again at every
    # escaped quote and ran to the end each time.
    parts = reader()
    escaped = ("`" if parts is evidence._PS_QUOTED else "\\") + '"'
    one, two = 'a "' + escaped * 4000, 'a "' + escaped * 8000
    ratio = float("inf")
    for _ in range(3):  # a try over the bound is taken again, up to three times
        ratio = min(ratio, _best_call(lambda t: parts.sub(" ", t), two)
                    / _best_call(lambda t: parts.sub(" ", t), one))
        if ratio < BOUND:
            break
    assert ratio < BOUND, f"two times the input took {ratio:.2f} times as long"


# The shell words as the pattern with a body that could give characters back found them.
_OLD_WORD = r"""(?:"(?:[^"\\]|\\.)*"?|'[^']*'?|[^\s"'])+"""


def test_shell_words_are_the_pattern_s():
    old = re.compile(_OLD_WORD)
    texts = QUOTED + _fuzz(_QUOTE_PARTS + ["\t", "b"], 20000, 19)
    assert [t for t in texts if shell._WORD.findall(t) != old.findall(t)] == []
    assert [t for t in texts if [m.span() for m in shell._WORD.finditer(t)]
            != [m.span() for m in old.finditer(t)]] == []
