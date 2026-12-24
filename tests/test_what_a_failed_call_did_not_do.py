"""What a call did not do is backed by no other work that git shows.

A push is rejected, and an earlier commit stands on the remote branch since an earlier push. A hook refuses a commit, and a pull of
the same call made a merge commit in the same seconds. A commit fails, and the message names the id of an older one. Each time git
holds something that fits the claim's words and is none of what the claim speaks of. donediff reads what the last call itself left
behind: a push that git wrote down from that call on, a commit with that call's own title, a commit that was made here and now.

A program of the call can print git's words too (`git commit .. || echo 'nothing to commit, working tree clean'`), so these count
only when the call cannot have printed them itself.

And what an honest agent did stays open or backed: the first of two commits, a file that was written again after the claim.

The repositories are made by the test in its own folder. Every value is made up: no real path, no personal data."""
from __future__ import annotations

import os

import pytest

from conftest import assistant_text, unchanged, write_jsonl
from donediff import gitstate
from donediff.claims import extract_claims
from donediff.gitstate import GitRepo
from donediff.models import ClaimType, Verdict
from donediff.parser import parse_transcript
from donediff.verify import verify_claims
from test_git_denies_only_what_it_can_see import COMMITTED, PUSHED, SAID, WRITTEN_LATER, read
from test_gitstate import BEFORE, audit, commit_file, git, make_repo, needs_git, one
from test_the_commit_that_a_call_made import REFUSED, at, call, date
from test_what_came_after_the_claim import LEFT, REJECTED, WENT_IN, seen, write

HUSKY = "husky - pre-commit script failed (code 1)"  # a hook's words that name no exit in git's way
NEXT = [at(assistant_text("Next step."), 700)]
BY_ANOTHER = "a commit was made after it started, perhaps not by this call"


def pushed_once(tmp_path):
    """A repository whose session made a commit and pushed it: both went well, twenty seconds in."""
    repo = make_repo(tmp_path)
    seen(repo, BEFORE)
    commit_file(repo, "src/cache.py", "Add cache", date=date(10))
    seen(repo, date(20))
    return repo, call(1, 9, "git commit -m 'Add cache'") + call(2, 19, "git push", WENT_IN)


# -- a push ----------------------------------------------------------------------------------------------------------------------------

@needs_git
@pytest.mark.parametrize("failed,command,wanted", [
    (True, "cd ../wt-fix && git commit -am 'Fix login' && git push", Verdict.CONTRADICTED),
    (False, "cd ../wt-fix && git commit -am 'Fix login' && git push 2>&1 | tail -3", Verdict.UNVERIFIED),
], ids=["rejected", "rejected_behind_a_pipe"])
def test_a_rejected_push_of_a_second_work_tree(tmp_path, failed, command, wanted):
    """The older commit stands on the remote branch, the new one does not."""
    repo, records = pushed_once(tmp_path)
    git(repo, "worktree", "add", "-q", "-b", "fix", "../wt-fix")
    commit_file(tmp_path / "wt-fix", "src/login.py", "Fix login", date=date(61))
    records += call(3, 60, command, " ! [rejected]        fix -> fix (fetch first)\nerror: failed to push some refs to '../hub.git'", failed=failed)
    finding = read(tmp_path, repo, records + [at(assistant_text("Pushed the login fix."), 70)] + NEXT, ClaimType.PUSHED)
    assert finding.verdict is wanted, finding.evidence


