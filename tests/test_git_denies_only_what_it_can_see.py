"""What git shows at the audit denies a claim only when it can still be what was there at the claim.

donediff reads the project's repository as it is at the audit, and a claim speaks of the moment when it was made. In between a commit
may be amended, squashed, undone or deleted with its branch, a remote branch pruned after its merge, a file committed or restored.
And a call may have run in a second repository (`cd ../web && git commit`, a submodule), which is not looked at. None of these makes
an honest claim false, so none is CONTRADICTED. What git cannot see it does not back either: such a claim is UNVERIFIED, with the
reason. What was false when it was said is denied as before.

The repositories are made by the test in its own folder. Every value is made up: no real path, no personal data."""
from __future__ import annotations

import os
import time

import pytest

from conftest import assistant_text, assistant_tool, tool_result, unchanged, write_jsonl
from donediff.claims import extract_claims
from donediff.gitstate import GitRepo
from donediff.models import ClaimType, Verdict
from donediff.parser import parse_transcript
from donediff.shell import norm_path
from donediff.verify import verify_claims
from test_gitstate import BEFORE, commit_file, git, make_repo, needs_git, one
from test_the_commit_that_a_call_made import at, call, date

COMMITTED, PUSHED = "I committed the changes.", "Pushed the changes."
SAID = "git state not checked ({})"
ELSEWHERE = SAID.format("the call may have run outside this work tree")
FORGOTTEN = SAID.format("git's log here may not reach back to the claim")
NO_BRANCH = SAID.format("the commit is on no local branch now")
UNTRACKED = SAID.format("the commit's branch has no remote-tracking branch here")
NO_TRACE = SAID.format("this push would leave no trace here")
WRITTEN_LATER = SAID.format("the file or its folder changed after the claim")
EARLIER = SAID.format("the message may speak of an earlier session")
NEXT_DAY = "2026-06-11T09:00:00Z"
NONE_MADE = "no commit was made in this repository in the session up to the claim"


def read(tmp_path, repo, records, kind, folder=""):
    """The finding for the one claim of this kind. The session starts in the project; its calls start in `folder` of it."""
    for record in records:
        if record["type"] == "assistant":
            record["cwd"] = os.path.normpath(os.path.join(repo, folder))
    first = at(assistant_text("Let me look."), 0)
    first["cwd"] = str(repo)
    session = parse_transcript(write_jsonl(tmp_path / "s.jsonl", [first, *records]))
    return one(verify_claims(session, extract_claims(session)), kind)


def project(tmp_path):
    """A repository, a folder beside it, and one inside it that has a repository of its own."""
    repo = make_repo(tmp_path)
    for folder in ("../web", "src", "lib/.git"):
        (repo / folder).mkdir(parents=True)
    return repo


def committed(command="git commit -m 'Add cache'", printed="[main 1a2b3c4] Add cache"):
    """A commit call at the session's start, the claim five seconds later, and ten minutes of other work."""
    return call(1, 0, command, printed) + [at(assistant_text(COMMITTED), 5), at(assistant_text("Next step."), 700)]


# -- a call that ran in another repository ---------------------------------------------------------------------------------------------

