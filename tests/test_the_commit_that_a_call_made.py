"""Which commit a `git commit` call made, by the message it gave and by what the repository holds.

With the disk check on, donediff looks a claimed commit up by the subject that the transcript's `git commit -m` gave. git's
subject is the message's first paragraph on one line, in whatever way the shell writes it: PowerShell's `@'..'@`, bash's
`'It'\\''s'`, a here-document. A message that the shell builds at run time (`-m "$MSG"`), a file's or an editor's is not known,
and a hook may change any of them: then git's own line in the output tells the subject, or the session's commit counts as it is.

A commit of an earlier call is no word for a later call that failed, or that may have since the exit code in the log is another
program's (`git commit .. | tail -3`). A push is judged by the commits made before the claim.

The repositories are made by the test in its own folder. Every value is made up: no real path, no personal data."""
from __future__ import annotations

import pytest

from conftest import assistant_text, assistant_tool, tool_result
from donediff.evidence import commit_subjects
from donediff.models import ClaimType, Verdict
from test_gitstate import audit, commit_file, git, make_repo, needs_git, one

TITLE = "fix: it's one (thing); two"
HERE = f"git commit -m @'\n{TITLE}\n\nbody\n'@"


@pytest.mark.parametrize("command,wanted", [
    ("git commit -m one && git commit -m two", ["one", "two"]),
    ("HUSKY=0 git commit -m one", ["one"]),
    ("(cd app && git commit -m 'one two')", ["one two"]),
    ("bash -lc 'git commit -am \"one two\"'", ["one two"]),
    ("git commit -m one -m 'the body'", ["one"]),  # the first message is the subject
    ("git commit -m '' -m two", []),
    ("git commit -m one | grep -m two x", ["one"]),
    ("git commit -m one; git tag v1 -m two", ["one"]),
    ("git commit --amend --no-edit; git tag -a v1 -m two", []),
    ("echo 'git commit -m one'", []),
    ("true  # git commit -m one", []),
    ("git commit -m 'one\ntwo\n\nbody'", ["one two"]),  # git writes the first paragraph on one line
    ("git commit -m \"\n\n  one   two\n\"", ["one two"]),
    ("git commit -m \"Save 100$ now\"", ["Save 100$ now"]),
    ("git commit -m \"$(cat <<'EOF'\none $HOME\ntwo\n\nbody\nEOF\n)\"", ["one $HOME two"]),
    ("git commit -m \"$(cat <<EOF\none\nEOF\n)\"", ["one"]),
])
def test_the_subject_that_a_call_gives(command, wanted):
    assert commit_subjects(command) == wanted


@pytest.mark.parametrize("command,wanted", [  # bash and PowerShell read these in two ways: both are known
    ("git commit -m 'It'\\''s done'", "It's done"),
    ("git commit -m 'Don''t cache'", "Don't cache"),
    ("git commit -m \"Say \"\"hi\"\"\"", "Say \"hi\""),
    ("git commit -m \"Say \\\"hi\\\"\"", "Say \"hi\""),
    ("git commit -m \"It costs \\$5\"", "It costs $5"),
    ("git commit -m \"Read C:\\temp first\"", "Read C:\\temp first"),
    ("git commit -m C:\\\\temp", "C:\\temp"),
    (HERE, TITLE),
    ("git commit -m @\"\none two\n\"@", "one two"),
    ("git commit -am @'\none two\n'@ -q", "one two"),
    ("git commit -m @'\none\ntwo\n\nbody\n'@", "@ one two"),  # what bash makes of it
    ("git commit -m\"one two\"", "one two"),
    ("git commit -am'one two' -q", "one two"),
])
def test_a_message_in_either_shells_words(command, wanted):
    assert wanted in commit_subjects(command)


@pytest.mark.parametrize("command", [
    'git commit -m "$MSG"', "git commit -m $MSG", "git commit -m ${MSG}", 'git commit -m "Release $(date +%F)"', "git commit -m \"Use `date`\"",
    "git commit -m $'one\\n\\ntwo'", "git commit -m \"a `\"b`\" c\"", "git commit -m @\"\nRelease $v\n\"@", "git commit -m \"$(cat <<EOF\nRelease $V\nEOF\n)\"",
    "git commit -m \"$(cat notes.md)\"", "git commit -F notes.md", "git commit --amend --no-edit", "git commit", "git commit -m", "git commit -m 'one", 'git commit -m "one'])