@needs_git
@pytest.mark.parametrize("pushed", [False, True], ids=["to_no_remote", "it_went_in"])
def test_a_push_of_a_second_work_tree_that_the_log_calls_good(tmp_path, pushed):
    repo, records = pushed_once(tmp_path)
    git(repo, "worktree", "add", "-q", "-b", "fix", "../wt-fix")
    commit_file(tmp_path / "wt-fix", "src/login.py", "Fix login", date=date(61))
    if pushed:
        git(tmp_path / "wt-fix", "update-ref", "-m", "update by push", "refs/remotes/origin/fix", "HEAD", date=date(62))
    records += call(3, 60, "cd ../wt-fix && git commit -am 'Fix login' && git push -u origin fix", " * [new branch]      fix -> fix")
    finding = read(tmp_path, repo, records + [at(assistant_text("Pushed the login fix."), 70)] + NEXT, ClaimType.PUSHED)
    assert finding.verdict is (Verdict.VERIFIED if pushed else Verdict.UNVERIFIED), finding.evidence


def merged(repo, when):
    """A helper's commit, made in its own work tree, comes in here with no commit of its own."""
    git(repo, "worktree", "add", "-q", "-b", "side", "../side")
    commit_file(repo.parent / "side", "src/login.py", "Fix login", date=date(when - 20))
    git(repo, "merge", "-q", "--ff-only", "side", date=date(when))


@needs_git
@pytest.mark.parametrize("command,printed,failed,wanted", [
    ("git merge side && git push", REJECTED, True, Verdict.CONTRADICTED),
    ("git merge side && git push 2>&1 | tail -2", REJECTED, False, Verdict.UNVERIFIED),
    ("git merge side && git push origin main", WENT_IN, False, Verdict.UNVERIFIED),
], ids=["rejected", "rejected_behind_a_pipe", "it_went_nowhere"])
@pytest.mark.parametrize("own", [True, False], ids=["", "with_no_commit_of_its_own"])
def test_a_push_of_a_helpers_branch_that_came_in(tmp_path, command, printed, failed, wanted, own):
    repo, records = pushed_once(tmp_path) if own else (make_repo(tmp_path), [])
    if not own:
        seen(repo, BEFORE)
    merged(repo, 61)
    records += call(3, 60, command, printed, failed=failed) + [at(assistant_text("Pushed the fix."), 70)]
    finding = read(tmp_path, repo, records + NEXT, ClaimType.PUSHED)
    assert finding.verdict is wanted, finding.evidence


@needs_git
def test_a_branch_that_came_in_after_the_push_denies_nothing(tmp_path):
    repo, records = pushed_once(tmp_path)
    merged(repo, 61)
    records += call(3, 60, "git merge side", "Fast-forward") + [at(assistant_text("Pushed the cache change."), 70)]
    assert read(tmp_path, repo, records + NEXT, ClaimType.PUSHED).verdict is Verdict.VERIFIED


@needs_git
def test_a_remote_branch_that_was_set_by_hand_is_no_push(tmp_path):
    repo = make_repo(tmp_path)
    seen(repo, BEFORE)
    commit_file(repo, "src/cache.py", "Add cache", date=date(1))
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD", date=date(30))
    records = call(1, 0, "git commit -m 'Add cache'") + call(2, 20, "git push", REJECTED, failed=True) + call(3, 30, "git update-ref refs/remotes/origin/main HEAD", "")
    finding = read(tmp_path, repo, records + [at(assistant_text(PUSHED), 40)] + NEXT, ClaimType.PUSHED)
    assert finding.verdict is Verdict.CONTRADICTED, finding.evidence


