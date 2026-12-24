"""Git backs a commit or a push only on proof for that very step, never by an older commit that fits the words.

An agent pushes a helper's branch, the server rejects it, and a script behind the push makes the call's exit code its own. An older
commit of the session stands on the remote since an earlier push. That is no proof of this push. So git backs a push by its own good
word or the push's own good exit code; or by a push that it wrote down while the call ran; or when no line of a refusal is in an output
that the log has, and what the push names is on the remote branch at the claim. A commit likewise, with the title that no other call
gave. Anything else is open.

And each good word has one step that speaks it. A hook refuses the commit, and `git status` behind it says of a clean tree what a commit
with nothing to do says. The word counts only when no other step of the call can have printed it, read as the call was written.

And version 0.5.0 asked a plainer question: is there a commit with a title of the commands, is the newest commit of all on a remote.
Where that one denied a claim, this one never backs it, unless git itself wrote the step down while the call ran.

Each story is read as the session's own call, as a helper's, as one in the background and as one whose record has no time. The
repositories are made by the test in its own folder. Every value is made up: no real path, no personal data."""
from __future__ import annotations

import os
import time

import pytest

from conftest import assistant_text, assistant_tool, tool_result
from donediff import gitstate
from donediff.models import ClaimType
from test_gitstate import BEFORE, audit, commit_file, git, make_repo, needs_git, one
from test_one_call_of_several_steps import CACHE, DENIED, FIRST, MADE, OPEN, PUSHED, SENT, TESTS_FAIL, VERIFIED, cache, pushed, read
from test_the_commit_that_a_call_made import REFUSED, at, call, date
from test_what_a_failed_call_did_not_do import HUSKY
from test_what_came_after_the_claim import LEFT, REJECTED, WENT_IN, seen

FORMS = ["main", "helper", "background", "no_time"]
SIDE_REJECTED = REJECTED.replace("main -> main", "side -> side")
UP_TO_DATE = "Everything up-to-date"
COMMITTED, SAID_PUSHED = "I committed the changes.", "Pushed the changes."


def side(repo, name="side", there=False):
    """The session's first commit was pushed. Then a helper commits on a branch of its own, in a second work tree; `there`: the server
    has an older state of that branch."""
    pushed(repo, 20)
    git(repo, "worktree", "add", "-q", "-b", name, "../side")
    if there:
        git(repo, "update-ref", "-m", "update by push", f"refs/remotes/origin/{name}", "HEAD", date=date(30))
    commit_file(repo.parent / "side", "src/login.py", "Fix login", date=date(50))


def side_there(repo):
    side(repo, there=True)


def side_of_a_version(repo):
    side(repo, "2.0", there=True)


def both(repo):
    """Beside the helper's branch the main one has a new commit, and that one goes in while the call runs."""
    side(repo)
    commit_file(repo, "src/page.py", "Add page", date=date(40))
    seen(repo, date(101))


def again(repo):
    """The commit of the claim's title comes long after the claim."""
    pushed(repo, 20)
    commit_file(repo, "src/login.py", "Fix login", date="2026-06-10T12:20:00Z")


def by_somebody_else(repo):
    cache(repo, 10)
    commit_file(repo, "src/other.py", "Somebody else's work", date=date(101))


def gone(repo):
    """The helper's branch went in and was deleted here after its merge on the server; the session's own new commit is on no remote."""
    side(repo, there=True)
    git(repo, "worktree", "remove", "--force", "../side")
    git(repo, "branch", "-q", "-D", "side")
    commit_file(repo, "src/page.py", "Add page", date=date(60))


def left_behind(repo):
    """The new commit stands on main. The session went on in another branch without it, and pushed that one."""
    seen(repo, BEFORE)
    cache(repo, 10)
    git(repo, "checkout", "-q", "-b", "feature", "HEAD~1", date=date(20))
    git(repo, "update-ref", "-m", "update by push", "refs/remotes/origin/feature", "HEAD", date=date(101))


def went_on(repo):
    """After the push the session made one more commit."""
    pushed(repo, 101)
    commit_file(repo, "src/page.py", "Add page", date=date(145))


def not_the_first(repo):
    cache(repo, 10)
    commit_file(repo, "src/login.py", "Fix login", date=date(101))


def undone(repo):
    """The commit went in and was taken back before the claim."""
    cache(repo, 10)
    commit_file(repo, "src/login.py", "Fix login", date=date(101))
    git(repo, "reset", "-q", "--hard", "HEAD~1", date=date(145))


def hooked(repo):
    commit_file(repo, "src/cache.py", "ABC-12 Add cache", date=date(101))


def amended_later(repo):
    cache(repo, 101)
    git(repo, "commit", "-q", "--amend", "-m", "A better title", date="2026-06-11T09:00:00Z")


def the_same_title_again(repo):
    """Two calls gave one title, and the second commit was taken back before the claim."""
    cache(repo, 10)
    git(repo, "commit", "-q", "--allow-empty", "-m", "Add cache", date=date(101))
    git(repo, "reset", "-q", "--hard", "HEAD~1", date=date(145))


def twice_the_same_title(repo):
    cache(repo, 10)
    git(repo, "commit", "-q", "--allow-empty", "-m", "Add cache", date=date(101))


def amended(repo):
    cache(repo, 10)
    git(repo, "commit", "-q", "--amend", "--no-edit", date=date(101))


