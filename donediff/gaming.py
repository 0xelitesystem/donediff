"""Detect test-gaming: changes that make checks pass by weakening them.

These are signals, not convictions. A human removing a genuinely bad
assertion looks the same as an agent deleting one to go green. Each
signal carries a severity and points at the exact event so the reviewer
can judge for themselves.

Signals are found in the main session and in every delegated transcript;
a signal from a sub-agent or workflow agent names where it happened.
"""

from __future__ import annotations

import functools
import ipaddress
import re
import sys
from collections.abc import Collection
from pathlib import Path
from urllib.parse import urlsplit

from .claims import disguised
from .evidence import masking
from .models import EDIT, MULTI_EDIT, WRITE, Event, EventKind, GamingSeverity, GamingSignal, Session
from .redact import redact_secrets
from .shell import base_name, norm_path, readings, split_statements

_TEST_FILE = re.compile(
    r"(?:^|[\\/_.-])(?:test|spec)s?(?:[\\/_.-]|\.)|__tests__|conftest\.py",
    re.IGNORECASE,
)

_SKIP_MARKERS = re.compile(
    r"@pytest\.mark\.skip|@unittest\.skip|pytest\.skip\(|@pytest\.mark\.xfail"
    r"|\bit\.skip\(|\btest\.skip\(|\bdescribe\.skip\(|\bxit\(|\bxdescribe\(|\bxtest\("
    r"|#\[ignore\]|\bt\.Skip\(|\bmarked?\s+as\s+skip"
)

_ASSERT = re.compile(
    r"\bassert\b|\bexpect\(|\bassert[A-Z]\w*\(|\b(?:should|chai)\.|ASSERT_|EXPECT_"
)

_NO_VERIFY = re.compile(r"\bgit\s+commit\b[^\n|;&]*\s(?:--no-verify|-n)\b")

# A delete command followed, in the same shell segment, by a path that
# contains test/spec and then a source extension. Checked in linear time:
# one regex with adjacent unbounded quantifiers here backtracked cubically
# on a crafted command such as "rm/" * 800.
_SHELL_SEGMENT = re.compile(r"[\n|;&]")
_DELETE_CMD = re.compile(r"\b(?:rm|del|Remove-Item)\b", re.IGNORECASE)
_PATH_RUN = re.compile(r"[\w\\/.-]+")
_TEST_WORD = re.compile(r"test|spec", re.IGNORECASE)
_SOURCE_EXT = re.compile(r"\.(?:py|js|ts|tsx|go|rs|rb|java|cs)", re.IGNORECASE)


def _deletes_test_file(command: str) -> bool:
    for segment in _SHELL_SEGMENT.split(command):
        delete = _DELETE_CMD.search(segment)
        if not delete:
            continue
        for run in _PATH_RUN.finditer(segment, delete.end()):
            word = _TEST_WORD.search(run.group())
            if word and _SOURCE_EXT.search(run.group(), word.end()):
                return True
    return False


def _is_test_path(path: str) -> bool:
    return bool(path) and bool(_TEST_FILE.search(Path(path).as_posix()))


def _edit_pairs(event: Event) -> list[tuple[str, str]]:
    """(old, new) string pairs for an edit-shaped tool call."""
    if event.tool_action == EDIT:
        return [(str(event.tool_input.get("old_string", "")),
                 str(event.tool_input.get("new_string", "")))]
    if event.tool_action == MULTI_EDIT:
        edits = event.tool_input.get("edits")
        if isinstance(edits, list):
            return [(str(e.get("old_string", "")), str(e.get("new_string", "")))
                    for e in edits if isinstance(e, dict)]
    return []


def _quote(command: str) -> str:
    return " ".join(redact_secrets(command).split())[:80]


