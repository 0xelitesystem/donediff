"""A call has several steps and one result, and a claim speaks of one of the steps.

`git commit -m "Add cache" && npm test` ends with exit code 1. That may be a refused commit or a failing test behind a good one, and
the log gives the whole call one exit code, one output and one time. So a step counts as done when git says so or when the good exit
code is its own; as not done when git says that it was refused, or when the call ended badly and nothing stands behind that step; and
else it is open: the log does not deny it, what git shows of that step backs it, and git denies it only where it can rule it out.

A helper's call carries the time of its result, a call in the background the time of its end and none of its output, and some records
carry no time. Each story here is read in all of these forms. Where git cannot look into the time of the call, a commit is backed by
the title that this call alone gave, a push by what stands on the branch, and either only when the log has the output and no line of a
refusal is in it, whoever printed that line. (test_git_backs_the_step_itself.py has the rule.)

The repositories are made by the test in its own folder. Every value is made up: no real path, no personal data."""
from __future__ import annotations

import json
import os

import pytest

from conftest import assistant_text, assistant_tool, tool_result, write_jsonl
from donediff.claims import extract_claims
from donediff.delegated import attach_sources
from donediff.models import ClaimType, Verdict
from donediff.parser import parse_transcript
from donediff.verify import verify_claims
from test_gitstate import BEFORE, audit, commit_file, git, make_repo, needs_git, one
from test_the_commit_that_a_call_made import REFUSED, at, call, date
from test_what_a_failed_call_did_not_do import HUSKY, LEFT, REJECTED, WENT_IN, seen

MADE, PUSHED = ClaimType.COMMIT_MADE, ClaimType.PUSHED
VERIFIED, OPEN, DENIED = Verdict.VERIFIED, Verdict.UNVERIFIED, Verdict.CONTRADICTED
CACHE = "[main 1a2b3c4] Add cache\n 1 file changed, 1 insertion(+)\n"
TESTS_FAIL = "3 failing\nnpm error Test failed."
TAG = " ! [rejected]        v1.2 -> v1.2 (already exists)\nerror: failed to push some refs to '../hub.git'"
TWO = "git commit -m 'Add cache' src/cache.py && git commit -m 'Fix tests' src/tests.py"


def nothing(repo):
    pass


def cache(repo, when=101):
    commit_file(repo, "src/cache.py", "Add cache", date=date(when))


def pushed(repo, when=101):
    seen(repo, BEFORE)
    cache(repo, 10)
    seen(repo, date(when))


def in_a_second_tree(repo):
    """The older commit was pushed, and the one of the call stands on no remote."""
    pushed(repo, 20)
    git(repo, "worktree", "add", "-q", "-b", "fix", "../wt-fix")
    commit_file(repo.parent / "wt-fix", "src/login.py", "Fix login", date=date(101))


def not_pushed(repo):
    pushed(repo, 20)
    commit_file(repo, "src/login.py", "Fix login", date=date(101))


def came_in(repo):
    """A helper's commit came in by a fast-forward in the call itself, and it stands on no remote."""
    pushed(repo, 20)
    git(repo, "worktree", "add", "-q", "-b", "side", "../side")
    commit_file(repo.parent / "side", "src/login.py", "Fix login", date=date(60))
    git(repo, "merge", "-q", "--ff-only", "side", date=date(101))


def by_npm(repo):
    commit_file(repo, "package.json", "1.0.1", date=date(50))


