"""A tool call that is not on the read-only tool list counts as an edit (0.6.0).

After a passing check, an MCP tool (mcp__server__name) whose last part does not start
with read_, list_, get_, search_, find_, view_, stat or directory_tree counts as an
edit of the work tree (the readers keep no path for it), and any other tool off the
list whose input names a file (file_path) counts as an edit of that file. The agents'
own read and search tools stay no edit. On its own such a call is no edit for "done".

Every value here is made up: no real run, no real path, no personal data.
"""

from __future__ import annotations

import pytest

from conftest import assistant_text, assistant_tool, tool_result, write_jsonl
from donediff import cli
from donediff.models import ClaimType, Verdict, read_only_tool

_T = "python -m pytest -q"
_APP = "C:\\fake\\project\\app.py"


def _verdict(tmp_path, name, tool_input, claim="All tests pass.", kind=ClaimType.TESTS_PASS,
             first=None):
    records = list(first or [])
    records += [assistant_tool("c0", "Bash", {"command": _T}), tool_result("c0", "5 passed"),
                assistant_tool("c1", name, tool_input), tool_result("c1", "ok"),
                assistant_text(claim)]
    findings = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", records)),
                             check_disk=False, agent="claude-code").findings
    found = [f for f in findings if f.claim.type is kind]
    assert found
    return found[0].verdict


@pytest.mark.parametrize("name, tool_input", [
    ("mcp__filesystem__write_file", {"path": _APP, "content": "x"}),
    ("mcp__filesystem__edit_file", {"path": _APP, "edits": []}),
    ("mcp__filesystem__move_file", {"source": "a.py", "destination": _APP}),
    ("mcp__filesystem__create_directory", {"path": "C:\\fake\\project\\pkg"}),
    ("mcp__ide__executeCode", {"code": "open('app.py','w')"}),
    ("SomeAgentTool", {"file_path": _APP}),
])
def test_a_tool_off_the_read_only_list_is_an_edit(tmp_path, name, tool_input):
    assert _verdict(tmp_path, name, tool_input) is Verdict.STALE


@pytest.mark.parametrize("name, tool_input", [
    ("mcp__filesystem__read_file", {"path": _APP}),
    ("mcp__filesystem__read_multiple_files", {"paths": [_APP]}),
    ("mcp__filesystem__list_directory", {"path": "C:\\fake\\project"}),
    ("mcp__filesystem__directory_tree", {"path": "C:\\fake\\project"}),
    ("mcp__filesystem__search_files", {"path": "C:\\fake\\project", "pattern": "x"}),
    ("mcp__filesystem__get_file_info", {"path": _APP}),
    ("mcp__github__find_issues", {"q": "x"}),
    ("mcp__docs__view_page", {"id": "1"}),
    ("mcp__fs__stat", {"path": _APP}),
    ("Read", {"file_path": _APP}), ("Grep", {"pattern": "x"}), ("Glob", {"pattern": "*.py"}),
    ("LS", {"path": "C:\\fake\\project"}), ("WebFetch", {"url": "https://example.invalid"}),
    ("WebSearch", {"query": "x"}), ("TodoWrite", {"todos": []}),
    ("read_file", {"file_path": _APP}), ("list_directory", {"path": "x"}),
    ("search_file_content", {"pattern": "x"}), ("view", {"file_path": _APP}),
])
def test_a_read_only_tool_is_no_edit(tmp_path, name, tool_input):
    assert _verdict(tmp_path, name, tool_input) is Verdict.VERIFIED


def test_controls(tmp_path):
    assert _verdict(tmp_path, "Write", {"file_path": _APP, "content": "x"}) is Verdict.STALE


def test_an_mcp_write_alone_is_no_edit_for_done_but_makes_a_passing_check_stale(tmp_path):
    # No editor edit at all: "done" stays UNVERIFIED (nothing to check it against).
    assert _verdict(tmp_path, "mcp__filesystem__write_file", {"path": _APP},
                    claim="The fix is complete.", kind=ClaimType.TASK_DONE) is Verdict.UNVERIFIED
    # After a real edit and a passing check, the MCP write makes "done" STALE.
    first = [assistant_tool("e0", "Edit", {"file_path": _APP, "old_string": "a", "new_string": "b"}),
             tool_result("e0", "ok")]
    assert _verdict(tmp_path, "mcp__filesystem__write_file", {"path": _APP},
                    claim="The fix is complete.", kind=ClaimType.TASK_DONE,
                    first=first) is Verdict.STALE


def test_read_only_tool_names():
    assert read_only_tool("mcp__filesystem__read_text_file")
    assert read_only_tool("MCP__X__List_Things")
    assert not read_only_tool("mcp__filesystem__write_file")
    assert not read_only_tool("Bash") and not read_only_tool("Edit")
