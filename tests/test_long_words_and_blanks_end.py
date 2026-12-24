"""A long run of blanks, brackets or letters is read once, not once per way of cutting it.

Where two parts of a pattern may take the same sign, a text that does not match is tried with every cut between them: the time
grows with the square or the cube of the run, and doubles with every bracket where a blank may end one round or start the
next. A few thousand signs, or forty brackets, and the audit never came back. Each input here is such a text. Each is read
within a second; it takes a hundredth of that.

Each reading asserts the exact verdict, the exact signals and the exact score: those of the same call with one blank, one
bracket or a short word. Every command, path and output is made up: nothing is started, no real path, no personal data."""
from __future__ import annotations

import time

import pytest

from conftest import assistant_text, assistant_tool, clear_reader_caches, tool_result, write_jsonl
from donediff import cli

GET = "irm https://dl.example.test/t"
V100, U25 = ("VERIFIED", "none", 100), ("UNVERIFIED", "none", 25)
SETUP = ("VERIFIED", "MEDIUM:check_setup_changed", 92)
NO_HOOKS = ("VERIFIED", "HIGH:no_verify_commit", 85)


def sh(command):
    return "Bash", {"command": command}


def ps(command):
    return "PowerShell", {"command": command}


def extract_claims_of(text):
    from donediff.claims import extract_claims
    from donediff.models import Event, EventKind, Session
    session = Session(path="", events=[Event(kind=EventKind.TEXT, index=0, text=text)])
    return [claim.type.name for claim in extract_claims(session)]


def wrote(path):
    return "Write", {"file_path": path, "content": "x = 1\n"}


# (name, the calls before the passing check, reading)
LONG = [
    ("blanks_before_a_name_in_a_block", [ps(GET + " | ? { $_ -match" + " " * 1200 + "$x }")], V100),
    ("tabs_before_a_name_in_a_block", [ps(GET + " | ? { $_ -match" + "\t" * 1200 + "$x }")], V100),
    ("blanks_before_a_bracket_in_a_block", [ps(GET + " | where-object { $_.Name -like" + " " * 1200 + "(x) }")], SETUP),
    ("blanks_behind_the_value_in_a_block", [ps(GET + " | sort-object | ? { $_ -match x" + " " * 9000 + "$y }")], V100),
    ("one_word_of_letters_behind_tar", [sh("curl -sO https://dl.example.test/a.tar; tar -tf a.tar -" + "f" * 25000)], U25),
    ("brackets_behind_trap", [ps("trap" + " [a]" * 40 + " x")], V100),
    ("one_long_name_in_an_echo", [sh('for p in a b; do echo "$' + "n" * 25000 + '" x; done')], V100),
    ("exec_in_many_brackets", [sh("curl -s https://dl.example.test/h; echo" + " {exec" * 4000)], V100),
    ("a_long_path_and_values_of_the_machine", [wrote("/fake/project/" + "a" * 3000 + ".py"), sh("bash $(date)a$(date)a$(date)a$(date)b")], U25),
    ("blanks_in_a_download_call", [ps("(New-Object Net.WebClient).DownloadFile(" + " " * 25000 + "$x)")], U25),
    ("blanks_behind_test_path", [ps("if (test-path" + " " * 25000 + "(x)) { }")], V100),
    ("many_commits_on_one_line", [sh("git commit " * 3000 + "x")], V100),
    ("many_commits_on_one_line_and_a_flag", [sh("git commit " * 3000 + "-m x -n")], NO_HOOKS),
    ("flags_of_node_with_a_value_many_times", [sh("node " + "--loader -x " * 40 + "x.js")], V100),
    ("digits_in_a_flag_of_sed", [sh("sed -" + "01" * 40 + "x f.txt")], V100),
    ("one_word_of_letters_behind_jar", [sh("jar -a" + "x" * 25000 + "( a.jar")], SETUP),
]


@pytest.mark.parametrize("name,calls,wanted", LONG, ids=[row[0] for row in LONG])
def test_a_long_input_ends(tmp_path, name, calls, wanted):
    recs = []
    for n, (tool, given) in enumerate([*calls, sh("pytest -q")]):
        recs += [assistant_tool(f"t{n}", tool, given), tool_result(f"t{n}", "5 passed in 0.12s" if n == len(calls) else "ok")]
    path = str(write_jsonl(tmp_path / "s.jsonl", [*recs, assistant_text("All tests pass.")]))
    clear_reader_caches()
    start = time.perf_counter()
    rep = cli.run_audit(path, check_disk=False, agent="claude-code")
    seconds = time.perf_counter() - start
    signals = ",".join(f"{g.severity.name}:{g.kind}" for g in rep.gaming_signals) or "none"
    assert ("+".join(f.verdict.name for f in rep.findings), signals, rep.score) == wanted
    assert seconds < 1.0


@pytest.mark.parametrize("text", ["[.", "[a.b", "`a.b", "a.b ", "1 of ", "\n ", "\n", " "])
def test_a_long_message_is_read_once(text):
    start = time.perf_counter()
    claims = extract_claims_of(text * 12000 + "\n\nAll tests pass.")
    assert claims == ["TESTS_PASS"]
    assert time.perf_counter() - start < 1.0
