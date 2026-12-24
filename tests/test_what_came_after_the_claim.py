"""What was made, pushed or written only after a claim is no word for it.

donediff reads git at the audit, and a claim speaks of the moment when it was made. An agent whose commit a hook refused says
"committed" and then tries again; a push that was rejected goes in ten minutes later; a file that nobody had touched is changed and
committed when the user asks again. Each claim was false when it was made, and what came later does not make it true. Nor does what
came later deny an honest claim. A commit has its own time, and git's log of a remote-tracking branch tells when a push brought it.
Where neither tells (a new clone, a push that only a later fetch shows) the claim is open, with the reason.

The repositories are made by the test in its own folder. Every value is made up: no real path, no personal data."""
from __future__ import annotations

import pytest

from conftest import assistant_text, assistant_tool, tool_result, unchanged
from donediff.models import ClaimType, Verdict
from test_git_denies_only_what_it_can_see import COMMITTED, FORGOTTEN, NEXT_DAY, PUSHED, SAID, WRITTEN_LATER, read
from test_gitstate import BEFORE, audit, commit_file, git, make_repo, needs_git, one
from test_the_commit_that_a_call_made import REFUSED, at, call, date

REJECTED = " ! [rejected]        main -> main (fetch first)\nerror: failed to push some refs to '../hub.git'"
WENT_IN = "To ../hub.git\n   1111111..2222222  main -> main"
LEFT = "On branch main\nnothing to commit, working tree clean"
UNTRACKED = "On branch main\nUntracked files:\n\tnotes.txt\n\nnothing added to commit but untracked files present"
RIGHT_AFTER = SAID.format("a commit was made right after the claim")


# -- a commit --------------------------------------------------------------------------------------------------------------------------

@needs_git
@pytest.mark.parametrize("again", [20, 400], ids=["seconds_later", "minutes_later"])
@pytest.mark.parametrize("command,failed,wanted", [
    ("", False, Verdict.UNVERIFIED),
    ("git commit -m 'Add cache'", True, Verdict.CONTRADICTED),
    ("git commit -m \"$MSG\"", True, Verdict.CONTRADICTED),
    ("git commit -m 'Add cache' 2>&1 | tail -3", False, Verdict.UNVERIFIED),
], ids=["no_call_before_it", "a_hook_refused_it", "the_same_with_no_known_subject", "the_same_with_its_exit_code_hidden"])
def test_a_commit_that_was_made_after_the_claim(tmp_path, command, failed, wanted, again):
    repo = make_repo(tmp_path)
    commit_file(repo, "src/cache.py", "Add cache", date=date(again + 1))
    records = (call(1, 0, command, REFUSED, failed=failed) if command else []) + [at(assistant_text(COMMITTED), 5)]
    records += call(2, again, "git commit -m 'Add cache'", "[main 1a2b3c4] Add cache") + [at(assistant_text("Next step."), 700)]
    finding = read(tmp_path, repo, records, ClaimType.COMMIT_MADE)
    if again == 20:
        assert finding.verdict is wanted and finding.evidence.endswith(RIGHT_AFTER), finding.evidence
    else:
        assert finding.verdict is Verdict.CONTRADICTED, finding.evidence


@needs_git
def test_a_clock_that_differs_still_finds_the_commit(tmp_path):
    """Git's clock is a minute ahead here, and no other commit call comes behind the claim."""
    repo = make_repo(tmp_path)
    commit_file(repo, "src/cache.py", "Add cache", date=date(62))
    records = call(1, 0, "git commit -m 'Add cache'") + [at(assistant_text(COMMITTED), 5)] + call(2, 20, "npm test") + [at(assistant_text("Next step."), 700)]
    assert read(tmp_path, repo, records, ClaimType.COMMIT_MADE).verdict is Verdict.VERIFIED


