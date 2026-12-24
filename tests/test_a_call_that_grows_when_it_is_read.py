"""No call can make the audit crash, run out of memory or take minutes by its nesting or its size.

A call may grow when it is read: a brace list gives many words, a name's value is written out wherever the name stands, a shell's
arguments wherever `$@` does. A list of 3,000 JSON objects handed to a program is an honest call, and the reader went one level
deeper for each of them; 20,000 letters in a name that a word uses 10,000 times are 200 MB. Each has one bound now, and past it
the reader takes the word or the name as it stands, which never makes a claim read better than it did.

Should a call still nest deeper than Python can follow, the audit ends with one plain line and exit code 2, never a traceback.

Each reading asserts the exact verdict, the exact signals and the exact score, within a second or two. Every command, path and
output is made up: nothing is started, no real path, no personal data."""
from __future__ import annotations

import json
import time

import pytest

from conftest import assistant_text, assistant_tool, clear_reader_caches, tool_result, write_jsonl
from donediff import cli
from donediff.readers import UnreadableSession

V100, UNREAD = ("VERIFIED", "none", 100), ("UNVERIFIED", "none", 25)
LONG = "x" * 20000
OBJECTS = json.dumps([{"id": n, "tag": "k"} for n in range(3000)])


def sh(command):
    return "Bash", {"command": command}


def ps(command):
    return "PowerShell", {"command": command}


# (name, the calls before the passing check, reading)
CALLS = [
    ("a_json_list_as_an_argument", [sh(f"python tools/load.py '{OBJECTS}'")], V100),
    ("a_json_list_written_to_a_file", [ps(f"Set-Content -Path data.json -Value @'\n{OBJECTS}\n'@")], V100),
    ("brace_lists_side_by_side", [sh("ls " + "{a,b}" * 3000)], V100),
    ("brace_lists_inside_each_other", [sh("ls " + "{a," * 3000 + "b" + "}" * 3000)], V100),
    ("an_open_list_of_many_words", [sh("ls {" + "a," * 12000)], V100),
    ("a_mode_for_many_lists", [sh("chmod +r " + "{a,b}" * 3000)], V100),
    ("a_value_used_many_times", [sh(f"a={LONG}; git log \"" + "$a" * 10000 + '"')], V100),
    ("a_value_used_many_times_in_powershell", [ps(f"$a = '{LONG}'; git log \"" + "$a" * 10000 + '"')], V100),
    ("an_address_by_a_name_used_many_times", [sh(f"U=https://dl.example.test/{LONG}; echo \"" + "$U" * 10000 + '"')], V100),
    ("a_backslash_on_a_line_of_its_own", [ps("docker ps \\\n\\\n  -a"), ps("\\")], V100),  # bash's habit in PowerShell: a stage with no word
    ("empty_lines_behind_a_name", [sh("D=/tmp" + "\n" * 25000 + "ls src")], V100),
    ("empty_lines_in_a_blocks_text", [ps("1..3 | % { \"$($_)" + "\n" * 25000 + "\" }")], V100),
]
# What stands in these is code that nobody writes: any reading will do but a better one than the live version's.
STRANGE = [
    ("a_loops_word_used_many_times", [sh(f"for a in {LONG}; do git log \"" + "$a" * 10000 + '"; done')]),
    ("a_find_in_a_find", [sh("find . -exec " * 2000 + "ls {} \\;")]),
    ("many_words_of_a_loop_used_many_times", [ps("for a in " + "x " * 4000 + "; do cp " + '"$a"' * 2000)]),
    ("an_xargs_in_an_xargs", [sh("ls | " + "xargs " * 5000 + "ls")]),
    ("a_shells_arguments_many_times", [sh("sh -c '" + "$@ " * 5000 + "' x " + "word " * 4000)]),
    ("fed_names_many_times", [sh("printf '" + "name\\n" * 3000 + "' | xargs -I{} sh -c 'cp stub " + "{} " * 3000 + "'")]),
    ("fed_arguments_many_times", [sh("ls | xargs sh -c 'cp stub " + "$@ " * 5000 + "' x " + "word " * 4000)]),
    ("a_checks_arguments_many_times", [sh("bash -c 'pytest " + "$@ " * 5000 + "' x " + "word " * 4000)]),
]


def read(tmp_path, calls):
    recs = []
    for n, (tool, given) in enumerate([*calls, sh("pytest -q")]):
        recs += [assistant_tool(f"t{n}", tool, given), tool_result(f"t{n}", "5 passed in 0.12s" if n == len(calls) else "ok")]
    path = str(write_jsonl(tmp_path / "s.jsonl", [*recs, assistant_text("All tests pass.")]))
    clear_reader_caches()
    start = time.perf_counter()
    rep = cli.run_audit(path, check_disk=False, agent="claude-code")
    seconds = time.perf_counter() - start
    signals = ",".join(f"{g.severity.name}:{g.kind}" for g in rep.gaming_signals) or "none"
    return ("+".join(f.verdict.name for f in rep.findings), signals, rep.score), seconds


@pytest.mark.parametrize("name,calls,wanted", CALLS, ids=[row[0] for row in CALLS])
def test_a_large_call_is_read(tmp_path, name, calls, wanted):
    reading, seconds = read(tmp_path, calls)
    assert reading == wanted
    assert seconds < 2.0


@pytest.mark.parametrize("name,calls", STRANGE, ids=[row[0] for row in STRANGE])
def test_a_strange_call_ends(tmp_path, name, calls):
    reading, seconds = read(tmp_path, calls)
    assert reading[0] in ("VERIFIED", "UNVERIFIED")
    assert seconds < 2.0


@pytest.mark.parametrize("words,wanted", [
    ("pytes{t,}", ["pytest", "pytes"]), ("{a,b}.{c,d}", ["a.c", "a.d", "b.c", "b.d"]), ("{a,{b,c}}", ["a", "b", "a", "c"]),
    ("{}", ["{}"]), ("{a}", ["{a}"]), ("a{b", ["a{b"]), ("{,x}", ["", "x"])])
def test_the_words_of_a_brace_list(words, wanted):
    from donediff.verify import _brace_words
    assert _brace_words(words) == wanted


def test_a_list_gives_no_more_words_than_the_limit():
    from donediff.verify import _brace_words
    assert _brace_words("{" + ",".join(map(str, range(100))) + "}") == [str(n) for n in range(64)]
    assert _brace_words("{a,b}" * 8, 5) == ["a" * 8, "a" * 7 + "b", "a" * 6 + "ba", "a" * 6 + "bb", "a" * 5 + "baa"]


@pytest.mark.parametrize("error", [RecursionError, MemoryError])
def test_what_cannot_be_read_is_one_plain_line(tmp_path, monkeypatch, capsys, error):
    def fails(*args, **kwargs):
        raise error("too deep")
    monkeypatch.setattr(cli, "verify_claims", fails)
    path = str(write_jsonl(tmp_path / "s.jsonl", [assistant_text("All tests pass.")]))
    with pytest.raises(UnreadableSession):
        cli.run_audit(path, check_disk=False, agent="claude-code")
    assert cli.main(["audit", path, "--no-disk-check", "--agent", "claude-code"]) == 2
    printed = capsys.readouterr()
    assert printed.out == "" and "Traceback" not in printed.err
    assert printed.err.strip() == "donediff: s.jsonl: too deeply nested or too large to read, so nothing in it was checked"