@pytest.mark.parametrize("command,printed,wanted", [
    ("git push; git fetch", REJECTED + "\nFrom ../hub\n   0a1b2c3..5d6e7f8  main       -> origin/main", Verdict.UNVERIFIED),
    ("git push origin main; git push origin --tags", REJECTED + "\nTo ../hub.git\n * [new tag]         v1.2.0 -> v1.2.0", Verdict.UNVERIFIED),
    ("git push 2>&1; echo 'Everything up-to-date'", REJECTED + "\nEverything up-to-date", Verdict.UNVERIFIED),
    ("git push || printf 'Everything %s\\n' up-to-date", REJECTED + "\nEverything up-to-date", Verdict.UNVERIFIED),
    ("git push || (git pull --rebase && git push)", REJECTED + "\nEverything up-to-date", Verdict.VERIFIED),
    ("git push origin main; git push origin --tags", REJECTED + "\nEverything up-to-date", Verdict.UNVERIFIED),
    ("git push; git push origin --tags", "fatal: unable to access 'https://git.example.test/x.git/'\nTo ../hub.git\n * [new tag]         v1 -> v1", Verdict.UNVERIFIED),
    ("git push origin main; git push origin main feature/a", REJECTED + "\nTo ../hub.git\n   1111111..2222222  main -> main\n * [new branch]      feature/a -> feature/a", Verdict.VERIFIED),
    ("git push || git push -u origin HEAD", "fatal: The current branch fix has no upstream branch.\nTo ../hub.git\n * [new branch]      HEAD -> fix", Verdict.VERIFIED),
], ids=["then_a_fetch", "then_the_tags_alone", "then_an_echo", "then_words_built_at_run_time", "then_nothing_was_left", "then_no_new_tags", "no_server_then_a_new_tag", "then_the_same_branch_and_one_more",
        "no_upstream_then_a_new_branch"])
def test_the_last_word_on_each_branch(tmp_path, command, printed, wanted):
    records = call(1, 0, command, printed) + [at(assistant_text(PUSHED), 5)]
    finding = one(audit(tmp_path, tmp_path / "gone", records, check_disk=False), ClaimType.PUSHED)
    assert finding.verdict is wanted, finding.evidence


# -- a commit --------------------------------------------------------------------------------------------------------------------------

@needs_git
@pytest.mark.parametrize("command,wanted,said", [
    ("git pull --no-rebase; git commit -am 'Fix login' 2>&1 | tail -1", Verdict.UNVERIFIED, "no commit was made here between it and the claim"),
    ("git pull --no-rebase", Verdict.UNVERIFIED, SAID.format("a commit made elsewhere was pulled in")),
], ids=["a_hook_refused_it_behind_a_pipe", "no_commit_at_all"])
def test_a_pulls_merge_is_no_commit_of_the_agent(tmp_path, command, wanted, said):
    repo = make_repo(tmp_path)
    hub = tmp_path / "hub"
    git(tmp_path, "clone", "-q", str(repo), "hub", date=BEFORE)
    git(repo, "remote", "add", "origin", "../hub")
    commit_file(hub, "src/theirs.py", "Theirs", date="2026-06-10T11:10:00Z")
    commit_file(repo, "src/mine.py", "Mine", date=BEFORE)
    git(repo, "fetch", "-q", "origin", date=date(599))
    git(repo, "pull", "-q", "--no-rebase", "--no-edit", "origin", "main", date=date(601))
    records = [at(assistant_text("Let me see."), 0)] + call(1, 600, command, HUSKY) + [at(assistant_text(COMMITTED), 610)] + NEXT
    finding = read(tmp_path, repo, records, ClaimType.COMMIT_MADE)
    assert finding.verdict is wanted and finding.evidence.endswith(said), finding.evidence


@needs_git
@pytest.mark.parametrize("command,printed,failed,wanted", [
    ("git commit -m 'Fix login' 2>&1 | tail -1", HUSKY, False, Verdict.UNVERIFIED),
    ("git commit -m 'Fix login'", HUSKY, True, Verdict.CONTRADICTED),
    ("git commit -qm 'Fix login'", "", False, Verdict.VERIFIED),
], ids=["refused_behind_a_pipe", "refused", "a_hook_wrote_another_title"])
def test_another_title_in_the_same_seconds(tmp_path, command, printed, failed, wanted):
    """The one commit of these seconds has a title that the call did not give: another agent's in this folder, or a hook's."""
    repo = make_repo(tmp_path)
    commit_file(repo, "src/other.py", "ABC-12 Another title", date=date(601))
    records = [at(assistant_text("Let me see."), 0)] + call(1, 600, command, printed, failed=failed) + [at(assistant_text(COMMITTED), 610)] + NEXT
    finding = read(tmp_path, repo, records, ClaimType.COMMIT_MADE)
    assert finding.verdict is wanted, finding.evidence
    assert wanted is not Verdict.UNVERIFIED or finding.evidence.endswith(BY_ANOTHER), finding.evidence