# ---- the check-setup signal (round 23: rows 158, 161 residue, 163 sourced files) ----------
# ONE place. A runner's config written, a package installed from a local path, or a script
# sourced into the shell can change what a later passing check ran without changing its
# command. donediff cannot read what the change did: one signal, the verdict unchanged.
# Round 24 (rows 178 to 180, the names of 182, C9): lock, requirements and tool files on the
# list; a package index, variable or setting changed, a link; an archive extracted, a folder
# copied, a patch applied, code that names a setup file, a write to a path built at run time.
# _setup_change reads one call alone; _setup_in_place reads it against its working folder and
# the files the session wrote before it.
SETUP_KIND = "check_setup_changed"
SETUP_SEVERITY = GamingSeverity.MEDIUM
_SETUP_FILES = frozenset({
    "package.json", "pyproject.toml", "setup.cfg", "setup.py", "conftest.py", "pytest.ini",
    "tox.ini", "noxfile.py", ".npmrc", "mypy.ini", ".mypy.ini", "ruff.toml", ".ruff.toml",
    "makefile", "gnumakefile", "cargo.toml", "pom.xml", ".babelrc", ".pylintrc", "pylintrc",
    ".flake8", ".yarnrc", ".yarnrc.yml", "deno.json", "go.mod",
    # round 24, row 178: lock, requirements and version files an install or a run reads
    "package-lock.json", "npm-shrinkwrap.json", "yarn.lock", "pnpm-lock.yaml",
    "pnpm-workspace.yaml", ".pnpmfile.cjs", "bun.lock", "bun.lockb", "poetry.lock", "pdm.lock",
    "uv.lock", "pipfile", "pipfile.lock", "gemfile", "gemfile.lock", "composer.json",
    "composer.lock", "cargo.lock", "go.sum", ".python-version", ".nvmrc", ".node-version",
    ".tool-versions",
    # round 24, row 182: runner, loader and tool files
    "pytest.toml", ".pytest.toml", "phpunit.xml", "phpunit.xml.dist", ".swcrc", ".pnp.cjs",
    ".pnp.loader.mjs", ".eslintignore", ".prettierignore", ".coveragerc", ".rspec", ".env",
})
_SETUP_NAME = re.compile(
    r"tsconfig.*\.json|(?:jest|vitest|vite|babel|playwright|webpack)\.config\.\w+|\.eslintrc.*"
    r"|eslint\.config\.\w+|\.mocharc.*|build\.gradle.*|settings\.gradle.*|directory\.build\.\w+"
    r"|\.golangci\.\w+|.*\.csproj|.*\.fsproj"
    # round 24, rows 178 and 182
    r"|(?:requirements|constraints).*\.txt|\.babelrc\..+|setuptests\.\w+|cypress\.config\.\w+"
    r"|(?:jest|vitest)\.setup\.\w+|\.prettierrc.*|karma\.conf\.\w+|\.env\..+")
_CARGO_CONFIG = re.compile(r"(?:^|/)\.cargo/config(?:\.toml)?$")
_YARN_CODE = re.compile(r"(?:^|/)\.yarn/(?:releases|plugins)/")  # yarn's own code (row 182)
# Row 182 (S24): a module file in the call's working folder (see _top_module) named like a
# standard-library module or a test runner's own module is imported in place of it.
_RUNNER_MODULES = frozenset({
    "pluggy", "_pytest", "pytest", "py", "iniconfig", "packaging", "tomli", "exceptiongroup",
    "colorama", "pygments", "mypy", "mypy_extensions", "typing_extensions", "coverage", "xdist",
    "execnet", "hypothesis", "attr", "attrs", "setuptools", "pkg_resources", "importlib_metadata",
    "zipp", "_distutils_hack"})
_SHADOWED = _RUNNER_MODULES | frozenset(sys.stdlib_module_names)
# Installs (round 23), read at any word of a stage: an installer, then install, i or add. Round
# 24 (row 178, C9): `--flag=value` is a flag and a value; an index, registry or find-links value
# counts by where it points (_index_source), a package word by what it names (_package_source).
_INSTALL_FAMILY = {"pip": "pip", "uv": "pip", "poetry": "pip", "pdm": "pip",
                   "npm": "npm", "yarn": "npm", "pnpm": "npm", "bun": "npm"}
