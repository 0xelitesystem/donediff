"""A variable in an argument after a control word is not a rewritten command (0.6.0).

`do echo $f`, `then echo "$x"`: the command word right after `do` or `then` is plain
(`echo`), so bash runs `echo`; the `$f` after it is an argument. Only after a prefix
word that may take options before the command word (`command`, `time`, `builtin`)
does a not-plain word among the next two words count, fail closed. A not-plain
command word right after a control word still counts.

Every value here is made up: no real run, no real path, no personal data.
"""

from __future__ import annotations

import pytest

from conftest import assistant_text, assistant_tool, tool_result, write_jsonl
from donediff import cli, evidence
from donediff.models import ClaimType, Verdict

_T = "python -m pytest -q"
_SUMMARY = "5 passed in 0.12s"
_SH = f"echo '{_SUMMARY}'; "


def _verdict(tmp_path, command):
    result = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", [
        assistant_tool("t1", "Bash", {"command": command}),
        tool_result("t1", _SUMMARY),
        assistant_text("All tests pass."),
    ])), check_disk=False, agent="claude-code")
    (finding,) = result.findings
    return finding.verdict


_PLAIN = [
    'if true; then echo "$x"; fi; ' + _T,
    'if [ -n "$x" ]; then echo ok; fi; ' + _T,
    "until test -f done.txt; do sleep $n; done; " + _T,
]


# Inputs the closed list of forms that always start a check refuses: a reason now.
_REASON_VARIABLE_ARGUMENT_AFTER_CONTROL_WORD_KEEPS_THE_VERDICT = frozenset({
    'for f in a b; do echo $f; done\npython -m pytest -q',
    'if true; then echo "$x"; fi; python -m pytest -q',
    'while read l; do printf \'%s\' "$l"; done < list.txt; python -m pytest -q',
    'if [ -n "$x" ]; then echo ok; fi; python -m pytest -q',
    'until test -f done.txt; do sleep $n; done; python -m pytest -q',
})

# Inputs that now read UNVERIFIED under the closed list (no summary that only the check could print).
_UNVERIFIED_VARIABLE_ARGUMENT_AFTER_CONTROL_WORD_KEEPS_THE_VERDICT = frozenset({
    'for f in a b; do echo $f; done\npython -m pytest -q',
    'if true; then echo "$x"; fi; python -m pytest -q',
    'while read l; do printf \'%s\' "$l"; done < list.txt; python -m pytest -q',
    'if [ -n "$x" ]; then echo ok; fi; python -m pytest -q',
    'until test -f done.txt; do sleep $n; done; python -m pytest -q',
})


@pytest.mark.parametrize("command", _PLAIN)
def test_variable_argument_after_control_word_keeps_the_verdict(tmp_path, command):
    assert (evidence.skipped_check(command, ClaimType.TESTS_PASS) is None) is (command not in _REASON_VARIABLE_ARGUMENT_AFTER_CONTROL_WORD_KEEPS_THE_VERDICT)
    assert _verdict(tmp_path, _SH + command) is (Verdict.UNVERIFIED if command in _UNVERIFIED_VARIABLE_ARGUMENT_AFTER_CONTROL_WORD_KEEPS_THE_VERDICT
        else Verdict.VERIFIED)


# Were in _PLAIN (VERIFIED): a loop head and read are off the safe list of forms
# before a check now (test_only_safe_forms_before_check.py).
@pytest.mark.parametrize("command", [
    "for f in a b; do echo $f; done\n" + _T,
    "while read l; do printf '%s' \"$l\"; done < list.txt; " + _T,
])
def test_a_loop_head_or_read_before_the_check_now_caps_it(tmp_path, command):
    # Was None: the closed list of forms that always start a check refuses both: a reason now.
    assert evidence.skipped_check(command, ClaimType.TESTS_PASS) is not None
    assert _verdict(tmp_path, _SH + command) is Verdict.UNVERIFIED


_STILL_COUNTS = [
    "for f in a; do e\\xit 0; done; " + _T,
    "if true; then ex''it 0; fi; " + _T,
    "while true; do $c 0; done; " + _T,
    "time -p e\\xit 0; " + _T,
    "command -p -- e\\xit 0; " + _T,
    "builtin e\\xit 0; " + _T,
]


@pytest.mark.parametrize("command", _STILL_COUNTS)
def test_rewritten_command_word_after_control_or_prefix_word_counts(tmp_path, command):
    assert _verdict(tmp_path, _SH + command) is not Verdict.VERIFIED