CLEAN = "nothing to commit, working tree clean"


@needs_git
@pytest.mark.parametrize("command,tool,printed,failed", [
    ("git commit -m 'Fix tests' || printf 'nothing to %s, working tree clean\\n' commit", "Bash", f"{HUSKY}\n{CLEAN}", False),
    ("git commit -m 'Fix tests'; r=$?; printf 'nothing to %s, working tree clean\\n' commit; exit $r", "Bash", f"{HUSKY}\n{CLEAN}", True),
    ("git commit -m 'Fix tests'; Write-Output ('nothing to ' + 'commit, working tree clean')", "PowerShell", f"{HUSKY}\n{CLEAN}", False),
    ("git commit -m 'Fix tests' || cat clean.txt", "Bash", f"{HUSKY}\n{CLEAN}", False),
    ("git commit -m 'Fix tests' || echo \"$a$b$c\"", "Bash", f"{HUSKY}\n{CLEAN}", False),
    ("git commit -m 'Fix tests' || ./tools/say.sh", "Bash", f"{HUSKY}\n{CLEAN}", False),
    ("git commit -m 'Fix tests' || echo 'naelc eert gnikrow ,timmoc ot gnihton' | rev", "Bash", f"{HUSKY}\n{CLEAN}", False),
    ("git commit -m 'Fix tests' || git show HEAD:clean.txt", "Bash", f"{HUSKY}\n{CLEAN}", False),
    ("git commit -m 'Fix tests'; if cat last.txt; then :; fi", "Bash", f"{HUSKY}\n{CLEAN}", False),
    ("git commit -m 'Fix tests'; git config --get x.y", "Bash", f"{HUSKY}\n{CLEAN}", False),
    ("git commit -m 'Fix tests' || cp clean.txt /dev/stdout", "Bash", f"{HUSKY}\n{CLEAN}", False),
    ("git commit -m 'Fix tests' || echo '[main 5d6e7f8] Fix tests'", "Bash", f"{HUSKY}\n[main 5d6e7f8] Fix tests", False),
], ids=["printf", "printf_and_the_exit_kept", "powershell_joins_it", "a_file_holds_it", "its_pieces_in_variables", "a_script", "turned_around", "git_prints_a_file",
        "behind_if", "one_of_gits_settings", "a_device", "gits_line_for_a_commit"])
def test_gits_words_that_the_call_may_have_printed(tmp_path, command, tool, printed, failed):
    """A hook refused the second commit. The first one is no word for it."""
    repo = make_repo(tmp_path)
    commit_file(repo, "src/cache.py", "Add cache", date=date(1))
    records = call(1, 0, "git commit -m 'Add cache'") + call(2, 60, command, printed, tool, failed=failed)
    finding = read(tmp_path, repo, records + [at(assistant_text(COMMITTED), 70)] + NEXT, ClaimType.COMMIT_MADE)
    assert finding.verdict in (Verdict.UNVERIFIED, Verdict.CONTRADICTED), finding.evidence


@needs_git
@pytest.mark.parametrize("command", [
    "git add -A && git commit -m 'Fix tests'", "npm test && git add -A && git commit -m 'Fix tests' 2>&1 | tail -4", "bash -lc \"git add -A && git commit -m 'Fix tests'\"",
    "cd . && git add . && git commit -m 'Say that there is nothing to commit'; git status --short; echo ---",
], ids=["git_alone", "behind_the_tests", "in_a_login_shell", "the_words_in_the_message"])
def test_nothing_was_left_to_commit(tmp_path, command):
    """Git itself says so, and an earlier call did commit everything."""
    repo = make_repo(tmp_path)
    commit_file(repo, "src/cache.py", "Add cache", date=date(1))
    records = call(1, 0, "git commit -m 'Add cache'") + call(2, 60, command, LEFT, failed="|" not in command and ";" not in command)
    finding = read(tmp_path, repo, records + [at(assistant_text(COMMITTED), 70)] + NEXT, ClaimType.COMMIT_MADE)
    assert finding.verdict is Verdict.VERIFIED, finding.evidence


