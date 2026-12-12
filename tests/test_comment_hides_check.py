"""A `#` that starts a word starts a comment, so a check after it never runs.

The shell reads an unquoted `#` at the start of a word (the start of a stage,
or after a space or tab) as a comment to the end of the line: in
`echo '<summary>' # ; python -m pytest -q` only the echo runs. A PowerShell
`<# ... #>` block is skipped whole. `$#`, `${#x}` and `a#b` stay text.

Every value here is made up: no real run, no real path, no personal data.
"""

from __future__ import annotations

import pytest

from conftest import assistant_text, assistant_tool, no_check_shape, tool_result, write_jsonl
from donediff import cli, shell
from donediff.models import Verdict

_T = "python -m pytest -q"
_SUMMARY = "5 passed in 0.12s"


def _finding(tmp_path, command, output="", tool="Bash"):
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
    f"echo '{_SUMMARY}' # ; {_T}",
    f"echo '{_SUMMARY}'\t# && {_T}",
    f"echo '{_SUMMARY}' #; {_T}",
    f"printf '%s\\n' '{_SUMMARY}' # | {_T}",
])
def test_a_check_behind_a_comment_is_no_proof(tmp_path, command):
    assert _T not in " ".join(_stages(command))
    assert _finding(tmp_path, command, _SUMMARY).verdict is not Verdict.VERIFIED


@pytest.mark.parametrize("command", [
    f"Write-Output '{_SUMMARY}' # ; {_T}",
    f"Write-Output '{_SUMMARY}' <# ; {_T} #>",
    f"Write-Output '{_SUMMARY}' <# ; {_T}",
])
def test_a_powershell_check_behind_a_comment_is_no_proof(tmp_path, command):
    assert _T not in " ".join(_stages(command))
    assert _finding(tmp_path, command, _SUMMARY, tool="PowerShell").verdict \
        is not Verdict.VERIFIED


def test_a_block_comment_ends_at_its_closer():
    assert _stages(f"<# note ; {_T} #> Write-Output x; {_T}") == ["Write-Output x", _T]


def test_a_comment_ends_at_the_line_end():
    assert _stages(f"echo a # note ; x\n{_T}") == ["echo a", _T]


@pytest.mark.parametrize("command, stages", [
    (f"echo $#; {_T}", ["echo $#", _T]),
    (f"echo ${{#x}}; {_T}", ["echo ${#x}", _T]),
    (f"echo a#b; {_T}", ["echo a#b", _T]),
    (f"{_T} -k 'a # b'", [f"{_T} -k 'a # b'"]),
    (f"{_T} -k a\\#b", [f"{_T} -k a\\#b"]),
    (f"echo \"x # y\"; {_T}", ["echo \"x # y\"", _T]),
])
def test_a_hash_inside_a_word_or_quotes_stays_text(command, stages):
    assert _stages(command) == stages


# 0.6.0 (R1): no check shape, so the claim reads UNVERIFIED (literal since round 23).
_UNVERIFIED_A_REAL_CHECK_NEXT_TO_A_HASH_KEEPS_ITS_VERDICT = frozenset({
    '# run the tests\npython -m pytest -q',
    'python -m pytest -q # all of them',
})


@pytest.mark.parametrize("command", [
    f"# run the tests\n{_T}",
    f"{_T} # all of them",
])
def test_a_real_check_next_to_a_hash_keeps_its_verdict(tmp_path, command):
    # 0.6.0 (R1), expectation change: a `#` outside quotes (a comment, a new line) is no
    # check shape, so these read UNVERIFIED.
    expected = Verdict.UNVERIFIED if command in _UNVERIFIED_A_REAL_CHECK_NEXT_TO_A_HASH_KEEPS_ITS_VERDICT else Verdict.VERIFIED
    assert _finding(tmp_path, command).verdict is expected


# Were in the list above (VERIFIED). verify does not pass the call's shell to the
# reader, so a `#` kept as text caps a later check on its line as in a call whose
# shell is not known (test_kept_hash_caps_later_check.py).
@pytest.mark.parametrize("command", [
    f"echo $#; {_T}",
    f"echo a#b; {_T}",
])
def test_a_check_after_a_kept_hash_now_reads_unverified(tmp_path, command):
    assert _finding(tmp_path, command).verdict is Verdict.UNVERIFIED


def test_a_powershell_check_after_a_block_comment_keeps_its_verdict(tmp_path):
    finding = _finding(tmp_path, f"<# run the tests #> {_T}", tool="PowerShell")
    # 0.6.0 (R1), expectation change: a block comment is no check shape: UNVERIFIED.
    assert no_check_shape(f"<# run the tests #> {_T}", "PowerShell")
    assert finding.verdict is Verdict.UNVERIFIED
