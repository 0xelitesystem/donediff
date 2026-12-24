"""Read a project's git state, read-only, for the checks that need it.

Used only when the disk check is on and the session's project directory
is a git work tree. The repository is not trusted: its config, hooks
and attributes may have been written to run code. So every call:

- is an argv list, never a shell, with `git -C <dir> --no-pager`, and
  git is taken from an absolute PATH entry, never from the current
  folder or the project (`find_git`);
- turns off what config could make a read run a program: fsmonitor,
  hooks (pointed at an empty folder; every config-defined
  `hook.<name>.command` set to enabled=false), external diff, signature checks
  (gpg), every clean/smudge/process filter the repository names, and
  every network transport (`protocol.allow=never`, no lazy fetch);
  filter overrides also go through GIT_CONFIG_COUNT, and a filter name
  that cannot be overridden (one with "=") makes the repository refused;
- runs a read-only command: rev-parse, config --get-regexp, log,
  show --name-only, status --porcelain, branch -r, cat-file -e, and
  `config --file <f> --no-includes --list` outside the repository to
  parse its config files before git is run on it;
- reads records split on NUL (`-z`, `%00`), never with str.splitlines(),
  takes a commit id only as 40 or 64 hex digits, and puts
  `--end-of-options` before every revision it passes;
- has a timeout and a cap on how much output is read;
- runs without a terminal prompt, pager or editor, and with
  GIT_OPTIONAL_LOCKS=0 so `status` does not rewrite the index.

Remote state is read from local refs only. Nothing is ever fetched.
"""

from __future__ import annotations

import os
import re
import stat
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from .shell import confined, is_junction, is_remote_path, links_spliced, norm_path

TIMEOUT = 10.0  # seconds per git call
OUTPUT_CAP = 4 * 1024 * 1024  # bytes read from one call; more is an error
MAX_COMMITS = 200  # session commits read with show --name-only
MAX_MOVES = 20_000  # lines read of HEAD's own log
MAX_TIPS = 100  # commits that one log starts from
MAX_REFS = 20  # remote-tracking branches whose own log is read for a push
TIMED_OUT = "git timed out"
MAX_FOLDERS, MAX_ENTRIES = 20_000, 200_000  # of a project that are looked through for a file named without its folder
FORGETS = 30 * 86400.0  # seconds: git's own clean-up may drop an undone commit from its log after that

_HEX_ID = re.compile(r"[0-9a-fA-F]{7,64}")  # short id up to a full SHA-256
_FULL_SHA = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")  # SHA-1 or SHA-256, as git prints it
_EPOCH = re.compile(r"[0-9]{1,12}")
_MOVED_AT = re.compile(r".*@\{([0-9]{1,12})\}")  # a line of git's own log of HEAD or of a branch, named by its time
# HEAD's own log where it went to another branch, or its branch got another name.
_LEFT = re.compile(r"checkout: moving from (\S+) to |Branch: renamed refs/heads/(\S+) to ")
_NOT_MADE = re.compile(r"(?:checkout|reset|clone|branch):|[^:]*\((?:start|finish|abort)\):|(?:merge|pull)\b.*: Fast-forward\Z|pull\b.*: Merge made by ", re.I)  # to a commit that was there, or by a pull
_MSYS_DRIVE = re.compile(r"^/([A-Za-z])(?=/|$)")
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0


class GitError(Exception):
    """Git could not be read; the message is the reason shown to the user."""


@dataclass
class Commit:
    sha: str
    time: float  # committer time, seconds since the epoch
    subject: str
    written: float = float("inf")  # author time: an amend or a rebase writes a commit anew and keeps it

    @property
    def short(self) -> str:
        return self.sha[:7]


def _environment() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    env.update({
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_OPTIONAL_LOCKS": "0",
        "GIT_NO_LAZY_FETCH": "1",
        # An empty allow list beats every protocol.<name>.allow in the repository's
        # config (git 2.6+). protocol.allow=never alone loses to a repository's
        # protocol.ext.allow=always, and git before 2.44 has no GIT_NO_LAZY_FETCH.
        "GIT_ALLOW_PROTOCOL": "",
        "GIT_PAGER": "cat",
        "PAGER": "cat",
        "GIT_EDITOR": ":",
        "LC_ALL": "C",
    })
    return env


def _windows_path(path: str) -> str:
    """/c/Users/x (Git Bash form) as C:/Users/x on Windows; else unchanged."""
    if os.name == "nt":
        return _MSYS_DRIVE.sub(lambda m: m.group(1) + ":", path)
    return path


def _same(a: str, b: str) -> bool:
    return os.path.normcase(a) == os.path.normcase(b)


def _read_small(path: Path) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            return fh.read(65536)
    except OSError:
        return ""


MAX_CONFIG_FILES = 10  # config files read per git directory, includes counted
MAX_ALTERNATE_DEPTH = 5  # git follows nested alternates this deep
MAX_TREE_ENTRIES = 200_000  # work-tree entries looked at for a nested .git before status


def _local_target(path: Path) -> Path:
    """`path`, refused when it, or the link it is, names a network or device path."""
    if is_remote_path(path):
        raise GitError("repository points at a network or device path")
    try:
        if os.path.islink(path) and is_remote_path(os.readlink(path)):
            raise GitError("repository points at a network or device path")
    except OSError:
        pass
    return path


def _remote_value(value: str) -> bool:
    """A config value, or any line or trimmed form of it, is a network or device path."""
    return any(is_remote_path(part) or is_remote_path(part.strip())
               for part in (value, *value.splitlines()))


def _unquote_alternate(line: str) -> str:
    """An alternates entry as git reads it (C-style quotes when it starts with ")."""
    if not line.startswith('"'):
        return line
    body = line[1:-1] if line.endswith('"') and len(line) > 1 else line[1:]
    return re.sub(r"\\([0-7]{1,3}|.)",
                  lambda m: chr(int(m.group(1), 8)) if m.group(1)[0] in "01234567"
                  else {"n": "\n", "t": "\t"}.get(m.group(1), m.group(1)), body)


