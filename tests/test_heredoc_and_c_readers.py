"""The here-doc and `-c` readers read a call the way the shell does.

Any `<<` word opens a here-doc (not `<<<`, and not a shift inside `(( ))`): its
delimiter is the next word with quotes and backslashes removed, whatever characters
it holds, and the lines up to it are text, not commands. A delimiter the reader
cannot read opens nothing, and the `<<` left in the call is a reason the check may
not have run. For bash, sh and zsh only the first word after `-c` is the command;
the rest are its positional arguments. PowerShell and cmd join every word.

Every value here is made up: no real run, no real path, no personal data.
"""

from __future__ import annotations

import time

import pytest

from conftest import assistant_text, assistant_tool, tool_result, write_jsonl
from donediff import cli
from donediff import evidence
from donediff.models import ClaimType, Verdict
from donediff.shell import normalize_stage, split_statements

_T = "python -m pytest -q"


def _stages(command):
    return [s for st in split_statements(command) for s in st.stages if s]


def _verdicts(tmp_path, command, output=""):
    result = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", [
        assistant_tool("t1", "Bash", {"command": command}),
        tool_result("t1", output),
        assistant_text("All tests pass."),
    ])), check_disk=False, agent="claude-code")
    return [f.verdict for f in result.findings]


_HEREDOC_BODIES = [
    f"cat > run.sh <<\\EOF\n{_T}\nEOF",
    f"cat > run.sh <<'END-TESTS'\n{_T}\nEND-TESTS",
    f"cat > run.sh <<-\\EOF\n\t{_T}\n\tEOF",
    f"cat > run.sh <<1\n{_T}\n1",
    f"cat > run.sh <<'.'\n{_T}\n.",
    f"cat > run.sh <<E\"O\"F\n{_T}\nEOF",
    f"cat > run.sh <<EOF-A\n{_T}\nEOF-A",
    f"cat <<\\EOF\n{_T}\nEOF",
    f"set -e\ncat > run.sh <<\\EOF\n{_T}\nEOF",
    f"set -euo pipefail\ncat > ci.sh <<\\EOF\n#!/bin/sh\n{_T}\nEOF\nchmod +x ci.sh",
    f"set -e\ncat > run.sh <<'END-TESTS'\n{_T}\nEND-TESTS",
    f"set -e\ncat > run.sh <<\"END.SH\"\n{_T}\nEND.SH",
    f"cat > run.sh << 'EOF'\n{_T}\nEOF",
    f"cat > run.sh <<$EOF\n{_T}\n$EOF",
    f"cat > run.sh <<a\\ b\n{_T}\na b",
    f"cat > run.sh <<'E;F'\n{_T}\nE;F",
    f"cat > run.sh <<EOF\r\n{_T}\r\nEOF\r\n",
    f"cat > a <<A; cat > b <<B\nx\nA\n{_T}\nB",
]


@pytest.mark.parametrize("command", _HEREDOC_BODIES)
def test_a_here_doc_body_is_text_whatever_its_delimiter(command):
    assert not any("pytest" in s for s in _stages(command))
    assert not (evidence.check_types(command) & {ClaimType.TESTS_PASS})


@pytest.mark.parametrize("command", _HEREDOC_BODIES)
def test_a_here_doc_body_never_backs_a_tests_claim(tmp_path, command):
    assert Verdict.VERIFIED not in _verdicts(tmp_path, command)


@pytest.mark.parametrize("command", [
    f"cat > run.sh <<'END-X'\nbody\nEND-X\n{_T}",
    f"cat > run.sh <<-'E.1'\n\tbody\n\tE.1\n{_T}",
    f"cat > run.sh <<\"A B\"\nbody\nA B\n{_T}",
])
def test_the_line_after_a_here_doc_is_read_again(command):
    assert _T in _stages(command)


@pytest.mark.parametrize("command", [
    f"cat <<$(echo E)\n{_T}",
    f"cat <<`echo E` > out.txt\n{_T}",  # (a line ending in a backquote goes on in PowerShell)
    f"cat <<\n{_T}",
    f"cat <<${{E}}\n{_T}",
])
def test_a_delimiter_the_reader_cannot_read_is_a_reason(command):
    assert _T in _stages(command)
    assert evidence.skipped_check(command, ClaimType.TESTS_PASS)


@pytest.mark.parametrize("command", [
    f"echo $((1<<2))\n{_T}",
    f"(( x = 1 << 3 ))\n{_T}",
    f"cat <<< x\n{_T}",
])
def test_a_shift_or_a_here_string_opens_no_here_doc(command):
    assert _T in _stages(command)


def test_a_long_here_doc_line_is_read_in_linear_time():
    for command in ("cat <<'" + "a" * 32000 + "'\nx\n" + _T,
                    "echo $((1<<2)); " * 3000 + _T,
                    "<<" * 16000 + "\n" + _T,
                    "cat <<\"" + "\\a" * 16000 + "\"\n" + _T,
                    ("cat <<E\n" + "x\n" * 8000 + "E\n") * 2 + _T,
                    "((" * 8000 + "<<" * 8000 + "\n" + _T):
        started = time.perf_counter()
        split_statements(command)
        evidence.skipped_check(command, ClaimType.TESTS_PASS, powershell=None)
        assert time.perf_counter() - started < 5


@pytest.mark.parametrize("stage,inner", [
    (f"bash -c {_T}", "python"),
    (f"bash -lc {_T}", "python"),
    (f"sh -c {_T}", "python"),
    (f"zsh -c {_T}", "python"),
    ("bash -c cargo test", "cargo"),
    (f"bash -c env {_T}", ""),  # the word alone starts nothing
    (f"bash -c \"{_T}\"", _T),
    (f"sh -c '{_T}' sh extra", _T),
    (f"bash -c 'cd src && {_T}'", "cd src"),
])
def test_only_the_first_word_after_c_is_the_posix_shell_command(stage, inner):
    assert normalize_stage(stage) == inner


@pytest.mark.parametrize("stage", [
    f"pwsh -Command {_T}",
    f"powershell -c {_T}",
    f"cmd /c {_T}",
])
def test_powershell_and_cmd_join_every_word(stage):
    assert normalize_stage(stage) == _T


@pytest.mark.parametrize("command", [
    f"bash -c {_T}",
    f"bash -lc {_T}",
    f"sh -c {_T}",
    f"bash -c env {_T}",
    "bash -c cargo test",
])
def test_an_unquoted_c_command_is_not_the_check(tmp_path, command):
    assert not (evidence.check_types(command) & {ClaimType.TESTS_PASS})
    assert Verdict.VERIFIED not in _verdicts(tmp_path, command)