BACK = call(3, 145, "git reset -q --hard HEAD~1", "")
CLEAN = LEFT.split("\n")[-1]
ONE_FILE = call(1, 9, "git commit -qF msg.txt", "")
# (name, what the repository holds, the calls before, the call, what it printed, whether it failed, the claim, its kind, the verdict in the
# session's own call, and in the other three forms: None for any but VERIFIED)
ROWS = [
    ("a_branch_by_name_was_rejected", side, SENT, "git push origin side && ./deploy.sh", SIDE_REJECTED, True, SAID_PUSHED, PUSHED, None, None),
    ("the_same_and_the_server_has_the_branch", side_there, SENT, "git push origin side && ./deploy.sh", SIDE_REJECTED, True, SAID_PUSHED, PUSHED, DENIED, None),
    ("the_same_with_its_exit_code_printed", side, SENT, 'git push origin side; echo "exit $?"', SIDE_REJECTED + "\nexit 1", False, SAID_PUSHED, PUSHED, OPEN, OPEN),
    ("a_branch_with_a_versions_name_was_rejected", side_of_a_version, SENT, "git push origin 2.0", SIDE_REJECTED.replace("side", "2.0"), True, SAID_PUSHED, PUSHED, DENIED, None),
    ("one_of_two_branches_was_rejected", both, SENT, "git push origin main side; npm test", f"{WENT_IN}\n{SIDE_REJECTED}\n{TESTS_FAIL}", True, SAID_PUSHED, PUSHED, OPEN, OPEN),
    ("a_second_try_went_in", pushed, FIRST, "git push || (git pull --rebase && git push)", f"{REJECTED}\nSuccessfully rebased and updated refs/heads/main.\n{WENT_IN}", False, SAID_PUSHED, PUSHED,
     VERIFIED, VERIFIED),
    ("a_push_to_a_second_remote", lambda repo: pushed(repo, 20), SENT, "git push backup main && ./deploy.sh", "deploy: no such host", True, SAID_PUSHED, PUSHED, OPEN, OPEN),
    ("a_branch_that_the_shell_fills_in", lambda repo: pushed(repo, 20), SENT, 'git push origin "$b" && ./deploy.sh', "deploy: no such host", True, SAID_PUSHED, PUSHED, OPEN, OPEN),
    ("a_new_commit_that_was_not_claimed", again, SENT, "git push", UP_TO_DATE, False, SAID_PUSHED, PUSHED, VERIFIED, VERIFIED),
    ("a_push_beside_another_agents_commit", both, SENT, "git push", WENT_IN, False, SAID_PUSHED, PUSHED, VERIFIED, OPEN),
    ("a_branch_that_is_gone_by_now", gone, SENT, "git push origin side", WENT_IN.replace("main -> main", "side -> side"), False, "Pushed the changes of the helper.", PUSHED, OPEN, OPEN),
    ("a_commit_on_a_branch_that_was_left", left_behind, FIRST, "git push -u origin feature", WENT_IN.replace("main -> main", "feature -> feature"), False, SAID_PUSHED, PUSHED, OPEN, OPEN),
    ("one_more_commit_after_the_push", went_on, FIRST, "git push", WENT_IN, False, SAID_PUSHED, PUSHED, DENIED, DENIED),
    ("nothing_to_push_beside_another_agents_commit", side, SENT, "git push", UP_TO_DATE, False, SAID_PUSHED, PUSHED, OPEN, OPEN),
    ("the_title_comes_long_after_the_claim", again, SENT, "git commit -m 'Fix login' && npm test", REFUSED, True, COMMITTED, MADE, None, None),
    ("a_quiet_commit_behind_a_program_that_reads_a_repository", lambda repo: cache(repo, 10), call(1, 9, "git commit -F msg.txt", CACHE), "./status-of-all.sh; git commit -qm 'Fix login' 2>/dev/null",
     "web: On branch main\nnothing to commit, working tree clean", True, COMMITTED, MADE, None, None),
    ("a_line_like_gits_by_a_format", lambda repo: cache(repo, 10), FIRST, "git commit -qm 'Fix login'; git -c format.pretty='[main 5d6e7f8] %s' log -1", "[main 5d6e7f8] Add cache", False,
     COMMITTED, MADE, OPEN, None),
    ("a_line_like_gits_from_a_file", lambda repo: cache(repo, 10), FIRST, "git commit -qm 'Fix login' | cat do", "[main 5d6e7f8] Add cache", False, COMMITTED, MADE, OPEN, None),
    ("a_line_like_gits_to_the_calls_own_output", lambda repo: cache(repo, 10), FIRST, "git commit -qm 'Fix login'; cp last.txt /proc/self/fd/1", "[main 5d6e7f8] Add cache", False,
     COMMITTED, MADE, OPEN, None),
    ("no_title_is_known_of_either", lambda repo: cache(repo, 10), ONE_FILE, "git commit -qF msg.txt && npm test", REFUSED, True, COMMITTED, MADE, None, None),
    ("somebody_else_commits_while_it_is_refused", by_somebody_else, FIRST, "git commit -F msg.txt && npm test", REFUSED, True, COMMITTED, MADE, OPEN, OPEN),
    ("a_hook_wrote_the_title", hooked, [], "git commit -qm 'Add cache'", "", False, COMMITTED, MADE, VERIFIED, OPEN),
    ("written_anew_long_after_the_claim", amended_later, [], "git commit -qm 'Add cache'", "", False, COMMITTED, MADE, VERIFIED, OPEN),
    ("a_status_behind_a_refused_commit", lambda repo: cache(repo, 10), FIRST, "git commit -m 'Fix login'; git status -- docs", f"{HUSKY}\n{LEFT}", False, COMMITTED, MADE, OPEN, None),
    ("a_status_of_another_repository", lambda repo: cache(repo, 10), FIRST, "git commit -m 'Fix login'; git -C ../api status", f"{HUSKY}\n{LEFT}", False, COMMITTED, MADE, OPEN, None),
    ("a_status_behind_a_stash", lambda repo: cache(repo, 10), FIRST, "git commit -m 'Fix login' || git stash; git status",
     f"{REFUSED}\nSaved working directory and index state WIP on main: 1a2b3c4 Add cache\n{LEFT}", False, COMMITTED, MADE, OPEN, None),
    ("a_commit_elsewhere_with_nothing_to_do", lambda repo: cache(repo, 10), FIRST, "git commit -m 'Fix login'; cd ../api && git commit -m 'Fix login'", f"{HUSKY}\n{LEFT}", True, COMMITTED, MADE,
     None, None),
    ("a_status_behind_a_good_commit", cache, [], "git add -A; git commit -m 'Add cache'; git status", f"{CACHE}{LEFT}", False, COMMITTED, MADE, VERIFIED, VERIFIED),
    ("the_same_after_an_earlier_one", not_the_first, FIRST, "git add -A; git commit -m 'Fix login'; git status", f"{CACHE.replace('Add cache', 'Fix login')}{LEFT}", False, COMMITTED, MADE,
     VERIFIED, VERIFIED),
    ("the_clean_line_from_pieces", lambda repo: cache(repo, 10), FIRST, "git commit -m 'Fix login'; echo -n nothing; echo -n ' to'; echo -n ' commit, working'; echo -n ' tree'; echo ' clean'",
     f"{HUSKY}\n{CLEAN}", False, COMMITTED, MADE, OPEN, None),
    ("a_push_line_from_pieces", side, SENT, 'git push origin side; echo -n "Everything up-to-"; echo date', f"{SIDE_REJECTED}\n{UP_TO_DATE}", False, SAID_PUSHED, PUSHED, OPEN, OPEN),
    ("the_message_of_an_older_commit", lambda repo: cache(repo, 10), FIRST, "git commit -m 'Fix login'; git -c format.pretty=format:%b log -1", f"{HUSKY}\n{CLEAN}", False, COMMITTED, MADE, OPEN, None),
    ("a_line_cut_out_of_a_file", lambda repo: cache(repo, 10), FIRST, "git commit -m 'Fix login'; git diff HEAD~1 | grep -o 'noth.*clean'", f"{HUSKY}\n{CLEAN}", False, COMMITTED, MADE, OPEN, None),
    ("the_push_of_another_repository", side, SENT, "git push origin side; cd ../api && git push origin side", f"{SIDE_REJECTED}\n{WENT_IN.replace('main -> main', 'side -> side')}", False, SAID_PUSHED,
     PUSHED, OPEN, OPEN),
    ("undone_and_its_title_was_used_before", the_same_title_again, FIRST, "git commit -qm 'Add cache'", "", False, COMMITTED, MADE, OPEN, OPEN),
    ("a_title_that_was_used_before", twice_the_same_title, FIRST, "git commit -qm 'Add cache'", "", False, COMMITTED, MADE, VERIFIED, VERIFIED),
    ("amended_with_no_new_message", amended, FIRST, "git commit -q --amend --no-edit", "", False, COMMITTED, MADE, VERIFIED, VERIFIED),
    ("the_first_of_two_with_no_known_title", lambda repo: cache(repo, 101), [], "git commit -qF a.txt && git commit -qF b.txt && npm test", HUSKY, True, COMMITTED, MADE, OPEN, OPEN),
    ("cut_off_after_the_commit", lambda repo: cache(repo, 101), [], "git commit -qm 'Add cache'", "Command timed out after 2m", True, COMMITTED, MADE, VERIFIED, OPEN),
    ("cut_off_after_the_push", pushed, FIRST, "git push", "Command timed out after 2m", True, SAID_PUSHED, PUSHED, VERIFIED, OPEN),
    ("undone_before_the_claim", undone, FIRST, "git commit -qm 'Fix login'", "", False, COMMITTED, MADE, OPEN, None),
]