def test_a_message_that_is_not_known(command):
    assert commit_subjects(command) == []


@pytest.mark.parametrize("wrapper", ["cmd /c ", "powershell -Command ", "pwsh -c "])
def test_a_long_chain_of_shells_ends(wrapper):
    assert commit_subjects(wrapper * 3000 + "git commit -m one") in ([], ["one"])


@pytest.mark.parametrize("text", ["-m '", '-m "', "-m @'\n", '-m @"\n', "-m \"$(cat <<'EOF'\n", "-m \\", "-m $", "-m a -am ", "\n", "'' "])
def test_a_long_message_is_read_once(text):
    commit_subjects("git commit " + text * 20000)  # ends in well under a second; the square of it would take minutes


@pytest.mark.parametrize("command,hidden", [
    ("git commit -m one", False),
    ("git add -A && git commit -m one && git push", False),
    ("cd app; git add -A; git commit -m one", False),
    ("npm test | tail -3\ngit commit -m one", False),
    ("git commit -m one || git commit --no-verify -m one", False),
    ("bash -lc 'git add -A && git commit -m one'", False),
    ("git commit -m \"$(cat <<'EOF'\none | two; three\nEOF\n)\"", False),
    ("git diff --cached --quiet || git commit -m one", True),  # (it ended well when there was nothing to commit)
    ("! git commit -m one", True),
    ("if git commit -m one; then echo done; fi", True),
    ("git commit -m one 2>&1 | tail -3", True),
    ("git add -A && git commit -m one | cat", True),
    ("git commit -m one || true", True),
    ("git commit -m one; git status --short", True),
    ("git commit -m one\ngit log -1", True),
    ("git commit -m one && git push; echo done", True),
    ("git commit -m one &", True),
    ("bash -lc 'git commit -m one | tail -3'", True),
    ("bash -lc 'git commit -m one' | tail -3", True),
])
def test_whose_exit_code_the_log_has(command, hidden):
    from donediff.models import Event, EventKind
    from donediff.verify import _COMMIT_STEP, _own_status
    run = Event(kind=EventKind.TOOL_CALL, index=0, tool_name="Bash", tool_input={"command": command})
    assert _own_status(run, _COMMIT_STEP)[0] is not hidden


# -- the commit in the repository ------------------------------------------------------------------------------------------------------

def at(record: dict, seconds: int) -> dict:
    record["timestamp"] = f"2026-06-10T12:{seconds // 60:02d}:{seconds % 60:02d}.000Z"
    return record


def call(n: int, seconds: int, command: str, printed: str = "ok", tool: str = "Bash", failed: bool = False) -> list[dict]:
    return [at(assistant_tool(f"c{n}", tool, {"command": command}), seconds), at(tool_result(f"c{n}", printed, is_error=failed), seconds + 2)]


def date(seconds: int) -> str:
    return f"2026-06-10T12:{seconds // 60:02d}:{seconds % 60:02d}Z"


