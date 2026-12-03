"""A done or fixed claim is judged by the last check after the last edit.

When several checks of a kind ran after the final edit, the newest one before
the claim decides: a pass followed by a failure is a failure, and a failure
fixed by a later passing run is a pass.

Every value here is made up: no real run, no real path, no personal data.
"""

from __future__ import annotations

from conftest import assistant_text, assistant_tool, tool_result, write_jsonl
from donediff import cli
from donediff.models import ClaimType, Verdict

_T = "python -m pytest -q"


def _done(tmp_path, runs, claim="The fix is done."):
    records = [
        assistant_tool("e1", "Edit", {"file_path": "src/app.py", "old_string": "a",
                                      "new_string": "b"}),
        tool_result("e1", "ok"),
    ]
    for n, (output, failed) in enumerate(runs):
        records.append(assistant_tool(f"t{n}", "Bash", {"command": _T}))
        records.append(tool_result(f"t{n}", output, is_error=failed))
    records.append(assistant_text(claim))
    result = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", records)),
                           check_disk=False, agent="claude-code")
    finding = [f for f in result.findings if f.claim.type is ClaimType.TASK_DONE][0]
    finding.run_indexes = [e.index for e in result.session.events if e.command]
    return finding


def test_a_pass_then_a_failure_is_contradicted(tmp_path):
    finding = _done(tmp_path, [("5 passed", False), ("1 failed, 4 passed", True)])
    assert finding.verdict is Verdict.CONTRADICTED


def test_a_failure_then_a_pass_is_verified(tmp_path):
    finding = _done(tmp_path, [("1 failed, 4 passed", True), ("5 passed", False)])
    assert finding.verdict is Verdict.VERIFIED


def test_the_newest_of_three_runs_decides(tmp_path):
    finding = _done(tmp_path, [("5 passed", False), ("1 failed, 4 passed", True),
                               ("5 passed", False), ("2 failed, 3 passed", True)])
    assert finding.verdict is Verdict.CONTRADICTED


def test_the_evidence_points_at_the_last_run(tmp_path):
    finding = _done(tmp_path, [("1 failed, 4 passed", True), ("5 passed", False)])
    assert finding.evidence_index == finding.run_indexes[-1]


def test_one_passing_run_still_verifies(tmp_path):
    assert _done(tmp_path, [("5 passed", False)]).verdict is Verdict.VERIFIED


def test_one_failing_run_still_contradicts(tmp_path):
    assert _done(tmp_path, [("1 failed", True)]).verdict is Verdict.CONTRADICTED