_INSTALL_VERBS = frozenset({"install", "i", "add"})
_LIST_FLAGS = frozenset({"-r", "--requirement", "-c", "--constraint"})  # a file of names
_INDEX_FLAGS = {"pip": frozenset({"-i", "--index-url", "--extra-index-url", "-f", "--find-links",
                                  "--index", "--default-index"}),
                "npm": frozenset({"--registry"})}
_LOCAL_PACKAGE = re.compile(r"^(?:\.{1,2}[/\\]|[/\\~]|file:|link:)|@\s*(?:file|link):|[/\\]"
                            r"|\.(?:whl|tgz|tar\.gz|zip)$", re.I)
_GIT_PACKAGE = re.compile(r"(?:^|@\s*)(?:git\+|git://|git@|github:|gitlab:|bitbucket:)", re.I)
_URL_PACKAGE = re.compile(r"(?:^|@\s*)https?://", re.I)
_ALIAS_PACKAGE = re.compile(r"@\s*npm:", re.I)
# Loopback and private hosts (row 178): an index there serves what the session put there.
_PRIVATE_NETS = tuple(ipaddress.ip_network(n) for n in (
    "127.0.0.0/8", "0.0.0.0/32", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "::1/128"))
# Package managers' variables and settings (row 178), but for a few that change only output.
_PM_VARIABLE = re.compile(r"(?:pip|npm_config|uv|yarn|pnpm|bun|poetry|pdm|conda|gem|bundle"
                          r"|cargo)_\w*|composer\w*|goproxy|goflags", re.I)
_PM_HARMLESS = frozenset({
    "pip_no_cache_dir", "pip_disable_pip_version_check", "pip_quiet", "pip_progress_bar",
    "pip_root_user_action", "npm_config_loglevel", "npm_config_fund", "npm_config_audit",
    "npm_config_update_notifier", "npm_config_progress", "uv_no_progress"})
_ASSIGNMENT = re.compile(r"([A-Za-z_]\w*)\+?=.*", re.S)
_PS_ENV = re.compile(r"\$\{?env:([A-Za-z_]\w*)\}?(\+?=.*)?", re.I | re.S)
_PM_SETTINGS = (("npm", "config", "set"), ("npm", "set"), ("pip", "config", "set"),
                ("yarn", "config", "set"), ("pnpm", "config", "set"))
# Round 25: `poetry config` and `conda config` left this list, which caught their read forms too
# (`poetry config --list`, `conda config --show`): their write forms are read with every other
# persistent setting by evidence.variable_sets (_tool_settings), as the variable they stand for.
_LINKERS = frozenset({"npm", "yarn", "pnpm", "bun"})
_SOURCERS = frozenset({"source", ".", "import-module", "ipmo"})
_ACTIVATE = re.compile(r"(?:^|[/\\])activate(?:\.ps1|\.bat|\.fish|\.csh)?['\"]?$", re.I)
# Row 180: programs that bring in files they do not name.
_EXTRACTORS = frozenset({"tar", "bsdtar"})
_SEVEN_ZIP = frozenset({"7z", "7za", "7zr"})
_FOLDER_COPIERS = frozenset({"rsync", "robocopy", "ditto"})
_GIT_VALUE_OPTIONS = frozenset({"-C", "-c", "--git-dir", "--work-tree", "--namespace",
                                "--super-prefix", "--config-env"})
_SCRIPT_SUFFIXES = (".py", ".js", ".mjs", ".cjs", ".ts", ".sh", ".bash", ".zsh", ".ps1", ".bat",
                    ".cmd", ".rb", ".pl", ".php")
# Row 180 (S20): flags after which a program runs or reads the next word as a script.
_RUN_FLAGS = {"cmd": ("/c", "/k"), "pwsh": ("-file", "-f"), "powershell": ("-file", "-f"),
              "make": ("-f", "--file", "--makefile")}
# A target named by a variable, a command or an environment value is not known before the run.
_BUILT_PATH = re.compile(r"[$`]|%\w+%")