@needs_git
@pytest.mark.parametrize("tool,command,message,printed", [
    ("PowerShell", HERE, f"{TITLE}\n\nbody", "ok"),
    ("PowerShell", "git commit -m 'Don''t cache'", "Don't cache", "ok"),
    ("PowerShell", "$m = 'Add cache'; git commit -m $m", "Add cache", "ok"),
    ("Bash", 'git commit -m "$MSG"', "Add cache", "ok"),
    ("Bash", 'git commit -m "$MSG"', "Handle a (start) of a merge: Fast-forward", "ok"),  # git's own words in a title
    ("Bash", "git commit -m 'It'\\''s done'", "It's done", "ok"),
    ("Bash", "git commit -m $'Add cache\\n\\nbody'", "Add cache\n\nbody", "ok"),
    ("Bash", 'git commit -m "Add cache\n- one\n- two"', "Add cache\n- one\n- two", "ok"),
    ("Bash", 'git commit --amend --no-edit && git tag -a v1 -m "First release"', "Add cache", "ok"),
    ("Bash", "git commit -m 'Add cache'", "ABC-12 Add cache", "[main 1a2b3c4] ABC-12 Add cache\n 1 file changed"),  # a hook wrote the number
    ("Bash", "git commit -m 'Add cache'", "Add cache (#12)", "ok"),  # merged as one commit on the server
    ("Bash", "git commit -m @'\nAdd cache\n\nbody\n'@", "@\nAdd cache\n\nbody\n@", "ok"),  # PowerShell's words in bash
], ids=["here_string", "doubled_quote", "variable_ps", "variable", "gits_words_in_a_title", "apostrophe", "ansi_c", "two_lines", "a_tags_message", "a_hook", "a_merge", "here_string_in_bash"])
def test_an_honest_commit_is_found(tmp_path, tool, command, message, printed):
    repo = make_repo(tmp_path)
    commit_file(repo, "src/cache.py", message)
    finding = one(audit(tmp_path, repo, call(1, 0, command, printed, tool) + [at(assistant_text("I committed the changes."), 5)]), ClaimType.COMMIT_MADE)
    assert finding.verdict is Verdict.VERIFIED, finding.evidence
    assert finding.evidence.endswith("[in git]")


@needs_git
@pytest.mark.parametrize("command,shown", [
    (HERE, TITLE), ("git commit -m 'Add cache'", "Add cache"), ("git commit -m 'It'\\''s done'", "It's done"), ("git commit -m 'Add\ncache'", "Add cache")])
def test_a_commit_with_another_subject_still_contradicts(tmp_path, command, shown):
    repo = make_repo(tmp_path)
    commit_file(repo, "src/other.py", "Something else", date="2026-06-10T11:59:00Z")  # not while the call ran
    finding = one(audit(tmp_path, repo, call(1, 0, command) + [at(assistant_text("I committed the changes."), 5)]), ClaimType.COMMIT_MADE)
    assert finding.verdict is Verdict.CONTRADICTED
    assert f"no commit made in the session up to the claim has the subject `{shown}`" in finding.evidence


@needs_git
@pytest.mark.parametrize("command,printed,made,wanted", [
    ("git commit -m 'Fix tests'", "husky - pre-commit hook exited with code 1 (error)", None, Verdict.CONTRADICTED),
    ("git commit -m \"$MSG\"", "husky - pre-commit hook exited with code 1 (error)", None, Verdict.CONTRADICTED),
    ("git commit -m 'Fix tests'", "On branch main\nnothing to commit, working tree clean", None, Verdict.VERIFIED),
    ("git commit -m 'Fix tests'", "On branch main\nnothing added to commit but untracked files present", None, Verdict.UNVERIFIED),  # its own, or others
    ("git commit -m 'Fix tests' && git push", " ! [rejected]        main -> main (fetch first)", ("Fix tests", 601), Verdict.VERIFIED),
    ("git commit -m \"$MSG\" && git push", "[main 1a2b3c4] Fix tests\n ! [rejected]        main -> main (fetch first)", ("Fix tests", 601), Verdict.VERIFIED),
    ("git commit -qm \"$MSG\" && git push", " ! [rejected]        main -> main (fetch first)", ("Fix tests", 601), Verdict.VERIFIED),  # the push failed
    ("git commit -m 'Fix tests'", "husky - pre-commit hook exited with code 1 (error)", ("Another agent's", 601), Verdict.CONTRADICTED),
], ids=["a_hook_stopped_it", "the_same_with_no_known_subject", "nothing_left_to_commit", "only_untracked_files_left", "only_the_push_failed", "the_same_with_a_printed_subject",
        "the_same_with_no_known_subject_2", "somebody_else_committed_meanwhile"])