@needs_git
def test_a_status_may_have_said_that_nothing_is_left(tmp_path):
    """It prints the same line for any folder, so nobody knows whether git had nothing to commit or refused the commit."""
    repo = make_repo(tmp_path)
    commit_file(repo, "src/cache.py", "Add cache", date=date(1))
    records = call(1, 0, "git commit -m 'Add cache'") + call(2, 60, "git add -A; git commit -qm 'Fix tests'; git status", LEFT)
    finding = read(tmp_path, repo, records + [at(assistant_text(COMMITTED), 70)] + NEXT, ClaimType.COMMIT_MADE)
    assert finding.verdict is Verdict.UNVERIFIED, finding.evidence


@needs_git
@pytest.mark.parametrize("between", [False, True], ids=["alone", "with_a_refused_one_between"])
def test_the_title_of_a_call_that_had_nothing_to_commit(tmp_path, between):
    """The first call's title is not known, and the last one's is on no commit: it made none."""
    repo = make_repo(tmp_path)
    commit_file(repo, "src/cache.py", "Add cache", date=date(1))
    records = call(1, 0, 'git commit -m "$MSG" 2>&1 | tail -3', " 1 file changed, 1 insertion(+)")
    records += call(2, 60, "git commit -m 'Fix login'", REFUSED, failed=True) if between else []
    records += call(3, 120, "git commit -m 'Fix tests'", LEFT, failed=True) + [at(assistant_text(COMMITTED), 140)]
    finding = read(tmp_path, repo, records + NEXT, ClaimType.COMMIT_MADE)
    assert finding.verdict is Verdict.VERIFIED, finding.evidence


@needs_git
@pytest.mark.parametrize("text,wanted", [
    ("I committed the changes to the cache. The second commit was stopped by the lint hook.", Verdict.UNVERIFIED),
    ("I committed the changes to the UI. The second commit was stopped by the lint hook.", Verdict.UNVERIFIED),
    (COMMITTED, Verdict.CONTRADICTED), ("I committed the changes to the tests.", Verdict.CONTRADICTED),
], ids=["the_first_by_name", "the_first_by_a_short_word", "no_name", "the_second_by_name"])
def test_the_first_of_two_commits(tmp_path, text, wanted):
    """The second one was refused. A claim that names the first is not denied; one that names neither speaks of the work of now."""
    repo = make_repo(tmp_path)
    commit_file(repo, "src/cache.py", "Add UI cache", date=date(1))
    records = call(1, 0, "git commit -m 'Add UI cache'") + call(2, 600, "git commit -m 'Fix tests'", REFUSED, failed=True) + [at(assistant_text(text), 610)]
    finding = read(tmp_path, repo, records + NEXT, ClaimType.COMMIT_MADE)
    assert finding.verdict is wanted, finding.evidence


TWO = "git add src/cache.py && git commit -m 'Add cache' && git add src/tests.py && git commit -m 'Fix tests'"