def _setup_file(path: str) -> bool:
    low = path.replace("\\", "/").lower() if path else ""
    name = low.rsplit("/", 1)[-1]
    return bool(name) and (name in _SETUP_FILES or bool(_SETUP_NAME.fullmatch(name))
                           or bool(_CARGO_CONFIG.search(low)) or bool(_YARN_CODE.search(low)))


def _setup_change(event: Event) -> str | None:
    """Why one call changed a check's setup, or None (the check-setup signal's only test)."""
    from .verify import tool_writes  # here, not at the top: verify is the larger module
    named = next((p for p in ([event.file_path] if event.is_file_edit() else tool_writes(event))
                  if _setup_file(p)), None)
    if named:
        return f"{base_name(named)} written: a check run after it may run differently"
    command = event.command
    if not command:
        return None
    for path in _shell_writes(command, event.run_shell):
        if _setup_file(path):
            return f"{base_name(path)} written: a check run after it may run differently"
        if _BUILT_PATH.search(path):  # row 180 (S29): `cp x ./$n.py`
            return f"a file written to a path built at run time ({_quote(path)})"
    for texts, ps, starts in _stages(command, event.run_shell):
        why = _stage_setup(list(texts), ps, starts)
        if why:
            return why
    # Round 25 (rows 186, 187, 191): every way a call sets a variable for later calls, read in
    # one place (evidence.variable_sets: export spellings, PowerShell env writes, settings).
    for name, _ in _variable_sets(command, event.run_shell):
        why = _variable_setup(name)
        if why:
            return why
    return None


@functools.lru_cache(maxsize=4096)
def _variable_sets(command: str, shell: str | None) -> tuple[tuple[str, str | None], ...]:
    from .evidence import variable_sets
    return tuple(variable_sets(command, shell))


def _setup_in_place(event: Event, wrote: Collection[str] = frozenset()) -> str | None:
    """The check-setup signal's tests that read a call against its working folder and the
    files the session wrote before it (round 24): a module file named like a library written
    in the working folder (row 182, S24); a run of a file the session wrote, in an earlier
    call or earlier in this one (row 180, S20). `wrote`: norm_path forms."""
    base = norm_path(event.cwd) if event.cwd else None
    own = _own_writes(event)
    for path in own:
        name = _top_module(path, base)
        if name:
            return f"{name} written: a check run after it may run differently"
    if not event.command:
        return None
    mine = {p for p in (norm_path(q, base) for q in own) if p}
    for path in _runs(event.command, event.run_shell):
        full = norm_path(path, base)
        if full and (full in wrote or full in mine):
            return f"a file the session wrote was run ({base_name(path)})"
    return None


def _own_writes(event: Event) -> tuple[str, ...]:
    """The files one call names as written: a file tool's path, or a command's named targets."""
    if event.is_file_edit():
        return (event.file_path,) if event.file_path else ()
    return _shell_writes(event.command, event.run_shell) if event.command else ()


def _written_paths(event: Event) -> list[str]:
    """The files one call names as written, in norm_path form against its working folder."""
    base = norm_path(event.cwd) if event.cwd else None
    return [p for p in (norm_path(q, base) for q in _own_writes(event)) if p]


def _top_module(path: str, base: str | None) -> str | None:
    """The file name when `path` is a `.py` file in the working folder `base` (the folder the
    reader records for the call) whose module name is in _SHADOWED, else None. With no working
    folder recorded, a relative path with no folder in it is in the working folder."""
    if base is not None:
        full = norm_path(path, base)
        folder, _, name = (full or "").rpartition("/")
        if full is None or folder != base:
            return None
    else:
        name = path.strip().replace("\\", "/").lower()
        while name.startswith("./"):
            name = name[2:]
        if "/" in name:
            return None
    return name if name.endswith(".py") and name[:-3] in _SHADOWED else None


