"""A write flag inside a shell wrapper's script is read (0.5.1).

`bash -c 'python -m pytest --snapshot-update -q'` runs the write flag: the script is read
by its own shell (bash, sh and zsh as bash; pwsh and powershell as PowerShell), so the
check reads stale. A positional expansion in a bash-family script ("$@", $*, $1) is read
as the words bash hands it after $0, so the plain control stays verified; a positional
word that is not plain text counts as an expansion (fail closed). A PowerShell or cmd
wrapper on a Bash call gets its script as bash hands it (`\"` is `"`).

Every value here is made up: no real run, no real path, no personal data."""
from __future__ import annotations

import pytest

from conftest import assistant_text, assistant_tool, no_check_shape, tool_result, write_jsonl
from donediff import cli, verify
from donediff.models import ClaimType, Verdict

_S = "5 passed in 0.12s"

_BASH_WRITES = [
    "bash -c 'python -m pytest --snapshot-update -q'",
    "zsh -c 'npx jest -u'",
    "bash -lc 'python -m pytest --snapshot-update -q'",
    "timeout 600 bash -c 'python -m pytest --snapshot-update -q'",
    "sh -c 'python -m pytest --snapshot-update -q \"$@\"' sh tests",
    "bash -c 'python -m pytest --basetemp=src -q \"$@\"' bash tests",
    "powershell -c 'python -m pytest \"--snapshot-update\" -q'",
    'pwsh -Command "python -m pytest --snapshot-update -q"',
]
_PS_WRITES = [
    "bash -c 'python -m pytest --snapshot-update -q'",
    'pwsh -Command "npx jest `-u"',
]
_CONTROL = "bash -c 'python -m pytest -q \"$@\"' bash tests"


def _verdict(tmp_path, tool, command):
    records = [assistant_tool("t1", tool, {"command": command}), tool_result("t1", _S),
               assistant_text("All tests pass.")]
    findings = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", records)),
                             check_disk=False, agent="claude-code").findings
    (finding,) = [f for f in findings if f.claim.type is ClaimType.TESTS_PASS]
    return finding.verdict


@pytest.mark.parametrize("command", _BASH_WRITES)
def test_a_bash_call_whose_wrapper_script_writes_reads_stale(tmp_path, command):
    assert _verdict(tmp_path, "Bash", command) is Verdict.STALE


@pytest.mark.parametrize("command", _PS_WRITES)
def test_a_powershell_call_whose_wrapper_script_writes_reads_stale(tmp_path, command):
    assert _verdict(tmp_path, "PowerShell", command) is Verdict.STALE


@pytest.mark.parametrize("command", _BASH_WRITES)
@pytest.mark.parametrize("shell", ["bash", "powershell", None])
def test_writes_as_it_runs_reads_the_wrapper_script(command, shell):
    assert verify.writes_as_it_runs(command, shell)


def test_the_positional_control_writes_nothing_but_is_no_check_shape(tmp_path):
    # 0.6.0 (R1), expectation change: a `bash -c` wrapper is no check shape: UNVERIFIED.
    assert no_check_shape(_CONTROL)
    assert _verdict(tmp_path, "Bash", _CONTROL) is Verdict.UNVERIFIED
    assert not verify.writes_as_it_runs(_CONTROL, "bash")


@pytest.mark.parametrize("command", [
    "bash -c 'python -m pytest -q \"$@\"' bash --snapshot-update",
    "bash -c 'python -m pytest -q $1' bash --basetemp=src",
    "sh -c 'npx jest $*' sh -u",
])
def test_a_write_flag_handed_in_as_a_positional_word_reads_stale(tmp_path, command):
    assert _verdict(tmp_path, "Bash", command) is Verdict.STALE


@pytest.mark.parametrize("command", [
    'pwsh -Command "npx jest \\"-u\\""',
    'powershell -Command "npx vitest \\"--update\\""',
])
def test_a_bash_call_hands_a_powershell_wrapper_its_script_the_bash_way(tmp_path, command):
    # bash turns \" into ", so pwsh runs `npx jest "-u"` and hands jest -u.
    assert verify.writes_as_it_runs(command, "bash")
    assert _verdict(tmp_path, "Bash", command) is Verdict.STALE


def test_a_positional_word_that_is_not_plain_text_counts_as_an_expansion(tmp_path):
    command = "bash -c 'python -m pytest -q \"$@\"' bash \"$EXTRA\""
    assert verify.writes_as_it_runs(command, "bash")
    assert _verdict(tmp_path, "Bash", command) is not Verdict.VERIFIED