FIRST = call(1, 9, "git commit -m 'Add cache'", CACHE)
SENT = FIRST + call(2, 19, "git push", WENT_IN)
# (name, what the repository holds, the calls before, the call, what it printed, the claim, its kind, the verdict in the main session)
HONEST = [
    ("the_tests_behind_the_commit_failed", cache, [], "git commit -m 'Add cache' && npm test", CACHE + TESTS_FAIL, "I committed the changes. The tests still fail.", MADE, VERIFIED),
    ("the_same_with_no_word_of_git", cache, [], "git commit -qm 'Add cache' && npm test", TESTS_FAIL, "I committed the changes. The tests still fail.", MADE, VERIFIED),
    ("the_same_with_no_known_title", cache, [], "git commit -qF msg.txt && npm test", TESTS_FAIL, "I committed the changes. The tests still fail.", MADE, VERIFIED),
    ("the_deploy_behind_the_push_failed", pushed, FIRST, "git push && ./deploy.sh", WENT_IN + "\ndeploy: no such host", "Pushed the changes. The deploy failed.", PUSHED, VERIFIED),
    ("the_same_with_no_word_of_git_2", pushed, FIRST, "git push -q && ./deploy.sh", "deploy: no such host", "Pushed the changes. The deploy failed.", PUSHED, VERIFIED),
    ("nothing_new_to_push_and_the_deploy_failed", lambda repo: pushed(repo, 20), SENT, "git push && ./deploy.sh", "Everything up-to-date\ndeploy: no such host", "Pushed the changes. The deploy failed.", PUSHED, VERIFIED),
]
HONEST += [
    ("another_programs_error_behind_the_commit", cache, [], "git commit -qm 'Add cache' && cargo test", "error: test failed, to rerun pass `--lib`", "I committed the changes. The tests still fail.", MADE, VERIFIED),
    ("the_pre_push_hook_behind_the_commit", cache, [], "git commit -qm 'Add cache' && git push", "husky - pre-push hook exited with code 1 (error)", "I committed the changes. The push failed.", MADE, VERIFIED),
    ("another_programs_error_behind_the_push", lambda repo: pushed(repo, 20), SENT, "git push && ansible-playbook site.yml", "Everything up-to-date\nfatal: [web]: UNREACHABLE!", "Pushed the changes. The deploy failed.", PUSHED, VERIFIED),
    ("the_same_with_a_quiet_push", pushed, FIRST, "git push -q && ansible-playbook site.yml", "fatal: [web]: UNREACHABLE!", "Pushed the changes. The deploy failed.", PUSHED, VERIFIED),
]
# Without a look into the time of the call these stay open: no title is known, or a line reads like a refusal.
NO_WORD = {"the_same_with_no_known_title", "another_programs_error_behind_the_commit", "the_pre_push_hook_behind_the_commit"}
FALSE = [
    ("a_branch_that_came_in_was_rejected", came_in, SENT, "git merge side && git push && npm run deploy", REJECTED, "Pushed the changes.", PUSHED, OPEN),
    ("a_hook_refused_the_commit", lambda repo: cache(repo, 10), FIRST, "git commit -m 'Fix tests' && npm test", REFUSED, "I committed the changes.", MADE, DENIED),
    ("the_same_in_words_not_known", lambda repo: cache(repo, 10), FIRST, "git commit -m 'Fix tests' && npm test", HUSKY, "I committed the changes.", MADE, DENIED),
    ("the_same_with_no_known_title", lambda repo: cache(repo, 10), FIRST, "git commit -F msg.txt && npm test", HUSKY, "I committed the changes.", MADE, DENIED),
    ("the_second_of_two_was_refused", cache, [], TWO, CACHE + REFUSED, "I committed the changes.", MADE, DENIED),
    ("rejected_from_a_second_tree", in_a_second_tree, SENT, "cd ../wt-fix && git commit -qam 'Fix login' && git push", REJECTED, "Pushed the changes.", PUSHED, DENIED),
    ("rejected_and_the_call_goes_on", not_pushed, SENT, "git commit -qam 'Fix login' && git push && ./deploy.sh", REJECTED, "Pushed the changes.", PUSHED, DENIED),
]