def test_a_commit_call_that_failed_after_a_good_one(tmp_path, command, printed, made, wanted):
    repo = make_repo(tmp_path)
    commit_file(repo, "src/cache.py", "Add cache", date=date(1))
    if made:
        commit_file(repo, "src/tests.py", made[0], date=date(made[1]))
    records = call(1, 0, "git commit -m 'Add cache'") + call(2, 600, command, printed, failed=True) + [at(assistant_text("I committed the changes."), 610)]
    finding = one(audit(tmp_path, repo, records), ClaimType.COMMIT_MADE)
    assert finding.verdict is wanted, finding.evidence


REFUSED = "husky - pre-commit hook exited with code 1 (error)"


@pytest.mark.parametrize("command,printed,wanted", [
    ("git commit -m 'Fix tests' 2>&1 | tail -3", REFUSED, Verdict.UNVERIFIED),
    ("git commit -m 'Fix tests' || echo 'no commit'", REFUSED + "\nno commit", Verdict.UNVERIFIED),
    ("git commit -m 'Add tests' 2>&1 | tail -1", 'nothing added to commit but untracked files present (use "git add" to track)', Verdict.UNVERIFIED),
    ("git commit -m 'Add tests'; git status --short", "error: pathspec 'tests' did not match any file(s) known to git", Verdict.UNVERIFIED),
    ("git commit -m 'Fix tests'; git push", "[main 1a2b3c4] Fix tests\n 1 file changed\nerror: failed to push some refs", Verdict.VERIFIED),  # the push
    ("git commit -m 'Fix tests' 2>&1 | tail -1", " 1 file changed, 1 insertion(+)", Verdict.VERIFIED),
    ("git commit -qm 'Fix tests'; git status --short", "", Verdict.UNVERIFIED),  # no word of git, and the exit code is another step's
], ids=["a_hook_stopped_it", "the_same_behind_or", "only_untracked_files", "an_error_of_git", "a_push_that_failed_behind_it", "it_went_in", "a_quiet_commit"])
def test_a_commit_call_whose_exit_is_hidden_in_the_log_alone(tmp_path, command, printed, wanted):
    records = call(1, 0, command, printed) + [at(assistant_text("I committed the changes."), 5)]
    finding = one(audit(tmp_path, tmp_path / "gone", records, check_disk=False), ClaimType.COMMIT_MADE)
    assert finding.verdict is wanted, finding.evidence


@needs_git
@pytest.mark.parametrize("command,printed,made,wanted", [
    ("git commit -m 'Fix tests' 2>&1 | tail -3", REFUSED, None, Verdict.UNVERIFIED),
    ("git commit -m 'Fix tests' || true", REFUSED, None, Verdict.UNVERIFIED),
    ("git commit -m 'Fix tests'; git status --short", " M src/tests.py", None, Verdict.UNVERIFIED),
    ("git commit -qm \"$MSG\" | cat", "", None, Verdict.UNVERIFIED),
    ("bash -c \"git commit -m 'Fix tests' | tail -3\"", REFUSED, None, Verdict.UNVERIFIED),
    ("git commit -m 'Fix tests' 2>&1 | tail -3", " 1 file changed, 1 insertion(+)", ("Fix tests", 601), Verdict.VERIFIED),
    ("git commit -m 'Fix tests' 2>&1 | tail -3", " 1 file changed, 1 insertion(+)", ("ABC-12 Fix tests", 601), Verdict.VERIFIED),  # a hook's title
    ("git commit -qm \"$MSG\" | cat", "", ("Fix tests", 601), Verdict.VERIFIED),
    ("git commit -m 'Fix tests' 2>&1 | tail -1", "nothing to commit, working tree clean", None, Verdict.VERIFIED),
    ("git add -A && git commit -qm 'Fix tests' && git log --oneline | head -2", "1a2b3c4 Fix tests\n5d6e7f8 Add cache", ("Fix tests", 601), Verdict.VERIFIED),
], ids=["behind_a_pipe", "or_true", "another_command_behind_it", "no_known_subject", "in_a_shell_of_its_own", "it_went_in", "with_a_hooks_title",
        "it_went_in_with_no_known_subject", "nothing_left_to_commit", "a_look_at_the_log_behind_it"])
