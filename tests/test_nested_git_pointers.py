"""A `.git` pointer file in a folder of the work tree (0.6.0).

`git status --untracked-files=all --ignored=matching` checks every untracked
folder (and ignored folders whose parent it walks) for a nested repository,
and a `.git` file there makes git open the folder it names. So before the
status call every nested `.git` is checked like the repository's own: a
pointer at a network or device path, or anywhere outside the repository, is
refused and status is never run. A submodule's pointer into the repository's
own `.git/modules` is allowed. Every target here is a local folder.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from conftest import assistant_text, assistant_tool, tool_result, write_jsonl
from donediff import gitstate
from donediff.claims import extract_claims
from donediff.models import ClaimType, Verdict
from donediff.parser import parse_transcript
from donediff.verify import verify_claims

needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")

DATE = "2026-06-01T09:00:00Z"
OUTSIDE = "nested .git points outside the repository"
REMOTE = "nested .git points at a network or device path"


def git(repo: Path, *args: str) -> str:
    """Set up a test repository (never used by the code under test)."""
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    env.update(GIT_AUTHOR_NAME="Test", GIT_AUTHOR_EMAIL="test@example.invalid",
               GIT_COMMITTER_NAME="Test", GIT_COMMITTER_EMAIL="test@example.invalid",
               GIT_AUTHOR_DATE=DATE, GIT_COMMITTER_DATE=DATE,
               GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
    done = subprocess.run(["git", "-C", str(repo), *args], check=True,
                          capture_output=True, text=True, env=env)
    return done.stdout.strip()


def make_repo(tmp_path: Path, ignore: str = "") -> Path:
    repo = tmp_path / "proj"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "commit.gpgsign", "false")
    (repo / "README.md").write_text("start\n", encoding="utf-8")
    files = ["README.md"]
    if ignore:
        (repo / ".gitignore").write_text(ignore, encoding="utf-8")
        files.append(".gitignore")
    git(repo, "add", *files)
    git(repo, "commit", "-q", "-m", "Initial")
    return repo


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def record_git(monkeypatch) -> list[list[str]]:
    """Every git argv the code under test runs."""
    real, seen = gitstate._run_git, []

    def spy(argv, env, cwd):
        seen.append(list(argv))
        return real(argv, env, cwd)
    monkeypatch.setattr(gitstate, "_run_git", spy)
    return seen


def ran_status(seen: list[list[str]]) -> bool:
    return any("status" in argv for argv in seen)


def shape(repo: Path, case: str) -> Path:
    """Lay out the folder for one case; return where its `.git` pointer goes."""
    if case == "A":  # sub/ untracked
        write(repo / "sub" / "x.txt", "x\n")
        return repo / "sub" / ".git"
    if case == "B":  # same layout, the target is missing (see `target`)
        write(repo / "sub" / "x.txt", "x\n")
        return repo / "sub" / ".git"
    if case == "C":  # sub/ tracked
        write(repo / "sub" / "keep.txt", "keep\n")
        git(repo, "add", "sub/keep.txt")
        git(repo, "commit", "-q", "-m", "Keep")
        return repo / "sub" / ".git"
    if case == "D1":  # inside an ignored parent (ignore "ign/")
        write(repo / "ign" / "sub" / "x.txt", "x\n")
        return repo / "ign" / "sub" / ".git"
    if case == "D2":  # the folder itself ignored, its parent walked (ignore "/ign/sub/")
        write(repo / "ign" / "other.txt", "o\n")
        write(repo / "ign" / "sub" / "x.txt", "x\n")
        return repo / "ign" / "sub" / ".git"
    # D3: the folder not ignored, only what is in it (ignore "*.log")
    write(repo / "sub" / "x.log", "x\n")
    return repo / "sub" / ".git"


IGNORES = {"A": "", "B": "", "C": "", "D1": "ign/\n", "D2": "/ign/sub/\n", "D3": "*.log\n"}


@needs_git
@pytest.mark.parametrize("form", ["absolute", "relative"])
@pytest.mark.parametrize("case", ["A", "B", "C", "D1", "D2", "D3"])
def test_nested_pointer_outside_the_repository_is_refused(tmp_path, monkeypatch, case, form):
    repo = make_repo(tmp_path, IGNORES[case])
    pointer = shape(repo, case)
    outside = tmp_path / "outside"
    if case != "B":
        outside.mkdir()  # an empty local folder; in B it does not exist
    target = str(outside) if form == "absolute" else os.path.relpath(outside, pointer.parent)
    pointer.write_text(f"gitdir: {target}\n", encoding="utf-8")
    seen = record_git(monkeypatch)
    repo_state = gitstate.GitRepo(str(repo))
    assert repo_state.available  # the repository itself is fine
    with pytest.raises(gitstate.GitError, match=OUTSIDE):
        repo_state.status()
    assert not ran_status(seen)
    assert OUTSIDE in repo_state.reason  # no later call runs git on it
    with pytest.raises(gitstate.GitError):
        repo_state.status()
    assert not ran_status(seen)


@needs_git
def test_refusal_is_a_plain_note_in_the_report(tmp_path, monkeypatch):
    repo = make_repo(tmp_path)
    pointer = shape(repo, "A")
    (tmp_path / "outside").mkdir()
    pointer.write_text(f"gitdir: {tmp_path / 'outside'}\n", encoding="utf-8")
    (repo / "README.md").write_text("changed\n", encoding="utf-8")
    seen = record_git(monkeypatch)
    records = [assistant_tool("w1", "Write", {"file_path": str(repo / "README.md"),
                                              "content": "x"}),
               tool_result("w1", "ok"),
               assistant_text("Updated `README.md` with the new flags.")]
    for record in records:
        if record.get("type") == "assistant":
            record["cwd"] = str(repo)
    session = parse_transcript(write_jsonl(tmp_path / "s.jsonl", records))
    finding, = [f for f in verify_claims(session, extract_claims(session), check_disk=True)
                if f.claim.type is ClaimType.FILE_EDITED]
    assert finding.verdict is Verdict.VERIFIED  # the disk check's own verdict
    assert f"git state not checked ({OUTSIDE})" in finding.evidence
    assert not ran_status(seen)


@needs_git
def test_device_path_pointer_is_refused(tmp_path, monkeypatch):
    repo = make_repo(tmp_path)
    pointer = shape(repo, "A")
    (tmp_path / "outside").mkdir()
    # The NT-namespace form of a local folder, as the confinement tests use it.
    pointer.write_text(f"gitdir: \\??\\{tmp_path / 'outside'}\n", encoding="utf-8")
    seen = record_git(monkeypatch)
    repo_state = gitstate.GitRepo(str(repo))
    with pytest.raises(gitstate.GitError, match=REMOTE):
        repo_state.status()
    assert not ran_status(seen)


@needs_git
def test_drive_relative_pointer_is_refused(tmp_path, monkeypatch):
    repo = make_repo(tmp_path)
    pointer = shape(repo, "A")
    # "C:name" is relative to the current folder of drive C, which no lexical check knows.
    pointer.write_text("gitdir: C:outside\n", encoding="utf-8")
    seen = record_git(monkeypatch)
    repo_state = gitstate.GitRepo(str(repo))
    with pytest.raises(gitstate.GitError, match=OUTSIDE):
        repo_state.status()
    assert not ran_status(seen)


@needs_git
def test_nested_commondir_outside_the_repository_is_refused(tmp_path, monkeypatch):
    repo = make_repo(tmp_path)
    pointer = shape(repo, "A")
    modules = repo / ".git" / "modules" / "sub"
    (modules / "objects").mkdir(parents=True)
    write(modules / "HEAD", "ref: refs/heads/main\n")
    (tmp_path / "outside").mkdir()
    write(modules / "commondir", f"{tmp_path / 'outside'}\n")
    pointer.write_text("gitdir: ../.git/modules/sub\n", encoding="utf-8")
    seen = record_git(monkeypatch)
    repo_state = gitstate.GitRepo(str(repo))
    with pytest.raises(gitstate.GitError, match=OUTSIDE):
        repo_state.status()
    assert not ran_status(seen)


@needs_git
def test_submodule_pointer_into_git_modules_is_allowed(tmp_path, monkeypatch):
    repo = make_repo(tmp_path)
    lib = repo / "lib"
    lib.mkdir()
    git(lib, "init", "-q", "-b", "main")
    # Move its git directory into .git/modules, as `git submodule absorbgitdirs` does,
    # and point at it with a relative path, as `git submodule add` writes it.
    (repo / ".git" / "modules").mkdir()
    shutil.move(str(lib / ".git"), str(repo / ".git" / "modules" / "lib"))
    (lib / ".git").write_text("gitdir: ../.git/modules/lib\n", encoding="utf-8")
    write(lib / "code.py", "x = 1\n")
    seen = record_git(monkeypatch)
    repo_state = gitstate.GitRepo(str(repo))
    changed, _ = repo_state.status()
    assert ran_status(seen)
    assert any(path.startswith("lib") for path in changed)
    assert repo_state.available


@needs_git
def test_nested_repository_folder_is_allowed(tmp_path, monkeypatch):
    repo = make_repo(tmp_path)
    inner = repo / "vendor" / "dep"
    inner.mkdir(parents=True)
    git(inner, "init", "-q", "-b", "main")
    write(inner / "a.txt", "a\n")
    seen = record_git(monkeypatch)
    repo_state = gitstate.GitRepo(str(repo))
    changed, _ = repo_state.status()
    assert ran_status(seen)
    assert any(path.startswith("vendor") for path in changed)


@needs_git
def test_over_the_entry_limit_fails_closed(tmp_path, monkeypatch):
    repo = make_repo(tmp_path)
    for i in range(12):
        write(repo / "many" / f"f{i}.txt", "x\n")
    monkeypatch.setattr(gitstate, "MAX_TREE_ENTRIES", 10)
    seen = record_git(monkeypatch)
    repo_state = gitstate.GitRepo(str(repo))
    with pytest.raises(gitstate.GitError, match="too many files"):
        repo_state.status()
    assert not ran_status(seen)


@needs_git
def test_under_the_entry_limit_runs_status(tmp_path, monkeypatch):
    repo = make_repo(tmp_path)
    write(repo / "new.txt", "x\n")
    monkeypatch.setattr(gitstate, "MAX_TREE_ENTRIES", 10)
    seen = record_git(monkeypatch)
    changed, _ = gitstate.GitRepo(str(repo)).status()
    assert ran_status(seen)
    assert "new.txt" in changed