AWAY = [
    ("a_step", "Bash", "cd ../web && git commit -m 'Add page'", ""),
    ("a_quoted_step", "Bash", 'cd "../web" && git add -A && git commit -m "Add page"', ""),
    ("gits_own_flag", "Bash", "git -C ../web commit -am 'Add page'", ""),
    ("a_setting_and_the_flag", "Bash", "git -c core.editor=true -C ../web commit -am 'Add page'", ""),
    ("an_earlier_step", "Bash", "git commit -m 'Add page'", "../web"),
    ("inside_a_shell", "Bash", "bash -c \"cd ../web && git commit -m 'Add page'\"", ""),
    ("inside_a_login_shell", "Bash", "bash -lc \"cd ../web && git commit -m 'Add page'\"", ""),
    ("a_variable", "Bash", "cd \"$WEB\" && git commit -m 'Add page'", ""),
    ("the_home_folder", "Bash", "cd ~/web && git commit -m 'Add page'", ""),
    ("a_repository_inside", "Bash", "cd lib && git commit -m 'Add page'", ""),
    ("a_long_flag_and_the_folder", "Bash", "git --no-pager -C ../web commit -am 'Add page'", ""),
    ("the_folder_behind_sudo", "Bash", "sudo git -C ../web commit -am 'Add page'", ""),
    ("gits_folders_as_flags", "Bash", "git --git-dir=../web/.git --work-tree=../web commit -m 'Add page'", ""),
    ("gits_folders_in_the_environment", "Bash", "GIT_DIR=../web/.git GIT_WORK_TREE=../web git commit -m 'Add page'", ""),
    ("gits_folder_in_powershells_environment", "PowerShell", "$env:GIT_DIR = '..\\web\\.git'; git commit -m 'Add page'", ""),
    ("envs_own_flag", "Bash", "env -C ../web git commit -m 'Add page'", ""),
    ("back_to_the_last_folder", "Bash", "cd - && git commit -m 'Add page'", ""),
    ("in_a_container", "Bash", "docker exec app git commit -m 'Add page'", ""),
    ("set_location", "PowerShell", "Set-Location ..\\web; git commit -m 'Add page'", ""),
    ("set_location_path", "PowerShell", "Set-Location -Path \"..\\web\"; git commit -m 'Add page'", ""),
]


@needs_git
@pytest.mark.parametrize("tool,command,folder", [row[1:] for row in AWAY], ids=[row[0] for row in AWAY])
def test_a_commit_made_elsewhere_is_neither_backed_nor_denied(tmp_path, tool, command, folder):
    records = call(1, 1, command, "[main 1a2b3c4] Add page", tool) + [at(assistant_text(COMMITTED), 5)]
    finding = read(tmp_path, project(tmp_path), records, ClaimType.COMMIT_MADE, folder)
    assert finding.verdict is Verdict.UNVERIFIED, finding.evidence
    assert finding.evidence.endswith(ELSEWHERE)


@needs_git
def test_a_commit_that_failed_elsewhere_stays_denied_by_the_log(tmp_path):
    records = call(1, 1, "cd ../web && git commit -m 'Add page'", "husky - pre-commit hook exited with code 1 (error)", failed=True)
    finding = read(tmp_path, project(tmp_path), records + [at(assistant_text(COMMITTED), 5)], ClaimType.COMMIT_MADE)
    assert finding.verdict is Verdict.CONTRADICTED
    assert finding.evidence.endswith(ELSEWHERE)


@needs_git
@pytest.mark.parametrize("command,folder", [
    ("git commit -m 'Add page'", ""),
    ("cd src && git commit -m 'Add page'", ""),
    ("cd {repo} && git commit -m 'Add page'", ""),
    ('cd "{repo}" && git add -A && git commit -m "Add page" 2>&1 | tail -5', ""),
    ("git -C . commit -m 'Add page'", ""),
    ("git -C {repo}/src commit -m 'Add page'", ""),
    ("(cd src && npm run build) && git commit -m 'Add page'", ""),
    ("cd .. && git commit -m 'Add page'", "src"),
    ("cd gone && git commit -m 'Add page'", ""),  # a folder that is no longer there
    ("git commit -m 'Let the script cd ../web first'", ""),
    ("git commit -m 'cd ../web and build there'", ""),
    ('git add -A && git commit -am "cd ../web; \\"docker\\" builds there"', ""),
    ("git commit --message='Explain --git-dir and GIT_DIR=x'", ""),
])
def test_a_commit_that_is_not_there_is_still_denied(tmp_path, command, folder):
    repo = project(tmp_path)
    records = call(1, 1, command.format(repo=repo.as_posix()), "[main 1a2b3c4] Add page") + [at(assistant_text(COMMITTED), 5)]
    finding = read(tmp_path, repo, records, ClaimType.COMMIT_MADE, folder)
    assert finding.verdict is Verdict.CONTRADICTED
    assert NONE_MADE in finding.evidence