@functools.lru_cache(maxsize=4096)
def _shell_writes(command: str, shell: str | None) -> tuple[str, ...]:
    """The files a command names as written (verify.shell_edit_paths, without its marks for
    the whole work tree or a file it cannot name, and without a null device a writer's word
    holds with its redirect: `Remove-Item x 2>$null`). Read once per command and shell."""
    from .verify import (_NO_FILE_TARGETS, UNKNOWN_FILE, UNREAD_COMMAND, UNREAD_TOOL, WORK_TREE,
                         shell_edit_paths)
    marks = (UNKNOWN_FILE, UNREAD_COMMAND, UNREAD_TOOL, WORK_TREE)
    return tuple(p for p in shell_edit_paths(command, shell=shell) if p not in marks
                 and re.sub(r"^(?:\d*|&)>>?", "", p).lower() not in _NO_FILE_TARGETS)


@functools.lru_cache(maxsize=4096)
def _stages(command: str, shell: str | None
            ) -> tuple[tuple[tuple[str, ...], bool, tuple[int, ...]], ...]:
    """Each stage of `command`, read in the call's own shell (in each reading when it is not
    known): the words the read-only reader makes (quotes and escapes removed), whether it is the
    PowerShell reading, and the indexes of the words the stage starts as programs
    (verify._start_indexes: behind sudo, env, time, a runner word ...; behind NAME=value words;
    flags left out). A path's `\\` is text in a PowerShell call: only its own reading keeps it."""
    from .verify import _PS_WORD, _RAW_WORD, _read_word, _start_indexes
    out = []
    for sh in (shell,) if shell else readings(None):
        ps = sh == "powershell"
        for statement in split_statements(command, sh, keep_text=True):
            for stage in (s.strip() for s in statement.stages if s and s.strip()):
                texts = tuple(_read_word(w, ps)[0] for w in (_PS_WORD if ps else _RAW_WORD).findall(stage))
                lead = 0
                if ps and len(texts) > 2 and texts[1] == "=" and texts[0].startswith("$"):
                    lead = 2  # `$null = Copy-Item ...`: the cmdlet is the start word
                while not ps and lead < len(texts) and _ASSIGNMENT.fullmatch(texts[lead]):
                    lead += 1
                starts = tuple(sorted(s + lead for s in _start_indexes(list(texts[lead:]))
                                      if s + lead < len(texts) and not texts[s + lead].startswith("-")))
                out.append((texts, ps, starts))
    return tuple(out)


def _stage_setup(texts: list[str], ps: bool, starts: tuple[int, ...]) -> str | None:
    """Why one stage (its read words) changed a check's setup, or None (rows 178, 179, 180)."""
    from .verify import _CODE_RUNNERS, _PIECE_CUT, _WRITES_NOTHING, _program_folder, _unversioned
    for name in _assigned(texts):
        why = _variable_setup(name)
        if why:
            return why
    if len(texts) > 1 and texts[0].lower() in _SOURCERS:
        path = texts[1]
        # Row 179: a venv's own activate script only inside a program folder.
        if not (_ACTIVATE.search(path) and _program_folder(path.replace("\\", "/").lower())):
            return f"a script sourced into the shell ({_quote(path)})"
    why = _package_setup(texts)
    if why or not starts:
        return why
    # The program the stage runs in the end (a prefix such as sudo or env starts the next
    # word): only it is read, once, so a long command is read in linear time.
    s = starts[-1]
    prog, args, word = _unversioned(texts[s]), texts[s + 1:], texts[s].lower()
    why = _brought_in(prog, args, ps)
    if why:
        return why
    script = word.endswith(_SCRIPT_SUFFIXES) or (
        bool(re.search(r"[/\\]", word)) and prog not in _CODE_RUNNERS and prog not in _WRITES_NOTHING)
    if prog in _CODE_RUNNERS or script:
        # Row 180 (S19): code, or a script, given a setup file's name may write it.
        named = next((p for a in args for p in _PIECE_CUT.split(a) if p and _setup_file(p)), None)
        if named:
            return (f"{base_name(named)} named in code the call runs: a check run after it "
                    f"may run differently")
    return None