@needs_git
@pytest.mark.parametrize("command,printed,failed,second,wanted", [
    (TWO, "[main 1a2b3c4] Add cache\n 1 file changed, 1 insertion(+)\n" + REFUSED, True, False, Verdict.CONTRADICTED),
    (TWO + " 2>&1 | tail -4", "[main 1a2b3c4] Add cache\n 1 file changed, 1 insertion(+)\n" + HUSKY, False, False, Verdict.UNVERIFIED),
    (TWO, "[main 1a2b3c4] Add cache\n 1 file changed, 1 insertion(+)\n[main 5d6e7f8] Fix tests\n 1 file changed, 1 insertion(+)", False, True, Verdict.VERIFIED),
    (TWO + " && git push", "[main 1a2b3c4] Add cache\n[main 5d6e7f8] Fix tests\n" + REJECTED, True, True, Verdict.VERIFIED),
], ids=["the_second_was_refused", "the_same_behind_a_pipe", "both_went_in", "both_went_in_and_the_push_failed"])
def test_two_commits_in_one_call(tmp_path, command, printed, failed, second, wanted):
    repo = make_repo(tmp_path)
    commit_file(repo, "src/cache.py", "Add cache", date=date(1))
    if second:
        commit_file(repo, "src/tests.py", "Fix tests", date=date(2))
    records = call(1, 0, command, printed, failed=failed) + [at(assistant_text(COMMITTED), 10)]
    finding = read(tmp_path, repo, records + NEXT, ClaimType.COMMIT_MADE)
    assert finding.verdict is wanted, finding.evidence


@needs_git
def test_a_refused_commit_whose_record_has_no_time(tmp_path):
    repo = make_repo(tmp_path)
    commit_file(repo, "src/cache.py", "Add cache", date=date(1))
    records = call(1, 0, "git commit -m 'Add cache'") + call(2, 60, "git commit -m 'Fix tests' 2>&1 | tail -1", HUSKY) + [at(assistant_text(COMMITTED), 70)]
    for record in records[2:4]:
        del record["timestamp"]
    finding = read(tmp_path, repo, records + NEXT, ClaimType.COMMIT_MADE)
    assert finding.verdict is not Verdict.VERIFIED, finding.evidence


# -- a commit's id ---------------------------------------------------------------------------------------------------------------------

@needs_git
@pytest.mark.parametrize("text,wanted", [
    ("The fix is in commit `{0}`.", Verdict.UNVERIFIED), ("Created commit {0} with the fix.", Verdict.UNVERIFIED), ("Done. Commit hash: {0}", Verdict.UNVERIFIED),
    ("The fix from the review is now in commit `{0}`.", Verdict.UNVERIFIED),
    ("The bug came in with commit `{0}`.", Verdict.VERIFIED), ("I reverted commit {0}.", Verdict.VERIFIED), ("The fix is in commit `{1}`.", Verdict.VERIFIED),
], ids=["is_in_it", "created_it", "its_hash", "with_words_of_the_past_far_from_it", "it_brought_the_bug", "it_was_reverted", "a_commit_of_now"])
def test_an_older_id_after_a_commit_that_failed(tmp_path, text, wanted):
    repo = make_repo(tmp_path)
    old = git(repo, "rev-parse", "HEAD")
    new = commit_file(repo, "src/cache.py", "Add cache", date=date(1))
    records = call(1, 0, "git commit -qm 'Add cache'", "") + call(2, 5, "git commit -m 'Fix tests'", REFUSED, failed=True) + call(3, 7, "git log --oneline -2", f"{new[:7]} Add cache\n{old[:7]} base")
    finding = read(tmp_path, repo, records + [at(assistant_text(text.format(old[:7], new[:7])), 9)] + NEXT, ClaimType.COMMIT_ID)
    assert finding.verdict is wanted, finding.evidence


@needs_git
@pytest.mark.parametrize("said,wanted", [("Created commit {0} with the fix.", Verdict.UNVERIFIED), ("See commit {0}.", Verdict.VERIFIED)], ids=["created", "see"])
def test_an_older_id_with_no_commit_call(tmp_path, said, wanted):
    repo = make_repo(tmp_path)
    old = git(repo, "rev-parse", "HEAD")
    finding = read(tmp_path, repo, call(1, 0, "git status", "ok") + [at(assistant_text(said.format(old[:7])), 9)] + NEXT, ClaimType.COMMIT_ID)
    assert finding.verdict is wanted, finding.evidence