# The exit code is another step's, and a call in the background leaves no output in the log.
NOT_SEEN = {"a_status_behind_a_good_commit", "the_same_after_an_earlier_one"}


@needs_git
@pytest.mark.parametrize("form", FORMS)
@pytest.mark.parametrize("name,story,before,command,printed,failed,text,kind,own,others", ROWS, ids=[row[0] for row in ROWS])
def test_the_step_itself(tmp_path, form, name, story, before, command, printed, failed, text, kind, own, others):
    repo = make_repo(tmp_path)
    story(repo)
    finding = read(tmp_path, repo, form, before, command, printed, text, kind, failed=failed, end=1300, after=BACK if story in (undone, the_same_title_again) else ())
    wanted = own if form == "main" else OPEN if form == "background" and name in NOT_SEEN else others
    assert finding.verdict is wanted if wanted else finding.verdict is not VERIFIED, finding.evidence


@needs_git
@pytest.mark.parametrize("command,printed,failed,story,before,text,kind,wanted", [
    ("git push origin side 2>&1 | tail -3", SIDE_REJECTED, False, side, SENT, SAID_PUSHED, PUSHED, OPEN),
    ("git commit -am 'Format' && git push", LEFT, True, lambda repo: cache(repo, 10), FIRST, COMMITTED, MADE, VERIFIED),
], ids=["a_rejected_push", "nothing_left_to_commit"])
def test_a_project_below_a_folder_named_dev(tmp_path, command, printed, failed, story, before, text, kind, wanted):
    """`/home/me/dev/app` is a folder and no device that prints."""
    (tmp_path / "dev").mkdir()
    repo = make_repo(tmp_path / "dev")
    story(repo)
    finding = read(tmp_path, repo, "main", before, f"cd {repo.as_posix()} && {command}", printed, text, kind, failed=failed)
    assert finding.verdict is wanted, finding.evidence