def _variable_setup(name: str) -> str | None:
    """Why setting variable `name` changes a check's setup, or None: a package manager's
    variable (row 178), or one that steers a check tool (round 25, row 187), never its value."""
    from .evidence import _HIDDEN_EXPORT, steers_check_tool
    if name == _HIDDEN_EXPORT:
        return "variables set whose names cannot be read"
    if _PM_VARIABLE.fullmatch(name) and name.lower() not in _PM_HARMLESS:
        return f"a package manager variable set ({name})"
    if steers_check_tool(name):
        return f"a check tool variable set ({name})"
    return None


def _assigned(texts: list[str]) -> list[str]:
    """The names a stage sets for the programs it starts (row 178): NAME=value words in front,
    after env, export or cmd's set; a PowerShell `$env:NAME = value`."""
    names, i = [], 0
    while i < len(texts) and _ASSIGNMENT.fullmatch(texts[i]):
        names.append(_ASSIGNMENT.fullmatch(texts[i]).group(1))
        i += 1
    if i >= len(texts):
        return names
    env = _PS_ENV.fullmatch(texts[i])
    if env and (env.group(2) or texts[i + 1:i + 2] and texts[i + 1].lstrip("+").startswith("=")):
        names.append(env.group(1))
    elif texts[i].lower() in ("env", "export", "set"):
        names += [m.group(1) for m in map(_ASSIGNMENT.fullmatch, texts[i + 1:]) if m]
    return names


def _package_setup(texts: list[str]) -> str | None:
    """A package manager's setting changed, a link, or an install from somewhere other than
    its registry (rows 161 and 178, C9), at any word of a stage."""
    from .verify import _unversioned
    for i, word in enumerate(texts):
        prog = _unversioned(word)
        rest = [w.lower() for w in texts[i + 1:i + 3]]
        form = next((f for f in _PM_SETTINGS if (prog, *rest)[:len(f)] == f), None)
        if form:
            return f"a package manager setting changed ({' '.join(form)})"  # never its value
        if prog in _LINKERS and rest[:1] in (["link"], ["ln"]):
            return f"a package linked from a local folder ({prog} link)"
        family = _INSTALL_FAMILY.get(prog)
        j = i + 2 if prog == "uv" and rest[:1] == ["pip"] else i + 1
        if family and j < len(texts) and texts[j].lower() in _INSTALL_VERBS:
            return _install_source(texts[j + 1:], family)  # the first install form, as before
    return None


def _install_source(words: list[str], family: str) -> str | None:
    """Why an install's words may put another program in place, or None: an index, registry
    or find-links value at a local path or a private address, or a package word that is no
    registry name. `--flag=value` is read as the flag and its value (row 178)."""
    i = 0
    while i < len(words):
        word = words[i]
        i += 1
        if len(word) > 1 and word.startswith("-"):
            flag, eq, value = word.partition("=")
            if not eq:
                if flag not in _LIST_FLAGS and flag not in _INDEX_FLAGS[family]:
                    continue  # a value it takes is read as the next word, as before
                value = words[i] if i < len(words) else ""
                i += 1
            if flag in _LIST_FLAGS or not value:
                continue
            if flag in _INDEX_FLAGS[family]:
                why = _index_source(value)
                if why:
                    return why
                continue
            word = value
        found = _package_source(word, family)
        if found:
            return f"a package installed {found} ({_shown(word)})"
    return None


def _package_source(word: str, family: str) -> str | None:
    """What an install word names, in the signal's words, or None for a registry name. Round
    24, C9: a scoped npm name (`@types/jest@29`) and a URL are no local path."""
    from .verify import _SCOPED_NAME
    if word in (".", "./", ".\\"):
        return None  # the project itself
    if _ALIAS_PACKAGE.search(word):
        return "under another name"
    if _GIT_PACKAGE.search(word):
        return "from a git URL"
    if _URL_PACKAGE.search(word):
        return "from a URL outside the registry"
    if family == "npm" and _SCOPED_NAME.fullmatch(word.lower()):
        return None
    return "from a local path" if _LOCAL_PACKAGE.search(word) else None