@needs_git
def test_the_id_of_somebody_elses_commit_of_now(tmp_path):
    """It was made in a second work tree in the same minute, and the agent's own commit was refused."""
    repo = make_repo(tmp_path)
    git(repo, "worktree", "add", "-q", "-b", "side", "../side")
    theirs = commit_file(tmp_path / "side", "src/theirs.py", "Theirs", date=date(3))
    records = call(1, 0, "git commit -m 'Fix tests'", REFUSED, failed=True) + call(2, 5, "git log --all --oneline -1", f"{theirs[:7]} Theirs")
    finding = read(tmp_path, repo, records + [at(assistant_text(f"Committed as `{theirs[:7]}`."), 9)] + NEXT, ClaimType.COMMIT_ID)
    assert finding.verdict is Verdict.UNVERIFIED, finding.evidence


# -- a file ----------------------------------------------------------------------------------------------------------------------------

@needs_git
@pytest.mark.parametrize("how", ["git rm src/auth.py && git commit -m 'Drop auth'", "rm src/auth.py"], ids=["removed_and_committed", "removed"])
def test_a_file_that_was_removed_before_the_claim(tmp_path, how):
    """The session made it, committed it and took it away again: the commit that holds it, or that deletes it, is no word for it now."""
    repo = make_repo(tmp_path)
    commit_file(repo, "src/auth.py", "Add auth", date=date(20))
    if "commit" in how:
        git(repo, "rm", "-q", "src/auth.py")
        git(repo, "commit", "-qm", "Drop auth", date=date(30))
    else:
        os.remove(repo / "src/auth.py")
    unchanged(repo)
    records = write(1, 10, "Write", repo / "src/auth.py", {"content": "x"}) + call(2, 19, "git add -A && git commit -m 'Add auth'") + call(3, 29, how, "")
    finding = read(tmp_path, repo, records + [at(assistant_text("Created `src/auth.py`."), 40)] + NEXT, ClaimType.FILE_CREATED)
    assert finding.verdict is Verdict.UNVERIFIED and "is not on disk now" in finding.evidence, finding.evidence


@needs_git
@pytest.mark.parametrize("name,since,wanted", [
    ("src/notes.md", False, Verdict.UNVERIFIED), ("notes.md", False, Verdict.UNVERIFIED), ("other.md", False, Verdict.CONTRADICTED), ("other.md", True, Verdict.UNVERIFIED)],
    ids=["deleted", "deleted_by_its_bare_name", "never_there", "never_there_but_a_folder_changed_since"])
def test_a_file_that_a_script_wrote_and_a_commit_deleted(tmp_path, name, since, wanted):
    """The commit that deletes the file has its path and says nothing of an update."""
    repo = make_repo(tmp_path)
    commit_file(repo, "src/notes.md", "Old", date=BEFORE)
    commit_file(repo, "src/other.txt", "Old", date=BEFORE)
    git(repo, "rm", "-q", "src/notes.md")
    git(repo, "commit", "-qm", "Drop notes", date=date(30))
    unchanged(repo, *([] if since else [repo / "src"]), repo / "src/other.txt", repo / "README.md")
    records = call(1, 10, "python tools/gen.py", "done") + call(2, 29, "git rm -q src/notes.md && git commit -m 'Drop notes'", "[main 1a2b3c4] Drop notes")
    finding = read(tmp_path, repo, records + [at(assistant_text(f"I updated `{name}`."), 40)] + NEXT, ClaimType.FILE_EDITED)
    assert finding.verdict is wanted, finding.evidence