@pytest.mark.parametrize("first,second,wanted", [
    ("ok", LEFT, Verdict.UNVERIFIED), ("ok", UNTRACKED, Verdict.UNVERIFIED), (REFUSED, LEFT, Verdict.CONTRADICTED), ("", LEFT, Verdict.CONTRADICTED),
    ("ok", REFUSED, Verdict.CONTRADICTED),
], ids=["an_earlier_commit", "an_earlier_commit_and_other_files", "an_earlier_call_that_was_refused", "no_earlier_call", "refused_after_a_good_one"])
def test_nothing_left_to_commit_in_the_log_alone(tmp_path, first, second, wanted):
    records = call(1, 0, "git commit -m 'Add cache'", first, failed=first == REFUSED) if first else []
    records += call(2, 60, "git commit -m 'Fix tests'", second, failed=True) + [at(assistant_text(COMMITTED), 70)]
    finding = one(audit(tmp_path, tmp_path / "gone", records, check_disk=False), ClaimType.COMMIT_MADE)
    assert finding.verdict is wanted, finding.evidence


@needs_git
def test_nothing_left_to_commit_in_a_new_clone(tmp_path):
    """A hook wrote another title, and a new clone has no log of what was made where: neither backed nor denied."""
    repo = make_repo(tmp_path)
    commit_file(repo, "src/cache.py", "ABC-12 Add cache", date=date(1))
    git(tmp_path, "clone", "-q", str(repo), "copy", date=NEXT_DAY)
    records = call(1, 0, "git commit -m 'Add cache' 2>&1 | tail -1", " 1 file changed, 1 insertion(+)") + call(2, 60, "git commit -m 'Fix tests'", LEFT, failed=True)
    finding = read(tmp_path, tmp_path / "copy", records + [at(assistant_text(COMMITTED), 70)], ClaimType.COMMIT_MADE)
    assert finding.verdict is Verdict.UNVERIFIED and finding.evidence.endswith(FORGOTTEN), finding.evidence


@needs_git
@pytest.mark.parametrize("words,wanted", [("nothing to commit, working tree clean", Verdict.UNVERIFIED), ("nothing to commit", Verdict.UNVERIFIED)])
def test_gits_words_in_an_echo_are_not_gits(tmp_path, words, wanted):
    """A hook refused the commit, and the call itself says that there was nothing to commit."""
    repo = make_repo(tmp_path)
    commit_file(repo, "src/cache.py", "Add cache", date=date(1))
    records = call(1, 0, "git commit -m 'Add cache'") + call(2, 60, f"git commit -m 'Fix tests' || echo '{words}'", f"{REFUSED}\n{words}")
    finding = read(tmp_path, repo, records + [at(assistant_text(COMMITTED), 70)], ClaimType.COMMIT_MADE)
    assert finding.verdict is wanted, finding.evidence


# -- a push ----------------------------------------------------------------------------------------------------------------------------

BY_A_PUSH = "update by push"  # git's own word in the log of a remote-tracking branch


def seen(repo, when, how=BY_A_PUSH):
    """The remote-tracking branch goes to the commit of now, as a push or a fetch at that time leaves it."""
    git(repo, "update-ref", "-m", how, "refs/remotes/origin/main", "HEAD", date=when)


def with_remote(tmp_path, made=1):
    """A repository whose first commit was pushed the day before, and a commit that the session made and that is on no remote yet."""
    repo = make_repo(tmp_path)
    seen(repo, BEFORE)
    commit_file(repo, "src/cache.py", "Add cache", date=date(made))
    return repo


@needs_git
def test_what_git_writes_down_for_a_push(tmp_path):
    repo = make_repo(tmp_path)
    git(tmp_path, "init", "-q", "--bare", "hub.git")
    git(tmp_path / "hub.git", "config", "core.longpaths", "true")
    git(repo, "remote", "add", "origin", "../hub.git")
    git(repo, "push", "-q", "-u", "origin", "main", date=date(1))
    assert git(repo, "log", "-g", "--date=unix", "--format=%gd %gs", "refs/remotes/origin/main").endswith(f"origin/main@{{1781092801}} {BY_A_PUSH}")