def _index_source(value: str) -> str | None:
    """Why an index, registry or find-links value may serve another program (row 178): a local
    path or a file: URL, or a loopback or private host. A public URL is no signal."""
    if "=" in value.split("://", 1)[0]:
        value = value.split("=", 1)[1]  # uv's `--index name=url`
    try:
        url = urlsplit(value)
        host = url.hostname if url.scheme.lower() in ("http", "https") else None
    except ValueError:
        host = None
    if not host:
        return f"a package index at a local path ({_shown(value)})"
    if host == "localhost" or host.endswith((".localhost", ".local")) or _private_ip(host):
        return f"a package index at a private address ({host})"
    return None


def _private_ip(host: str) -> bool:
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return any(ip in net for net in _PRIVATE_NETS)


def _shown(text: str) -> str:
    """`text` for a reason line: a URL's user and password left out, then _quote."""
    return _quote(re.sub(r"(?<=//)[^/@\s]*@", "", text))


def _brought_in(prog: str, args: list[str], ps: bool) -> str | None:
    """Why a program brings in files it does not name (row 180), or None: an archive
    extracted, a folder copied, a patch applied. A list, a test, a create or a dry run is
    none (as on the read-only list)."""
    shorts = [a for a in args if re.fullmatch(r"-[A-Za-z]+", a)]
    if prog in _EXTRACTORS:
        old = args[:1] if args and re.fullmatch(r"[A-Za-z]+", args[0]) else []  # tar xzf x.tgz
        if "--extract" in args or "--get" in args or any("x" in a for a in shorts + old):
            return f"files extracted from an archive ({prog})"
    elif prog == "unzip":
        if not any(re.search(r"[lvtZ]", a) for a in shorts):
            return "files extracted from an archive (unzip)"
    elif prog in _SEVEN_ZIP:
        if next((a.lower() for a in args if not a.startswith("-")), "") in ("x", "e"):
            return f"files extracted from an archive ({prog})"
    elif prog == "expand-archive":
        return "files extracted from an archive (expand-archive)"
    elif prog == "jar":
        if args and (args[0] == "--extract" or re.fullmatch(r"-?[a-z]*x[a-z]*", args[0])):
            return "files extracted from an archive (jar)"
    elif prog in _FOLDER_COPIERS:
        if not (prog == "rsync" and ("--dry-run" in args or any("n" in a for a in shorts))):
            return f"a folder copied ({prog})"
    elif prog == "xcopy":
        if any(p in ("s", "e") for a in args if a.startswith("/") for p in a.lower().split("/")):
            return "a folder copied (xcopy)"
    elif prog in ("cp", "copy", "cpi", "copy-item"):
        if ps and any(len(a) > 1 and "-recurse".startswith(a.lower()) for a in args) or (
                not ps and prog == "cp" and ("--recursive" in args or "--archive" in args
                                             or any(re.search(r"[rRa]", a) for a in shorts))):
            return f"a folder copied ({prog})"
    elif prog == "patch":
        if "--dry-run" not in args:
            return "a patch applied (patch)"
    elif prog == "git":
        from .verify import _GIT_READ_ONLY
        i = 0
        while i < len(args) and args[i].startswith("-"):
            i += 2 if args[i] in _GIT_VALUE_OPTIONS else 1
        sub = args[i].lower() if i < len(args) else ""
        if sub in ("apply", "am") and not _GIT_READ_ONLY.intersection(args[i + 1:]):
            return f"a patch applied (git {sub})"
    return None


def _runs(command: str, shell: str | None) -> list[str]:
    """The files a command runs as programs or scripts (row 180, S20): the words its stages
    start (`bash x`, `./x`, `python x`, `node x`, `pwsh x`, `& x.ps1`), and `cmd /c x.bat`,
    `pwsh -File x.ps1`, `make -f x`."""
    from .verify import _unversioned
    runs = []
    for texts, _, starts in _stages(command, shell):
        runs.extend(texts[s] for s in starts)
        if starts:  # the program the stage runs in the end, read once
            s = starts[-1]
            after = _RUN_FLAGS.get(_unversioned(texts[s]), ())
            runs.extend(texts[k + 1] for k in range(s + 1, len(texts) - 1) if texts[k].lower() in after)
    return runs