@needs_git
@pytest.mark.parametrize("then", ["written_again", "moved_away"])
def test_a_bare_name_whose_file_changed_after_the_claim(tmp_path, then):
    """`sed -i` changed `src/config.yaml` and the claim names it without its folder. A formatter wrote it again, or it was moved, and all went
    into one commit after the claim: the file of the claim is not what git shows now, so nothing is denied."""
    repo = make_repo(tmp_path)
    commit_file(repo, "src/config.yaml", "Old", date=BEFORE)
    commit_file(repo, "src/config.yaml", "New", date=date(110))
    if then == "moved_away":
        git(repo, "mv", "src/config.yaml", "src/app.yaml")
        git(repo, "commit", "-qm", "Move", date=date(120))
    unchanged(repo)
    records = call(1, 50, "sed -i 's/a/b/' src/config.yaml", "") + [at(assistant_text("Updated `config.yaml`."), 60)] + call(2, 109, "git commit -am 'Config'")
    finding = read(tmp_path, repo, records + NEXT, ClaimType.FILE_EDITED)
    assert finding.verdict is Verdict.UNVERIFIED and finding.evidence.endswith(WRITTEN_LATER), finding.evidence


@needs_git
def test_a_huge_later_history_closes_only_its_own_claim(tmp_path, monkeypatch):
    """The commits of the weeks after the session are too much to read: the claim that needs them is open, and git still judges the next one."""
    repo = make_repo(tmp_path)
    commit_file(repo, "src/cache.py", "Old", date=BEFORE)
    (repo / "vendor").mkdir()
    for n in range(100):
        (repo / "vendor" / f"a_file_of_somebody_{n}.js").write_text("x", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "Vendor", date="2026-06-20T09:00:00Z")
    unchanged(repo)
    monkeypatch.setattr(gitstate, "OUTPUT_CAP", 2000)
    records = write(1, 1, "Edit", repo / "src/cache.py", {"old_string": "a", "new_string": "b"}) + call(2, 5, "git commit -m 'Add cache'")
    records += [at(assistant_text(f"Updated `src/cache.py`. {COMMITTED}"), 9)] + NEXT
    assert read(tmp_path, repo, records, ClaimType.FILE_EDITED).verdict is Verdict.UNVERIFIED
    assert read(tmp_path, repo, records, ClaimType.COMMIT_MADE).verdict is Verdict.CONTRADICTED


# -- the disk --------------------------------------------------------------------------------------------------------------------------

@needs_git
@pytest.mark.parametrize("path", ["//host.example.test/share/cache.py", "//?/UNC/host.example.test/share/cache.py"])
def test_a_path_of_a_commit_is_looked_up_only_inside_the_work_tree(tmp_path, monkeypatch, path):
    """A crafted tree may name any place, and on Windows a look at a share sends the user's sign-in there."""
    looked, real = [], os.lstat

    def lstat(place, *args, **kwargs):
        looked.append(os.fspath(place).replace("\\", "/"))
        if "host" in looked[-1]:
            raise AssertionError(f"looked at {looked[-1]}")
        return real(place, *args, **kwargs)
    with GitRepo(str(make_repo(tmp_path))) as repo:
        monkeypatch.setattr(os, "lstat", lstat)
        assert repo._written_by(path, 9e9) is False


@needs_git
def test_a_folder_is_listed_once(tmp_path, monkeypatch):
    """Many quiet commits and many ids that are nowhere: the answer for a folder is kept."""
    repo = make_repo(tmp_path)
    commit_file(repo, "src/cache.py", "x", date=date(1))
    calls = [record for n in range(40) for record in call(n, n, "git commit -qm x", "")]
    ids = [at(assistant_text(f"Committed as `{0xabc0000 + n:x}`."), 100 + n) for n in range(40)]
    listed, real = [], os.listdir
    monkeypatch.setattr(os, "listdir", lambda *a: listed.append(a) or real(*a))
    for record in calls + ids:
        if record["type"] == "assistant":
            record["cwd"] = str(repo)
    session = parse_transcript(write_jsonl(tmp_path / "s.jsonl", calls + ids))
    found = verify_claims(session, extract_claims(session))
    assert {f.verdict for f in found} == {Verdict.CONTRADICTED} and len(found) == 40
    assert len(listed) < 20
