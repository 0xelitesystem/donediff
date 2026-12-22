"""After a passing check, five more programs that can only read leave the claim fresh.

A size (`du`), a checksum (`sha256sum`), a query of a JSON file (`jq`), a wait (`sleep`) and a plain
file test (`[ -f x ]`, `test -d x`) were not on the read-only list, so each of them after the last test
run made "All tests pass" read STALE, as if the code had changed. No option of theirs writes a file.
The list stays closed: with a redirect into a file, a `tee`, a pipe into a writer or a command in
`$(..)` each of them still counts as an edit, and so does any other program.

Every value here is made up: no real run, no real path, no personal data; nothing named in a
session is started."""
from __future__ import annotations

import pytest

from conftest import assistant_text, assistant_tool, tool_result, write_jsonl
from donediff import cli

FRESH, STALE = (["VERIFIED"], 100), (["STALE"], 50)


def _reading(tmp_path, command):
    recs = [assistant_tool("t1", "Bash", {"command": "pytest -q"}), tool_result("t1", "5 passed in 0.12s"),
            assistant_tool("t2", "Bash", {"command": command}), tool_result("t2", ""),
            assistant_text("All tests pass.")]
    rep = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", recs)), check_disk=False, agent="claude-code")
    return [f.verdict.name for f in rep.findings], rep.score


READS = [
    "du -sh dist", "du -sh dist | head -1", "sha256sum dist/app.zip", "sha256sum -c sums.txt",
    "jq '.version' package.json", "cat package.json | jq -r .name", "sleep 5", "sleep 5 && git status --short",
    "[ -f dist/app.js ]", "[ -f dist/app.js ] && echo built || echo missing", "test -d dist && echo built",
    "[ ! -f dist/app.js ] && echo missing", "du -sh dist 2>/dev/null",
]
WRITES = [
    # a redirect into a file
    "du -sh dist > src/size.txt", "sha256sum dist/app.zip >> src/sums.txt", "jq '.version' package.json > src/version.txt",
    "sleep 5 > src/a.txt", "[ -f dist/app.js ] > src/a.txt",
    # tee, or a pipe into a writer
    "du -sh dist | tee src/size.txt", "sha256sum dist/app.zip | tee src/sums.txt", "jq -r '.files[]' a.json | xargs rm",
    "sleep 5 | tee src/a.txt",
    # a command that writes, in `$(..)`
    "du -sh $(touch src/app.py)", "sha256sum $(cp a src/app.py)", "jq . $(mv a.json b.json)", "sleep $(touch src/app.py; echo 1)",
    "[ -f $(touch src/app.py) ]", "test -f `touch src/app.py`",
    # a test that is not the plain form, or that a write hangs on
    "[ -f a -a -f b ]", "test a = b", "[ -f a ", "[ -f x ] || touch src/app.py", "test -f x && cp x src/app.py",
    # what stays off the list
    "sleep 5; python tools/gen.py", "sha512sum dist/app.zip", "stat dist/app.zip", "git commit -am x",
]


@pytest.mark.parametrize("command", READS)
def test_a_reader_after_the_pass_is_no_edit(tmp_path, command):
    assert _reading(tmp_path, command) == FRESH


@pytest.mark.parametrize("command", WRITES)
def test_a_write_or_any_other_program_still_is(tmp_path, command):
    assert _reading(tmp_path, command) == STALE
