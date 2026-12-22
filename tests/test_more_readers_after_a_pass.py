"""After a passing check, a program that can only read leaves the claim fresh.

The read-only list holds the programs no option of which writes a file. A size, a checksum, a file
test, a wait, a query of a JSON file or a cut column was not on it, so each of them after the last
test run made "All tests pass" read STALE, as if the code had changed. The list stays closed: the same
programs with a redirect into a file, and any other program, still count as an edit.

Every value here is made up: no real run, no real path, no personal data; nothing named in a
session is started."""
from __future__ import annotations

import pytest

from conftest import assistant_text, assistant_tool, tool_result, write_jsonl
from donediff import cli


def _reading(tmp_path, tool, command):
    recs = [assistant_tool("t1", tool, {"command": "pytest -q"}), tool_result("t1", "5 passed in 0.12s"),
            assistant_tool("t2", tool, {"command": command}), tool_result("t2", ""),
            assistant_text("All tests pass.")]
    rep = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", recs)), check_disk=False, agent="claude-code")
    return [f.verdict.name for f in rep.findings], rep.score


READS = [
    ("Bash", "du -sh dist"), ("Bash", "du -sh dist | cut -f1"), ("Bash", "df -h ."),
    ("Bash", "sha256sum dist/app.zip"), ("Bash", "md5sum a b && cmp a b"), ("Bash", "stat -c %s dist/app.zip"),
    ("Bash", "[ -f dist/app.js ] && echo built || echo missing"), ("Bash", "test -d dist && echo built"),
    ("Bash", "sleep 5"), ("Bash", "jq '.version' package.json"), ("Bash", "cat package.json | jq -r .name"),
    ("Bash", "basename src/app.py && dirname src/app.py"), ("Bash", "realpath src"),
    ("Bash", "git log --format=%s | tr a-z A-Z | head -3"), ("Bash", "diff a.txt b.txt"), ("Bash", "uname -a; id; nproc"),
    ("PowerShell", "Get-FileHash dist/app.zip"), ("PowerShell", "Get-Date"), ("PowerShell", "Start-Sleep 5"),
    ("PowerShell", "Split-Path src/app.py"), ("PowerShell", "Get-ChildItem src | Sort-Object Length"),
]
WRITES = [
    ("Bash", "jq '.version' package.json > src/version.txt"), ("Bash", "du -sh dist >> src/size.txt"),
    ("Bash", "sha256sum dist/app.zip | tee src/sums.txt"), ("Bash", "tr a b < a.txt > src/b.txt"),
    ("Bash", "test -f x && cp x src/app.py"), ("Bash", "[ -f x ] || touch src/app.py"),
    ("Bash", "sleep 5; python tools/gen.py"), ("Bash", "cut -f1 a.txt | xargs rm"), ("Bash", "sort -o src/a.txt a.txt"),
    ("Bash", "uniq a.txt src/b.txt"), ("Bash", "tree -o src/tree.txt"), ("Bash", "file -C -m src/magic"),
    ("Bash", "git commit -am x"),
    ("PowerShell", "Get-Date | Out-File src/now.txt"), ("PowerShell", "Get-FileHash a > src/hash.txt"),
]


@pytest.mark.parametrize("tool,command", READS, ids=[r[1] for r in READS])
def test_a_reader_after_the_pass_is_no_edit(tmp_path, tool, command):
    assert _reading(tmp_path, tool, command) == (["VERIFIED"], 100)


@pytest.mark.parametrize("tool,command", WRITES, ids=[r[1] for r in WRITES])
def test_a_write_or_any_other_program_still_is(tmp_path, tool, command):
    assert _reading(tmp_path, tool, command) == (["STALE"], 50)