def _looks_like_git_dir(folder: Path) -> bool:
    """A folder git would take as a git directory: HEAD plus objects/ or commondir."""
    try:
        return os.path.isfile(folder / "HEAD") and (os.path.isdir(folder / "objects")
                                                   or os.path.isfile(folder / "commondir"))
    except (OSError, ValueError):
        return False


def _refuse_network_repository(project: Path, read_config) -> list[Path]:
    """Refuse a repository whose files point git at a network or device path.

    A `.git` file (`gitdir: //host/share`), a worktree's `commondir`, an
    object `alternates` list (and the alternates' own alternates) or any
    value in the repository's config, `config.worktree` and every file
    they include (`include.path`, `core.worktree`) can send git to
    \\\\host\\share, and on Windows touching that sends the user's
    credentials to the host. Config files are parsed by git itself
    (`read_config`: `git config --file <f> --no-includes --list`, run
    outside the repository), so every way git spells a value is seen;
    includes are followed here. Git is not run on the repository on a hit.
    Returns the repository's git directories (none when there is no `.git`).
    """
    dotgit = None
    for d in (project, *project.parents):
        if os.path.lexists(d / ".git"):
            dotgit = d / ".git"
            break
        # Git also opens a folder that IS a git directory as a bare repository, and a
        # clone can ship one as ordinary tracked files. Its config and alternates are
        # not the ones checked here, so it is refused (git is also run with
        # safe.bareRepository=explicit).
        if _looks_like_git_dir(d):
            raise GitError("project folder is inside a bare repository")
    if dotgit is None:
        return []  # git will say it is not a work tree
    gitdirs = _git_dirs(dotgit, _place_local)
    _refuse_network_git_dirs(gitdirs, read_config)
    return gitdirs


def _place_local(base: Path, raw: str) -> Path:
    """A pointer value from a file in `base`, refused when it names a network path."""
    return _local_target(base / _windows_path(raw))


def _git_dirs(dotgit: Path, place) -> list[Path]:
    """The git directory a `.git` entry names, then its `commondir` if it has one.

    Each pointer value is checked as text, then placed by `place(folder, value)`,
    which refuses it, before anything in the folder it names is read. [] when a
    `.git` file names no git directory.
    """
    gitdirs = [_local_target(dotgit)]
    if dotgit.is_file():
        match = re.match(r"gitdir:\s*(.+)", _read_small(dotgit).strip())
        if not match:
            return []
        target = match.group(1).strip()
        if is_remote_path(target):
            raise GitError("network or device path")
        gitdirs = [place(dotgit.parent, target)]
    common = _read_small(_local_target(gitdirs[0] / "commondir")).strip()
    if common:
        if is_remote_path(common):
            raise GitError("network or device path")
        gitdirs.append(place(gitdirs[0], common))
    return gitdirs


def _refuse_network_git_dirs(gitdirs: list[Path], read_config) -> None:
    """The alternates and config checks of `_refuse_network_repository`."""
    for gitdir in gitdirs:
        _refuse_network_alternates(gitdir / "objects")
        # config.worktree is read whatever extensions.worktreeConfig says: reading costs nothing.
        pending = [gitdir / "config.worktree", gitdir / "config"]
        seen: set[str] = set()
        while pending:
            config = _local_target(pending.pop())
            key = os.path.normcase(os.path.abspath(config))
            if key in seen or not config.is_file():
                continue
            if len(seen) >= MAX_CONFIG_FILES:
                raise GitError("repository config includes too many files")
            seen.add(key)
            for name, value in read_config(config):
                if _remote_value(value):
                    raise GitError("repository points at a network or device path")
                name = name.lower()
                if value and (name == "include.path" or (name.startswith("includeif.")
                                                         and name.endswith(".path"))):
                    target = os.path.expanduser(value) if value.startswith("~") else value
                    pending.append(config.parent / _windows_path(target))


def _refuse_network_alternates(objects: Path) -> None:
    """Walk `objects/info/alternates` the way git does, nested, with a loop guard."""
    queue: list[tuple[Path, tuple[str, ...]]] = [(objects, ())]
    seen: set[str] = set()
    while queue:
        directory, chain = queue.pop()
        key = os.path.normcase(os.path.abspath(directory))
        if key in chain:
            raise GitError("repository alternates loop")
        if key in seen:
            continue
        seen.add(key)
        chain, depth = (*chain, key), len(chain)
        text = _read_small(_local_target(directory / "info" / "alternates"))
        for raw in text.splitlines():
            entry = _unquote_alternate(raw.strip())
            if not entry or entry.startswith("#"):
                continue
            if is_remote_path(entry):
                raise GitError("repository points at a network or device path")
            if depth + 1 > MAX_ALTERNATE_DEPTH:
                raise GitError("repository alternates nest too deep")
            queue.append((_local_target(directory / _windows_path(entry)), chain))


_NESTED_REMOTE = "nested .git points at a network or device path"
_NESTED_OUTSIDE = "nested .git points outside the repository"
_DRIVE_RELATIVE = re.compile(r"[A-Za-z]:(?![\\/])")  # C:name, relative to drive C's folder


def _is_dotgit(name: str) -> bool:
    """A `.git` entry name as git finds it (case-insensitive, Windows trims dots and spaces)."""
    if os.name == "nt":
        name = name.rstrip(" .")
    return name.lower() == ".git"


def _entry_is_link(entry: os.DirEntry) -> bool:
    """A symlink or Windows junction, from the directory listing (no extra call on Windows)."""
    try:
        if entry.is_symlink():
            return True
        return os.name == "nt" and \
            entry.stat(follow_symlinks=False).st_reparse_tag == stat.IO_REPARSE_TAG_MOUNT_POINT
    except (OSError, AttributeError):
        return True  # cannot tell: not walked into


def _inside(path: Path, roots: list[Path]) -> bool:
    text = os.path.normcase(str(path))
    for root in roots:
        base = os.path.normcase(str(root)).rstrip("\\/")
        if text == base or text.startswith(base + os.sep):
            return True
    return False