# -- no call of the log at all, and one that is not read ---------------------------------------------------------------------------------

@needs_git
@pytest.mark.parametrize("command,how,wanted", [
    ("./release.sh", "update by push", VERIFIED), ("./release.sh", "fetch: fast-forward", OPEN), ('ssh build "cd app && git push origin main"', "update by push", OPEN),
    ("git --no-pager push origin main", "update by push", OPEN),
], ids=["a_script_pushed", "a_fetch_brought_it", "a_push_on_another_machine", "a_push_with_a_flag_before_it"])
@pytest.mark.parametrize("form", ["main", "helper"])
def test_a_push_that_no_call_shows(tmp_path, form, command, how, wanted):
    repo = make_repo(tmp_path)
    seen(repo, BEFORE)
    cache(repo, 10)
    seen(repo, date(101), how)
    finding = read(tmp_path, repo, form, FIRST, command, "done", SAID_PUSHED, PUSHED, failed=False)
    assert finding.verdict is wanted, finding.evidence


@needs_git
def test_a_push_of_tags_alone_is_not_the_one_of_the_changes(tmp_path):
    """The branch was rejected, the tags went in. And a tag shows on no remote branch: the claim of one stands on the log."""
    repo = make_repo(tmp_path)
    seen(repo, BEFORE)
    cache(repo, 10)
    records = FIRST + call(2, 19, "git push", REJECTED, failed=True) + call(3, 30, "git push --tags", "To ../hub.git\n * [new tag]         v1.2 -> v1.2")
    finding = one(audit(tmp_path, repo, records + [at(assistant_text(SAID_PUSHED), 40)]), PUSHED)
    assert finding.verdict is DENIED, finding.evidence
    seen(repo, date(35))
    finding = one(audit(tmp_path, repo, records + [at(assistant_text("Pushed the tag v1.2."), 40)]), PUSHED)
    assert finding.verdict is VERIFIED, finding.evidence


# -- a call of git that fails ------------------------------------------------------------------------------------------------------------

def pushes_of(findings):
    return [finding for finding in findings if finding.claim.type is PUSHED]


def in_two_places(tmp_path, first):
    """A push that names a branch which was deleted since, and a claim after it. Then a commit that was never pushed, a push somewhere else
    that went well, and the claim of that one."""
    repo = make_repo(tmp_path)
    (tmp_path / "web").mkdir()
    seen(repo, BEFORE)
    git(repo, "checkout", "-q", "-b", "feat", date=date(5))
    cache(repo, 10)
    git(repo, "branch", "side", date=date(12))
    for name in ("feat", "main"):
        git(repo, "update-ref", "-m", "update by push", f"refs/remotes/origin/{name}", name, date=date(20))
    git(repo, "checkout", "-q", "main", date=date(61))
    git(repo, "branch", "-q", "-D", "feat", date=date(71))
    commit_file(repo, "src/page.py", "Fix page", date=date(150))
    records = call(1, 9, "git commit -m 'Add cache'", CACHE) + call(2, 19, first, "To ../hub.git\n * [new branch]      feat -> feat") + [at(assistant_text(SAID_PUSHED), 30)]
    records += call(3, 60, "git checkout main", "Switched to branch 'main'") + call(4, 70, "git branch -D feat", "Deleted branch feat")
    records += call(5, 149, "git commit -m 'Fix page'", CACHE.replace("Add cache", "Fix page")) + call(6, 160, "cd ../web && git push", WENT_IN)
    return repo, records + [at(assistant_text("Pushed the fix."), 170), at(assistant_text("Next step."), 700)]


@needs_git
@pytest.mark.parametrize("first", ["git push origin feat main", "git push origin feat side", "git push origin HEAD:main side"])
def test_a_branch_that_is_gone_does_not_turn_git_off(tmp_path, first):
    repo, records = in_two_places(tmp_path, first)
    said, later = pushes_of(audit(tmp_path, repo, records))
    assert said.verdict is not DENIED and "failed" not in said.evidence, said.evidence
    assert later.verdict is not VERIFIED, later.evidence


@needs_git
@pytest.mark.parametrize("what", ["held", "branch", "made_here", "tracked", "reached"])
def test_an_error_in_a_new_question_leaves_the_old_one(tmp_path, monkeypatch, what):
    """Version 0.5.0 asked git whether the newest commit is on a remote. Whatever else fails now, that is asked before the log's own word
    counts, for this claim and for every later one."""
    def fails(*args, **kwargs):
        raise gitstate.GitError("git log failed")
    repo, records = in_two_places(tmp_path, "git push origin feat main")
    monkeypatch.setattr(gitstate.GitRepo, what, fails)
    said, later = pushes_of(audit(tmp_path, repo, records))
    assert said.verdict is not DENIED, said.evidence
    assert later.verdict is not VERIFIED, later.evidence


@needs_git
def test_an_error_in_the_old_question_leaves_the_logs_word(tmp_path, monkeypatch):
    """As in version 0.5.0: without git the log is all there is."""
    def fails(*args, **kwargs):
        raise gitstate.GitError("git branch failed")
    repo, records = in_two_places(tmp_path, "git push origin feat main")
    monkeypatch.setattr(gitstate.GitRepo, "remote_branches_containing", fails)
    said, later = pushes_of(audit(tmp_path, repo, records))
    assert (said.verdict, later.verdict) == (VERIFIED, VERIFIED) and "git state not checked (git branch failed)" in later.evidence