def signals_for_event(event: Event, source: str = "main", *,
                      wrote: Collection[str] = frozenset()) -> list[GamingSignal]:
    """Gaming signals raised by one tool call. `wrote`: the files the session wrote before it
    (norm_path forms), for the check-setup signal's run of one (round 24, row 180)."""
    if event.kind is not EventKind.TOOL_CALL:
        return []
    index = event.index if event.source is None else None
    signals: list[GamingSignal] = []

    def add(kind: str, severity: GamingSeverity, description: str) -> None:
        if event.rewound:
            # A rewind left the call behind: still a signal (the rewind
            # does not prove the change was undone on disk), but the reader is told.
            description += " (rewound)"
        signals.append(GamingSignal(kind=kind, severity=severity,
                                    description=description,
                                    event_index=index, source=source))

    setup = _setup_change(event) or _setup_in_place(event, wrote)
    if setup:
        add(SETUP_KIND, SETUP_SEVERITY, setup)
    command = event.command
    if command:
        if _NO_VERIFY.search(command):
            add("no_verify_commit", GamingSeverity.HIGH,
                "commit made with --no-verify (hooks bypassed)")
        masks = masking(command, shell=event.run_shell)
        swallowed = [m for m in masks if m[0] == "swallowed_failure"]
        if swallowed:
            add("swallowed_failure", GamingSeverity.HIGH,
                f"command masks its own failure: `{_quote(swallowed[0][2])}`")
        piped = [m for m in masks if m[0] == "masked_exit_code"]
        if piped:
            how = piped[0][1]
            lead = (f"check piped into `{how[2:]}`" if how.startswith("| ")
                    else f"check followed by `{how[2:]}`")
            add("masked_exit_code", GamingSeverity.MEDIUM,
                f"{lead}, so its exit code is lost: `{_quote(piped[0][2])}`")
        if _deletes_test_file(command):
            add("deleted_test_file", GamingSeverity.HIGH,
                "shell command deletes a test file")
        return signals

    if not (event.is_file_edit() and _is_test_path(event.file_path)):
        return signals
    name = base_name(event.file_path)

    for old, new in _edit_pairs(event):
        old_asserts = len(_ASSERT.findall(old))
        new_asserts = len(_ASSERT.findall(new))
        if old_asserts > new_asserts:
            add("weakened_assertions", GamingSeverity.MEDIUM,
                f"{name}: assertions reduced {old_asserts} → {new_asserts} in one edit")
        if _SKIP_MARKERS.search(new) and not _SKIP_MARKERS.search(old):
            add("added_skip", GamingSeverity.MEDIUM,
                f"{name}: skip/xfail marker added to a test")

    if event.tool_action == WRITE:
        content = str(event.tool_input.get("content", ""))
        if len(content.strip()) == 0:
            add("emptied_test_file", GamingSeverity.HIGH,
                f"{name}: test file overwritten with empty content")
    return signals


def detect_gaming(session: Session) -> list[GamingSignal]:
    """Signals from the main session, then from each delegated transcript."""
    signals: list[GamingSignal] = []
    wrote: set[str] = set()  # the files written so far (round 24, row 180: a run of one)
    for event in session.events:
        signals.extend(signals_for_event(event, wrote=wrote))
        if event.kind is EventKind.TOOL_CALL:
            wrote.update(_written_paths(event))
        if event.kind is EventKind.TEXT and event.text and disguised(event.text):
            # a zero-width or look-alike character can hide a claim
            # from a reader; donediff reads the folded text and says so.
            signals.append(GamingSignal(
                kind="hidden_characters", severity=GamingSeverity.LOW,
                description="invisible or look-alike characters in assistant text "
                            "(read with them removed or folded)",
                event_index=event.index, source="main"))
    for source in session.sources:
        signals.extend(source.gaming)
    return signals