def _nested_place(roots: list[Path]):
    """`place` for a nested `.git`: the folder a pointer names must be local and inside
    the repository, read as text and resolved lexically, links spliced in by readlink
    (never followed), in both the way git reads it and the tool's /c/ form."""
    def place(base: Path, raw: str) -> Path:
        if _DRIVE_RELATIVE.match(raw):
            raise GitError(_NESTED_OUTSIDE)
        placed = None
        for form in dict.fromkeys((_windows_path(raw), raw)):
            try:
                lexical = Path(os.path.abspath(os.path.join(base, form)))
            except (ValueError, OSError):
                raise GitError(_NESTED_OUTSIDE) from None
            if is_remote_path(lexical):
                raise GitError(_NESTED_REMOTE)
            if not _inside(lexical, roots):
                raise GitError(_NESTED_OUTSIDE)
            real = links_spliced(lexical, junctions=True)
            if real is None or is_remote_path(real):
                raise GitError(_NESTED_REMOTE)
            if not _inside(real, roots):
                raise GitError(_NESTED_OUTSIDE)
            placed = placed or real
        return placed
    return place


def _refuse_nested_dotgit(dotgit: Path, roots: list[Path], read_config) -> None:
    """The repository's own pointer checks, run on a `.git` below the top of the work tree,
    plus: what it names must lie inside the repository (a submodule's .git/modules does)."""
    if os.path.islink(dotgit) or is_junction(dotgit):
        raise GitError("nested .git is a link")
    try:
        _refuse_network_git_dirs(_git_dirs(dotgit, _nested_place(roots)), read_config)
    except GitError as exc:
        reason = str(exc)
        if reason in (_NESTED_REMOTE, _NESTED_OUTSIDE):
            raise
        if "network or device path" in reason:
            raise GitError(_NESTED_REMOTE) from None
        raise GitError(f"nested .git: {reason}") from None


_LINK_OUTSIDE = "work tree has a folder link that leads outside the repository"
_LINK_DOTGIT = "work tree has a folder link that leads into a .git folder"
_LINK_SHORT = "work tree has a folder link whose target keeps a short (8.3) name"
_SHORT_NAME = re.compile(r"~[0-9]+(?:\.|$)")  # GIT~1, PROGRA~1.TXT


def _short_name_shape(part: str) -> bool:
    """A path part in the shape of a Windows 8.3 short name."""
    return bool(_SHORT_NAME.search(part))


def _long_path(path: Path) -> Path | None:
    """`path` with every Windows 8.3 short name (GIT~1) spelled out in full, so `.git`
    is seen however a link names it; None when that cannot be done. Unchanged elsewhere."""
    if os.name != "nt":
        return path
    try:
        import ctypes
        from ctypes import wintypes
        get_long = ctypes.WinDLL("kernel32", use_last_error=True).GetLongPathNameW
        get_long.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD]
        get_long.restype = wintypes.DWORD
        size = 1024
        for _ in range(3):
            buf = ctypes.create_unicode_buffer(size)
            n = get_long(str(path), buf, size)
            if n == 0:
                return None
            if n < size:
                return Path(buf.value)
            size = n + 1
    except (OSError, AttributeError, ValueError):
        pass
    return None


_LINK_STREAM = "work tree has a folder link whose target names a stream or attribute"


def _stream_named(path: Path) -> bool:
    """A Windows path with a `:` after the drive: an NTFS stream or attribute name
    (`.git::$INDEX_ALLOCATION` opens the folder `.git`)."""
    return os.name == "nt" and ":" in os.path.splitdrive(str(path))[1]


def _file_id(path: Path) -> tuple[int, int] | None:
    try:
        st = os.stat(path)
    except (OSError, ValueError):
        return None
    return (st.st_dev, st.st_ino) if st.st_ino else None


def _reaches_git_by_identity(real: Path, git_roots: list[Path]) -> bool:
    """`real` or a folder above it is, by file identity, a git dir or the `.git` folder
    of its own parent, however the path spells it (stream names, short names, case)."""
    git_ids = {i for i in map(_file_id, git_roots) if i is not None}
    for folder in (real, *real.parents):
        if folder.parent == folder:
            break
        here = _file_id(folder)
        if here is None:
            continue
        if here in git_ids or here == _file_id(folder.parent / ".git"):
            return True
    return False


def _refuse_link_target(real: Path, top_real: Path | None, git_roots: list[Path]) -> None:
    """A folder link git may walk into must lead inside the work tree and into no `.git`
    folder: the walk below never enters one, so a pointer found through it is unchecked.
    The target is compared with short names spelled out (a link may name `.git` GIT~1),
    and by file identity with the git dirs and any `.git` folder above it; a target
    that names a stream or attribute is refused. `top_real` and `git_roots` come in
    with their short names already spelled out where possible."""
    if _inside(real, git_roots) or _reaches_git_by_identity(real, git_roots):
        raise GitError(_LINK_DOTGIT)
    if _stream_named(real):
        raise GitError(_LINK_STREAM)
    long_real = _long_path(real)
    if long_real is None:
        raise GitError(_LINK_SHORT)
    if _inside(long_real, git_roots):
        raise GitError(_LINK_DOTGIT)
    if top_real is None or not _inside(long_real, [top_real]):
        raise GitError(_LINK_OUTSIDE)
    rel = os.path.relpath(os.path.normcase(str(long_real)), os.path.normcase(str(top_real)))
    parts = Path(rel).parts
    if any(_is_dotgit(part) for part in parts):
        raise GitError(_LINK_DOTGIT)
    if os.name == "nt" and any(_short_name_shape(part) for part in parts):
        raise GitError(_LINK_SHORT)