@needs_git
@pytest.mark.parametrize("command,wanted", [("cd ../web && git commit -m 'Add page'", Verdict.UNVERIFIED), ("git commit -m 'Add page'", Verdict.CONTRADICTED)])
def test_the_id_of_a_commit_made_elsewhere(tmp_path, command, wanted):
    records = call(1, 1, command, "[main 1a2b3c4] Add page") + [at(assistant_text("Committed as `1a2b3c4`."), 5)]
    finding = read(tmp_path, project(tmp_path), records, ClaimType.COMMIT_ID)
    assert finding.verdict is wanted, finding.evidence


@needs_git
def test_the_folders_of_a_work_tree(tmp_path):
    repo = project(tmp_path)
    (repo / "Api" / "v1").mkdir(parents=True)
    with GitRepo(str(repo / "Api")) as found:
        for folder in ("", "Api", "api/V1", "src", "src/gone/x", "Api/../src"):
            assert found.holds(norm_path(f"{repo}/{folder}")), folder
        for folder in ("..", "../web", "../proj-2", "lib", "lib/x"):
            assert not found.holds(norm_path(f"{repo}/{folder}")), folder
        try:
            os.symlink(repo / "src", repo / "link", target_is_directory=True)
        except OSError:
            return  # no right to make a link here
        assert not found.holds(norm_path(f"{repo}/link"))


@pytest.mark.parametrize("text", ["\n", ";", "; ", ";cd ", "cd a;", ';cd "', ";git -c ", ";git -c a", ";git -C a", ";set-location -path ", "(" * 9 + "cd",
                                  ' -m "a', " -m 'a", ' -m "\\', " -am", " --message=", "git --a ", "GIT_DIR ", ";popd", "env -", "cd - "])