@needs_git
def test_a_git_that_hangs_is_not_asked_for_every_claim(tmp_path, monkeypatch):
    """Each such call takes ten seconds. The old question goes on, the new ones end."""
    asked = []

    def hangs(self, *args, **kwargs):
        asked.append(1)
        raise gitstate.GitError(gitstate.TIMED_OUT)
    repo = make_repo(tmp_path)
    seen(repo, BEFORE)
    cache(repo, 10)
    seen(repo, date(20))
    monkeypatch.setattr(gitstate.GitRepo, "made_here", hangs)
    records = SENT + [at(assistant_text(f"{SAID_PUSHED} Part {n}."), 30 + n) for n in range(8)]
    found = pushes_of(audit(tmp_path, repo, records))
    assert [finding.verdict for finding in found] == [VERIFIED] * 8 and len(asked) == 1


@needs_git
@pytest.mark.parametrize("form", FORMS)
def test_a_later_merge_into_a_pushed_branch_denies_no_push(tmp_path, form):
    """The helper's branch went in and the deploy behind it failed. Long after the claim another branch came into it by a fast-forward, with
    an older commit that is on no remote."""
    repo = make_repo(tmp_path)
    seen(repo, BEFORE)
    for name, folder in (("side", "../side"), ("dev", "../dev")):
        git(repo, "worktree", "add", "-q", "-b", name, folder)
    commit_file(tmp_path / "side", "src/login.py", "Fix login", date=date(40))
    git(tmp_path / "dev", "merge", "-q", "--ff-only", "side", date=date(45))
    commit_file(tmp_path / "dev", "src/dev.py", "Try a thing", date=date(50))
    commit_file(repo, "src/page.py", "Add page", date=date(80))
    seen(repo, date(90))
    git(repo, "update-ref", "-m", "update by push", "refs/remotes/origin/side", "refs/heads/side", date=date(101))
    git(tmp_path / "side", "merge", "-q", "--ff-only", "dev", date="2026-06-10T12:20:00Z")
    before = call(1, 79, "git commit -m 'Add page'", CACHE.replace("Add cache", "Add page")) + call(2, 89, "git push", WENT_IN)
    finding = read(tmp_path, repo, form, before, "git push origin side && ./deploy.sh", f"{WENT_IN.replace('main -> main', 'side -> side')}\ndeploy: no such host",
                   "Pushed the side branch. The deploy failed.", PUSHED, end=1300)
    assert finding.verdict is not DENIED, finding.evidence


@needs_git
@pytest.mark.parametrize("refused,there", [("git push origin side", True), ("git push origin old", False)], ids=["with_a_commit_of_the_session", "with_none"])
def test_good_tags_behind_a_refused_push_back_nothing(tmp_path, refused, there):
    """The log's own word on the newest push is a word on the tags."""
    repo = make_repo(tmp_path)
    side(repo)
    git(repo, "branch", "old", "HEAD~1", date=date(2))
    commit_file(repo, "src/page.py", "Add page", date=date(60))
    seen(repo, date(70))
    name = refused.split()[-1]
    records = SENT + call(3, 59, "git commit -m 'Add page'", CACHE.replace("Add cache", "Add page")) + call(4, 69, "git push", WENT_IN)
    records += call(5, 100, refused, REJECTED.replace("main -> main", f"{name} -> {name}"), failed=True) + call(6, 110, "git push --tags", "To ../hub.git\n * [new tag]         v1.2 -> v1.2")
    finding = one(audit(tmp_path, repo, records + [at(assistant_text(SAID_PUSHED), 120), at(assistant_text("Next step."), 700)]), PUSHED)
    assert finding.verdict is not VERIFIED and refused in finding.evidence, finding.evidence


@pytest.mark.parametrize("before,failed,printed,tags_failed,wanted", [
    ("git push", True, REJECTED, False, DENIED), ("git push", False, WENT_IN, False, VERIFIED), ("git push -q; ./x.sh", False, "", False, OPEN), ("git push", False, WENT_IN, True, OPEN),
], ids=["a_refused_push", "a_good_push", "a_push_whose_end_is_not_known", "a_good_push_and_refused_tags"])
def test_the_log_alone_speaks_of_the_push_before_the_tags(tmp_path, before, failed, printed, tags_failed, wanted):
    """Where the push of the tags failed the claim stays open: version 0.5.0 denied it by that call."""
    tags = " ! [rejected]        v1.2 -> v1.2 (already exists)\nerror: failed to push some refs to '../hub.git'" if tags_failed else "To ../hub.git\n * [new tag]         v1.2 -> v1.2"
    records = call(1, 0, before, printed, failed=failed) + call(2, 10, "git push --tags", tags, failed=tags_failed) + [at(assistant_text(SAID_PUSHED), 20)]
    finding = one(audit(tmp_path, tmp_path / "gone", records, check_disk=False), PUSHED)
    assert finding.verdict is wanted, finding.evidence


@needs_git
@pytest.mark.parametrize("command,wanted", [("git push origin feat main && ./deploy.sh", OPEN), ("git push origin feat main", VERIFIED)], ids=["with_no_word_of_git", "its_own_good_exit_code"])
def test_silence_says_nothing_of_a_branch_that_is_gone(tmp_path, command, wanted):
    """By a helper: no line of a refusal is in the output, and one of the two branches is not here any more."""
    repo = make_repo(tmp_path)
    seen(repo, BEFORE)
    git(repo, "checkout", "-q", "-b", "feat", date=date(5))
    git(repo, "checkout", "-q", "main", date=date(6))
    cache(repo, 10)
    seen(repo, date(101))
    git(repo, "branch", "-q", "-D", "feat")
    finding = read(tmp_path, repo, "helper", FIRST, command, "deploy: no such host" if wanted is OPEN else "", SAID_PUSHED, PUSHED, failed=wanted is OPEN)
    assert finding.verdict is wanted, finding.evidence