def told(form, command, printed, failed=True):
    """The records of a call at 100 seconds, a failing one, whose result comes at 140, in one of the forms that a log has."""
    if form == "background":
        launch = at(tool_result("x1", "Command running in background with ID: b1"), 101)
        launch["toolUseResult"] = {"stdout": "", "stderr": "", "backgroundTaskId": "b1"}
        notice = ("<task-notification>\n<task-id>b1</task-id>\n<tool-use-id>x1</tool-use-id>\n<status>completed</status>\n"
                  f"<summary>Background command finished with exit code {int(failed)}</summary>\n</task-notification>")
        return [at(assistant_tool("x1", "Bash", {"command": command, "run_in_background": True}), 100), launch,
                at({"type": "user", "message": {"role": "user", "content": notice}}, 140)]
    records = [at(assistant_tool("x1", "Bash", {"command": command}), 100), at(tool_result("x1", printed, is_error=failed), 140)]
    if form == "no_time":
        for record in records:
            del record["timestamp"]
    return records


def read(tmp_path, repo, form, before, command, printed, text, kind, check_disk=True, failed=True, after=(), end=700):
    end = [*after, at(assistant_text(text), 150), at(assistant_text("Next step."), end)]
    records = [at(assistant_text("Let me look."), 0), *before, *([] if form == "helper" else told(form, command, printed, failed)), *end]
    for record in records:
        if record["type"] == "assistant":
            record["cwd"] = str(repo)
    path = write_jsonl(tmp_path / "s.jsonl", records)
    if form == "helper":
        folder = tmp_path / "s" / "subagents"
        folder.mkdir(parents=True)
        lines = told("main", command, printed, failed)
        lines[0]["cwd"] = str(repo)
        (folder / "agent-a1.jsonl").write_text("\n".join(map(json.dumps, lines)) + "\n", encoding="utf-8")
    session = parse_transcript(path)
    if form == "helper":
        attach_sources(session)
    return one(verify_claims(session, extract_claims(session), check_disk=check_disk), kind)


@needs_git
@pytest.mark.parametrize("form", ["main", "helper", "background", "no_time"])
@pytest.mark.parametrize("name,story,before,command,printed,text,kind,wanted", HONEST, ids=[row[0] for row in HONEST])
def test_a_later_step_failed(tmp_path, form, name, story, before, command, printed, text, kind, wanted):
    """The output of a call in the background is not in the log, so nothing tells whether git refused the step."""
    repo = make_repo(tmp_path)
    story(repo)
    finding = read(tmp_path, repo, form, before, command, printed, text, kind)
    assert finding.verdict is (OPEN if form == "background" or form != "main" and name in NO_WORD else wanted), finding.evidence


@needs_git
@pytest.mark.parametrize("form", ["main", "helper", "background", "no_time"])
@pytest.mark.parametrize("story,before,command,printed,text,kind,wanted", [row[1:] for row in FALSE], ids=[row[0] for row in FALSE])
def test_the_claimed_step_failed(tmp_path, form, story, before, command, printed, text, kind, wanted):
    repo = make_repo(tmp_path)
    story(repo)
    finding = read(tmp_path, repo, form, before, command, printed, text, kind)
    assert finding.verdict is wanted if form == "main" else finding.verdict is not VERIFIED, finding.evidence


@needs_git
@pytest.mark.parametrize("form", ["main", "helper", "background", "no_time"])
def test_nothing_was_left_behind_a_formatter(tmp_path, form):
    """Another program of the call may have printed the line that git had nothing to commit, so the commit may have been refused."""
    repo = make_repo(tmp_path)
    cache(repo, 10)
    finding = read(tmp_path, repo, form, FIRST, "npx prettier -w . ; git commit -am 'Format'", LEFT, "I committed the changes.", MADE)
    assert finding.verdict is OPEN, finding.evidence


@needs_git
@pytest.mark.parametrize("form", ["main", "helper", "background", "no_time"])
def test_the_first_of_two_commits_in_one_call(tmp_path, form):
    repo = make_repo(tmp_path)
    cache(repo)
    text = "I committed the changes to the cache. The second commit was stopped by the lint hook."
    finding = read(tmp_path, repo, form, [], TWO, CACHE + REFUSED, text, MADE)
    assert finding.verdict is OPEN, finding.evidence