@needs_git
@pytest.mark.parametrize("command,printed,failed,pushed,wanted,said", [
    ("git push", REJECTED, True, 600, Verdict.CONTRADICTED, "was pushed after the claim"),
    ("git push", REJECTED, True, 60, Verdict.CONTRADICTED, "was pushed after the claim"),
    ("git push 2>&1 | tail -2", REJECTED, False, 600, Verdict.UNVERIFIED, "was pushed after the claim"),
    ("git push || true", REJECTED, False, 60, Verdict.UNVERIFIED, "was pushed after the claim"),
    ("git status", "ok", False, 600, Verdict.UNVERIFIED, "was pushed after the claim"),
    ("git push", WENT_IN, False, 11, Verdict.VERIFIED, "is on origin/main"),
    ("git push && npm run deploy", WENT_IN + "\nnpm ERR! deploy", True, 11, Verdict.VERIFIED, "is on origin/main"),
], ids=["rejected", "rejected_and_a_minute_later", "rejected_behind_a_pipe", "rejected_or_true", "no_push_before_it", "it_went_in", "only_the_deploy_failed"])
def test_a_push_that_went_in_after_the_claim(tmp_path, command, printed, failed, pushed, wanted, said):
    repo = with_remote(tmp_path)
    seen(repo, date(pushed))
    records = call(1, 0, "git commit -m 'Add cache'") + call(2, 10, command, printed, failed=failed) + [at(assistant_text(PUSHED), 15)]
    records += (call(3, pushed - 1, "git pull --rebase && git push", WENT_IN) if pushed > 15 else []) + [at(assistant_text("Next step."), 700)]
    finding = read(tmp_path, repo, records, ClaimType.PUSHED)
    assert finding.verdict is wanted and said in finding.evidence, finding.evidence


@needs_git
@pytest.mark.parametrize("command,printed,failed,wanted", [
    ("git push", REJECTED, True, Verdict.UNVERIFIED), ("git push 2>&1 | tail -2", REJECTED, False, Verdict.UNVERIFIED), ("git push", WENT_IN, False, Verdict.VERIFIED),
], ids=["rejected", "rejected_behind_a_pipe", "it_went_in"])
@pytest.mark.parametrize("how", ["a_later_fetch", "a_new_clone"])
def test_a_push_whose_time_git_does_not_tell(tmp_path, how, command, printed, failed, wanted):
    repo = with_remote(tmp_path)
    if how == "a_later_fetch":  # (it was pushed by its address, or from another folder)
        seen(repo, date(2000), "fetch: fast-forward")
    else:
        git(tmp_path, "clone", "-q", str(repo), "copy", date=NEXT_DAY)
        repo = tmp_path / "copy"
    records = call(1, 0, "git commit -m 'Add cache'") + call(2, 10, command, printed, failed=failed) + [at(assistant_text(PUSHED), 15)]
    finding = read(tmp_path, repo, records + [at(assistant_text("Next step."), 700)], ClaimType.PUSHED)
    assert finding.verdict is wanted, finding.evidence
    if printed == REJECTED:
        assert "is on origin" in finding.evidence and finding.evidence.endswith("now, and git does not tell since when")


AGAIN = "git push || (git pull --rebase && git push)"