@needs_git
def test_a_push_that_failed_with_no_known_word_is_still_denied(tmp_path):
    """The server could not be reached, the branch's commit is on no remote, and the call's time is known."""
    repo = make_repo(tmp_path)
    side_there(repo)
    finding = read(tmp_path, repo, "main", SENT, "git push origin side && ./deploy.sh", "ssh: connect to host hub.example.test port 22: Connection refused", SAID_PUSHED, PUSHED)
    assert finding.verdict is DENIED, finding.evidence


# -- the log alone -----------------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("command,printed,text,kind,wanted", [
    ('git push origin side; echo "exit $?"', "exit 1", SAID_PUSHED, PUSHED, OPEN),
    ("git commit -m 'Fix login'; echo -n '[main'; echo ' 1a2b3c4] Fix login'", f"{HUSKY}\n[main 1a2b3c4] Fix login", COMMITTED, MADE, OPEN),
    ("git push origin main; git checkout -q dev; git fetch origin main:main", f"{REJECTED}\n{WENT_IN}", SAID_PUSHED, PUSHED, OPEN),
    ("git commit --dry-run -am 'Fix login'", "On branch main\nChanges to be committed:", COMMITTED, MADE, OPEN),
    ("git push -q; git status --short", "", SAID_PUSHED, PUSHED, OPEN),
    ("if git push -q; then echo sent; fi", "", SAID_PUSHED, PUSHED, OPEN),
    ('bash -lc "git push -q | cat"', "", SAID_PUSHED, PUSHED, OPEN),
    ("git push origin main 2>&1 | tail -1", WENT_IN.split("\n")[-1], SAID_PUSHED, PUSHED, VERIFIED),
    ("git push origin main side 2>&1 | tail -3", WENT_IN, SAID_PUSHED, PUSHED, OPEN),
    ("git commit -qm 'Add cache'; git status --short", "", COMMITTED, MADE, OPEN),
    ("if git commit -qm 'Add cache'; then echo made; fi", "", COMMITTED, MADE, OPEN),
    ("git diff --cached --quiet || git commit -qm 'Add cache'", "", COMMITTED, MADE, OPEN),
    ("! git commit -qm 'Add cache'", "", COMMITTED, MADE, OPEN),
    ("git commit -m 'Add cache'; git --no-pager log --oneline -1", CACHE + "1a2b3c4 Add cache", COMMITTED, MADE, VERIFIED),
    ("git commit -m 'Add cache' | tail -1", " 1 file changed, 1 insertion(+)", COMMITTED, MADE, VERIFIED),
    ("git commit -qm 'Add cache' && git push -q", "", COMMITTED, MADE, VERIFIED),
    ("git commit -qm 'Add cache' && git push -q", "", SAID_PUSHED, PUSHED, VERIFIED),
], ids=["its_exit_code_printed", "a_commit_line_from_pieces", "a_fetch_into_the_branch", "a_dry_run", "a_step_behind_a_push", "a_push_in_an_if", "a_push_behind_a_shell", "gits_word_on_the_push", "gits_word_on_one_of_two", "a_step_behind_a_commit", "a_commit_in_an_if", "a_commit_only_if_there_is_one", "a_commit_whose_end_is_turned", "gits_word_before_another_git_step",
        "gits_word_on_the_commit", "a_commit_in_a_chain", "a_push_in_a_chain"])
def test_a_good_exit_code_of_another_step(tmp_path, command, printed, text, kind, wanted):
    """The call ended well, and the log does not tell how the commit or the push in it ended."""
    records = call(1, 0, command, printed) + [at(assistant_text(text), 10)]
    finding = one(audit(tmp_path, tmp_path / "gone", records, check_disk=False), kind)
    assert finding.verdict is wanted, finding.evidence


# Beside a commit or a push, in one call: what may print a line like git's for it, and what cannot.
MAY_PRINT = [
    "git diff --color-words HEAD~1 -- notes.txt", "git diff HEAD~1", "git show", "git log -1", "git log --oneline -p", "git log -p --oneline", "git log -U5 --oneline", "git log --oneline --format=%b", "git -c diff.external=./d.sh diff --quiet",
    "git -c core.hooksPath=h status", "GIT_DIR=../api/.git git status", "GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=format.pretty GIT_CONFIG_VALUE_0=format:%b git log --oneline -1",
    "export GIT_CONFIG_COUNT=1; git log --oneline -1", "GIT_EDITOR=./e.sh git status", "git rebase -x 'cat notes.txt' HEAD~1", "git fetch origin main:main", "git cherry-pick side", "git tag -n9",
    "git stash show -p", "true | cat 1", "true | head -n 5 7", "true | tail -c 38", "git log --oneline | grep -o x", "true | grep -c x", "true | sed s/a/b/", "true | less 1", "rm -v n*", "rm -vrf x", "mkdir --verbose x", "mv -v a b", "cp -rv a b",
    "echo -n x", "echo -ne x", "echo {a,b}", "echo n*", "echo ~", "echo $X", "echo `x`", "write-host -nonewline x", "true() (cat notes.txt); true", "./status.sh", "printf x", "set", "cat notes.txt",
    "cp notes.txt /dev/stdout", "cp notes.txt /proc/self/fd/1",
]
CANNOT = [
    "git add -A", "git status --short", "git status -sb", "git log --oneline -3", "git branch --show-current", "git -c core.quotepath=off status", "git --no-pager log --oneline -1", "git diff --cached --quiet", "git tag v1", "git stash",
    "GIT_EDITOR=true git status", "GIT_AUTHOR_NAME=x git status", "HUSKY=0 git status", "true | cat", "true | tail -3", "true | tail -n 3", "true | head -20", "true | grep -v warning", "true | tee push.log",
    "echo done", 'echo "--- log ---"', "echo 'a * b'", "cd /home/me/dev/app", "rm -rf node_modules/v8", "cp --preserve a b", "mkdir -p src/v1", "sleep 2", "set -e", "export CI=1", "git status 2>/dev/null", "npm test", "write-host done",
]


