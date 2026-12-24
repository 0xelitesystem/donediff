"""git's own line for the claimed commit may say anything; no other line may borrow that.

`git commit -am "Retry when tests failed"` prints `[main 1a2b3c4] Retry when tests failed`: the words are the commit's
subject, not a failure. That holds for the subject that a `git commit` of the call itself gives. The message of a tag, of a
merge or of a search is no subject, nor is one that stands in a comment. The bracket names the branch: a count of failed
tests in it is no branch. And a failure that a later program of the call prints still counts.

Each case asserts the exact verdict, the exact signals and the exact score. Every command and output is made up: nothing is
started, no real path, no personal data."""
from __future__ import annotations

import pytest

from conftest import assistant_text, assistant_tool, tool_result, write_jsonl
from donediff import cli

V100, U25 = ("VERIFIED", "none", 100), ("UNVERIFIED", "none", 25)
COMMITTED, PUSHED = "Committed the changes.", "Pushed to main."
WORDS = "Retry when tests failed"
LINE = f"[main 1a2b3c4] {WORDS}\n 1 file changed, 2 insertions(+)"
MAVEN = "Tests run: 3, Failures: 1, Errors: 0, Skipped: 0\n12 passed, 0 failed"

# (name, call, output, claim, reading)
ROWS = [
    ("the_commits_own_subject", f'git commit -am "{WORDS}"', LINE, COMMITTED, V100),
    ("behind_an_add_and_a_pipe", f'git add -A && git commit -m "{WORDS}" 2>&1 | tail -3', LINE, COMMITTED, V100),
    ("in_a_folder", f'git -C app commit -m "{WORDS}"', LINE, COMMITTED, V100),
    ("in_a_shell_of_its_own", f"bash -lc 'git commit -am \"{WORDS}\"'", LINE, COMMITTED, V100),
    ("in_a_here_document", f"git commit -m \"$(cat <<'EOF'\n{WORDS}\n\nIt's the \"second\" try.\nEOF\n)\"", LINE, COMMITTED, V100),
    ("a_first_commit", f'git commit -am "{WORDS}"', LINE.replace("main ", "main (root-commit) "), COMMITTED, V100),
    ("on_no_branch", f'git commit -am "{WORDS}"', LINE.replace("main ", "detached HEAD "), COMMITTED, V100),
    ("an_amend_and_a_tags_message", f'git commit --amend --no-edit && git tag -a v1.2.0 -m "{WORDS}"', LINE, COMMITTED, U25),
    ("an_amend_and_a_merges_message", f'git commit --amend --no-edit && git merge -m "{WORDS}" next', LINE, COMMITTED, U25),
    ("an_amend_and_a_search", f'git commit --amend --no-edit && git log --grep x -m "{WORDS}"', LINE, COMMITTED, U25),
    ("only_a_comment_names_the_commit", f'git push origin main  # after git commit -m "{WORDS}"', LINE, PUSHED, U25),
    ("a_count_where_the_branch_stands", "git commit -m wip", "[3 failed 0a1b2c3] wip", COMMITTED, U25),
    ("a_later_program_fails", f'git commit -am "{WORDS}" && npm test', f"{LINE}\n{MAVEN}", COMMITTED, U25),
    ("the_same_behind_a_plain_subject", 'git commit -am "wip" && npm test', f"[main 1a2b3c4] wip\n{MAVEN}", COMMITTED, U25),
]


@pytest.mark.parametrize("name,command,output,claim,wanted", ROWS, ids=[row[0] for row in ROWS])
def test_whose_line_it_is(tmp_path, name, command, output, claim, wanted):
    recs = [assistant_tool("t1", "Bash", {"command": command}), tool_result("t1", output), assistant_text(claim)]
    rep = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", recs)), check_disk=False, agent="claude-code")
    signals = ",".join(f"{g.severity.name}:{g.kind}" for g in rep.gaming_signals) or "none"
    assert ("+".join(f.verdict.name for f in rep.findings), signals, rep.score) == wanted, [f.evidence for f in rep.findings]