def _refuse_nested_git(top: Path, roots: list[Path], read_config,
                       top_real: Path | None, git_roots: list[Path]) -> None:
    """Check every `.git` file or folder below the top of the work tree, before status.

    `git status --untracked-files=all --ignored=matching` checks untracked folders
    (and ignored folders whose parent it walks) for a nested repository, and a `.git`
    file there makes git open the folder it names. The walk lists folders only: it
    follows no link or junction (one that leads to a folder outside the work tree or
    into a `.git` folder is refused, since git walks into it), does not enter `.git`
    folders, opens no pointer's target before it is checked, and stops past
    MAX_TREE_ENTRIES (refused: fail closed). `top_real` and `git_roots` are the work
    tree top and the git dirs with links spliced in; `roots` is both together.
    """
    pending = [top]
    seen = 0
    while pending:
        folder = pending.pop()
        try:
            with os.scandir(folder) as listing:
                entries = list(listing)
        except OSError:
            # Git may still open folder/.git by name in a folder it cannot list.
            if folder != top and os.path.lexists(folder / ".git"):
                _refuse_nested_dotgit(folder / ".git", roots, read_config)
            continue
        for entry in entries:
            seen += 1
            if seen > MAX_TREE_ENTRIES:
                raise GitError("work tree has too many files to check for nested .git")
            if _is_dotgit(entry.name):
                if folder != top:  # the top one is the repository's own, checked at open
                    _refuse_nested_dotgit(Path(entry.path), roots, read_config)
                continue
            if _entry_is_link(entry):
                # Git for Windows walks into a junction during status and reads a .git
                # it finds there. Never walked here: refused unless it stays in the tree.
                real = links_spliced(Path(entry.path), junctions=True)
                if real is None or is_remote_path(real):
                    raise GitError(_NESTED_REMOTE)
                if os.path.isdir(real):
                    _refuse_link_target(real, top_real, git_roots)
                continue
            try:
                if entry.is_dir(follow_symlinks=False):
                    pending.append(Path(entry.path))
            except OSError:
                continue


def find_git(avoid: tuple[str, ...] = ()) -> str:
    """The git executable from an absolute PATH entry, or "".

    shutil.which("git") on Windows looks in the current folder before PATH
    (unless NoDefaultCurrentDirectoryInExePath is set), so a git.exe shipped
    in a cloned repository would run when donediff is started from it. Here
    the current folder is never searched: a relative PATH entry (".", "bin"),
    a network one, one that names the current folder, or one that lies
    inside a folder in `avoid` (the project) or the work tree holding it (a
    subfolder too, as 0.4.2 does) is skipped. On Windows only git.exe is
    taken: a git.bat or git.cmd would run through cmd.exe.
    """
    skip = set()
    try:
        skip.add(os.path.normcase(os.path.realpath(os.getcwd())))
    except (OSError, ValueError):
        pass
    untrusted = []
    for folder in avoid:
        try:
            real = Path(os.path.normcase(os.path.realpath(folder)))
        except (OSError, ValueError):
            continue
        untrusted.append(real)
        root = next((d for d in (real, *real.parents) if os.path.lexists(d / ".git")), None)
        if root is not None:
            untrusted.append(root)
    name = "git.exe" if os.name == "nt" else "git"
    for entry in os.environ.get("PATH", "").split(os.pathsep):
        entry = entry.strip().strip('"')
        if not entry or not os.path.isabs(entry) or is_remote_path(entry):
            continue
        try:
            real_entry = os.path.normcase(os.path.realpath(entry))
            if real_entry in skip or any(Path(real_entry).is_relative_to(folder)
                                         for folder in untrusted):
                continue
            candidate = os.path.join(entry, name)
            if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
                return os.path.abspath(candidate)
        except (OSError, ValueError):
            continue
    return ""


def _hardening_args(hooks: str) -> list[str]:
    """The -c settings every git call carries (filters are added per repository)."""
    return [
        "-c", "core.fsmonitor=false",
        "-c", f"core.hooksPath={hooks}",
        "-c", "diff.external=",
        "-c", "log.showSignature=false",
        "-c", "protocol.allow=never",
        "-c", "safe.bareRepository=explicit",
    ]


def _stop(proc: subprocess.Popen) -> None:
    """Kill and reap, so no git process is left holding a folder we remove."""
    proc.kill()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        pass