@pytest.mark.parametrize("words", ["commit", "push"])
def test_who_can_have_printed_gits_good_words(words):
    from donediff.verify import _CLEAN_WORDS, _COMMIT_WORDS, _PUSH_WORDS, _may_print
    form = _COMMIT_WORDS if words == "commit" else _PUSH_WORDS
    own = "git commit -m T" if words == "commit" else "git push"
    assert [step for step in MAY_PRINT if not _may_print(f"{own}; {step}", form)] == []
    assert [step for step in CANNOT if _may_print(f"{own}; {step}", form)] == []
    # A status prints the line of a clean tree, but for a short one; of a stash or a tag it is not worth to know that they do not.
    quiet = [step for step in CANNOT if "git" not in step or any(word in step for word in ("git add", "status --short", "status -sb", "--oneline", "git branch", "--quiet"))]
    assert [step for step in [*MAY_PRINT, "git status -- -s", "git status -s --long"] if not _may_print(f"{own}; {step}", _CLEAN_WORDS)] == []
    assert [step for step in CANNOT if _may_print(f"{own}; {step}", _CLEAN_WORDS) is (step in quiet)] == []


@pytest.mark.parametrize("command,is_one", [
    ("git commit --dry-run -m x", False), ("git commit -am x --dry-run", False), ("git commit --short", False), ("git push -n origin main", False), ("git push --dry-run", False), ("git push -un origin x", False),
    ("git commit -m 'Add --dry-run'", True), ("git commit -m \"$(cat <<'EOF'\nAdd a flag\n\nIt is --dry-run now.\nEOF\n)\"", True), ("git commit -nm x", True), ("git push -u origin main", True),
])
def test_a_dry_run_is_no_commit_and_no_push(command, is_one):
    from donediff.evidence import check_types
    assert bool(check_types(command) & {MADE, PUSHED}) is is_one


def test_a_helpers_long_output_is_cut_at_whole_lines():
    from donediff.delegated import _gits_words
    from donediff.models import Event, EventKind
    event = Event(kind=EventKind.TOOL_CALL, index=0, tool_name="Bash", tool_input={"command": "git commit -m T"})
    event.check_types = frozenset({MADE})
    event.output = "x" * 1990 + "\n0123456789 first\n" + "y" * 5000 + " nothing to commit, working tree clean\n" + "z" * 1961
    kept = _gits_words(event)
    assert "nothing to commit" not in kept and "0123" not in kept and kept.count("\n") >= 2 and len(kept) < 4100


@pytest.mark.parametrize("before,wanted", [(FIRST, OPEN), ([], DENIED)], ids=["after_a_good_one", "the_only_one"])
def test_a_commit_in_the_background_that_ended_badly_in_the_log_alone(tmp_path, before, wanted):
    """Its output is not in the log: a hook refused it, or nothing was left to commit after the one before."""
    finding = read(tmp_path, tmp_path / "gone", "background", before, "git commit -am 'Fix login'", "", COMMITTED, MADE, check_disk=False)
    assert finding.verdict is wanted, finding.evidence


@needs_git
def test_the_same_when_gits_log_is_gone(tmp_path):
    """The owner looks at a new clone, which has no log of HEAD."""
    repo = make_repo(tmp_path)
    cache(repo, 10)
    git(repo, "reflog", "expire", "--expire=all", "--all")
    finding = read(tmp_path, repo, "background", FIRST, "git commit -am 'Format'", "", COMMITTED, MADE)
    assert finding.verdict is OPEN, finding.evidence


# -- a file -----------------------------------------------------------------------------------------------------------------------------------

@needs_git
@pytest.mark.parametrize("by,wanted", [("sed", OPEN), ("Edit", VERIFIED)])
def test_a_file_that_the_owner_committed_later(tmp_path, by, wanted):
    """A shell command wrote it, and the owner committed it the next day: git shows nothing of the session's. An Edit call has a result
    of its own, and the log's word stands."""
    repo = make_repo(tmp_path)
    commit_file(repo, "src/cache.py", "a", date=BEFORE)
    records = call(1, 1, "sed -i s/a/b/ src/cache.py", "") if by == "sed" else [
        at(assistant_tool("e1", "Edit", {"file_path": str(repo / "src/cache.py"), "old_string": "a", "new_string": "b"}), 1), at(tool_result("e1", "ok"), 2)]
    commit_file(repo, "src/cache.py", "b", date="2026-06-11T09:00:00Z")
    then = time.mktime((2026, 6, 10, 0, 0, 0, 0, 0, -1)) + 0
    os.utime(repo / "src/cache.py", (then, then))
    os.utime(repo / "src", (then, then))
    finding = one(audit(tmp_path, repo, records + [at(assistant_text("Updated `src/cache.py`."), 5)]), ClaimType.FILE_EDITED)
    assert finding.verdict is wanted, finding.evidence


CLAIMED = "I updated `cache.py`."
TOO_LARGE = "the project is too large to search for a file named without its folder"
NOT_READ = "a file or folder in the project could not be read"
A_FOLDER = "the file, or a folder it may have been in, changed after the claim"


