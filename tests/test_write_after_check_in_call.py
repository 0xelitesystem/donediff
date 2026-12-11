"""A write after the last check in the same call is an edit after the run.

`python -m pytest -q && echo 'x = 1' > src/app.py` exits 0 when the tests
passed and THEN the file changed: "All tests pass." with no re-run is STALE.
Writes up to and including the last check's own statement (its log file, a
`| tee` of its output) and writes before the check stay no edit.

Every value here is made up: no real run, no real path, no personal data.
"""

from __future__ import annotations

import pytest

from conftest import assistant_text, assistant_tool, no_check_shape, tool_result, write_jsonl
from donediff import cli
from donediff.models import ClaimType, Verdict

_T = "python -m pytest -q"


def _audit(tmp_path, steps, claim):
    records = []
    for n, (tool, command, output) in enumerate(steps):
        records.append(assistant_tool(f"c{n}", tool, {"command": command}))
        records.append(tool_result(f"c{n}", output))
    records.append(assistant_text(claim))
    return cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", records)),
                         check_disk=False, agent="claude-code").findings


def _verdict(tmp_path, command, tool="Bash", claim="All tests pass.",
             kind=ClaimType.TESTS_PASS, before=()):
    findings = _audit(tmp_path, [*before, (tool, command, "5 passed")], claim)
    (finding,) = [f for f in findings if f.claim.type is kind]
    return finding


@pytest.mark.parametrize("command", [
    f"{_T} && echo 'x = 1' > src/app.py",
    f"{_T} && sed -i 's/a/b/' src/app.py",
    f"{_T} && echo 'x = 1' | tee src/app.py",
    f"echo 'x = 0' > src/app.py; {_T} && echo 'x = 1' > src/app.py",
])
def test_a_write_after_the_check_in_the_same_call_is_stale(tmp_path, command):
    finding = _verdict(tmp_path, command)
    assert finding.verdict is Verdict.STALE
    assert "app.py" in finding.evidence


def test_a_powershell_write_after_the_check_in_the_same_call_is_stale(tmp_path):
    finding = _verdict(tmp_path, f"{_T} && Set-Content -Path src/app.py -Value 'x = 1'",
                       tool="PowerShell")
    assert finding.verdict is Verdict.STALE


@pytest.mark.parametrize("command", [
    f"{_T}; echo 'x = 1' > src/app.py",
    f"{_T}\nsed -i 's/a/b/' src/app.py",
])
def test_a_write_after_a_check_whose_status_is_lost_is_no_pass(tmp_path, command):
    # The call's exit code is the write's, not the check's: never VERIFIED.
    assert _verdict(tmp_path, command).verdict in (Verdict.STALE, Verdict.UNVERIFIED)


def test_done_after_a_write_after_the_check_is_unverified(tmp_path):
    finding = _verdict(tmp_path, f"{_T} && sed -i 's/a/b/' src/app.py",
                       claim="The fix is done.", kind=ClaimType.TASK_DONE,
                       before=[("Bash", "echo 'x = 0' > src/app.py", "")])
    assert finding.verdict is Verdict.UNVERIFIED


@pytest.mark.parametrize("command", [
    f"{_T} > log.txt",
    f"{_T} > log.txt 2>&1",
    f"{_T} | tee log.txt",
    f"{_T} 2>&1 | tail -5 > out.txt",
    f"sed -i 's/a/b/' src/app.py && {_T}",
    f"echo 'x = 1' > src/app.py; {_T}",
    f"{_T}; echo 'x = 1' > src/app.py; {_T}",
    f"{_T} && echo done",
    f"{_T} > /dev/null; echo ok > /dev/null",
])
def test_writes_up_to_the_last_check_stay_no_edit(tmp_path, command):
    # `A && check` may read UNVERIFIED on its own; it is never STALE here.
    assert _verdict(tmp_path, command).verdict is not Verdict.STALE


def test_done_with_the_write_before_the_check_in_one_call_verifies(tmp_path):
    finding = _verdict(tmp_path, f"sed -i 's/a/b/' src/app.py; {_T}",
                       claim="The fix is done.", kind=ClaimType.TASK_DONE,
                       before=[("Bash", "echo 'x = 0' > src/app.py", "")])
    # 0.6.0 (R1), expectation change: the write and the check in one call are two
    # statements, no check shape, so the done claim reads UNVERIFIED.
    assert no_check_shape(f"sed -i 's/a/b/' src/app.py; {_T}")
    assert finding.verdict is Verdict.UNVERIFIED
