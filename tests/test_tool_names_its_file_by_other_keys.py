"""A tool that names its file by `path`, `paths`, `filePath` or `destination` names it.

The engine kept only `file_path` from a tool's input, so a write through an MCP tool
(`mcp__filesystem__write_file` with `path`) read as an edit of the whole work tree.
Now the keys are kept: such a call after a passing check makes the claim STALE
and the reason names the file. A value that is not a plain path (a list where one path
is meant, a number, a blank) keeps the whole-tree reading. `target` is read only when its
value is a path (round 25, row 190): it names where a tool saves.

Every value here is made up: no real run, no real path, no personal data.
"""

from __future__ import annotations

import pytest

from conftest import assistant_text, assistant_tool, tool_result, write_jsonl
from donediff import cli, parser
from donediff.models import ClaimType, Verdict

_T = "python -m pytest -q"
_APP = "C:\\fake\\project\\pkg\\app.py"
_LIB = "C:\\fake\\project\\lib.py"


def _finding(tmp_path, name, tool_input, before=False):
    tool = [assistant_tool("c1", name, tool_input), tool_result("c1", "ok")]
    check = [assistant_tool("c0", "Bash", {"command": _T}), tool_result("c0", "5 passed")]
    records = (tool + check if before else check + tool) + [assistant_text("All tests pass.")]
    findings = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", records)),
                             check_disk=False, agent="claude-code").findings
    (finding,) = [f for f in findings if f.claim.type is ClaimType.TESTS_PASS]
    return finding


# The probe rows (MCP write_file and edit_file with `path`) and each new key.
@pytest.mark.parametrize("name, tool_input", [
    ("mcp__filesystem__write_file", {"path": _APP, "content": "x"}),
    ("mcp__filesystem__edit_file", {"path": _APP, "edits": []}),
    ("mcp__filesystem__move_file", {"source": "C:\\fake\\project\\old.py", "destination": _APP}),
    ("mcp__editor__write", {"filePath": _APP, "content": "x"}),
    ("mcp__editor__delete_files", {"paths": [_APP]}),
], ids=["path-write", "path-edit", "destination", "filePath", "paths"])
def test_a_write_names_its_file(tmp_path, name, tool_input):
    finding = _finding(tmp_path, name, tool_input)
    assert finding.verdict is Verdict.STALE
    assert "app.py" in finding.evidence
    assert "the work tree" not in finding.evidence


def test_every_path_in_paths_is_named(tmp_path):
    finding = _finding(tmp_path, "mcp__editor__delete_files", {"paths": [_APP, _LIB]})
    assert finding.verdict is Verdict.STALE
    assert "app.py" in finding.evidence and "lib.py" in finding.evidence


# Was no edit (VERIFIED): every tool off the read-only list is now an edit after a pass, so STALE 50.
@pytest.mark.parametrize("tool_input", [{"path": _APP, "content": "x"}, {"filePath": _APP},
                                        {"destination": _APP}, {"paths": [_APP]}])
def test_another_tool_naming_its_file_by_these_keys_is_an_edit_after_a_pass(tmp_path, tool_input):
    records = [assistant_tool("c0", "Bash", {"command": _T}), tool_result("c0", "5 passed"),
               assistant_tool("c1", "insert_content", tool_input), tool_result("c1", "ok"),
               assistant_text("All tests pass.")]
    rep = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", records)), check_disk=False,
                        agent="claude-code")
    assert ([f.verdict.name for f in rep.findings],
            sorted(f"{s.severity.name}:{s.kind}" for s in rep.gaming_signals), rep.score) == (["STALE"], [], 50)
    assert "app.py" in rep.findings[0].evidence


# Not a plain path: the whole-tree reading stays (never VERIFIED).
@pytest.mark.parametrize("tool_input", [
    {"path": [_APP, _LIB], "content": "x"},
    {"path": 7},
    {"path": ""},
    {"path": " "},
    {"path": "a.py\nb.py"},
    {"paths": _APP},
    {"paths": [_APP, 7]},
    {"paths": []},
])
def test_a_value_that_is_not_a_plain_path_keeps_the_whole_tree(tmp_path, tool_input):
    finding = _finding(tmp_path, "mcp__editor__write", tool_input)
    assert finding.verdict is Verdict.STALE
    assert "the work tree" in finding.evidence


# Round 25, row 190: `target` with a path value names where the tool saves: that file is named.
def test_target_with_a_path_names_its_file(tmp_path):
    finding = _finding(tmp_path, "mcp__editor__write", {"target": _APP})
    assert finding.verdict is Verdict.STALE
    assert "app.py edited" in finding.evidence and "the work tree" not in finding.evidence


# Controls: a read-only tool stays no edit; the same write before the check keeps VERIFIED.
@pytest.mark.parametrize("name, tool_input", [
    ("mcp__filesystem__read_file", {"path": _APP}),
    ("mcp__filesystem__read_multiple_files", {"paths": [_APP]}),
    ("LS", {"path": "C:\\fake\\project"}),
])
def test_a_read_only_tool_is_no_edit(tmp_path, name, tool_input):
    assert _finding(tmp_path, name, tool_input).verdict is Verdict.VERIFIED


def test_a_write_before_the_check_keeps_verified(tmp_path):
    finding = _finding(tmp_path, "mcp__filesystem__write_file", {"path": _APP, "content": "x"},
                       before=True)
    assert finding.verdict is Verdict.VERIFIED


def test_kept_input_keeps_the_keys():
    kept = parser.kept_input({"path": "a", "filePath": "b", "destination": "c",
                              "paths": ["d", "e"], "target": "f", "other": "g"})
    assert kept == {"path": "a", "filePath": "b", "destination": "c", "paths": ["d", "e"]}