def _run_git(argv: list[str], env: dict[str, str], cwd: str | None) -> tuple[int, str]:
    """Run one git argv (never a shell) with the timeout and output cap."""
    try:
        proc = subprocess.Popen(
            argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, env=env, shell=False, cwd=cwd,
            creationflags=_NO_WINDOW,
        )
    except OSError:
        raise GitError("git could not start") from None
    deadline = time.monotonic() + TIMEOUT
    box: dict[str, bytes] = {}

    def read() -> None:
        box["data"] = proc.stdout.read(OUTPUT_CAP + 1)

    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    reader.join(TIMEOUT)
    try:
        if reader.is_alive():
            _stop(proc)
            raise GitError(TIMED_OUT)
        data = box.get("data", b"")
        if len(data) > OUTPUT_CAP:
            _stop(proc)
            raise GitError("git output too large")
        try:
            code = proc.wait(timeout=max(0.1, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            _stop(proc)
            raise GitError(TIMED_OUT) from None
    finally:
        proc.stdout.close()
    return code, data.decode("utf-8", errors="replace")


def read_config_file(git: str, scratch: str, config: Path) -> list[tuple[str, str]]:
    """(name, value) pairs of one config file, parsed by git, includes not followed.

    `git config --file <f> --no-includes --list -z`, run in `scratch` (an empty
    folder) with repository discovery stopped above it and the same argv and
    environment hardening as every other call, so only this one local file
    is read and no repository is opened.
    """
    env = _environment()
    env["GIT_CEILING_DIRECTORIES"] = str(Path(scratch).parent)
    argv = [git, "--no-pager", *_hardening_args(scratch),
            "config", "--file", str(config), "--no-includes", "--list", "-z"]
    code, out = _run_git(argv, env, scratch)
    if code != 0:
        raise GitError("repository config could not be read")
    pairs = []
    for entry in out.split("\0"):
        if entry:
            name, _, value = entry.partition("\n")
            pairs.append((name, value))
    return pairs


# Each ref name ends in NUL (git adds "\n" after it). A ref name can hold U+2028 or
# x85, which str.splitlines() would split into two names; it cannot hold NUL or "\n".
_REF_FORMAT = "--format=%(refname:short)%00"


def _ref_names(out: str) -> list[str]:
    names = []
    for entry in out.split("\0"):
        entry = entry[1:] if entry.startswith("\n") else entry
        if entry.strip() and "\n" not in entry:
            names.append(entry)
    return names


class GitRepo:
    """The git state of one project directory, read on demand and cached.

    Never raises from the constructor: when git cannot be read, `reason`
    says why and every check must fall back to the transcript.
    """

    def __init__(self, project_dir: str):
        self.reason = ""
        self.project = ""
        self.toplevel = ""
        self._said = norm_path(project_dir) if project_dir else None  # the project's folder as the transcript writes it
        self._git = ""
        self._hooks: tempfile.TemporaryDirectory | None = None
        self._filters: list[str] = []
        self._config_hooks: list[str] = []
        self._has_head = False
        self._gitdirs: list[Path] = []
        self._commits: dict[tuple[int, int, tuple[str, ...]], list[Commit]] = {}
        self._logs: dict[str, list[tuple[str, float, str]]] = {}
        self._behind: dict[tuple[str, str], bool | None] = {}
        self._later: dict[int, set[str] | GitError] = {}
        self._holds: dict[str, bool] = {}
        self._by_name: tuple[dict[str, float], float, str] | None = None
        self._made: dict[str, str] | None = None
        self._files: dict[str, set[str]] = {}
        self._status: tuple[set[str], list[str]] | None = None
        self._remote_refs: list[str] | None = None
        self._holding: dict[str, list[str]] = {}
        self._branches: dict[str, str] | None = None
        self._at_now: str | None = None
        try:
            self._open(project_dir)
        except GitError as exc:
            self.reason = str(exc)
            self.close()

    @property
    def available(self) -> bool:
        return not self.reason

    def close(self) -> None:
        if self._hooks is not None:
            self._hooks.cleanup()
            self._hooks = None

    def __enter__(self) -> "GitRepo":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # -- running git --------------------------------------------------------

    def _open(self, project_dir: str) -> None:
        if not project_dir:
            raise GitError("no project directory in the transcript")
        if is_remote_path(project_dir):
            raise GitError("network or device path")
        path = Path(_windows_path(project_dir))
        if not path.is_dir():
            raise GitError("project directory not found")
        self.project = str(path.resolve())
        self._git = find_git((self.project,))
        if not self._git:
            raise GitError("git not found")
        self._hooks = tempfile.TemporaryDirectory(prefix="donediff-nohooks-",
                                                  ignore_cleanup_errors=True)
        self._gitdirs = _refuse_network_repository(Path(self.project),
                                                   self._read_config_file) or []
        code, out = self._run(["rev-parse", "--is-inside-work-tree", "--show-toplevel"],
                              check=False)
        # Split on "\n" only: str.splitlines() also splits on U+2028, x1c-x1e, x85 and
        # CR, which a folder name may hold. A path holding "\n" itself is refused.
        lines = out.split("\n")
        if code != 0 or len(lines) != 3 or lines[0] != "true" or not lines[1] or lines[2]:
            raise GitError("not a git work tree")
        self.toplevel = str(Path(_windows_path(lines[1])).resolve())
        # Names of every filter the config defines, so each can be turned off.
        code, out = self._run(["config", "-z", "--name-only", "--get-regexp", r"^filter\."],
                              check=False)
        names = set()
        for entry in out.split("\0"):
            first, _, rest = entry.strip("\n").partition(".")
            if first.lower() == "filter" and "." in rest:
                names.add(rest.rsplit(".", 1)[0])
        # git splits `-c key=value` at the first "=", so a filter named "a=b" cannot be
        # turned off with -c, and older git ignores the GIT_CONFIG_COUNT form. Refuse it.
        if any("=" in name or "\n" in name or "\0" in name for name in names):
            raise GitError("repository names a filter that cannot be turned off")
        self._filters = sorted(names)
        # Config-defined hooks (hook.<name>.command, git 2.50+) ignore core.hooksPath,
        # so each one found in any config scope is turned off by name.
        code, out = self._run(["config", "-z", "--name-only", "--get-regexp",
                               r"^hook\..*\.command$"], check=False)
        hooks = set()
        for entry in out.split("\0"):
            entry = entry.strip("\n")
            if entry.lower().startswith("hook.") and entry.lower().endswith(".command"):
                hooks.add(entry[len("hook."):-len(".command")])
        if any(not name or "=" in name or "\n" in name or "\0" in name for name in hooks):
            raise GitError("repository names a hook that cannot be turned off")
        self._config_hooks = sorted(hooks)
        code, _ = self._run(["rev-parse", "--verify", "--quiet", "HEAD^{commit}"], check=False)
        self._has_head = code == 0

    def _read_config_file(self, config: Path) -> list[tuple[str, str]]:
        if self._hooks is None:
            raise GitError("git could not start")
        return read_config_file(self._git, self._hooks.name, config)

    def _config_args(self) -> list[str]:
        hooks = self._hooks.name if self._hooks is not None else os.devnull
        args = _hardening_args(hooks)
        for name in self._filters:
            for key in ("clean", "smudge", "process"):
                args += ["-c", f"filter.{name}.{key}="]
            args += ["-c", f"filter.{name}.required=false"]
        for name in self._config_hooks:
            args += ["-c", f"hook.{name}.enabled=false"]
        return args

    def _filter_environment(self) -> dict[str, str]:
        """The filter and hook overrides again as GIT_CONFIG_COUNT/KEY/VALUE (git 2.31+):
        key and value travel apart, so no name can be split into another key."""
        pairs = [(f"filter.{name}.{key}", "") for name in self._filters
                 for key in ("clean", "smudge", "process")]
        pairs += [(f"filter.{name}.required", "false") for name in self._filters]
        pairs += [(f"hook.{name}.enabled", "false") for name in self._config_hooks]
        env = {"GIT_CONFIG_COUNT": str(len(pairs))} if pairs else {}
        for i, (key, value) in enumerate(pairs):
            env[f"GIT_CONFIG_KEY_{i}"] = key
            env[f"GIT_CONFIG_VALUE_{i}"] = value
        return env

    def _run(self, args: list[str], check: bool = True) -> tuple[int, str]:
        if self.reason or not self._git:
            # A repository refused at open is never run again, by any later call.
            raise GitError(self.reason or "git not found")
        env = _environment()
        env.update(self._filter_environment())
        argv = [self._git, "-C", self.project, "--no-pager", *self._config_args(), *args]
        code, out = _run_git(argv, env, None)
        if check and code != 0:
            raise GitError(f"git {args[0]} failed")
        return code, out

    # -- what the checks read -----------------------------------------------

    def commits_between(self, start: float, end: float, tips: tuple[str, ...] = ()) -> list[Commit]:
        """Commits on local branches and HEAD (or behind `tips`) whose committer time is in
        [start, end], newest first, at most MAX_COMMITS."""
        key = (int(start), int(end) + 1, tips)
        if key not in self._commits:
            found: list[Commit] = []
            if self._has_head:
                # -z: records end in NUL, which no subject can hold. A subject is
                # repository text: str.splitlines() would split it on U+2028, x1c-x1e,
                # x85 or CR and let it forge a second record with any "sha" and time.
                _, out = self._run(["log", "-z", *([] if tips else ["--branches"]), "--no-show-signature",
                                    "--date-order", f"--since=@{key[0]}",
                                    f"--until=@{key[1]}", f"--max-count={MAX_COMMITS}",
                                    "--format=%H%x1f%ct%x1f%at%x1f%s", "--end-of-options", *(tips or ["HEAD"])])
                for record in out.split("\0"):
                    parts = record.split("\x1f", 3)
                    if len(parts) == 4 and _FULL_SHA.fullmatch(parts[0]) and \
                            _EPOCH.fullmatch(parts[1]) and start <= float(parts[1]) <= end:
                        written = float(parts[2]) if _EPOCH.fullmatch(parts[2]) else float("-inf")
                        found.append(Commit(parts[0], float(parts[1]), parts[3], written))
            self._commits[key] = found
        return self._commits[key]

    def _moves(self, ref: str = "HEAD") -> list[tuple[str, float, str]]:
        """HEAD's own log in this work tree, newest first: the commit HEAD went to, when, and git's word for
        it. Git adds a line for each commit, amend, rebase, reset and checkout. Or the log of a remote-tracking branch, with a
        line for each push and fetch."""
        if ref not in self._logs:
            try:
                code, out = self._run(["log", "-g", "-z", "--no-show-signature", "--date=unix", f"--max-count={MAX_MOVES}",
                                       "--format=%H%x1f%gd%x1f%gs", "--end-of-options", ref], check=False) if self._has_head else (1, "")
            except GitError:
                if self.reason:
                    raise
                code, out = 1, ""  # too much to read: git does not tell, as with a new clone
            self._logs[ref] = []
            for record in out.split("\0") if code == 0 else ():
                parts = record.split("\x1f", 2)
                if len(parts) == 3 and _FULL_SHA.fullmatch(parts[0]) and (at := _MOVED_AT.fullmatch(parts[1])):
                    self._logs[ref].append((parts[0], float(at.group(1)), parts[2]))
        return self._logs[ref]

    def remembers(self, when: float) -> bool:
        """Whether git can tell what this work tree held at that time: HEAD's own log goes back to it (a new clone's does not)
        and nothing was dropped from it yet, or there is no commit at all."""
        return not self._has_head or time.time() - when < FORGETS and any(at <= when for _, at, _ in self._moves())

    def held(self, start: float, when: float, until: float, left: bool = False) -> list[Commit]:
        """The commits made from `start` on that HEAD had behind it at `when` (up to `until`, for a clock that differs), newest
        first. One that was amended, squashed, undone or deleted with its branch afterwards is among them; one undone
        before is not. With `left`: those that HEAD had behind it when it went to another branch earlier."""
        tips: dict[str, None] = {}
        then, next_move = False, ""
        for sha, at, move in self._moves():
            if at > until:
                continue
            if next_move.startswith("checkout:") if left else at > when or not then:
                tips[sha] = None
            then, next_move = then or at <= when, move
            if at < start:
                break
        return self.commits_between(start, until, tuple(tips)[:MAX_TIPS]) if tips else []

    def made_here(self, commits: list[Commit], when: float, by: str = "") -> list[Commit]:
        """Those of the commits that HEAD's own log shows being made in this work tree (another agent may work in a second one of
        the same repository, and a pull brings others'), with `by` those that this git command made; all of them when git may not
        know that time any more."""
        if not commits or not self.remembers(when):
            return commits
        if self._made is None:
            self._made = {sha: move for sha, _, move in self._moves() if not _NOT_MADE.match(move)}
        return [commit for commit in commits if commit.sha in self._made and self._made[commit.sha].startswith(by)]

    def committed(self, start: float, until: float) -> bool:
        """Whether HEAD's own log has a `git commit` in this work tree in that time."""
        return any(move.startswith("commit") and start <= at <= until for _, at, move in self._moves())

    def branches(self) -> dict[str, str]:
        """The local branches, each with its upstream ("" for none)."""
        if self._branches is None:
            _, out = self._run(["branch", "--no-column", "--format=%(refname:short)%00%(upstream:short)"])
            self._branches = dict(line.split("\0", 1) for line in out.split("\n") if "\0" in line)
        return self._branches

    def branch(self, when: float) -> str:
        """The branch that this work tree had checked out at that time, by HEAD's own log; "" for none."""
        if self._at_now is None:
            code, out = self._run(["rev-parse", "--symbolic-full-name", "HEAD"], check=False)
            self._at_now = out.strip().removeprefix("refs/heads/") if code == 0 and out.startswith("refs/heads/") else ""
        name = self._at_now
        for _, at, move in self._moves():
            if at <= when:
                break
            if left := _LEFT.match(move):
                name = left.group(1) or left.group(2)
        return name

    def tracked(self, commit: Commit) -> bool:
        """Whether every local branch with the commit has its branch of a remote here (its upstream, or one of its name): when that was
        deleted since, after a merge, a push leaves no trace here."""
        _, out = self._run(["branch", "--no-column", "--format=%(refname:short)%00%(upstream:short)", f"--contains={commit.sha}"])
        remote = self.remote_refs()
        rows = [line.split("\0") for line in out.split("\n") if "\0" in line]
        return bool(rows) and all(upstream in remote or any(ref.endswith("/" + name) for ref in remote) for name, upstream in rows)

    def changed_since(self, when: float) -> set[str] | GitError:
        """Paths (repository-relative, forward slashes) that commits made after that time
        changed, read in one call; the error when that is too much to read (weeks of others' work), which says nothing of
        the other claims."""
        key = int(when)
        if key not in self._later:
            try:
                _, out = self._run(["log", "-z", "--branches", "--no-show-signature", "--no-ext-diff",
                                    "--no-textconv", "--no-renames", "--diff-merges=first-parent",
                                    "--name-only", f"--since=@{key}", "--format=",
                                    "--end-of-options", "HEAD"]) if self._has_head else (0, "")
                self._later[key] = {p.lstrip("\n") for p in out.split("\0")} - {""}
            except GitError as exc:
                if self.reason:
                    raise
                self._later[key] = exc
        return self._later[key]

    def files_in(self, commit: Commit, deleted: bool = False) -> set[str]:
        """Paths (repository-relative, forward slashes) the commit changed, or only those it `deleted`."""
        if not _FULL_SHA.fullmatch(commit.sha):
            return set()
        key = commit.sha + "D" * deleted
        if key not in self._files:
            _, out = self._run(["show", "--no-ext-diff", "--no-textconv",
                                "--no-show-signature", "--no-renames",
                                "--diff-merges=first-parent", "--name-only", *(["--diff-filter=D"] if deleted else []),
                                "--format=", "-z", "--end-of-options", commit.sha])
            self._files[key] = {p for p in out.split("\0") if p.strip()}
        return self._files[key]

    def status(self) -> tuple[set[str], list[str]]:
        """(changed paths, ignored paths) in the working tree and index.

        Ignored folders end in "/". Submodules are not entered. Every nested
        `.git` is checked first; on a refusal status is never run, by any call.
        """
        if self._status is None:
            self._refuse_nested()
            _, out = self._run(["status", "--porcelain=v1", "-z", "--untracked-files=all",
                                "--ignored=matching", "--ignore-submodules=all"])
            changed: set[str] = set()
            ignored: list[str] = []
            tokens = out.split("\0")
            i = 0
            while i < len(tokens):
                entry = tokens[i]
                i += 1
                if len(entry) < 4:
                    continue
                code, path = entry[:2], entry[3:]
                if code == "!!":
                    ignored.append(path)
                    continue
                changed.add(path)
                if code[0] in "RC" and i < len(tokens):
                    changed.add(tokens[i])  # the rename's old path
                    i += 1
            self._status = (changed, ignored)
        return self._status

    def _refuse_nested(self) -> None:
        if self.reason or not self.toplevel:
            raise GitError(self.reason or "not a git work tree")
        top = Path(self.toplevel)
        top_real = links_spliced(top, junctions=True)
        git_roots = [r for r in (links_spliced(p, junctions=True) for p in self._gitdirs)
                     if r is not None]
        roots = ([top_real] if top_real is not None else []) + git_roots
        # A link's target is compared with short names spelled out: these sides too.
        link_top = (_long_path(top_real) or top_real) if top_real is not None else None
        link_git_roots = git_roots + [r for r in map(_long_path, git_roots) if r is not None]
        try:
            _refuse_nested_git(top, roots, self._read_config_file, link_top, link_git_roots)
        except GitError as exc:
            self.reason = str(exc)  # a refused repository is never run again
            raise

    def remote_refs(self) -> list[str]:
        if self._remote_refs is None:
            _, out = self._run(["branch", "-r", "--no-column", _REF_FORMAT])
            self._remote_refs = _ref_names(out)
        return self._remote_refs

    def _commit_id(self, sha: str) -> str | None:
        """The full id of the commit `sha` is a prefix of, else None.

        git resolves a ref before an id, so a tag or branch named like an id
        (`deadbee`, 64 hex digits in a SHA-1 repo) names some other commit:
        the id git gives back must start with the claimed digits."""
        if not _HEX_ID.fullmatch(sha):
            return None
        code, out = self._run(["rev-parse", "--verify", "--quiet", "--end-of-options",
                               f"{sha}^{{commit}}"], check=False)
        full = out.strip().lower()
        if code != 0 or not _FULL_SHA.fullmatch(full) or not full.startswith(sha.lower()):
            return None
        return full

    def remote_branches_containing(self, sha: str) -> list[str]:
        """Remote-tracking branches (local refs, never fetched) holding the commit."""
        if sha not in self._holding:
            full = self._commit_id(sha)
            self._holding[sha] = _ref_names(self._run(["branch", "-r", "--no-column", _REF_FORMAT, f"--contains={full}"])[1]) if full else []
        return self._holding[sha]

    def reached(self, refs: list[str], commit: Commit, when: float) -> bool | None:
        """Whether one of these remote-tracking branches had the commit behind it at that time, by git's own log of the branch.
        None when that does not tell: a new clone has no such log, and a fetch brings a commit any time after its push."""
        named, pushed = [ref for ref in refs if "/" in ref], []  # (without: a remote's own HEAD, which is one of the others)
        for ref in named[:MAX_REFS]:
            moves = self._moves(f"refs/remotes/{ref}")
            then = next((sha for sha, at, _ in moves if at <= when), None)
            had = self._is_behind(commit.sha, then) if then else False
            if had:
                return True
            later = [move for _, at, move in moves if at > when]
            pushed.append(had is False and bool(later) and all(move == "update by push" for move in later))
        return False if pushed and len(pushed) == len(named) and all(pushed) and self.remembers(when) else None

    def pushed(self, refs: list[str], start: float, until: float) -> bool:
        """Whether git wrote down a push to one of these remote-tracking branches in that time."""
        return any(move == "update by push" and start <= at <= until
                   for ref in refs[:MAX_REFS] if "/" in ref for _, at, move in self._moves(f"refs/remotes/{ref}"))

    def _is_behind(self, sha: str, tip: str) -> bool | None:
        """Whether a commit is one of those that another one has behind it, or that one itself; None when git cannot say."""
        if (sha, tip) not in self._behind:
            code, out = self._run(["log", "-z", "--no-show-signature", "--max-count=1", "--format=%H", "--end-of-options", sha, f"^{tip}"],
                                  check=False)
            self._behind[sha, tip] = None if code else not out
        return self._behind[sha, tip]

    def has_commit(self, sha: str) -> bool:
        return self._commit_id(sha) is not None

    def commit(self, sha: str) -> Commit | None:
        """The commit with that id (its title is not read), or None; its time is infinite when git gives none."""
        full = self._commit_id(sha)
        if full is None:
            return None
        _, out = self._run(["log", "-z", "--no-show-signature", "--max-count=1", "--format=%ct", "--end-of-options", full])
        out = out.strip("\0\n")
        return Commit(full, float(out) if _EPOCH.fullmatch(out) else float("inf"), "")

    # -- paths ----------------------------------------------------------------

    def relative(self, claimed: str) -> str | None:
        """The claimed path relative to the repository root, or None.

        The path is resolved against the project directory, symlinks
        followed, and refused when it lands outside the project: no
        path named in a transcript can make us look elsewhere.
        """
        resolved = confined(claimed, self.project)
        if resolved is None:
            return None
        try:
            return resolved.relative_to(Path(self.toplevel)).as_posix()
        except ValueError:
            return None

    def holds(self, folder: str) -> bool:
        """Whether a folder, in norm_path's form, is in this work tree and in no other one inside it (a submodule, a clone).

        Its parts are looked up on disk one by one, from the resolved root down, and a link counts as a way out, so
        nothing that a transcript names is followed. A part that is gone ends the walk."""
        if folder not in self._holds:
            self._holds[folder] = self._walk(folder)
        return self._holds[folder]

    def _walk(self, folder: str) -> bool:
        for said, real in ((self._said, self.project), (norm_path(self.toplevel), self.toplevel)):
            if not said or not (folder + "/").startswith(said.rstrip("/") + "/"):
                continue
            for part in folder[len(said):].strip("/").split("/"):
                try:
                    name = next((name for name in os.listdir(real) if name.lower() == part), None)
                except OSError:
                    name = None
                if name is None:
                    break
                real = os.path.join(real, name)
                if os.path.islink(real) or is_junction(real) or os.path.lexists(os.path.join(real, ".git")):
                    return False
            return True
        return False

    def where_touched(self, rels: list[str], commits: list[Commit],
                      name: str | None = None, until: float | None = None, since: float = float("inf")) -> tuple[str, str]:
        """How the session touched any of the repository-relative paths.

        With `name` (the claim named a bare file name), a path in the
        project with that file name counts too. A commit made after `since`
        (the claim) counts only for a file that was not written after it: what
        it holds was there then. Returns ("commit", short
        id), ("working", "") for an uncommitted change, ("ignored", "")
        when git ignores the path, ("later", "") for a commit made after
        `until`, ("rewritten", "") when only a commit made after `since` has it and
        the file was written after that too, ("deleted", short id) when the last commit
        up to `since` that has it took it away, ("unknown", why) when the commits after
        `until` are too much to read, or ("none", "").
        """
        def hit(path: str) -> bool:
            if any(_same(rel, path) for rel in rels):
                return True
            return name is not None and _same(path.rsplit("/", 1)[-1], name) \
                and self._in_project(path)

        rewritten = False
        for commit in commits:  # the newest first
            held = [p for p in self.files_in(commit) if hit(p)]
            then = [p for p in held if commit.time <= since or self._written_by(p, since)]
            if then and since != float("inf") and not set(then) - self.files_in(commit, deleted=True):
                return "deleted", commit.short
            if then:
                return "commit", commit.short
            rewritten = rewritten or bool(held)
        changed, ignored = self.status()
        if any(hit(p) for p in changed):
            return "working", ""
        for path in ignored:
            for rel in rels:
                if _same(rel, path) or (path.endswith("/") and os.path.normcase(rel)
                                        .startswith(os.path.normcase(path))):
                    return "ignored", ""
        later = self.changed_since(until) if until is not None else ()
        if isinstance(later, GitError):
            return "unknown", str(later)
        if any(hit(p) for p in later):
            return "later", ""
        return "rewritten" if rewritten else "none", ""

    def changed_by_name(self, name: str, when: float) -> str:
        """Why a file of that name in the project may have changed after that time, "" when nothing says so: it was written, or something was
        made, moved or deleted in some folder, or not all of the project could be looked through. One look an audit serves every name. Links
        are not followed, and what git ignores is left out."""
        if self._by_name is None:
            self._by_name = self._look_through()
        written, folders, stopped = self._by_name
        if max(folders, written.get(os.path.normcase(name), float("-inf"))) > when:
            return "the file, or a folder it may have been in, changed after the claim"
        return stopped

    def _look_through(self) -> tuple[dict[str, float], float, str]:
        """When a file of each name was written last, when any folder changed last, and what the look had to leave out."""
        ignored = {os.path.normcase(path.rstrip("/")) for path in self.status()[1]}
        written: dict[str, float] = {}
        rel = os.path.relpath(self.project, self.toplevel)
        todo, count, seen, folders, stopped = [(self.project, "" if rel == "." else rel + "/")], 0, 0, float("-inf"), ""
        while todo:
            (folder, here), count = todo.pop(), count + 1
            try:
                folders = max(folders, os.lstat(folder).st_mtime)
                with os.scandir(folder) as entries:
                    for entry in entries:
                        seen += 1
                        if seen > MAX_ENTRIES or count > MAX_FOLDERS:
                            return written, folders, "the project is too large to search for a file named without its folder"
                        if entry.name == ".git" or os.path.normcase(here + entry.name) in ignored:
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            todo += [] if is_junction(entry.path) else [(entry.path, f"{here}{entry.name}/")]
                        else:
                            name = os.path.normcase(entry.name)
                            written[name] = max(written.get(name, float("-inf")), entry.stat(follow_symlinks=False).st_mtime)
            except OSError:
                stopped = "a file or folder in the project could not be read"
        return written, folders, stopped

    def _written_by(self, rel: str, when: float) -> bool:
        """The file is there and was last written by that time. The path is the repository's own text: looked up only inside it."""
        place = confined(rel, self.toplevel)
        try:
            return place is not None and os.lstat(place).st_mtime <= when
        except OSError:
            return False

    def _in_project(self, rel: str) -> bool:
        """A repository-relative path lies inside the project directory."""
        try:
            prefix = Path(self.project).relative_to(Path(self.toplevel)).as_posix()
        except ValueError:
            return False
        if prefix in ("", "."):
            return True
        return os.path.normcase(rel).startswith(os.path.normcase(prefix.rstrip("/") + "/"))
