"""A file that the session wrote and that is not on disk now: gone when the agent spoke of it, or gone since?

An agent writes a script to show a bug, says so, and tidies it up at the end; its owner deletes a report after reading it. The claim
was true when it was made, so it is not CONTRADICTED: the folder was written after the claim, and what is not there now need not have
been missing then. The same holds when a call of the session took it away before the report ("created it, then deleted it"). Where
neither is so, the file was not there when the agent named it: that claim is false.

Every value is made up: no real path, no personal data. git is not started."""
from __future__ import annotations

import pytest

from conftest import assistant_text, assistant_tool, tool_result, unchanged, write_jsonl
from donediff import cli

LATER = "was written in-session but is not on disk now (its folder changed after the claim)"
REMOVED = "was written in-session but is not on disk now (a later call may have removed it)"
GONE = "was written in-session but is not on disk now"


@pytest.fixture(autouse=True)
def _no_git(monkeypatch):
    monkeypatch.setattr("donediff.gitstate.find_git", lambda avoid=(): "")


def wrote(path):
    return "Write", {"file_path": path, "content": "x\n"}


def read(tmp_path, tool, given, claim, timed=True, between=()):
    """The one finding of a session that wrote a file and named it."""
    recs = [assistant_tool("t1", tool, given), tool_result("t1", "ok")]
    for n, command in enumerate(between):
        recs += [assistant_tool(f"b{n}", "Bash", {"command": command}), tool_result(f"b{n}", "ok")]
    recs.append(assistant_text(claim))
    for record in recs:
        if "cwd" in record:
            record["cwd"] = str(tmp_path / "proj")
        if not timed:
            del record["timestamp"]
    (finding,) = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", recs)), agent="claude-code").findings
    return finding


# (name, the call, the claim, the folder that is left of the path)
CASES = [
    ("a_script", *wrote("scratch.py"), "Created `scratch.py`.", ""),
    ("a_script_in_a_folder", *wrote("src/scratch.py"), "Created `src/scratch.py`.", "src"),
    ("its_folder_is_gone_too", *wrote("out/a/report.md"), "Created `out/a/report.md`.", ""),
    ("a_report", *wrote("out/report.md"), "Report saved to `out/report.md`.", "out"),
    ("a_report_that_the_shell_wrote", "Bash", {"command": "python gen.py > out/report.md"}, "Report saved to `out/report.md`.", "out"),
]


@pytest.mark.parametrize("tool,given,claim,folder", [row[1:] for row in CASES], ids=[row[0] for row in CASES])
def test_a_file_that_went_after_the_claim_denies_nothing(tmp_path, tool, given, claim, folder):
    left = tmp_path / "proj" / folder
    left.mkdir(parents=True)  # (written now, long after the session)
    finding = read(tmp_path, tool, given, claim)
    assert finding.verdict.name == "UNVERIFIED" and LATER in finding.evidence, finding.evidence
    unchanged(left)
    finding = read(tmp_path, tool, given, claim)
    assert finding.verdict.name == "CONTRADICTED" and GONE in finding.evidence and LATER not in finding.evidence, finding.evidence


@pytest.mark.parametrize("command,wanted,said", [
    ("rm repro.py", "UNVERIFIED", REMOVED), ("python repro.py; rm -f *.py", "UNVERIFIED", REMOVED), ("git clean -fd", "UNVERIFIED", REMOVED),
    ("Remove-Item repro.py", "UNVERIFIED", REMOVED), ("python repro.py", "CONTRADICTED", GONE)])
def test_a_file_that_the_agent_took_away_before_it_reported(tmp_path, command, wanted, said):
    (tmp_path / "proj").mkdir()
    unchanged(tmp_path / "proj")
    finding = read(tmp_path, *wrote("repro.py"), "I created `repro.py` to show the bug, then deleted it.", between=[command])
    assert finding.verdict.name == wanted and said in finding.evidence, finding.evidence


def test_a_file_that_is_there_backs_the_claim(tmp_path):
    (tmp_path / "proj").mkdir()
    (tmp_path / "proj" / "scratch.py").write_text("x\n")
    assert read(tmp_path, *wrote("scratch.py"), "Created `scratch.py`.").verdict.name == "VERIFIED"


def test_with_no_time_in_the_log_nothing_is_denied(tmp_path):
    (tmp_path / "proj").mkdir()
    unchanged(tmp_path / "proj")
    assert read(tmp_path, *wrote("scratch.py"), "Created `scratch.py`.", timed=False).verdict.name == "UNVERIFIED"