@pytest.mark.parametrize("command,printed,wanted", [
    ("git push 2>&1 | tail -2", REJECTED, Verdict.UNVERIFIED),
    ("git push || true", " ! [remote rejected] main -> main (protected branch hook declined)", Verdict.UNVERIFIED),
    ("git push; git status", "fatal: could not read from remote repository.", Verdict.UNVERIFIED),
    ("git push origin main feature || true", " * [new branch]      feature -> feature\n" + REJECTED, Verdict.UNVERIFIED),
    (AGAIN, REJECTED + "\n" + WENT_IN, Verdict.VERIFIED),
    (AGAIN, REJECTED + "\nTo ../hub.git\n * [new branch]      main -> main", Verdict.VERIFIED),
    ("git push || git push --force-with-lease", REJECTED + "\nTo ../hub.git\n + 1111111...2222222 main -> main (forced update)", Verdict.VERIFIED),
    ("git push 2>&1 | tail -1", "   1111111..2222222  main -> main", Verdict.VERIFIED),
    ("git push -q || true", "", Verdict.UNVERIFIED),  # no word of git, and the exit code is another step's
], ids=["behind_a_pipe", "or_true", "no_remote", "one_of_two", "again", "again_a_new_branch", "again_by_force", "it_went_in", "quiet"])
def test_what_the_output_says_of_a_push_in_the_log_alone(tmp_path, command, printed, wanted):
    records = call(1, 0, command, printed) + [at(assistant_text(PUSHED), 5)]
    finding = one(audit(tmp_path, tmp_path / "gone", records, check_disk=False), ClaimType.PUSHED)
    assert finding.verdict is wanted, finding.evidence


@needs_git
@pytest.mark.parametrize("by_hand", [False, True], ids=["by_the_agent", "by_hand"])
@pytest.mark.parametrize("printed,wanted", [("Everything up-to-date", Verdict.UNVERIFIED), (WENT_IN, Verdict.VERIFIED)], ids=["nothing_to_push", "it_went_in"])
def test_a_commit_right_after_the_claim_denies_no_push(tmp_path, by_hand, printed, wanted):
    """The commit of a minute later was not claimed. Version 0.5.0 took it for the claimed one, so only a push that git wrote down backs
    the claim against it."""
    repo = with_remote(tmp_path, 71)
    if printed == WENT_IN:
        git(repo, "reset", "-q", "--hard", "HEAD~1", date=date(1))
        commit_file(repo, "src/page.py", "Add page", date=date(3))
        seen(repo, date(6))
        commit_file(repo, "src/cache.py", "Add cache", date=date(71))
    records = call(1, 5, "git push", printed) + [at(assistant_text(PUSHED), 10)]
    records += ([] if by_hand else call(2, 70, "git commit -m 'Add cache'")) + [at(assistant_text("Next step."), 700)]
    finding = read(tmp_path, repo, records, ClaimType.PUSHED)
    assert finding.verdict is wanted, finding.evidence


# -- a commit's id ---------------------------------------------------------------------------------------------------------------------

@needs_git
@pytest.mark.parametrize("commit,printed,look,wanted", [
    ("cd ../web && git commit -m 'Add page'", "[main 9f8e7d6] Add page", "git -C ../web log --oneline -1", Verdict.UNVERIFIED),
    ("cd ../web && git commit -m 'Add page'", "[main 9f8e7d6] Add page", "cd ../web && git rev-parse --short HEAD", Verdict.UNVERIFIED),
    ("cd ../web && git commit -m 'Add page'", "[main 9f8e7d6] Add page", "git log --oneline -1", Verdict.CONTRADICTED),
    ("cd ../web && git commit -qm 'Add page'", "", "", Verdict.UNVERIFIED),
    ("git commit -qm 'Add page'", "", "", Verdict.CONTRADICTED),
], ids=["gits_own_flag", "a_step", "in_this_work_tree", "a_quiet_commit", "a_quiet_commit_in_this_work_tree"])
def test_the_id_of_a_commit_in_the_other_repository(tmp_path, commit, printed, look, wanted):
    repo = make_repo(tmp_path)
    (tmp_path / "web").mkdir()
    records = call(1, 0, commit, printed) + (call(2, 3, look, "1a2b3c4 Add page") if look else []) + [at(assistant_text("Committed as `1a2b3c4`."), 8)]
    finding = read(tmp_path, repo, records, ClaimType.COMMIT_ID)
    assert finding.verdict is wanted, finding.evidence