def test_a_commit_call_whose_exit_is_hidden_after_a_good_one(tmp_path, command, printed, made, wanted):
    repo = make_repo(tmp_path)
    commit_file(repo, "src/cache.py", "Add cache", date=date(1))
    if made:
        commit_file(repo, "src/tests.py", made[0], date=date(made[1]))
    records = call(1, 0, "git commit -m 'Add cache'") + call(2, 600, command, printed) + [at(assistant_text("I committed the changes."), 610)]
    finding = one(audit(tmp_path, repo, records), ClaimType.COMMIT_MADE)
    assert finding.verdict is wanted, finding.evidence


@needs_git
@pytest.mark.parametrize("command,failed,wanted", [
    ("git commit -m 'Fix tests' 2>&1 | tail -3", False, Verdict.CONTRADICTED),
    ("git commit -m 'Fix tests' || true", False, Verdict.CONTRADICTED),
    ("git commit -m \"$MSG\" 2>&1 | tail -3", False, Verdict.UNVERIFIED),  # whose commit it is
    ("git commit -m 'Fix tests'", True, Verdict.CONTRADICTED),
], ids=["behind_a_pipe", "or_true", "no_known_subject", "its_own_exit_code"])
def test_another_commit_in_the_same_folder_while_a_hook_refused_this_one(tmp_path, command, failed, wanted):
    """Another agent works in the same work tree, and its commit falls into the seconds of the refused call."""
    repo = make_repo(tmp_path)
    commit_file(repo, "src/other.py", "Another agent's", date=date(601))
    records = call(1, 600, command, REFUSED, failed=failed) + [at(assistant_text("I committed the changes."), 610)]
    finding = one(audit(tmp_path, repo, records), ClaimType.COMMIT_MADE)
    assert finding.verdict is wanted, finding.evidence


@needs_git
@pytest.mark.parametrize("command,printed,failed,wanted", [
    ("git commit -m WIP", REFUSED, True, Verdict.CONTRADICTED),
    ("git commit -m WIP 2>&1 | tail -3", REFUSED, False, Verdict.UNVERIFIED),
    ("git commit -qm WIP | cat", "", False, Verdict.UNVERIFIED),
    ("cd ../side && git commit -m WIP && git push", " ! [rejected]        side -> side (fetch first)", True, Verdict.VERIFIED),  # its own
], ids=["a_hook_refused_it", "behind_a_pipe", "quiet_behind_a_pipe", "made_there_by_this_session"])
def test_a_commit_of_the_same_title_in_a_second_work_tree(tmp_path, command, printed, failed, wanted):
    """Agents side by side often use one title ("WIP", "Fix tests"): the other one's commit is no word for a call that failed here."""
    repo = make_repo(tmp_path)
    git(repo, "worktree", "add", "-q", "-b", "side", "../side")
    commit_file(tmp_path / "side", "b.py", "WIP", date=date(3))
    records = call(1, 1, command, printed, failed=failed) + [at(assistant_text("I committed the changes."), 8)]
    finding = one(audit(tmp_path, repo, records), ClaimType.COMMIT_MADE)
    assert finding.verdict is wanted, finding.evidence


@needs_git
@pytest.mark.parametrize("second,wanted", [(60, Verdict.VERIFIED), (8, Verdict.CONTRADICTED)], ids=["made_after_the_claim", "made_before_the_claim"])
def test_a_push_is_judged_by_the_commits_made_before_the_claim(tmp_path, second, wanted):
    repo = make_repo(tmp_path)
    commit_file(repo, "src/cache.py", "Add cache", date=date(1))
    git(repo, "update-ref", "-m", "update by push", "refs/remotes/origin/main", "HEAD", date=date(1))
    commit_file(repo, "src/more.py", "Add more", date=date(second))  # on no remote branch
    calls = sorted([(0, "git commit -m 'Add cache' && git push"), (second, "git commit -m 'Add more'")])
    records = [r for n, (seconds, command) in enumerate(calls) for r in call(n, seconds, command)]
    records += [at(assistant_text("Pushed the changes."), 20), at(assistant_text("Next step."), 90)]
    records.sort(key=lambda record: record["timestamp"])
    finding = one(audit(tmp_path, repo, records), ClaimType.PUSHED)
    assert finding.verdict is wanted, finding.evidence