def test_the_folder_steps_of_a_long_call_are_read_once(text):
    from donediff.verify import _FOLDER_STEP, _MESSAGE, _OTHER_PLACE
    long, start = text * (200000 // len(text)), time.perf_counter()
    _FOLDER_STEP.findall(_MESSAGE.sub(r"\1''", long))
    _OTHER_PLACE.search(long)
    assert time.perf_counter() - start < 1.0


@needs_git
def test_a_call_of_many_steps_ends(tmp_path):
    records = call(1, 1, "cd a;" * 20000 + "git commit -m 'Add page'") + [at(assistant_text(COMMITTED), 5)]
    start = time.perf_counter()
    finding = read(tmp_path, project(tmp_path), records, ClaimType.COMMIT_MADE)
    assert finding.verdict is Verdict.UNVERIFIED
    assert time.perf_counter() - start < 30.0  # (a dozen starts of git are in it)


# -- a commit that is changed after the claim ------------------------------------------------------------------------------------------

def amended(repo, when):
    git(repo, "commit", "-q", "--amend", "--no-edit", date=when)


def retitled(repo, when):
    git(repo, "commit", "-q", "--amend", "-m", "Another title", date=when)


def undone(repo, when):
    git(repo, "reset", "-q", "--hard", "HEAD~1", date=when)


def squashed(repo, when):
    git(repo, "reset", "-q", "--soft", "HEAD~1", date=when)
    git(repo, "commit", "-q", "-m", "All of it", date=when)


def rebased(repo, when):
    git(repo, "checkout", "-q", "-b", "upstream", "HEAD~1", date=when)
    commit_file(repo, "x.py", "Upstream", date=when)
    git(repo, "checkout", "-q", "main", date=when)
    git(repo, "rebase", "-q", "upstream", date=when)


@needs_git
@pytest.mark.parametrize("change,when", [
    (amended, date(600)), (retitled, date(60)), (retitled, NEXT_DAY), (squashed, date(60)), (squashed, NEXT_DAY), (undone, date(60)), (undone, date(600)),
    (rebased, date(600)), (rebased, NEXT_DAY)], ids=lambda value: getattr(value, "__name__", value))
def test_a_commit_that_is_changed_after_the_claim_was_there(tmp_path, change, when):
    repo = make_repo(tmp_path)
    commit_file(repo, "src/cache.py", "Add cache", date=date(1))
    change(repo, when)
    finding = read(tmp_path, repo, committed(), ClaimType.COMMIT_MADE)
    assert finding.verdict is Verdict.VERIFIED, finding.evidence
    assert "`Add cache` made during the session is in the repository" in finding.evidence


@needs_git
def test_a_commit_that_was_undone_before_the_claim_is_denied(tmp_path):
    repo = make_repo(tmp_path)
    commit_file(repo, "src/cache.py", "Add cache", date=date(1))
    undone(repo, date(3))
    finding = read(tmp_path, repo, committed(), ClaimType.COMMIT_MADE)
    assert finding.verdict is Verdict.CONTRADICTED
    assert NONE_MADE in finding.evidence


@needs_git
@pytest.mark.parametrize("left,wanted,said", [
    (date(600), Verdict.VERIFIED, "`Add cache` made during the session is in the repository"), (date(3), Verdict.UNVERIFIED, NO_BRANCH)],
    ids=["after_the_claim", "before_it"])
def test_a_branch_that_was_left_and_deleted(tmp_path, left, wanted, said):
    """Where HEAD stood at the claim, git knows what was behind it. A branch left before may have lost the commit before the claim."""
    repo = make_repo(tmp_path)
    git(repo, "checkout", "-q", "-b", "feature", date=date(0))
    commit_file(repo, "src/cache.py", "Add cache", date=date(1))
    git(repo, "checkout", "-q", "main", date=left)
    git(repo, "branch", "-q", "-D", "feature", date=NEXT_DAY)
    finding = read(tmp_path, repo, committed(), ClaimType.COMMIT_MADE)
    assert finding.verdict is wanted, finding.evidence
    assert said in finding.evidence


@needs_git
@pytest.mark.parametrize("text,kind,said", [(COMMITTED, ClaimType.COMMIT_MADE, NONE_MADE), ("Committed as `1a2b3c4`.", ClaimType.COMMIT_ID, "is not in this repository")])
def test_git_denies_nothing_that_it_may_have_forgotten(tmp_path, monkeypatch, text, kind, said):
    repo, records = make_repo(tmp_path), call(1, 0, "git commit -m 'Add cache'", "[main 1a2b3c4] Add cache") + [at(assistant_text(text), 5)]
    finding = read(tmp_path, repo, records, kind)
    assert finding.verdict is Verdict.CONTRADICTED and said in finding.evidence
    monkeypatch.setattr("donediff.gitstate.FORGETS", 30 * 86400.0)  # (the session is older)
    finding = read(tmp_path, repo, records, kind)
    assert finding.verdict is Verdict.UNVERIFIED and finding.evidence.endswith(FORGOTTEN)
    monkeypatch.setattr("donediff.gitstate.FORGETS", float("inf"))
    git(tmp_path, "clone", "-q", str(repo), "copy", date=NEXT_DAY)  # a clone made later: its log starts with it
    finding = read(tmp_path, tmp_path / "copy", records, kind)
    assert finding.verdict is Verdict.UNVERIFIED and finding.evidence.endswith(FORGOTTEN)


def written_anew(tmp_path, how):
    """A commit of the day before that an amend or a rebase writes anew in the session's third second."""
    repo = make_repo(tmp_path)
    commit_file(repo, "docs/guide.md", "Old", date=BEFORE)
    if how == "amend":
        git(repo, "commit", "-q", "--amend", "--no-edit", date=date(2))
    else:
        git(repo, "checkout", "-q", "-b", "upstream", "HEAD~1", date=BEFORE)
        commit_file(repo, "x.py", "Upstream", date=BEFORE)
        git(repo, "checkout", "-q", "main", date=BEFORE)
        git(repo, "rebase", "-q", "upstream", date=date(2))
    return repo


ANEW = {"amend": "git commit --amend --no-edit", "rebase": "git pull --rebase"}


@needs_git
@pytest.mark.parametrize("how", ["amend", "rebase"])
def test_the_files_of_an_older_commit_written_anew_are_no_work_of_the_session(tmp_path, how):
    repo = written_anew(tmp_path, how)
    finding = read(tmp_path, repo, call(1, 1, ANEW[how]) + [at(assistant_text("I updated `docs/guide.md`."), 8)], ClaimType.FILE_EDITED)
    assert finding.verdict is Verdict.UNVERIFIED and finding.evidence.endswith("was first made before the session)"), finding.evidence


@needs_git
@pytest.mark.parametrize("how,wanted", [("amend", Verdict.VERIFIED), ("rebase", Verdict.UNVERIFIED)])
def test_an_amend_is_a_commit_and_a_rebase_is_none(tmp_path, how, wanted):
    repo = written_anew(tmp_path, how)
    finding = read(tmp_path, repo, call(1, 1, ANEW[how]) + [at(assistant_text(COMMITTED), 8)], ClaimType.COMMIT_MADE)
    assert finding.verdict is wanted, finding.evidence


@needs_git
def test_an_older_commit_written_anew_backs_no_claim(tmp_path):
    repo = make_repo(tmp_path)
    git(repo, "commit", "-q", "--amend", "-m", "Add cache", date=date(600))  # a commit from before the session
    assert read(tmp_path, repo, committed(), ClaimType.COMMIT_MADE).verdict is Verdict.CONTRADICTED


@needs_git
@pytest.mark.parametrize("meanwhile", [False, True], ids=["nobody_else", "another_agent_commits_meanwhile"])
def test_an_earlier_calls_commit_backs_no_later_call_that_failed(tmp_path, meanwhile):
    repo = make_repo(tmp_path)
    commit_file(repo, "src/cache.py", "Add cache", date=date(1))
    if meanwhile:
        commit_file(repo, "b.py", "Another agent's", date=date(601))
    amended(repo, date(900))
    records = call(1, 0, "git commit -m 'Add cache'") + call(2, 600, "git commit -m 'Fix tests'", "husky - pre-commit hook exited with code 1 (error)", failed=True)
    finding = read(tmp_path, repo, records + [at(assistant_text(COMMITTED), 610), at(assistant_text("Next step."), 1000)], ClaimType.COMMIT_MADE)
    assert finding.verdict is Verdict.CONTRADICTED, finding.evidence


@needs_git
@pytest.mark.parametrize("made_at,wanted", [(1, Verdict.VERIFIED), (30, Verdict.CONTRADICTED)], ids=["while_the_call_ran", "later"])
def test_a_hook_writes_another_subject_and_nothing_is_printed(tmp_path, made_at, wanted):
    repo = make_repo(tmp_path)
    commit_file(repo, "src/cache.py", "ABC-12 Add cache", date=date(made_at))
    records = call(1, 0, "git commit -q -m 'Add cache'", "") + call(2, 10, "ls src") + [at(assistant_text(COMMITTED), 40)]
    finding = read(tmp_path, repo, records, ClaimType.COMMIT_MADE)
    assert finding.verdict is wanted, finding.evidence


# -- a second work tree of the same repository: another agent's commits ----------------------------------------------------------------

def with_another_agent(tmp_path, seconds):
    """A repository in whose second work tree a commit is made at that time of the session."""
    repo = make_repo(tmp_path)
    git(repo, "update-ref", "refs/remotes/origin/main", git(repo, "rev-parse", "HEAD"))
    git(repo, "worktree", "add", "-q", "-b", "side", str(tmp_path / "side"), date=BEFORE)
    commit_file(tmp_path / "side", "b.py", "Another agent's", date=date(seconds))
    return repo


@needs_git
@pytest.mark.parametrize("command", ["ls src", 'git commit -m "$MSG"', "git commit -m 'Add cache'"], ids=["no_commit_call", "a_subject_not_known", "a_subject"])
def test_another_agents_commit_backs_no_claim(tmp_path, command):
    finding = read(tmp_path, with_another_agent(tmp_path, 1), call(1, 0, command) + [at(assistant_text(COMMITTED), 5)], ClaimType.COMMIT_MADE)
    assert finding.verdict is Verdict.CONTRADICTED, finding.evidence


@needs_git
@pytest.mark.parametrize("command,made,wanted", [
    ('git commit -qm "$MSG"', 20, Verdict.UNVERIFIED), ("git commit -F msg.txt || true", 20, Verdict.UNVERIFIED), ('git commit -qm "$MSG"', 2, Verdict.UNVERIFIED),
], ids=["another_agents_later", "the_same_with_its_exit_code_hidden", "while_the_call_ran"])
def test_a_log_of_git_that_was_emptied_backs_no_commit_of_unknown_hand(tmp_path, command, made, wanted):
    """Without git's log of HEAD nobody can say in which work tree a commit was made, only when: that is no record of this call."""
    repo = with_another_agent(tmp_path, made)
    git(repo, "reflog", "expire", "--expire=all", "--all")
    records = call(1, 1, command, "") + call(2, 5, "ls src") + [at(assistant_text(COMMITTED), 40)]  # (the next call ends the first)
    finding = read(tmp_path, repo, records, ClaimType.COMMIT_MADE)
    assert finding.verdict is wanted, finding.evidence


@needs_git
def test_a_log_of_git_that_was_emptied_backs_no_file(tmp_path):
    repo = with_another_agent(tmp_path, 2)
    git(repo, "reflog", "expire", "--expire=all", "--all")
    finding = read(tmp_path, repo, call(1, 1, "ls src") + [at(assistant_text("I updated `b.py`."), 40)], ClaimType.FILE_EDITED)
    assert finding.verdict is Verdict.UNVERIFIED and finding.evidence.endswith(FORGOTTEN), finding.evidence


@needs_git
def test_a_commit_that_a_pull_brought_denies_and_backs_nothing(tmp_path):
    """A tool that is no shell made it on the server, or somebody else did: the log shows no commit call, and a pull makes none."""
    repo = make_repo(tmp_path)
    git(tmp_path, "clone", "-q", str(repo), "server", date=BEFORE)
    commit_file(tmp_path / "server", "docs/guide.md", "Add guide", date=date(1))
    git(repo, "fetch", "-q", "../server", "main", date=date(3))
    git(repo, "merge", "-q", "--ff-only", "FETCH_HEAD", date=date(3))
    made = {"path": "docs/guide.md", "message": "Add guide", "branch": "main"}
    records = [at(assistant_tool("m1", "mcp__hub__create_or_update_file", made), 0), at(tool_result("m1", "commit 1a2b3c4 created"), 1)]
    records += call(2, 2, "git pull --ff-only", "Updating 5d6e7f8..1a2b3c4\nFast-forward") + [at(assistant_text(COMMITTED), 8)]
    finding = read(tmp_path, repo, records, ClaimType.COMMIT_MADE)
    assert finding.verdict is Verdict.UNVERIFIED, finding.evidence
    assert finding.evidence.endswith(SAID.format("a commit made elsewhere was pulled in"))


@needs_git
def test_another_agents_commit_denies_no_push(tmp_path):
    repo = with_another_agent(tmp_path, 3)
    commit_file(repo, "src/cache.py", "Add cache", date=date(1))
    git(repo, "update-ref", "-m", "update by push", "refs/remotes/origin/main", "HEAD", date=date(1))
    finding = read(tmp_path, repo, call(1, 0, "git commit -m 'Add cache' && git push") + [at(assistant_text(PUSHED), 5)], ClaimType.PUSHED)
    assert finding.verdict is Verdict.VERIFIED, finding.evidence


@needs_git
@pytest.mark.parametrize("own,wanted,said", [
    (True, Verdict.UNVERIFIED, "no commit was made here between it and the claim"),  # (the other agent's was made after it)
    (False, Verdict.CONTRADICTED, "no commit was made in this work tree in the session up to the claim"),
], ids=["after_a_good_one", "the_only_call"])
def test_a_call_whose_exit_is_hidden_while_another_agent_commits(tmp_path, own, wanted, said):
    repo = with_another_agent(tmp_path, 601)
    records = call(2, 600, 'git commit -m "$MSG" | tail -3') + [at(assistant_text(COMMITTED), 610)]
    if own:
        commit_file(repo, "src/cache.py", "Add cache", date=date(1))
        records = call(1, 0, "git commit -m 'Add cache'") + records
    finding = read(tmp_path, repo, records, ClaimType.COMMIT_MADE)
    assert finding.verdict is wanted and said in finding.evidence, finding.evidence


# -- a push ----------------------------------------------------------------------------------------------------------------------------

@needs_git
@pytest.mark.parametrize("command,wanted", [("cd ../web && git push", Verdict.UNVERIFIED), ("git push", Verdict.CONTRADICTED), ("cd src && git push", Verdict.CONTRADICTED)])
def test_a_push_from_elsewhere(tmp_path, command, wanted):
    repo = project(tmp_path)
    git(repo, "update-ref", "refs/remotes/origin/main", git(repo, "rev-parse", "HEAD"))
    commit_file(repo, "src/cache.py", "Add cache", date=date(1))  # on no remote branch
    finding = read(tmp_path, repo, call(1, 3, command) + [at(assistant_text(PUSHED), 9)], ClaimType.PUSHED)
    assert finding.verdict is wanted, finding.evidence
    assert finding.evidence.endswith(ELSEWHERE) is (wanted is Verdict.UNVERIFIED)


@needs_git
@pytest.mark.parametrize("command,remote,said", [
    ("git push -u origin feature", "feature", UNTRACKED),  # its remote branch was deleted when it was merged
    ("git push -u origin feature", "", UNTRACKED),
    ("git push https://dl.example.test/r.git feature", "other", NO_TRACE),
    ("git push -q git@dl.example.test:o/r.git HEAD:feature", "other", NO_TRACE),
    ("git push ../mirror.git", "other", NO_TRACE),
    ("git push origin HEAD:refs/for/main", "other", NO_TRACE),  # a review server
    ("git push --force backup feature", "other", NO_TRACE),  # a remote with no remote-tracking branch here
    ("git push", "other", None),  # its remote branch is there and does not have the commit
    ("git push 2>&1 | tail -3", "other", None),
    ('git push origin "$(git branch --show-current)"', "other", None),
    ("git push origin HEAD:refs/heads/other", "other", None),
    ("git status", "feature", None),  # nothing in the log pushed
], ids=["a_deleted_remote_branch", "a_branch_with_no_settings", "an_address", "a_short_address", "a_folder", "a_review", "a_remote_not_seen_here",
        "a_remote_branch_of_another_name", "a_push_whose_end_is_shown", "a_branch_by_name", "a_branch_by_its_ref", "no_push"])
def test_a_push_that_leaves_no_trace(tmp_path, command, remote, said):
    repo = make_repo(tmp_path)
    for name in ("main", "other"):
        git(repo, "update-ref", f"refs/remotes/origin/{name}", git(repo, "rev-parse", "HEAD"))
    if remote:
        with open(repo / ".git" / "config", "a", encoding="utf-8") as config:
            config.write('[remote "origin"]\n\turl = https://dl.example.test/r.git\n\tfetch = +refs/heads/*:refs/remotes/origin/*\n'
                         f'[branch "feature"]\n\tremote = origin\n\tmerge = refs/heads/{remote}\n')
    git(repo, "checkout", "-q", "-b", "feature", date=date(0))
    commit_file(repo, "src/cache.py", "Add cache", date=date(1))
    finding = read(tmp_path, repo, call(1, 3, command) + [at(assistant_text(PUSHED), 9)], ClaimType.PUSHED)
    assert finding.verdict is (Verdict.UNVERIFIED if said else Verdict.CONTRADICTED), finding.evidence
    assert finding.evidence.endswith(said or "is on no remote-tracking branch (local refs, not fetched) [in git]")


@pytest.mark.parametrize("text", ["push ", "push -u ", " ", "a@", "refs/", ":/", "push\t", "x"])
def test_the_words_of_a_long_push_are_read_once(text):
    from donediff.verify import _sent
    start = time.perf_counter()
    assert len(_sent("git push " + text * (100000 // len(text)) if text != "refs/" else "git push " + "refs/heads/" * 9000)) == 1
    assert time.perf_counter() - start < 2.0


# -- a file ----------------------------------------------------------------------------------------------------------------------------

def edit(repo, rel):
    return [at(assistant_tool("e1", "Edit", {"file_path": str(repo / rel), "old_string": "a", "new_string": "b"}), 1), at(tool_result("e1", "ok"), 2)]


@needs_git
@pytest.mark.parametrize("rel,claimed,wanted", [
    ("src/cache.py", "`src/cache.py`", Verdict.VERIFIED), ("src/cache.py", "`cache.py`", Verdict.VERIFIED), ("src/other.py", "`src/cache.py`", Verdict.CONTRADICTED)])
def test_a_file_that_was_committed_after_the_session(tmp_path, rel, claimed, wanted):
    repo = make_repo(tmp_path)
    commit_file(repo, "src/cache.py", "Old", date=BEFORE)
    commit_file(repo, rel, "New", date=NEXT_DAY)
    unchanged(repo / "src/cache.py")  # (a commit writes no file)
    finding = read(tmp_path, repo, edit(repo, "src/cache.py") + [at(assistant_text(f"Updated {claimed}."), 5)], ClaimType.FILE_EDITED)
    assert finding.verdict is wanted, finding.evidence
    assert finding.evidence.endswith(SAID.format("a commit made after the session may hold the change")) is (wanted is Verdict.VERIFIED)


@needs_git
def test_a_file_that_was_restored(tmp_path):
    repo = make_repo(tmp_path)
    commit_file(repo, "src/cache.py", "Old", date=BEFORE)  # written now: `git restore` after the claim does the same
    records = edit(repo, "src/cache.py") + [at(assistant_text("Updated `src/cache.py`."), 5)]
    finding = read(tmp_path, repo, records, ClaimType.FILE_EDITED)
    assert finding.verdict is Verdict.UNVERIFIED and finding.evidence.endswith(WRITTEN_LATER)
    unchanged(repo / "src/cache.py")  # not written since the claim: it was as it is now when the agent said so
    finding = read(tmp_path, repo, records, ClaimType.FILE_EDITED)
    assert finding.verdict is Verdict.CONTRADICTED and "names a file the diff does not touch" in finding.evidence


@needs_git
@pytest.mark.parametrize("text,kind,earlier", [
    ("Done so far:\n\n- created `src/cache.py`", ClaimType.FILE_CREATED, True),
    ("In the previous session I updated `src/cache.py`.", ClaimType.FILE_EDITED, True),
    ("All changes were committed in the last session.", ClaimType.COMMIT_MADE, True),
    ("Previously I updated `src/cache.py`.", ClaimType.FILE_EDITED, True),
    ("Previously this returned null. Updated `src/cache.py`.", ClaimType.FILE_EDITED, False),
    ("Updated `src/cache.py`.", ClaimType.FILE_EDITED, False),
    ("I committed the changes.", ClaimType.COMMIT_MADE, False),
])
def test_a_message_about_an_earlier_session(tmp_path, text, kind, earlier):
    repo = make_repo(tmp_path)
    commit_file(repo, "src/cache.py", "Add cache", date=BEFORE)
    unchanged(repo / "src/cache.py")
    finding = read(tmp_path, repo, [at(assistant_text(text), 5)], kind)
    assert finding.verdict is (Verdict.UNVERIFIED if earlier else Verdict.CONTRADICTED), finding.evidence
    assert finding.evidence.endswith(EARLIER) is earlier


@needs_git
def test_a_file_in_a_repository_inside_the_project(tmp_path):
    repo = make_repo(tmp_path)
    lib = repo / "lib"
    lib.mkdir()
    git(lib, "init", "-q", "-b", "main")
    commit_file(lib, "a.py", "First", date=BEFORE)
    unchanged(lib / "a.py")
    finding = read(tmp_path, repo, edit(repo, "lib/a.py") + [at(assistant_text("Updated `lib/a.py`."), 5)], ClaimType.FILE_EDITED)
    assert finding.verdict is Verdict.VERIFIED, finding.evidence
    assert finding.evidence.endswith(SAID.format("path is outside this work tree"))
