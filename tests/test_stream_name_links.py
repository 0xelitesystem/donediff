"""A folder link whose target names `.git` through an NTFS stream name (0.5.1).

NTFS opens a folder by its index stream too: `<repo>\\.git::$INDEX_ALLOCATION\\z` and
`<repo>\\.git:$I30:$INDEX_ALLOCATION\\z` are the same folder as `<repo>\\.git\\z`. A junction
spelled that way passes a compare by text, while git walks it during status and opens a
pointer it finds there. The target and each folder above it are now compared by file
identity with the git dirs and with any `.git` folder, and a target that names a stream or
attribute (a `:` after the drive) is refused. Each link is made in tmp_path; a test is
skipped where the volume refuses the junction.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from donediff import gitstate
from test_folder_links_in_tree import LEADS_GIT, folder_link
from test_nested_git_pointers import make_repo, needs_git, ran_status, record_git, write

windows_only = pytest.mark.skipif(os.name != "nt", reason="NTFS stream names are a Windows feature")

REFUSED = r"work tree has a folder link (that leads into a \.git folder|whose target names a stream)"
STREAMS = ["::$INDEX_ALLOCATION", ":$I30:$INDEX_ALLOCATION"]


def stream_link(link: Path, folder: Path, stream: str, rest: str = "") -> None:
    """A junction whose target is `folder` spelled with a stream name, then `rest`."""
    target = str(folder) + stream + (("\\" + rest) if rest else "")
    done = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), target],
                          capture_output=True, text=True)
    if done.returncode != 0 or not os.path.isdir(link):
        pytest.skip("this volume refuses a junction with a stream name")


@needs_git
@windows_only
@pytest.mark.parametrize("stream", STREAMS)
def test_link_into_git_folder_by_stream_name_with_pointer_is_refused(tmp_path, monkeypatch, stream):
    repo = make_repo(tmp_path)
    (tmp_path / "elsewhere").mkdir()
    hidden = repo / ".git" / "z"
    write(hidden / "y.txt", "y\n")
    (hidden / ".git").write_text(f"gitdir: {tmp_path / 'elsewhere'}\n", encoding="utf-8")
    stream_link(repo / "js", repo / ".git", stream, "z")
    seen = record_git(monkeypatch)
    repo_state = gitstate.GitRepo(str(repo))
    assert repo_state.available
    with pytest.raises(gitstate.GitError, match=REFUSED):
        repo_state.status()
    assert not ran_status(seen)


@needs_git
@windows_only
@pytest.mark.parametrize("stream", STREAMS)
def test_link_to_git_folder_itself_by_stream_name_is_refused(tmp_path, monkeypatch, stream):
    repo = make_repo(tmp_path)
    stream_link(repo / "jg", repo / ".git", stream)
    seen = record_git(monkeypatch)
    with pytest.raises(gitstate.GitError, match=REFUSED):
        gitstate.GitRepo(str(repo)).status()
    assert not ran_status(seen)


@needs_git
@windows_only
@pytest.mark.parametrize("stream", STREAMS)
def test_link_into_nested_git_folder_by_stream_name_is_refused(tmp_path, monkeypatch, stream):
    repo = make_repo(tmp_path)
    write(repo / "vendor" / "lib" / ".git" / "x" / "y.txt", "y\n")
    stream_link(repo / "jn", repo / "vendor" / "lib" / ".git", stream, "x")
    seen = record_git(monkeypatch)
    with pytest.raises(gitstate.GitError, match=REFUSED):
        gitstate.GitRepo(str(repo)).status()
    assert not ran_status(seen)


@needs_git
@windows_only
def test_link_by_stream_name_to_a_plain_folder_is_refused(tmp_path, monkeypatch):
    # Fail closed: any stream or attribute name in a target is refused, .git or not.
    repo = make_repo(tmp_path)
    write(repo / "src" / "a.txt", "a\n")
    stream_link(repo / "js", repo / "src", STREAMS[0])
    seen = record_git(monkeypatch)
    with pytest.raises(gitstate.GitError, match=REFUSED):
        gitstate.GitRepo(str(repo)).status()
    assert not ran_status(seen)


@needs_git
def test_pnpm_link_by_long_name_still_runs_status(tmp_path, monkeypatch):
    repo = make_repo(tmp_path)
    write(repo / "node_modules" / ".pnpm" / "pkg" / "index.js", "x\n")
    folder_link(repo / "node_modules" / "pkg", repo / "node_modules" / ".pnpm" / "pkg")
    seen = record_git(monkeypatch)
    gitstate.GitRepo(str(repo)).status()
    assert ran_status(seen)


@needs_git
@windows_only
def test_pnpm_link_by_short_name_still_runs_status(tmp_path, monkeypatch):
    from test_short_name_links import short_name
    repo = make_repo(tmp_path)
    write(repo / "node_modules" / ".pnpm" / "long-package-name" / "index.js", "x\n")
    target = short_name(repo / "node_modules" / ".pnpm" / "long-package-name")
    folder_link(repo / "node_modules" / "pkg", target)
    seen = record_git(monkeypatch)
    gitstate.GitRepo(str(repo)).status()
    assert ran_status(seen)


@windows_only
def test_stream_name_is_seen():
    assert gitstate._stream_named(Path("C:\\r\\.git::$INDEX_ALLOCATION\\z"))
    assert gitstate._stream_named(Path("C:\\r\\.git:$I30:$INDEX_ALLOCATION"))
    assert not gitstate._stream_named(Path("C:\\r\\.git\\z"))
    assert not gitstate._stream_named(Path("C:\\"))


def test_git_folder_seen_by_file_identity(tmp_path):
    (tmp_path / "r" / ".git" / "z").mkdir(parents=True)
    (tmp_path / "r" / "src").mkdir()
    gitdir = tmp_path / "r" / ".git"
    assert gitstate._reaches_git_by_identity(gitdir / "z", [gitdir])
    assert gitstate._reaches_git_by_identity(gitdir / "z", [])  # a .git folder of its parent
    assert not gitstate._reaches_git_by_identity(tmp_path / "r" / "src", [gitdir])
