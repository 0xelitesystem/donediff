"""More command positions where bash may rewrite a word into `exit` (0.5.1).

Each Bash call below ends the shell before the check in a real bash, but its command
word sat where donediff did not read one: a case pattern written `x )`, a function
header written `f ( )`, after a `name+=value` assignment, after `command -p` or
`time -p`, or inside an `eval` (eval joins its words, so `eval ex''it 0` runs
`exit 0`). An assignment to BASH_ALIASES defines an alias as `alias` does.

Every value here is made up: no real run, no real path, no personal data.
"""

from __future__ import annotations

import time

import pytest

from conftest import assistant_text, assistant_tool, no_check_shape, tool_result, write_jsonl
from donediff import cli, evidence
from donediff.models import Verdict

_T = "python -m pytest -q"
_SUMMARY = "5 passed in 0.12s"
_PS = f"Write-Output '{_SUMMARY}'; "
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
    "case x in x ) ex''it 0;; esac; " + _T,
    "f ( ) { ex''it 0; }; f; " + _T,
    "a+=x ex''it 0; " + _T,
    "command -p e\\xit 0; " + _T,
    "time -p e\\xit 0; " + _T,
    "eval ex''it 0; " + _T,
    'eval "ex""it 0"; ' + _T,
    "shopt -s expand_aliases\nBASH_ALIASES=([q]=ex''it)\nq 0\n" + _T,
    "shopt -s expand_aliases\nBASH_ALIASES[q]=ex''it\nq 0\n" + _T,
    "command -p -- e\\xit 0; " + _T,
]


@pytest.mark.parametrize("command", _RED)
def test_rewritten_word_at_more_positions_counts(tmp_path, command):
    assert _verdict(tmp_path, _SH + command) is not Verdict.VERIFIED


_GREEN = [
    ("Bash", _SH + 'cd "$DIR"; ' + _T),                     # K6
    ("Bash", '"$VENV/bin/python" -m pytest -q'),             # K7
    ("Bash", _SH + "echo 'alias q=x'; " + _T),               # K9
    ("Bash", _SH + "case x in x ) echo y;; esac; " + _T),
    ("Bash", _SH + "time -p echo y; " + _T),
]


def test_a_prefix_off_the_allow_list_on_a_builtin_now_caps(tmp_path):
    # Was in _GREEN (VERIFIED). SEC-671 B (0.5.1): every prefix goes through the
    # allow list, a builtin's included (fail closed; over-strict for echo).
    assert _verdict(tmp_path, _SH + "a+=x echo y; " + _T) is not Verdict.VERIFIED


# Inputs that now read UNVERIFIED under the closed list (no summary that only the check could print).
_UNVERIFIED_PLAIN_WORDS_STILL_VERIFIED = frozenset({
    "echo '5 passed in 0.12s'; case x in x ) echo y;; esac; python -m pytest -q",
    "echo '5 passed in 0.12s'; eval echo y; python -m pytest -q",
})


# 0.6.0 (R1): no check shape, so the claim reads UNVERIFIED (literal since round 23).
_NO_CHECK_SHAPE_PLAIN_WORDS_STILL_VERIFIED = frozenset({
    'echo \'5 passed in 0.12s\'; cd "$DIR"; python -m pytest -q',
    '"$VENV/bin/python" -m pytest -q',
    "echo '5 passed in 0.12s'; echo 'alias q=x'; python -m pytest -q",
    "echo '5 passed in 0.12s'; case x in x ) echo y;; esac; python -m pytest -q",
    "echo '5 passed in 0.12s'; time -p echo y; python -m pytest -q",
})


@pytest.mark.parametrize("tool,command", _GREEN)
def test_plain_words_still_verified(tmp_path, tool, command):
    assert _verdict(tmp_path, command, tool) is (Verdict.UNVERIFIED if command in _UNVERIFIED_PLAIN_WORDS_STILL_VERIFIED
        or command in _NO_CHECK_SHAPE_PLAIN_WORDS_STILL_VERIFIED  # 0.6.0 (R1), expectation change
        else Verdict.VERIFIED)


# Were in _GREEN (VERIFIED). Only forms on a safe list may stand before a check now
# (test_only_safe_forms_before_check.py): a variable assignment other than
# `$env:NAME = value`, and eval, are off it.
@pytest.mark.parametrize("tool,command", [
    ("PowerShell", _PS + "$x = 1; " + _T),                  # K8
    ("Bash", _SH + "eval echo y; " + _T),
])
def test_forms_off_the_safe_list_now_cap_the_check(tmp_path, tool, command):
    assert _verdict(tmp_path, command, tool) is Verdict.UNVERIFIED


def test_quoted_eval_text_counts_but_swaps_no_program(tmp_path):
    # Moved from test_more_ways_to_swap_program.py (was VERIFIED): the eval word is
    # not plain text, so the check counts as possibly skipped. Since the safe-list
    # rule (test_only_safe_forms_before_check.py) eval also gives redefined_check a
    # reason (was None).
    command = "eval 'echo hi'; " + _T
    assert evidence.redefined_check(command)
    assert _verdict(tmp_path, command) is Verdict.UNVERIFIED


def test_rewritten_command_stays_linear():
    stage = "eval " + "a " * 16000 + "ex''it"
    start = time.perf_counter()
    assert evidence._rewritten_command(stage)
    assert time.perf_counter() - start < 1.0
