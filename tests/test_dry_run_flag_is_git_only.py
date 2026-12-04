"""The dry-run flag rule is for git rm and git mv only (0.5.1).

`git rm -n` and `git mv -n` change nothing. Plain `mv -n` is no dry run: it is
mv's no-clobber flag and still moves the file, so after a passing run it is an edit
and "All tests pass." with no re-run reads STALE.

Every value here is made up: no real run, no real path, no personal data.
"""

from __future__ import annotations

import pytest

from conftest import assistant_text, assistant_tool, tool_result, write_jsonl
from donediff import cli
from donediff.models import ClaimType, Verdict

_T = "python -m pytest -q"


def _tests_verdict(tmp_path, edit, tool="Bash"):
    records = []
    for n, (name, command, output) in enumerate([("Bash", _T, "5 passed"), (tool, edit, "")]):
        records.append(assistant_tool(f"c{n}", name, {"command": command}))
        records.append(tool_result(f"c{n}", output))
    records.append(assistant_text("All tests pass."))
    findings = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", records)),
                             check_disk=False, agent="claude-code").findings
    (finding,) = [f for f in findings if f.claim.type is ClaimType.TESTS_PASS]
    return finding


@pytest.mark.parametrize("edit", [
    "mv -n src/app_new.py src/app.py",
    "mv -nv src/app_new.py src/app.py",
    "mv --no-clobber src/app_new.py src/app.py",
])
def test_plain_mv_no_clobber_after_a_passing_run_is_stale(tmp_path, edit):
    assert _tests_verdict(tmp_path, edit).verdict is Verdict.STALE


@pytest.mark.parametrize("edit", ["git mv -n a.py src/app.py", "git rm -n src/old.py"])
def test_git_dry_runs_stay_no_edit(tmp_path, edit):
    assert _tests_verdict(tmp_path, edit).verdict is Verdict.VERIFIED
