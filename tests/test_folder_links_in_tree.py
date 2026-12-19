"""A folder link in the work tree (0.6.0).

Git for Windows walks into a directory junction during `git status` and reads a
`.git` pointer it finds there. The nested `.git` check never walks a link, so a
link that leads outside the repository, or into any .git folder (never walked
here either), is refused before status instead; a link that stays inside the work
tree (pnpm's node_modules junctions) is allowed.
Every target here is a local folder.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from donediff import gitstate
from test_nested_git_pointers import make_repo, needs_git, ran_status, record_git, write

LEADS_OUT = "work tree has a folder link that leads outside the repository"
LEADS_GIT = "work tree has a folder link that leads into a .git folder"


def folder_link(link: Path, target: Path) -> None:
    """A junction on Windows (no admin needed), a symlink elsewhere; skip if refused."""
    try:
        if os.name == "nt":
            done = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)],
                                  capture_output=True, text=True)
            if done.returncode != 0:
                pytest.skip("cannot create a junction here")
        else:
            os.symlink(target, link, target_is_directory=True)
    except OSError:
        pytest.skip("cannot create a folder link here")


@needs_git
def test_link_to_outside_folder_with_pointer_is_refused(tmp_path, monkeypatch):
    repo = make_repo(tmp_path)
    far = tmp_path / "far-real"
    (tmp_path / "elsewhere").mkdir()
    write(far / "y.txt", "y\n")
    (far / ".git").write_text(f"gitdir: {tmp_path / 'elsewhere'}\n", encoding="utf-8")
    folder_link(repo / "j-real", far)
    seen = record_git(monkeypatch)
    repo_state = gitstate.GitRepo(str(repo))
    assert repo_state.available
    with pytest.raises(gitstate.GitError, match=LEADS_OUT):
        repo_state.status()
    assert not ran_status(seen)
    assert LEADS_OUT in repo_state.reason


@needs_git
def test_link_to_outside_folder_without_pointer_is_refused(tmp_path, monkeypatch):
    repo = make_repo(tmp_path)
    write(tmp_path / "far" / "y.txt", "y\n")
    folder_link(repo / "j-far", tmp_path / "far")
    seen = record_git(monkeypatch)
    with pytest.raises(gitstate.GitError, match=LEADS_OUT):
        gitstate.GitRepo(str(repo)).status()
    assert not ran_status(seen)


@needs_git
def test_link_into_the_git_folder_with_pointer_is_refused(tmp_path, monkeypatch):
    # The walk never enters .git, so a pointer reached through a link into it is never
    # checked; git would walk the link during status and open the folder it names.
    repo = make_repo(tmp_path)
    (tmp_path / "elsewhere").mkdir()
    hidden = repo / ".git" / "x"
    write(hidden / "y.txt", "y\n")
    (hidden / ".git").write_text(f"gitdir: {tmp_path / 'elsewhere'}\n", encoding="utf-8")
    folder_link(repo / "jx", hidden)
    seen = record_git(monkeypatch)
    repo_state = gitstate.GitRepo(str(repo))
    assert repo_state.available
    with pytest.raises(gitstate.GitError, match=LEADS_GIT):
        repo_state.status()
    assert not ran_status(seen)
    assert LEADS_GIT in repo_state.reason


@needs_git
def test_link_to_the_git_folder_itself_is_refused(tmp_path, monkeypatch):
    repo = make_repo(tmp_path)
    folder_link(repo / "jg", repo / ".git")
    seen = record_git(monkeypatch)
    with pytest.raises(gitstate.GitError, match=LEADS_GIT):
        gitstate.GitRepo(str(repo)).status()
    assert not ran_status(seen)


@needs_git
def test_link_into_a_nested_git_folder_is_refused(tmp_path, monkeypatch):
    # Not the repository's own git folder, but still a .git folder the walk never enters.
    repo = make_repo(tmp_path)
    write(repo / "vendor" / "lib" / ".git" / "x" / "y.txt", "y\n")
    folder_link(repo / "jn", repo / "vendor" / "lib" / ".git" / "x")
    seen = record_git(monkeypatch)
    with pytest.raises(gitstate.GitError, match=LEADS_GIT):
        gitstate.GitRepo(str(repo)).status()
    assert not ran_status(seen)


@needs_git
def test_link_inside_the_repository_runs_status(tmp_path, monkeypatch):
    repo = make_repo(tmp_path)
    write(repo / "node_modules" / ".pnpm" / "pkg" / "index.js", "x\n")
    folder_link(repo / "node_modules" / "pkg", repo / "node_modules" / ".pnpm" / "pkg")
    seen = record_git(monkeypatch)
    gitstate.GitRepo(str(repo)).status()
    assert ran_status(seen)