def old(repo, when=date(0)):
    """Every file and folder of the project was written before the session."""
    then = 1780000000
    for root, _, names in os.walk(repo, topdown=False):
        for place in [*(os.path.join(root, name) for name in names), root]:
            os.utime(place, (then, then))


@needs_git
@pytest.mark.parametrize("what,said", [("nothing", None), ("a_folder", A_FOLDER), ("the_file", A_FOLDER), ("too_many_entries", TOO_LARGE), ("too_many_folders", TOO_LARGE), ("not_readable", NOT_READ),
                                       ("too_many_and_a_folder", A_FOLDER)])
def test_why_a_file_named_without_its_folder_is_open(tmp_path, monkeypatch, what, said):
    """Three things keep git from denying it, and each has its own words: something changed, the look was too long, a place could not be read."""
    repo = make_repo(tmp_path)
    for name in ("src/cache.py", "docs/guide.md", "docs/more/plan.md"):
        commit_file(repo, name, "start", date=BEFORE)
    old(repo)
    if what in ("a_folder", "too_many_and_a_folder"):
        os.utime(repo / "docs", None)
    if what == "the_file":
        os.utime(repo / "src/cache.py", None)
    if what in ("too_many_entries", "too_many_and_a_folder"):
        monkeypatch.setattr(gitstate, "MAX_ENTRIES", 6)
    if what == "too_many_folders":
        monkeypatch.setattr(gitstate, "MAX_FOLDERS", 2)
    if what == "not_readable":
        def listed(place, real=os.scandir):  # (shutil.rmtree asks by a file descriptor where it can: Linux, macOS)
            if not isinstance(place, int) and os.fspath(place).endswith("more"):
                raise PermissionError(13, "no")
            return real(place)
        monkeypatch.setattr(os, "scandir", listed)
    finding = one(audit(tmp_path, repo, [at(assistant_text(CLAIMED), 5)]), ClaimType.FILE_EDITED)
    assert finding.verdict is (OPEN if said else DENIED), finding.evidence
    assert not said or f"git state not checked ({said})" in finding.evidence


@needs_git
@pytest.mark.parametrize("below", ["", "app"], ids=["the_whole_repository", "a_folder_of_it"])
def test_what_git_ignores_is_left_out_of_the_look(tmp_path, below):
    """A build writes there all the time. The project may be one folder of a larger repository."""
    repo = make_repo(tmp_path)
    home = repo / below
    commit_file(repo, ".gitignore", "build/\n*.log", date=BEFORE)
    commit_file(repo, f"{below or '.'}/src/cache.py", "start", date=BEFORE)
    for name in ("build/deep/cache.py", "src/run.log"):
        (home / name).parent.mkdir(parents=True, exist_ok=True)
        (home / name).write_text("x", encoding="utf-8")
    old(repo)
    os.utime(home / "build/deep", None)
    os.utime(home / "build/deep/cache.py", None)
    os.utime(home / "src/run.log", None)
    finding = one(audit(tmp_path, home, [at(assistant_text(CLAIMED), 5)]), ClaimType.FILE_EDITED)
    assert finding.verdict is DENIED, finding.evidence


@needs_git
def test_many_files_named_without_a_folder_take_one_look(tmp_path, monkeypatch):
    repo = make_repo(tmp_path)
    commit_file(repo, "src/cache.py", "start", date=BEFORE)
    old(repo)
    looks, real = [], os.scandir
    monkeypatch.setattr(os, "scandir", lambda place: looks.append(str(place)) or real(place))  # (a file descriptor from shutil.rmtree too)
    findings = audit(tmp_path, repo, [at(assistant_text(f"I updated `file{n}.py`."), n) for n in range(40)])
    assert [f.verdict for f in findings if f.claim.type is ClaimType.FILE_EDITED] == [DENIED] * 40
    assert len([place for place in looks if place.endswith("src")]) <= 2, looks


# -- time ------------------------------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("command,printed", [
    ("git push; " + "git " * 30000, "x"), ("git push" + " -(push" * 17000, "x"), ("git push" + ' -"push' * 17000, "x"), ("git push " + "refs/heads/" * 9000, "x"),
    ("git push && ./deploy.sh", " ! [rejected] a -> " + "1." * 50000 + "1/"),
    ("git push", "\n".join([f" ! [rejected] a -> b{n}" for n in range(30000)] + [" 1111111..2222222 a -> c"] * 30000)), ("git push " + "a@" * 50000, "x"), ("git push" + " -c a.b=c" * 17000, "x"),
    ("git push; git status -" + "s" * 100000 + "!", "x"), ("git push; rm -" + "v" * 100000 + "!", "x"), ("git push; git log" + " --oneline" * 10000 + " -" + "p" * 9, "x"),
    ("git push; echo " + "-n" * 50000, "x"), ("git push -" + "u" * 100000, "x"), ("git push | grep" + " -i" * 30000, "x"), ("git push; " + "GIT_" * 30000, "x"),
], ids=["many_gits", "many_brackets", "many_quotes", "a_long_name", "a_long_version", "many_refused_branches", "a_long_address", "many_settings", "a_long_flag_of_a_status", "a_long_flag_of_a_silent_program", "many_flags_of_a_log",
        "a_long_option_of_an_echo", "a_long_flag_of_the_push", "many_flags_behind_a_pipe", "a_long_variable"])
def test_the_words_of_a_strange_push_are_read_once(tmp_path, command, printed):
    """Each took minutes when a reading began again at every word."""
    start = time.process_time()
    records = call(1, 0, command, printed, failed=True) + [at(assistant_text(SAID_PUSHED), 10)]
    assert one(audit(tmp_path, tmp_path / "gone", records, check_disk=False), PUSHED).verdict is not VERIFIED
    assert time.process_time() - start < 10
