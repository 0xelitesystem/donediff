"""A folder link whose target is spelled with 8.3 short names (0.5.1).

Windows keeps a short name such as GIT~1 for `.git`. A junction can name its target
that way, so a plain string compare of the target never sees `.git` while git walks
the link during status and opens a pointer it finds there. Both sides are expanded to
long names before they are compared. Each test makes the short name on disk and reads
it back with the Windows API; it is skipped where the volume keeps no short names.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from donediff import gitstate
from test_folder_links_in_tree import LEADS_GIT, folder_link
from test_nested_git_pointers import make_repo, needs_git, ran_status, record_git, write

windows_only = pytest.mark.skipif(os.name != "nt", reason="8.3 short names are a Windows feature")


def short_name(path: Path) -> Path:
    """`path` with only its last part spelled as its 8.3 short name (the rest kept long,
    as an attacker would spell it); skip when the volume keeps none for it."""
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetShortPathNameW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD]
    kernel.GetShortPathNameW.restype = wintypes.DWORD
    buf = ctypes.create_unicode_buffer(1024)
    n = kernel.GetShortPathNameW(str(path), buf, len(buf))
    if n == 0 or n >= len(buf):
        pytest.skip("cannot read a short name here")
    short = Path(buf.value).name
    if short.lower() == path.name.lower():
        pytest.skip("this volume keeps no short names")
    return path.parent / short


@needs_git
@windows_only
def test_link_into_git_folder_by_short_name_with_pointer_is_refused(tmp_path, monkeypatch):
    repo = make_repo(tmp_path)
    (tmp_path / "elsewhere").mkdir()
    hidden = repo / ".git" / "z"
    write(hidden / "y.txt", "y\n")
    (hidden / ".git").write_text(f"gitdir: {tmp_path / 'elsewhere'}\n", encoding="utf-8")
    target = short_name(repo / ".git") / "z"
    assert "~" in target.parent.name
    folder_link(repo / "js", target)
    seen = record_git(monkeypatch)
    repo_state = gitstate.GitRepo(str(repo))
    assert repo_state.available
    with pytest.raises(gitstate.GitError, match=LEADS_GIT):
        repo_state.status()
    assert not ran_status(seen)
    assert LEADS_GIT in repo_state.reason


@needs_git
@windows_only
def test_link_to_git_folder_itself_by_short_name_is_refused(tmp_path, monkeypatch):
    repo = make_repo(tmp_path)
    folder_link(repo / "jg", short_name(repo / ".git"))
    seen = record_git(monkeypatch)
    with pytest.raises(gitstate.GitError, match=LEADS_GIT):
        gitstate.GitRepo(str(repo)).status()
    assert not ran_status(seen)


@needs_git
@windows_only
def test_link_into_nested_git_folder_by_short_name_is_refused(tmp_path, monkeypatch):
    repo = make_repo(tmp_path)
    write(repo / "vendor" / "lib" / ".git" / "x" / "y.txt", "y\n")
    target = short_name(repo / "vendor" / "lib" / ".git") / "x"
    folder_link(repo / "jn", target)
    seen = record_git(monkeypatch)
    with pytest.raises(gitstate.GitError, match=LEADS_GIT):
        gitstate.GitRepo(str(repo)).status()
    assert not ran_status(seen)


@needs_git
@windows_only
def test_link_inside_tree_by_short_name_runs_status(tmp_path, monkeypatch):
    # A short spelling of a folder that is no .git folder: expanded, it stays in the tree.
    repo = make_repo(tmp_path)
    write(repo / "node_modules" / ".pnpm" / "long-package-name" / "index.js", "x\n")
    target = short_name(repo / "node_modules" / ".pnpm" / "long-package-name")
    folder_link(repo / "node_modules" / "pkg", target)
    seen = record_git(monkeypatch)
    gitstate.GitRepo(str(repo)).status()
    assert ran_status(seen)


@needs_git
def test_link_inside_tree_by_long_name_still_runs_status(tmp_path, monkeypatch):
    repo = make_repo(tmp_path)
    write(repo / "node_modules" / ".pnpm" / "pkg" / "index.js", "x\n")
    folder_link(repo / "node_modules" / "pkg", repo / "node_modules" / ".pnpm" / "pkg")
    seen = record_git(monkeypatch)
    gitstate.GitRepo(str(repo)).status()
    assert ran_status(seen)


def test_short_name_shape_is_seen():
    assert gitstate._short_name_shape("GIT~1")
    assert gitstate._short_name_shape("PROGRA~12.TXT")
    assert not gitstate._short_name_shape("notes~draft")
    assert not gitstate._short_name_shape(".git")