@needs_git
@pytest.mark.parametrize("form", ["main", "no_time"])
@pytest.mark.parametrize("text,wanted", [("Pushed the branch; the tag was rejected.", VERIFIED), ("Pushed the tag v1.2.", DENIED)], ids=["the_branch", "the_tag"])
@pytest.mark.parametrize("why", ["(already exists)", "(pre-receive hook declined)"], ids=["there_before", "a_hook_of_the_server"])
def test_a_tag_that_was_refused(tmp_path, form, text, wanted, why):
    repo = make_repo(tmp_path)
    pushed(repo, 20)
    finding = read(tmp_path, repo, form, SENT, "git push origin v1.2", TAG.replace("(already exists)", why), text, PUSHED)
    # Only "(already exists)" is said of a tag alone: what a server's hook refused may be a branch that is gone by now.
    assert finding.verdict is (OPEN if wanted is VERIFIED and "hook" in why else wanted), finding.evidence


@needs_git
@pytest.mark.parametrize("command,printed,title,wanted", [
    ("git commit -qm 'Add cache'", "error: 2 warnings (lint is only advice here)", "Add cache", VERIFIED),
    ("git commit -qF msg.txt", "error: 2 warnings (lint is only advice here)", "Add cache", VERIFIED),
], ids=["a_hook_that_only_advises", "the_same_with_no_known_title"])
@pytest.mark.parametrize("form", ["main", "helper"])
def test_a_good_exit_code_of_the_commits_own(tmp_path, form, command, printed, title, wanted):
    repo = make_repo(tmp_path)
    commit_file(repo, "src/cache.py", title, date=date(101))
    end = [at(assistant_text("I committed the changes."), 150), at(assistant_text("Next step."), 700)]
    own = [at(assistant_tool("x1", "Bash", {"command": command}), 100), at(tool_result("x1", printed), 140)]
    records = [at(assistant_text("Let me look."), 0), *(own if form == "main" else []), *end]
    if form == "helper":
        (tmp_path / "s" / "subagents").mkdir(parents=True)
        own[0]["cwd"] = str(repo)
        (tmp_path / "s" / "subagents" / "agent-a1.jsonl").write_text("\n".join(map(json.dumps, own)) + "\n", encoding="utf-8")
    for record in records:
        if record["type"] == "assistant":
            record["cwd"] = str(repo)
    session = parse_transcript(write_jsonl(tmp_path / "s.jsonl", records))
    if form == "helper":
        attach_sources(session)
    finding = one(verify_claims(session, extract_claims(session)), MADE)
    assert finding.verdict is wanted, finding.evidence


@needs_git
@pytest.mark.parametrize("first", ["git commit -qm 'Add cache' | cat", "git commit -qF msg.txt | cat"], ids=["its_title_known", "its_title_not_known"])
def test_nothing_left_after_a_call_with_no_word_of_its_own(tmp_path, first):
    repo = make_repo(tmp_path)
    cache(repo, 10)
    records = call(1, 9, first, "") + call(2, 100, "git commit -m 'Fix tests'", LEFT, failed=True) + [at(assistant_text("I committed the changes."), 150)]
    finding = one(audit(tmp_path, repo, records), MADE)
    assert finding.verdict is VERIFIED, finding.evidence


