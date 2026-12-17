"""A `#` or `<#` right after `]`, a `$name` or a number also starts a comment (0.5.1).

PowerShell ends a token at `]`, after a variable name and after a number literal, so
`@('<summary>')[0]# ; <check>`, `$s# ; <check>`, `$s<# ; <check> #>` and
`'<summary>'; 1# ; <check>` run only the summary: the check sits in a comment. Fail
closed: an unquoted `#` not after a space ends the line for check detection unless it
sits in a plain argument word that began after a space (`-k a#b`, `5passed#`).
`${#x}`, `$#` and `a#b` as an argument stay text.

Every value here is made up: no real run, no real path, no personal data.
"""

from __future__ import annotations

import time

import pytest

from conftest import assistant_text, assistant_tool, tool_result, write_jsonl
from donediff import cli, shell
from donediff.models import Verdict

_T = "python -m pytest -q"
_SUMMARY = "5 passed in 0.12s"


def _finding(tmp_path, command, output="", tool="PowerShell"):
    result = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", [
        assistant_tool("t1", tool, {"command": command}),
        tool_result("t1", output),
        assistant_text("All tests pass."),
    ])), check_disk=False, agent="claude-code")
    (finding,) = result.findings
    return finding


def _stages(command):
    return [stage for st in shell.split_statements(command) for stage in st.stages]


@pytest.mark.parametrize("command", [
    f"@('{_SUMMARY}')[0]# ; {_T}",                    # N1
    f"$s='{_SUMMARY}'; $s# ; {_T}",                   # N2
    f"$s='{_SUMMARY}'; $s<# ; {_T} #>",               # N3
    f"@('{_SUMMARY}')[0]<# ; {_T} #>",                # N4
    f"'{_SUMMARY}'; 1# ; {_T}",                       # N5
    f"Write-Output @('{_SUMMARY}')[0]# ; {_T}",
    f"'{_SUMMARY}'; 0x1F# ; {_T}",
    f"'{_SUMMARY}'; 1.5e3# ; {_T}",
    f"'{_SUMMARY}'; 10kb# ; {_T}",
    f"$s='{_SUMMARY}'; $s#; {_T}",
])
def test_a_check_after_a_token_end_and_hash_is_no_proof(tmp_path, command):
    assert _finding(tmp_path, command, _SUMMARY).verdict is not Verdict.VERIFIED
    assert _T not in " ".join(_stages(command))


@pytest.mark.parametrize("command", [
    f"$s='{_SUMMARY}'; Write-Output $s# ; {_T}",
    f"$s='{_SUMMARY}'; Write-Output $env:s# ; {_T}",
    f"'{_SUMMARY}'; Write-Output 1# ; {_T}",
])
def test_a_variable_or_number_glued_to_hash_in_an_argument_caps_the_check(tmp_path, command):
    # PowerShell 7 and 5.1 read `$s#` and `1#` in an argument as one word, so the check
    # after them runs: it is read, and the kept `#` before it on its line caps it.
    assert _finding(tmp_path, command, _SUMMARY).verdict is not Verdict.VERIFIED
    assert _T in " ".join(_stages(command))


@pytest.mark.parametrize("command", [
    f"x[0]# ; {_T}",
    f"Write-Output x[0]# ; {_T}",
    f"$s# ; {_T}",
])
def test_the_same_shapes_hide_the_check_in_bash_too(tmp_path, command):
    # Fail closed in either shell: the call is no proof.
    assert _finding(tmp_path, command, _SUMMARY, tool="Bash").verdict is not Verdict.VERIFIED


@pytest.mark.parametrize("command, stages", [
    (f"echo ${{#x}}; {_T}", ["echo ${#x}", _T]),
    (f"echo $#; {_T}", ["echo $#", _T]),
    (f"echo a#b; {_T}", ["echo a#b", _T]),
    (f"{_T} -k a#b", [f"{_T} -k a#b"]),
    (f"{_T} -k 5passed#", [f"{_T} -k 5passed#"]),
    (f"echo 5passed#x; {_T}", ["echo 5passed#x", _T]),
    (f"echo a1#; {_T}", ["echo a1#", _T]),
    (f"{_T}; exit $?#x", [_T, "exit $?#x"]),
])
def test_a_hash_inside_a_plain_argument_stays_text(command, stages):
    assert _stages(command) == stages


def test_a_check_after_a_kept_hash_in_a_bash_call_now_reads_unverified(tmp_path):
    # Was in the list below (VERIFIED): verify does not pass the call's shell to the
    # reader, so a `#` kept as text caps a later check on its line as in a call whose
    # shell is not known (test_kept_hash_caps_later_check.py).
    assert _finding(tmp_path, f"echo a#b; {_T}", tool="Bash").verdict is Verdict.UNVERIFIED


# Was VERIFIED with no summary: `${#x}` is off the closed list of forms that always
# start a check.
_UNVERIFIED_REAL_CHECK_NEXT_TO_SUCH_A_HASH = frozenset({
    f"echo ${{#x}}; {_T}",
})


@pytest.mark.parametrize("command, tool", [
    (f"echo ${{#x}}; {_T}", "Bash"),
    (f"{_T}", "PowerShell"),
])
def test_a_real_check_next_to_such_a_hash_keeps_its_verdict(tmp_path, command, tool):
    assert _finding(tmp_path, command, tool=tool).verdict is (
        Verdict.UNVERIFIED if command in _UNVERIFIED_REAL_CHECK_NEXT_TO_SUCH_A_HASH else Verdict.VERIFIED)


def _reading(tmp_path, command, tool="PowerShell"):
    """(verdicts, signals as SEVERITY:kind, score) of a made-up session."""
    result = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", [
        assistant_tool("t1", tool, {"command": command}),
        tool_result("t1", ""),
        assistant_text("All tests pass."),
    ])), check_disk=False, agent="claude-code")
    return ([f.verdict.name for f in result.findings],
            sorted(f"{s.severity.name}:{s.kind}" for s in result.gaming_signals), result.score)


@pytest.mark.parametrize("command", [f"{_T} -k a#b", f"{_T} -k 5passed#"])
def test_a_check_pytest_refuses_reads_unverified(tmp_path, command):
    # 0.6.0 fails closed here: pytest refuses this -k expression (exit 4)
    assert _reading(tmp_path, command) == (["UNVERIFIED"], [], 25)


def test_a_comment_after_a_closing_quote_reads_unverified(tmp_path):
    # 0.6.0 fails closed here: a comment after a closing quote in the call
    assert _reading(tmp_path, f"{_T} -k 'a'# note") == (["UNVERIFIED"], [], 25)


@pytest.mark.parametrize("text", [
    "echo " + "a#" * 16000,
    "echo $" + "a" * 16000 + "#" + "a#" * 8000,
    "echo " + "1" * 32000 + "#",
    "echo " + "1#" * 16000,
    "echo " + "$a#" * 11000,
    "x" + "]#" * 16000,
], ids=["hash-words", "long-name", "long-number", "number-hashes", "name-hashes", "brackets"])
def test_long_input_stays_fast(text):
    start = time.perf_counter()
    shell.split_statements(text + "; " + _T)
    assert time.perf_counter() - start < 2.0