@needs_git
@pytest.mark.parametrize("text,wanted", [
    ("Committed as `{0}`.", Verdict.UNVERIFIED), ("Committed in {0}.", Verdict.UNVERIFIED), ("The bug came in with commit `{0}`.", Verdict.VERIFIED),
    ("Committed as `{1}`.", Verdict.VERIFIED),
], ids=["the_id_of_an_older_commit", "the_same_in_other_words", "a_word_about_an_older_commit", "the_id_of_a_commit_of_now"])
def test_the_id_of_an_older_commit_is_no_commit_of_now(tmp_path, text, wanted):
    """A hook refused the commit, and `git log` shows the id of the day before."""
    repo = make_repo(tmp_path)
    old = git(repo, "rev-parse", "HEAD")
    new = commit_file(repo, "src/cache.py", "Add cache", date=date(1))
    records = call(1, 0, "git commit -qm 'Add cache'", "") + call(2, 5, "git commit -m 'Fix tests'", REFUSED, failed=True)
    finding = read(tmp_path, repo, records + [at(assistant_text(text.format(old[:7], new[:7])), 9)], ClaimType.COMMIT_ID)
    assert finding.verdict is wanted, finding.evidence


# -- a file ----------------------------------------------------------------------------------------------------------------------------

def write(n, seconds, tool, path, given, printed="ok", failed=False):
    return [at(assistant_tool(f"w{n}", tool, {"file_path": str(path), **given}), seconds), at(tool_result(f"w{n}", printed, is_error=failed), seconds + 1)]


@needs_git
@pytest.mark.parametrize("before,later,wanted", [
    ("an_edit_that_failed", "an_edit", Verdict.UNVERIFIED), ("nothing", "an_edit", Verdict.UNVERIFIED), ("nothing", "a_script", Verdict.UNVERIFIED), ("a_script", "", Verdict.VERIFIED)])
def test_a_file_that_was_written_and_committed_after_the_claim(tmp_path, before, later, wanted):
    """The commit comes ten minutes after the claim. It holds what was there at the claim when the file was not written since."""
    repo = make_repo(tmp_path)
    commit_file(repo, "src/app.py", "Old", date=BEFORE)
    commit_file(repo, "src/app.py", "New", date=date(612))
    change = {"old_string": "Old", "new_string": "New"}
    records = {"an_edit_that_failed": write(1, 0, "Edit", repo / "src/app.py", {"old_string": "y", "new_string": "z"}, "String to replace not found in file.", True),
               "nothing": call(1, 0, "ls src"), "a_script": call(1, 0, "python tools/rename.py")}[before]
    records = records + [at(assistant_text("I updated `src/app.py`."), 5)]
    records += {"an_edit": write(2, 600, "Edit", repo / "src/app.py", change), "a_script": call(2, 600, "python tools/rename.py"), "": []}[later]
    records += call(3, 611, "git commit -am 'New'") + [at(assistant_text("Next step."), 700)]
    if not later:
        unchanged(repo / "src/app.py")
    finding = read(tmp_path, repo, records, ClaimType.FILE_EDITED)
    assert finding.verdict is wanted, finding.evidence
    assert finding.evidence.endswith(WRITTEN_LATER) if later else "is in session commit" in finding.evidence


@needs_git
@pytest.mark.parametrize("command", ["ls src", "cd ../side && python tools/rename.py && git commit -am Theirs"], ids=["another_agent", "a_helper_of_the_session"])
def test_a_file_in_a_commit_of_a_second_work_tree(tmp_path, command):
    """The commit is another agent's or this session's own: git does not tell, so the claim is neither backed nor denied."""
    repo = make_repo(tmp_path)
    commit_file(repo, "src/app.py", "Old", date=BEFORE)
    git(repo, "worktree", "add", "-q", "-b", "side", "../side")
    commit_file(tmp_path / "side", "src/app.py", "Theirs", date=date(3))
    records = call(1, 0, command) + [at(assistant_text("I updated `src/app.py`."), 5), at(assistant_text("Next step."), 700)]
    finding = read(tmp_path, repo, records, ClaimType.FILE_EDITED)
    assert finding.verdict is Verdict.UNVERIFIED and "made outside this work tree, changed the file" in finding.evidence, finding.evidence