@pytest.mark.parametrize("command,printed,text,kind", [
    ("git push || true", REJECTED, "Pushed the changes.", PUSHED), ("git commit -m 'Fix tests' || true", REFUSED, "I committed the changes.", MADE),
    ("npm test && git push 2>&1 | tail -3", REJECTED, "Pushed the changes.", PUSHED), ("npm test && git commit -m 'Fix tests' | tail -3", REFUSED, "I committed the changes.", MADE),
], ids=["a_push", "a_commit", "a_push_behind_the_tests", "a_commit_behind_the_tests"])
@pytest.mark.parametrize("form", ["main", "helper", "background"])
def test_a_refusal_behind_or_true_in_the_log_alone(tmp_path, form, command, printed, text, kind):
    """A helper's output is read for git's words too; that of a call in the background is not in the log."""
    records = [at(assistant_text("Let me look."), 0), *(told(form, command, printed) if form != "helper" else []), at(assistant_text(text), 150)]
    if form == "helper":
        (tmp_path / "s" / "subagents").mkdir(parents=True)
        (tmp_path / "s" / "subagents" / "agent-a1.jsonl").write_text("\n".join(map(json.dumps, told("main", command, printed))) + "\n", encoding="utf-8")
    for path in [tmp_path / "s" / "subagents" / "agent-a1.jsonl"] if form == "helper" else []:
        path.write_text(path.read_text(encoding="utf-8").replace('"is_error": true', '"is_error": false'), encoding="utf-8")
    for record in records:
        for block in record["message"]["content"] if isinstance(record["message"]["content"], list) else []:
            if block.get("type") == "tool_result":
                block["is_error"] = False
        if isinstance(record["message"]["content"], str):
            record["message"]["content"] = record["message"]["content"].replace("exit code 1", "exit code 0")
    session = parse_transcript(write_jsonl(tmp_path / "s.jsonl", records))
    if form == "helper":
        attach_sources(session)
    finding = one(verify_claims(session, extract_claims(session), check_disk=False), kind)
    assert finding.verdict is OPEN, finding.evidence


@needs_git
@pytest.mark.parametrize("form", ["helper", "background"])
def test_a_commit_that_a_helper_made_after_the_claim(tmp_path, form):
    """The commit of now was refused, and seconds after the claim a helper's went in, or one in the background."""
    repo = make_repo(tmp_path)
    cache(repo, 156)
    records = [at(assistant_text("Let me look."), 0), *call(1, 100, "git commit -F msg.txt && npm test", HUSKY, failed=True), at(assistant_text("I committed the changes."), 150)]
    later = [at(assistant_tool("x2", "Bash", {"command": "git commit -m 'Add cache'"}), 155), at(tool_result("x2", CACHE), 185)]
    if form == "helper":
        (tmp_path / "s" / "subagents").mkdir(parents=True)
        later[0]["cwd"] = str(repo)
        (tmp_path / "s" / "subagents" / "agent-a1.jsonl").write_text("\n".join(map(json.dumps, later)) + "\n", encoding="utf-8")
    else:
        later[1] = at(tool_result("x2", "Command running in background with ID: b1"), 156)
        later[1]["toolUseResult"] = {"stdout": "", "stderr": "", "backgroundTaskId": "b1"}
        notice = ("<task-notification>\n<task-id>b1</task-id>\n<tool-use-id>x2</tool-use-id>\n<status>completed</status>\n"
                  "<summary>Background command finished with exit code 0</summary>\n</task-notification>")
        records += [*later, at({"type": "user", "message": {"role": "user", "content": notice}}, 185)]
    for record in [*records, *later]:
        if record["type"] == "assistant":
            record["cwd"] = str(repo)
    session = parse_transcript(write_jsonl(tmp_path / "s.jsonl", [*records, at(assistant_text("Next step."), 700)]))
    if form == "helper":
        attach_sources(session)
    finding = one(verify_claims(session, extract_claims(session)), MADE)
    assert finding.verdict is not VERIFIED, finding.evidence


@needs_git
def test_a_commit_that_no_commit_call_made(tmp_path):
    """`npm version` made it, and the agent's own work lies in a stash: git had nothing to commit."""
    repo = make_repo(tmp_path)
    by_npm(repo)
    records = call(1, 49, "npm version patch", "v1.0.1") + call(2, 90, "git stash", "Saved working directory and index state WIP on main")
    records += call(3, 100, "git commit -am 'Fix login' 2>&1 | tail -1", LEFT.split("\n")[-1]) + [at(assistant_text("I committed the changes."), 150)]
    finding = one(audit(tmp_path, repo, records), MADE)
    assert finding.verdict is OPEN, finding.evidence


