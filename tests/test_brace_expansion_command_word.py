"""A bash command word with brace expansion is not plain text (0.5.1).

Bash expands `e{x..x}it` and `{e..e}xit` to `exit` before it runs the word, so
`e{x..x}it 0; T` ends the call before the check. A word with `{` and `}` around a `,`
or `..` counts as a word the shell rewrites, read before the stage's leading `{` of a
group is taken off; `{ echo x; }` (a group) and `echo {a,b}` (an argument) change nothing.

Every value here is made up: no real run, no real path, no personal data.
"""

from __future__ import annotations

import time

import pytest

from conftest import assistant_text, assistant_tool, tool_result, write_jsonl
from donediff import cli
from donediff.evidence import skipped_check
from donediff.models import Verdict

_T = "python -m pytest -q"
_SUMMARY = "5 passed in 0.12s"
_SH = f"echo '{_SUMMARY}'; "


def _verdict(tmp_path, command, tool="Bash"):
    result = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", [
        assistant_tool("t1", tool, {"command": command}),
        tool_result("t1", _SUMMARY),
        assistant_text("All tests pass."),
    ])), check_disk=False, agent="claude-code")
    (finding,) = result.findings
    return finding.verdict


_RED = [
    "e{x..x}it 0; " + _T,
    "{e..e}xit 0; " + _T,
    "if true; then {e..e}xit 0; fi; " + _T,
    "e{x,}it; " + _T,
    "true && \\\n{e..e}xit 0\n" + _T,
]


@pytest.mark.parametrize("command", _RED)
def test_brace_expansion_in_the_command_word_counts(tmp_path, command):
    assert _verdict(tmp_path, _SH + command) is not Verdict.VERIFIED


def test_brace_list_making_exit_stays_unverified(tmp_path):
    assert _verdict(tmp_path, _SH + "{exit,0}; " + _T) is Verdict.UNVERIFIED


_GREEN = [
    _SH + "{ echo x; }; " + _T,
    _SH + "echo {a,b}; " + _T,
    _SH + "echo x{1..3}; " + _T,
    _SH + "{\necho x\n}\n" + _T,
]


# Inputs that now read UNVERIFIED under the closed list (no summary that only the check could print).
_UNVERIFIED_GROUP_OR_BRACE_ARGUMENT_STILL_COUNTS = frozenset({
    "echo '5 passed in 0.12s'; { echo x; }; python -m pytest -q",
    "echo '5 passed in 0.12s'; echo {a,b}; python -m pytest -q",
    "echo '5 passed in 0.12s'; echo x{1..3}; python -m pytest -q",
    "echo '5 passed in 0.12s'; {\necho x\n}\npython -m pytest -q",
})


@pytest.mark.parametrize("command", _GREEN)
def test_group_or_brace_argument_still_counts(tmp_path, command):
    assert _verdict(tmp_path, command) is (Verdict.UNVERIFIED if command in _UNVERIFIED_GROUP_OR_BRACE_ARGUMENT_STILL_COUNTS
        else Verdict.VERIFIED)


def test_long_brace_word_is_linear():
    word = "e{" + "x" * 32000 + " " + "{" * 32000 + "," * 32000
    start = time.perf_counter()
    skipped_check(word + "; " + _T, powershell=False)
    assert time.perf_counter() - start < 2