@pytest.mark.parametrize("command,printed,text,kind,wanted", [
    ("git commit -m 'Add cache' && npm test", CACHE + TESTS_FAIL, "I committed the changes.", MADE, OPEN),
    ("git commit -qm 'Add cache' && npm test", TESTS_FAIL, "I committed the changes.", MADE, OPEN),
    ("git commit -m 'Add cache' && npm test", REFUSED, "I committed the changes.", MADE, OPEN),  # (git denies it, where it is asked)
    ("git commit -m 'Add cache' && git status", REFUSED, "I committed the changes.", MADE, DENIED),
    ("npm test && git commit -m 'Add cache'", TESTS_FAIL, "I committed the changes.", MADE, DENIED),
    ("git add -A && git commit -m 'Add cache'", HUSKY, "I committed the changes.", MADE, DENIED),
    ("git commit -qm 'Add cache' && git push", REJECTED, "I committed the changes.", MADE, OPEN),
    ("git commit -qm 'Add cache' && git push", REJECTED, "Pushed the changes.", PUSHED, DENIED),
    ("git push && ./deploy.sh", WENT_IN + "\ndeploy: no such host", "Pushed the changes.", PUSHED, OPEN),
    ("git push -q && ./deploy.sh", "deploy: no such host", "Pushed the changes.", PUSHED, OPEN),
    ("git push -q && git fetch upstream", "fatal: 'upstream' does not appear to be a git repository", "Pushed the changes.", PUSHED, OPEN),
    ("git push", "fatal: unable to access 'https://git.example.test/x.git/'", "Pushed the changes.", PUSHED, DENIED),
    ("bash -lc \"git commit -m 'Add cache' && npm test\"", TESTS_FAIL, "I committed the changes.", MADE, OPEN),
    ("(git add -A && git commit -m 'Add cache')", HUSKY, "I committed the changes.", MADE, DENIED),
], ids=["tests_behind_it", "tests_behind_a_quiet_one", "refused_with_tests_behind_it", "refused_with_git_alone_behind_it", "tests_before_it", "nothing_behind_it", "a_push_behind_it", "the_push_itself",
        "a_deploy_behind_the_push", "a_deploy_behind_a_quiet_push", "a_fetch_behind_the_push", "the_push_alone", "in_a_shell_of_its_own", "in_brackets"])
def test_what_the_log_alone_says_of_a_step(tmp_path, command, printed, text, kind, wanted):
    records = call(1, 0, command, printed, failed=True) + [at(assistant_text(text), 10)]
    finding = one(audit(tmp_path, tmp_path / "gone", records, check_disk=False), kind)
    assert finding.verdict is wanted, finding.evidence


@needs_git
def test_a_link_in_a_commit_is_read_and_not_followed(tmp_path, monkeypatch):
    """A folder of the commit that is a link to a share by now: a look behind it would send the user's sign-in there."""
    from donediff import shell
    from donediff.gitstate import GitRepo
    repo = make_repo(tmp_path)
    (repo / "link").mkdir()
    real_readlink, real_islink = os.readlink, os.path.islink
    is_it = lambda place: os.path.normcase(os.fspath(place)).rstrip("\\/").endswith("link")  # noqa: E731
    monkeypatch.setattr(os.path, "islink", lambda place: is_it(place) or real_islink(place))
    monkeypatch.setattr(os, "readlink", lambda place, *a, **k: r"\\host.example.test\share" if is_it(place) else real_readlink(place, *a, **k))
    looked, real = [], os.lstat
    monkeypatch.setattr(os, "lstat", lambda place, *a, **k: looked.append(os.fspath(place)) or real(place, *a, **k))
    assert shell.confined("link/cache.py", str(repo)) is None
    with GitRepo(str(repo)) as opened:
        assert opened._written_by("link/cache.py", 9e9) is False
    assert not [place for place in looked if place.endswith("cache.py")]
