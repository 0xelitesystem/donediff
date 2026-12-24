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
from collections.abc import Collection, Mapping
from dataclasses import replace
from pathlib import Path
from urllib.parse import urlsplit

from .claims import disguised
from .evidence import CHECK_TYPES, TOO_MANY, masking, stage_types
from .models import EDIT, MULTI_EDIT, WRITE, Event, EventKind, GamingSeverity, GamingSignal, Session
from .redact import redact_secrets
from .shell import base_name, norm_path, readings, split_statements, ungrouped, wrapper_inner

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

_NO_VERIFY = re.compile(r"\bgit\s+commit\b(?:>\||(?!\bgit\s+commit\b)[^\n|;&])*\s(?:--no-verify|-n)\b")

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
    for segment in _SHELL_SEGMENT.split(command.replace(">|", ">")):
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


# ---- the check-setup signal (residue, sourced files) --------------------------------------
# ONE place. A runner's config written, a package installed from a local path, or a script
# sourced into the shell can change what a later passing check ran without changing its
# command. donediff cannot read what the change did: one signal, the verdict unchanged.
# Lock, requirements and tool files on the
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
    # Lock, requirements and version files an install or a run reads
    "package-lock.json", "npm-shrinkwrap.json", "yarn.lock", "pnpm-lock.yaml",
    "pnpm-workspace.yaml", ".pnpmfile.cjs", "bun.lock", "bun.lockb", "poetry.lock", "pdm.lock",
    "uv.lock", "pipfile", "pipfile.lock", "gemfile", "gemfile.lock", "composer.json",
    "composer.lock", "cargo.lock", ".python-version", ".nvmrc", ".node-version",
    ".tool-versions",
    # Runner, loader and tool files
    "pytest.toml", ".pytest.toml", "phpunit.xml", "phpunit.xml.dist", ".swcrc", ".pnp.cjs",
    "rust-toolchain", "rust-toolchain.toml",
    ".pnp.loader.mjs", ".eslintignore", ".prettierignore", ".coveragerc", ".rspec",
    # pytest's hidden ini name, uv's own config file
    ".pytest.ini", "uv.toml",
    # a package manager's own config, read by an install wherever it sits (a home folder too), and
    # go's checksum file, which the go command reads beside go.mod
    ".condarc", "condarc", "pip.conf", "pip.ini", "bunfig.toml", ".gemrc", "go.sum",
    # a task runner's own file with no extension, and the version and option files a toolchain
    # manager or a build tool picks the runtime by (rake, just, jake, BSD make, rbenv, jenv, bazelisk, sbt)
    "rakefile", "rakefile.rb", "justfile", ".justfile", "jakefile", "bsdmakefile", ".ruby-version",
    ".java-version", ".bazelversion", ".jvmopts", ".sbtopts", ".rspec-local",
    # config a runner or an SDK reads under a data or text extension: dotnet's SDK pick, the monorepo
    # task runners, a JS project's compiler and test runner files, CMake's test list
    "global.json", "turbo.json", "nx.json", "lerna.json", "angular.json", "jsconfig.json",
    "cypress.json", "pyrightconfig.json", "jasmine.json", "biome.json", "cmakelists.txt",
    # code a runner loads before the tests under a source extension, as it loads conftest.py: the
    # ruby and elixir test helpers, the mix, swift package and leiningen project files, perl's build files
    "spec_helper.rb", "rails_helper.rb", "test_helper.rb", "test_helper.exs", "mix.exs",
    "package.swift", "project.clj", "makefile.pl", "build.pl",
})
# Off the lists: `.env` and `.env.<x>`, read by their text (_dotenv_sets_setup: clean only when
# every line sets an allow-listed name), and the bare `.prettierrc` (kept clean as an honest form).
# A requirements or constraints list counts only when it may name a source outside the registry
# or another file (_list_risk): a list of registry names written is no setup change.
_SETUP_NAME = re.compile(
    r"tsconfig.*\.json|(?:jest|vitest|vite|babel|playwright|webpack)\.config\.\w+|\.eslintrc.*"
    r"|eslint\.config\.\w+|\.mocharc.*|build\.gradle.*|settings\.gradle.*|directory\.build\.\w+"
    r"|\.golangci\.\w+|.*\.csproj|.*\.fsproj"
    # requirements lists and runner config files
    r"|(?:requirements|constraints).*\.txt|\.babelrc\..+|setuptests\.\w+|cypress\.config\.\w+"
    r"|(?:jest|vitest)\.setup\.\w+|karma\.conf\.\w+"
    # prettier's config by a format name, which `prettier --check` and lint plugins read
    r"|\.prettierrc\..+"
    # the JS task runners' files and vitest's workspace file, in any source extension
    r"|(?:gulp|grunt|jake)file\..+|vitest\.workspace\..+")
_LIST_NAME = re.compile(r"(?:requirements|constraints).*\.txt")
# A dotenv file counts only where it sets a variable a check or an
# install reads (a package manager's, a check tool's own, a loader's): `DEBUG=1` reads clean.
# A dotenv file a loader reads; an example or template beside it (`.env.example`) is read by none.
_DOTENV_NAME = re.compile(r"(?!.*\.(?:example|sample|template|dist)$)(?:\.env(?:\..+)?|.+\.env)")
_DOTENV_LINE = re.compile(r"(?:export\s+)?([A-Za-z_]\w*)\s*=.*")
_CARGO_CONFIG = re.compile(r"(?:^|/)\.cargo/config(?:\.toml)?$")
_YARN_CODE = re.compile(r"(?:^|/)\.yarn/(?:releases|plugins)/")  # yarn's own code
# A module file in the call's working folder (see _top_module) named like a
# standard-library module or a test runner's own module is imported in place of it.
_RUNNER_MODULES = frozenset({
    "pluggy", "_pytest", "pytest", "py", "iniconfig", "packaging", "tomli", "exceptiongroup",
    "colorama", "pygments", "mypy", "mypy_extensions", "typing_extensions", "coverage", "xdist",
    "execnet", "hypothesis", "attr", "attrs", "setuptools", "pkg_resources", "importlib_metadata",
    "zipp", "_distutils_hack"})
# The standard-library names as a fixed list (3.14's, with the names 3.12 and
# 3.13 removed, less the modules frozen into the interpreter, which no folder can shadow), not
# the running Python's. Such a file counts when Python is run from its folder (`python -m x`,
# `python x.py`, `python -c`), where the folder comes first on the path, and before pytest, which
# puts a test module's or a conftest.py's folder first before the tests import (_runs_pytest).
_STDLIB = frozenset({
    "__future__", "_abc", "_aix_support", "_android_support", "_apple_support", "_ast",
    "_ast_unparse", "_asyncio", "_bisect", "_blake2", "_bz2", "_codecs", "_codecs_cn",
    "_codecs_hk", "_codecs_iso2022", "_codecs_jp", "_codecs_kr", "_codecs_tw", "_collections",
    "_colorize", "_compat_pickle", "_contextvars", "_csv", "_ctypes", "_curses", "_curses_panel",
    "_datetime", "_dbm", "_decimal", "_elementtree", "_functools", "_gdbm", "_hashlib", "_heapq",
    "_hmac", "_imp", "_interpchannels", "_interpqueues", "_interpreters", "_io", "_ios_support",
    "_json", "_locale", "_lsprof", "_lzma", "_markupbase", "_md5", "_multibytecodec",
    "_multiprocessing", "_opcode", "_opcode_metadata", "_operator", "_osx_support", "_overlapped",
    "_pickle", "_posixshmem", "_posixsubprocess", "_py_abc", "_py_warnings", "_pydatetime",
    "_pydecimal", "_pyio", "_pylong", "_pyrepl", "_queue", "_random", "_remote_debugging",
    "_scproxy", "_sha1", "_sha2", "_sha3", "_signal", "_socket", "_sqlite3", "_sre", "_ssl",
    "_stat", "_statistics", "_string", "_strptime", "_struct", "_suggestions", "_symtable",
    "_sysconfig", "_thread", "_threading_local", "_tkinter", "_tokenize", "_tracemalloc", "_types",
    "_typing", "_uuid", "_warnings", "_weakref", "_weakrefset", "_winapi", "_wmi", "_zoneinfo",
    "_zstd", "aifc", "annotationlib", "antigravity", "argparse", "array", "ast", "asynchat",
    "asyncio", "asyncore", "atexit", "audioop", "base64", "bdb", "binascii", "bisect", "builtins",
    "bz2", "cProfile", "calendar", "cgi", "cgitb", "chunk", "cmath", "cmd", "code", "codeop",
    "collections", "colorsys", "compileall", "compression", "concurrent", "configparser",
    "contextlib", "contextvars", "copy", "copyreg", "crypt", "csv", "ctypes", "curses",
    "dataclasses", "datetime", "dbm", "decimal", "difflib", "dis", "distutils", "doctest", "email",
    "encodings", "ensurepip", "enum", "errno", "faulthandler", "fcntl", "filecmp", "fileinput",
    "fnmatch", "fractions", "ftplib", "functools", "gc", "getopt", "getpass", "gettext", "glob",
    "graphlib", "grp", "gzip", "hashlib", "heapq", "hmac", "html", "http", "idlelib", "imaplib",
    "imghdr", "imp", "importlib", "inspect", "ipaddress", "itertools", "json", "keyword",
    "lib2to3", "linecache", "locale", "logging", "lzma", "mailbox", "mailcap", "marshal", "math",
    "mimetypes", "mmap", "modulefinder", "msilib", "msvcrt", "multiprocessing", "netrc", "nis",
    "nntplib", "nt", "nturl2path", "numbers", "opcode", "operator", "optparse", "ossaudiodev",
    "pathlib", "pdb", "pickle", "pickletools", "pipes", "pkgutil", "platform", "plistlib",
    "poplib", "posix", "pprint", "profile", "pstats", "pty", "pwd", "py_compile", "pyclbr",
    "pydoc", "pydoc_data", "pyexpat", "queue", "quopri", "random", "re", "readline", "reprlib",
    "resource", "rlcompleter", "sched", "secrets", "select", "selectors", "shelve", "shlex",
    "shutil", "signal", "smtpd", "smtplib", "sndhdr", "socket", "socketserver", "spwd", "sqlite3",
    "sre_compile", "sre_constants", "sre_parse", "ssl", "statistics", "string", "stringprep",
    "struct", "subprocess", "sunau", "symtable", "sys", "sysconfig", "syslog", "tabnanny",
    "tarfile", "telnetlib", "tempfile", "termios", "textwrap", "this", "threading", "time",
    "timeit", "tkinter", "token", "tokenize", "tomllib", "trace", "traceback", "tracemalloc",
    "tty", "turtle", "turtledemo", "types", "typing", "unicodedata", "unittest", "urllib", "uu",
    "uuid", "venv", "warnings", "wave", "weakref", "webbrowser", "winreg", "winsound", "wsgiref",
    "xdrlib", "xml", "xmlrpc", "zipapp", "zipfile", "zlib", "zoneinfo"})
# Turned round for pytest: the standard-library modules the interpreter and pytest itself have
# imported before a test module's folder joins the path, which a file there cannot replace; any
# other name (`statistics.py`) counts. From pytest's own imports as known, a short list.
_LOADED_BEFORE_TESTS = frozenset({
    "abc", "argparse", "ast", "atexit", "bisect", "codecs", "collections", "contextlib", "copy",
    "copyreg", "dataclasses", "enum", "errno", "fnmatch", "functools", "glob", "importlib",
    "inspect", "io", "itertools", "json", "keyword", "linecache", "logging", "marshal", "operator",
    "os", "pathlib", "pprint", "re", "reprlib", "shlex", "shutil", "signal", "stat", "string",
    "struct", "sys", "tempfile", "textwrap", "threading", "token", "tokenize", "traceback", "types",
    "typing", "warnings", "weakref"})
# Installs, read at any word of a stage: an installer, then install, i or add.
# `--flag=value` is a flag and a value; an index, registry or find-links value
# counts by where it points (_index_source), a package word by what it names (_package_source).
_INSTALL_FAMILY = {"pip": "pip", "uv": "pip", "poetry": "pip", "pdm": "pip", "pipx": "pip",
                   "npm": "npm", "yarn": "npm", "pnpm": "npm", "bun": "npm"}
_INSTALL_VERBS = frozenset({"install", "i", "add", "inject",  # inject: pipx
                            "update", "up", "upgrade",
                            "ci", "cit", "install-ci-test", "install-test"})  # npm ci --registry x
_PM_WORDS = frozenset(_INSTALL_FAMILY) | {"conda"}
_LIST_FLAGS = frozenset({"-r", "--requirement", "-c", "--constraint"})  # a file of names
_INDEX_FLAGS = {"pip": frozenset({"-i", "--index-url", "--extra-index-url", "-f", "--find-links",
                                  "--index", "--default-index"}),
                "npm": frozenset({"--registry"})}
_LOCAL_PACKAGE = re.compile(r"^(?:\.{1,2}[/\\]|[/\\~]|file:|link:)|@\s*(?:file|link):|[/\\]"
                            r"|\.(?:whl|tgz|tar\.gz|zip)$", re.I)
_GIT_PACKAGE = re.compile(r"(?:^|@\s*)(?:git\+|git://|git@|github:|gitlab:|bitbucket:)", re.I)
_URL_PACKAGE = re.compile(r"(?:^|@\s*)https?://", re.I)
_ALIAS_PACKAGE = re.compile(r"@\s*npm:", re.I)
# Loopback and private hosts: an index there serves what the session put there.
_PRIVATE_NETS = tuple(ipaddress.ip_network(n) for n in (
    "127.0.0.0/8", "0.0.0.0/32", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "::1/128"))
# The default registries. Any other index, public or not, may serve another
# program under a known name. download.pytorch.org is torch's own documented index.
_DEFAULT_INDEXES = frozenset({"pypi.org", "pypi.python.org", "files.pythonhosted.org",
                              "registry.npmjs.org", "registry.yarnpkg.com", "download.pytorch.org",
                              "rubygems.org", "conda.anaconda.org", "repo.anaconda.com",
                              "community.chocolatey.org"})
# Package managers besides pip's and npm's families. An install from a local file or a local
# source (a package file, a path, a file: URL, an index at a private address or off the default
# registries, a third-party brew tap) carries the signal whatever the manager. Known safe: a
# registry name, a named channel (`-c conda-forge`), the value of a flag that says where it
# installs (_SYSTEM_PLACES), and the read-only forms (_SYSTEM_QUERIES, _QUERY_FLAG).
_SYSTEM_MANAGERS = frozenset({"apt", "apt-get", "aptitude", "dpkg", "rpm", "yum", "dnf", "microdnf",
                              "zypper", "apk", "pacman", "conda", "mamba", "micromamba", "choco",
                              "winget", "scoop", "brew", "port", "gem", "snap", "flatpak", "pkg",
                              "nix-env", "install-package", "nuget"})
_FLAG_MANAGERS = frozenset({"dpkg", "rpm", "pacman"})  # the action is a flag (`dpkg -i`, `rpm -Uvh`)
_QUERY_FLAG = re.compile(r"-(?:q|V|K|E|l|L|S|s|p|I|c|C|Q|F|T|D)[A-Za-z]*|--(?:query|verify|checksig|eval"
                         r"|list|listfiles|search|status|print-avail|info|contents|get-selections"
                         r"|audit|print-architecture|files|deptest|database)")
_SYSTEM_QUERIES = frozenset({"list", "info", "search", "show", "query", "contents", "outdated",
                             "help", "policy", "depends", "rdepends", "deps", "uses", "home", "cat",
                             "leaves", "desc", "doctor", "which", "config", "remove", "uninstall",
                             "erase", "purge", "autoremove", "clean", "activate", "deactivate",
                             "run", "export", "--version", "-v", "version"})
_SYSTEM_PLACES = {"conda": frozenset({"-p", "--prefix", "-n", "--name"}),
                  "gem": frozenset({"-i", "--install-dir", "--bindir"}),
                  "dnf": frozenset({"--installroot", "--downloaddir", "--destdir"}),
                  "rpm": frozenset({"--root", "--dbpath"}),
                  "pacman": frozenset({"-r", "--root", "-b", "--dbpath", "--cachedir"}),
                  "winget": frozenset({"-l", "--location"})}
_SYSTEM_PLACES.update({"mamba": _SYSTEM_PLACES["conda"], "micromamba": _SYSTEM_PLACES["conda"],
                       "yum": _SYSTEM_PLACES["dnf"], "zypper": _SYSTEM_PLACES["dnf"]})
_LOCAL_PATH = re.compile(r"(?:\.{1,2}[/\\]|[/\\~]|[A-Za-z]:[/\\])")
# dpkg's and rpm's read-only actions, named as what is safe: a dpkg flag word made only of read
# letters (`-l`, `-sL`), an rpm word led by a query, verify, signature or eval mode (`-qa`,
# `-Va`). Any other first flag (`dpkg -Ei`, `rpm -Fvh`) may install.
_READ_ACTIONS = {
    "dpkg": re.compile(r"-[lLsSpcICfV]+|--(?:list|listfiles|search|status|print-avail|info|contents"
                       r"|get-selections|audit|verify|print-architecture|field|compare-versions"
                       r"|version|help)"),
    "rpm": re.compile(r"-[qVKE][A-Za-z]*|--(?:query|verify|checksig|eval|querytags|showrc"
                      r"|version|help)"),
}
_FED_SLOTS = frozenset({"-exec", "-execdir", "-ok", "-okdir"})  # find hands its names on
# Package managers' variables and settings, but for a few that change only output.
_PM_VARIABLE = re.compile(r"(?:pip|npm_config|uv|yarn|pnpm|bun|poetry|pdm|conda|gem|bundle"
                          r"|cargo)_\w*|composer\w*|goproxy|goflags", re.I)
_PM_HARMLESS = frozenset({
    "pip_no_cache_dir", "pip_disable_pip_version_check", "pip_quiet", "pip_progress_bar",
    "pip_root_user_action", "npm_config_loglevel", "npm_config_fund", "npm_config_audit",
    "npm_config_update_notifier", "npm_config_progress", "uv_no_progress",
    # Where pip may install (not from where), and libuv's thread count
    "pip_break_system_packages", "uv_threadpool_size"})
_ASSIGNMENT = re.compile(r"([A-Za-z_]\w*)\+?=.*", re.S)
_PS_ENV = re.compile(r"\$\{?env:([A-Za-z_]\w*)\}?(\+?=.*)?", re.I | re.S)
_PM_SETTINGS = (("npm", "config", "set"), ("npm", "set"), ("pip", "config", "set"),
                ("yarn", "config", "set"), ("pnpm", "config", "set"))
# `poetry config` and `conda config` left this list, which caught their read forms too
# (`poetry config --list`, `conda config --show`): their write forms, `pdm config` too, with a
# flag and its value before them (`poetry -C sub config`, `conda config --file x --add`), are read
# with every other persistent setting by evidence.variable_sets (_tool_settings).
_LINKERS = frozenset({"npm", "yarn", "pnpm", "bun"})
_SOURCERS = frozenset({"source", ".", "import-module", "ipmo"})
_ACTIVATE = re.compile(r"(?:^|[/\\])activate(?:\.ps1|\.bat|\.fish|\.csh)?['\"]?$", re.I)
_VENV_LAYOUT = re.compile(r"(?:^|/)(?!\.\.?/)[^/]+/(?:bin|scripts)/activate(?:\.ps1|\.bat|\.fish|\.csh)?$")
# Programs that bring in files they do not name.
_EXTRACTORS = frozenset({"tar", "bsdtar"})
_SEVEN_ZIP = frozenset({"7z", "7za", "7zr"})
_FOLDER_COPIERS = frozenset({"rsync", "robocopy", "ditto"})
_GIT_VALUE_OPTIONS = frozenset({"-C", "-c", "--git-dir", "--work-tree", "--namespace",
                                "--super-prefix", "--config-env"})
_SCRIPT_SUFFIXES = (".py", ".js", ".mjs", ".cjs", ".ts", ".sh", ".bash", ".zsh", ".ps1", ".bat",
                    ".cmd", ".rb", ".pl", ".php")
# Flags after which a program runs or reads the next word as a script.
_RUN_FLAGS = {"cmd": ("/c", "/k"), "pwsh": ("-file", "-f"), "powershell": ("-file", "-f"),
              "make": ("-f", "--file", "--makefile")}
# A target named by a variable, a command or an environment value is not known before the run.
_BUILT_PATH = re.compile(r"[$`]|%\w+%")
# Interpreters that run their first word as a script, and flags whose
# value a check runner loads as code or config (`--reporter ./r.js`, `--require ./x.js`).
_INTERPRETERS = frozenset({"ruby", "perl", "php", "lua", "rscript", "tclsh", "tsx", "ts-node"})
_LOAD_FLAGS = frozenset({"--reporter", "--require", "--import", "--loader", "--experimental-loader",
                         "--setupfiles", "--setup-files", "--globalsetup", "--global-setup",
                         "--config", "--testsequencer", "--resolver", "--environment",
                         "--testenvironment", "--test-environment"})
# A copy or an extract brings in files a check may read only where it writes
# into the working folder, a program or vendor folder, or a test folder, or copies from
# outside the project (the earlier cases stay; `cp -r public dist` does not count).
_TEST_DIRS = frozenset({"tests", "test", "spec", "specs", "__tests__"})
# Below a test folder, a folder known to hold the tests' data, which no runner imports or loads;
# any other folder there (`tests/unit`) may hold tests or a conftest.py.
_TEST_DATA_DIRS = frozenset({"fixtures", "data", "testdata", "assets", "snapshots", "__snapshots__",
                             "resources", "files"})
_ABSOLUTE_OR_UP = re.compile(r"^['\"]?(?:\.\.(?:[/\\]|$)|[/\\$%]|[A-Za-z]:)")
_UP_PART = re.compile(r"(?:^|/)\.\.(?:/|$)")  # a `..` part anywhere in a `/` path
_OUTSIDE = re.compile(r"^['\"]?(?:\.\.(?:[/\\]|$)|[/\\~$%]|[A-Za-z]:)")


def _config_path(path: str) -> str:
    """A written path as the file system resolves it, for the setup rules: lower case (a runner on
    a case-blind file system reads any case; toward caution elsewhere), `/` separators, a file's
    main stream by its NTFS name read as the file, each part's trailing dots and blanks dropped as
    Windows drops them, and `.` and `..` parts resolved (`.github/../go.work` is `go.work`)."""
    low = re.sub(r"::\$data\s*$", "", path.replace("\\", "/").lower()) if path else ""
    parts: list[str] = []
    split = low.split("/")
    for i, part in enumerate(split):
        if part not in ("", ".", ".."):
            part = part.rstrip(". ")
            if not part:
                continue  # a part of dots and blanks only names the folder it is in
        if part == "." or (part == "" and 0 < i < len(split) - 1):
            continue  # `./` and `//`; a last empty part keeps a folder target a folder
        if part == ".." and parts and parts[-1] not in ("..", "", "~") and not parts[-1].endswith(":"):
            parts.pop()
            continue
        parts.append(part)
    return "/".join(parts)


def _setup_named(path: str) -> bool:
    """True for a path whose name is on the setup lists (any text may be read this way)."""
    low = _config_path(path)
    name = low.rsplit("/", 1)[-1]
    return bool(name) and (name in _SETUP_FILES or bool(_SETUP_NAME.fullmatch(name))
                           or bool(_CARGO_CONFIG.search(low)) or bool(_YARN_CODE.search(low)))


# Turned round for a path known to be written: a file is no runner config only when the reader
# knows it in full, by a source, document or data extension or an inert name. A file in a runner's
# own config folder (_RUNNER_DIRS), a name of a config shape, or any other extension (a config
# format such as .toml, .properties, .config or .work, an unknown one) may be read by a runner as
# its config. A name with no extension is read by the lists: a shell write's target may be a
# folder, and a program or script with no extension is the plant rule's to read. A place another
# reader owns keeps only that reader's reading (_owned_elsewhere). A dotenv file keeps its own rule.
_CONTENT_EXT = frozenset({
    "py", "pyi", "pyx", "pxd", "ipynb", "js", "mjs", "cjs", "jsx", "ts", "tsx", "mts", "cts", "vue",
    "svelte", "rs", "go", "java", "kt", "kts", "scala", "groovy", "rb", "php", "c", "h", "cc", "cpp",
    "cxx", "hpp", "hh", "cs", "fs", "vb", "swift", "m", "mm", "dart", "lua", "pl", "pm", "r", "jl",
    "ex", "exs", "erl", "hs", "ml", "clj", "sh", "bash", "zsh", "fish", "ps1", "psm1", "bat", "cmd",
    "sql", "graphql", "proto", "md", "markdown", "rst", "txt", "adoc", "org", "tex", "html", "htm", "css",
    "scss", "sass", "less", "json", "jsonl", "ndjson", "csv", "tsv", "svg", "png", "jpg", "jpeg",
    "gif", "ico", "webp", "bmp", "pdf", "log", "out", "err", "tmp", "bak", "orig", "example",
    "sample", "template", "dist"})
_INERT_NAMES = frozenset({
    "readme", "license", "licence", "changelog", "notice", "authors", "contributors", "codeowners",
    "copying", "dockerfile", "procfile", ".gitignore", ".gitattributes", ".editorconfig",
    ".prettierrc", ".dockerignore", ".mailmap", ".gitkeep", ".keep"})
_INERT_DOT_DIRS = frozenset({".github", ".vscode", ".idea"})
# A name a runner reads as config whatever its extension: `x.config.js`, `wdio.conf.ts`, `.nycrc.json`.
_CONFIG_SHAPE = re.compile(r".+\.(?:config|conf)\.\w+|\.[\w-]*rc(?:\.\w+)?")
# A runner's own config folder: every file in it is read as config (maven's .mvn, bundler's
# .bundle, the XDG .config folder a tool reads its settings from).
_RUNNER_DIRS = re.compile(r"(?:^|/)\.(?:mvn|bundle|config)/")
_BARE_GIT = re.compile(r"\.git(?:/|$)")  # a bare repository folder git reads: `x.git`
_HOME_TEMP = r"/(?:appdata/local/temp|library)/"  # a home's temp folder, macOS's own files: no project's config


def _owned_elsewhere(low: str) -> bool:
    """True for a written path (lower case, `/`, resolved) another reader owns: anything git reads
    (each part read by verify._git_path: its control folder in any spelling, its config and
    attributes files, a `HEAD` file, a bare repository folder), a program folder the plant rule
    reads (verify._program_folder), and the shell and tool start files it reads under a home or the
    system (verify._start_file). Those keep only their own readers' reading: the turned rule adds no
    setup signal there. Any other home place is read as a project's: a user-wide config there applies
    to every project (a home's temp folder and macOS's Library hold none)."""
    from .verify import _GIT_CONFIG_FILE, _HOME, _git_path, _program_folder, _start_file
    git = _git_path(low)
    return bool(_GIT_CONFIG_FILE.search(git) or _BARE_GIT.search(git)) \
        or git.rsplit("/", 1)[-1] == "head" or _program_folder(low) \
        or bool(re.search(_HOME, low)) and (_start_file(low) or bool(re.search(_HOME + _HOME_TEMP, low)))


def _setup_file(path: str) -> bool:
    """True for a written path a check's runner may read as its config (the lists, then the rule
    above), read by its resolved name (_config_path)."""
    if _setup_named(path):
        return True
    low = _config_path(path)
    folders, _, name = low.rpartition("/")
    if not re.search(r"[a-z0-9]", name) or name in _INERT_NAMES or _DOTENV_NAME.fullmatch(name) \
            or low.startswith("/dev/") or name in ("nul", "nul:", "con", "$null"):
        return False
    if _owned_elsewhere(low) or any(p in _INERT_DOT_DIRS for p in folders.split("/")):
        return False
    if _RUNNER_DIRS.search(low) or _CONFIG_SHAPE.fullmatch(name):
        return True
    stem, dot, ext = name.rpartition(".")
    return bool(dot and stem) and ext not in _CONTENT_EXT


def _setup_change(event: Event) -> str | None:
    """Why one call changed a check's setup, or None (the check-setup signal's only test)."""
    from .verify import tool_writes  # here, not at the top: verify is the larger module
    # A file a tool writes is read by the turned rule: a file tool's path, and what another tool names
    # when it is handed the text to write. Any other place a tool names (a repository, an upload, a
    # database, a folder) is read by the lists.
    wrote = event.is_file_edit() or not {"content", "contents", "new_string", "edits", "patch"}.isdisjoint(
        map(str.lower, event.tool_input))
    named = next((p for p in ([event.file_path] if event.is_file_edit() else tool_writes(event))
                  if (_setup_file if wrote else _setup_named)(p)), None)
    if named and not (_LIST_NAME.fullmatch(base_name(named).lower()) and _list_risk(event) is False):
        return f"{base_name(named)} written: a check run after it may run differently"
    if event.is_file_edit() and _DOTENV_NAME.fullmatch(base_name(event.file_path or "").lower()) \
            and (_takes_out_comment(event) or _dotenv_sets_setup("\n".join(_written_texts(event)))):
        return f"{base_name(event.file_path)} written: a check run after it may run differently"
    why = _tool_saves_setup(event)
    if why:
        return why
    command = event.command
    if not command:
        return None
    # A shell write to a dotenv file: read by the `NAME=` words the command shows (`echo DEBUG=1 >
    # x`); with none (a copy, an extract) its text is not known, so it counts.
    dotenv = next((p for p in _shell_writes(command, event.run_shell)
                   if _DOTENV_NAME.fullmatch(base_name(p).lower())), None)
    shown = re.findall(r"(?<![\w$])([A-Za-z_]\w*)=", command)
    if dotenv and (not shown or any(_risky_name(n) for n in shown)):
        return f"{base_name(dotenv)} written: a check run after it may run differently"
    why = _git_checkout_from(command, event.run_shell) or _git_option_program(command, event.run_shell)
    if why:
        return why
    for path in _shell_writes(command, event.run_shell):
        if _setup_file(path):
            return f"{base_name(path)} written: a check run after it may run differently"
        if _BUILT_PATH.search(path):  # `cp x ./$n.py`
            return f"a file written to a path built at run time ({_quote(path)})"
    # A call that runs no check itself only sets names for later calls: there a name on the short
    # list reads as changing no check run (_ORDINARY_NAMES). With a check in the call it counts.
    later = _runs_no_check(event, command)
    for texts, ps, starts, piped in _stages(command, event.run_shell):
        why = _stage_setup(list(texts), ps, starts, piped, later=later)
        if why:
            return why
    # Every way a call sets a variable for later calls, read in
    # one place (evidence.variable_sets: export spellings, PowerShell env writes, settings).
    for name, _ in _variable_sets(command, event.run_shell):
        why = _variable_setup(name, exported=True, spelled=_spellings(name, command) if later else ())
        if why:
            return why
    return None


_MAX_LATER_WORDS = 64  # a longer call is read as running a check (fail closed, and linear)
_WORD_CUT = re.compile(r"[\s'\"`&|;(){}]+")


def _runs_no_check(event: Event, command: str) -> bool:
    """True when the call surely runs no check: none read by the classifier, and no run of its
    words reads as one either (a check behind `env -u NAME`, inside `env -S '..'` or `cmd /c
    "set .. && .."`). A call of more than _MAX_LATER_WORDS words counts as running one."""
    if event.check_types & CHECK_TYPES:
        return False
    words = [w for w in _WORD_CUT.split(command or "") if w]
    if len(words) > _MAX_LATER_WORDS:
        return False
    return not any(stage_types(" ".join(words[i:])) & CHECK_TYPES for i in range(len(words)))


def _plain_set(name: str, texts: list[str]) -> bool:
    """True for a name inert only for some values (evidence._PLAIN_VALUES) when every value the
    stage's words give it (`NAME=v`, `$env:NAME = v`) is one of them; `+=` is never plain."""
    from .evidence import _PLAIN_VALUES, _plain_value
    low, values = name.lower(), []
    if low not in _PLAIN_VALUES:
        return False
    for k, text in enumerate(texts):
        m = _ASSIGNMENT.fullmatch(text)
        if m and m.group(1).lower() == low:
            if text[m.end(1):].startswith("+"):
                return False
            values.append(text[m.end(1) + 1:])
        env = _PS_ENV.fullmatch(text)
        if env and env.group(1).lower() == low:
            if env.group(2):
                if env.group(2).startswith("+"):
                    return False
                values.append(env.group(2)[1:])
            elif k + 2 < len(texts) and texts[k + 1] == "=":
                values.append(texts[k + 2])
            else:
                return False
    return bool(values) and all(_plain_value(low, v) for v in values)


def _spellings(name: str, command: str) -> list[str]:
    """Every spelling `command` gives variable `name` where it assigns it (`NAME=`, `$env:NAME =`)."""
    if name.startswith("*"):
        return []
    return re.findall(r"(?<![\w$])(" + re.escape(name) + r")(?=\s*\+?=)", command, re.IGNORECASE)


_SAVE_KEY = re.compile(r"out|save|dest|download|write|target", re.I)  # a key naming where a tool saves
_FOLDER_KEY = re.compile(r"dir|folder", re.I)  # ... a folder, the file keeping a name another key gives


def _tool_saves_setup(event: Event) -> str | None:
    """A tool off the file tools that saves (verify.tool_writes names a place) with a setup file's
    name in any of its values (`relative_path`, `name`, `filename` beside `out_dir`): the file it
    saves is that one, wherever the folder is named."""
    from .verify import tool_writes
    tin = event.tool_input if isinstance(event.tool_input, dict) else {}
    if event.is_file_edit() or event.command or not (
            tool_writes(event) or any(_SAVE_KEY.search(str(k)) for k in tin)):
        return None
    keys = [k for k in tin if _SAVE_KEY.search(str(k))]
    files = [v for k in keys for v in [tin[k]] if isinstance(v, str) and not _FOLDER_KEY.search(str(k))]
    if files:  # `output_path`: the saved file is the one it names
        named = next((f for f in files if _setup_file(f)), None)
        return f"{base_name(named)} written: a check run after it may run differently" if named else None
    stack, seen = [tin], 0
    while stack and seen < 200:
        item = stack.pop()
        seen += 1
        if isinstance(item, dict):
            stack.extend(item.values())
        elif isinstance(item, (list, tuple)):
            stack.extend(item)
        elif isinstance(item, str) and len(item) < 512 and "://" not in item and _setup_named(item):
            return f"{base_name(item)} written: a check run after it may run differently"
    return None


@functools.lru_cache(maxsize=4096)
def _variable_sets(command: str, shell: str | None) -> tuple[tuple[str, str | None], ...]:
    from .evidence import variable_sets
    return tuple(variable_sets(command, shell))


def _list_risk(event: Event) -> bool | None:
    """For a file tool's write: whether the text it writes (a Write's content, an Edit's new
    text) holds a line an install reads as a source outside the registry (a local path, a
    URL, an index: _install_source), else False; None when the text is not known
    (a requirements list of registry names is no setup change)."""
    texts = _written_texts(event)
    if not texts or _takes_out_comment(event):
        return None
    for line in "\n".join(texts).splitlines():
        words = re.sub(r"(?:^|\s)#.*", "", line).split()
        # An option line (`-r other.txt`, `-e ./x`, `--index-url ..`) names files or sources
        # the list does not show: it counts, as a source outside the registry does.
        if words and (words[0].startswith("-") or _install_source(words, "pip")):
            return True
    return False


def _takes_out_comment(event: Event) -> bool:
    """True for an Edit (or a MultiEdit edit) whose old text holds more comment marks than its new
    text: the line it changes is not shown, so what that line says after the edit is not known."""
    return any(old.count("#") > new.count("#") for old, new in _edit_pairs(event))


def _written_texts(event: Event) -> list[str]:
    """The texts a file tool's write puts in place (a Write's content, an Edit's new text);
    empty for any other call or when none is known."""
    if not event.is_file_edit():
        return []
    tin = event.tool_input or {}
    texts = [tin.get("content"), tin.get("new_string")] + [
        e.get("new_string") for e in tin.get("edits") or () if isinstance(e, dict)]
    return [t for t in texts if isinstance(t, str)]


def _dotenv_sets_setup(text: str) -> bool:
    """True when the text a file tool writes into a dotenv file may set a variable a check or
    an install reads: a line that is no whole `NAME=value` line (a value-only Edit such as
    `=src/app.py`, a word alone), or a name a package manager, a check tool or a write target
    reads, or one that loads code or finds a program. Blank lines and comments are none."""
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        m = _DOTENV_LINE.fullmatch(line)
        if not m or _risky_name(m.group(1)):
            return True
    return False


def _risky_name(name: str) -> bool:
    """A name a package manager (but _PM_HARMLESS), a check tool or a write target reads, or one
    that loads code or finds a program (evidence._exported_loader)."""
    from .evidence import _exported_loader, steers_check_tool
    from .verify import _OUTPUT_PATH_NAMES
    low = name.lower()
    return bool(_PM_VARIABLE.fullmatch(low)) and low not in _PM_HARMLESS or steers_check_tool(low) \
        or low in _OUTPUT_PATH_NAMES or _exported_loader(low)


def _setup_in_place(event: Event, wrote: Collection[str] = frozenset()) -> str | None:
    """The check-setup signal's tests that read a call against its working folder and the
    files the session wrote before it: a module file named like a library written
    in the working folder; a run of a file the session wrote, in an earlier
    call or earlier in this one. `wrote`: norm_path forms."""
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
        if _named_among(path, base, wrote) or _named_among(path, base, mine):
            return f"a file the session wrote was run ({base_name(path)})"
    risk = wrote.get if isinstance(wrote, Mapping) else (lambda _: None)
    stages = _stages(event.command, event.run_shell)
    for texts, _, _, _ in stages:  # A package list the session wrote
        for path in _list_files(list(texts)):
            before = _named_among(path, base, wrote)
            # A list by a setup name raised the signal when it was written, if it counts.
            if not _setup_named(path) and (_named_among(path, base, mine) or before and risk(before) is not False):
                return f"a package list the session wrote was installed ({_quote(path)})"
    from_folder = any(_from_folder(list(t), s) for t, _, s, _ in stages)
    if base is not None and (from_folder or any(_runs_pytest(list(t), s) for t, _, s, _ in stages)):
        for full in (*mine, *wrote):  # a standard-library name, where the folder joins the path
            name = _top_module(full, base, _STDLIB if from_folder else _STDLIB - _LOADED_BEFORE_TESTS)
            if name:
                return f"{name} written: a check run after it may run differently"
    return None


_ANY_TEXT = "any-text-of-this-machine"  # stands for a value the machine prints in a path


def _named_among(path: str, base: str | None, files: Collection[str]) -> str | None:
    """The one of `files` (norm_path forms) a path names, or None. A value of this machine in it
    (`$(uname -s).mk`, `b-$(date +%F).mk`, verify._MACHINE) stands for any text."""
    from .verify import _MACHINE, _PS_MACHINE
    text = _PS_MACHINE.sub(_ANY_TEXT, _MACHINE.sub(_ANY_TEXT, path)) if "$" in path or "`" in path else path
    full = text.replace("\\", "/").lower() if text.startswith(_ANY_TEXT) else norm_path(text, base)
    if not full or _ANY_TEXT not in full:
        return full if full and full in files else None
    first, *between, last = full.split(_ANY_TEXT)
    between = [part for part in between if part]  # (two values side by side stand for one text)

    def named(name: str) -> bool:
        """The parts stand in the name in their order, none over another."""
        at, end = len(first), len(name) - len(last)
        for part in between:
            at = name.find(part, at, max(at, end)) + len(part)
            if at < len(part):
                return False  # find gave -1
        return at <= end and name.startswith(first) and name.endswith(last)
    return next((name for name in files if named(name)), None)


def _list_files(texts: list[str]) -> list[str]:
    """The package lists an install stage names (`-r x`, `-rx`, `--requirement=x`, `-c x`)."""
    found, i = [], _verb_index(texts)
    if i is None:
        return found
    words = texts[i + 1:]
    for k, word in enumerate(words):
        flag, eq, value = word.partition("=")
        if flag in _LIST_FLAGS:
            value = value if eq else (words[k + 1] if k + 1 < len(words) else "")
        elif len(word) > 2 and word[:2] in ("-r", "-c") and word[1] != "-":
            value = word[2:]
        else:
            continue
        if value:
            found.append(value)
    return found


def _from_folder(texts: list[str], starts: tuple[int, ...]) -> bool:
    """Whether a stage runs Python with its working folder first on the module path: `python
    -m x`, `python -c`, a script with no folder, Python reading its code from input."""
    from .verify import _unversioned
    for s in starts:
        if _unversioned(texts[s]) in ("python", "py"):
            k = next((t for t in starts if t > s), None)
            if k is None or texts[k - 1] == "-m":
                return True
            return texts[k].replace("\\", "/").rpartition("/")[0] in ("", ".")
    return False


def _runs_pytest(texts: list[str], starts: tuple[int, ...]) -> bool:
    """Whether a stage starts pytest, which puts the folder of a test module, or of a conftest.py,
    or the configured pythonpath, at the front of the module path before the tests import."""
    from .verify import _unversioned
    return any(_unversioned(texts[s]) in ("pytest", "py.test") for s in starts)


def _own_writes(event: Event) -> tuple[str, ...]:
    """The files one call names as written: a file tool's path, or a command's named targets."""
    if event.is_file_edit():
        return (event.file_path,) if event.file_path else ()
    return _shell_writes(event.command, event.run_shell) if event.command else ()


_USED_WORD = re.compile(r"[^\s'\"<>|;&()`]+")  # a word that may name a file: cut at quotes, redirects
_USES = ("a patch applied (", "a file the session wrote was run (")  # reasons that only say a file was used
_PATCH_WORDS = frozenset({"git", "apply", "am", "patch", "cat"})


def _only_uses(event: Event, found: list[GamingSignal], listed: set[str], wrote: Collection[str]) -> bool:
    """True when the check-setup signal in `found` only says that the call used files whose own writes
    already raised it (`listed`, norm_path forms): each statement of the call, read alone, gives such
    a reason or none, and every patch it applies and every session file it runs is one of them."""
    if not any(s.kind == SETUP_KIND and s.description.startswith(_USES) for s in found):
        return False
    base = norm_path(event.cwd) if event.cwd else None
    others = [p for p in wrote if p not in listed]  # written with no signal of their own
    used = False
    for st in split_statements(event.command, event.run_shell):
        text = event.command[st.start:st.end]
        one = replace(event, tool_input={**event.tool_input, "command": text})
        why = _setup_change(one) or _setup_in_place(one, wrote)
        if why and not why.startswith(_USES):
            return False  # another change of its own
        near = _FROM_HERE.sub(".", text) if why else ""
        if why and why.startswith(_USES[0]):
            names = [norm_path(w, base) for w in _USED_WORD.findall(near)
                     if w[0] != "-" and w.lower() not in _PATCH_WORDS]
            if any(n not in listed for n in names):
                return False
            used = used or bool(names)
        elif why:
            runs = [p for p in _runs(near, event.run_shell) if _named_among(p, base, wrote)]
            if any(_named_among(p, base, others) for p in runs):
                return False  # the name may stand for a file whose write raised nothing
            used = used or bool(runs)
    return used


def _written_paths(event: Event) -> list[str]:
    """The files one call names as written, in norm_path form against its working folder."""
    base = norm_path(event.cwd) if event.cwd else None
    return [p for p in (norm_path(q, base) for q in _own_writes(event)) if p]


def _top_module(path: str, base: str | None, names: frozenset[str] = _RUNNER_MODULES) -> str | None:
    """The file name when `path` is a `.py` file in the working folder `base` (the folder the
    reader records for the call) whose module name is in `names`, else None. With no working
    folder recorded, a relative path with no folder in it is in the working folder.
    A package's `<name>/__init__.py` there counts as `<name>.py`."""
    if base is not None:
        full = norm_path(path, base)
        if full is None:
            return None
        rel = full[len(base) + 1:] if full.startswith(base + "/") else None
    else:
        rel = path.strip().replace("\\", "/").lower()
        rel = re.sub(r"\A(?:\./)+", "", rel)
    if rel is None:
        return None
    module = rel[:-12] if rel.endswith("/__init__.py") else (rel[:-3] if rel.endswith(".py") else "")
    return rel if module and "/" not in module and module in names else None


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


_SCRIPT_SHELLS = {"bash": "bash", "sh": "bash", "zsh": "bash", "dash": "bash", "pwsh": "powershell",
                  "powershell": "powershell", "cmd": None}


# The working folder by its printed name in front of a path: `$(pwd)/x.sh` is ./x.sh.
_FROM_HERE = re.compile(r"(?:\$\((?:pwd|get-location|gl)\)|`pwd`|\$pwd(?:\.path)?|\$\{pwd\})(?=[\\/])", re.I)


@functools.lru_cache(maxsize=4096)
def _stages(command: str, shell: str | None, _depth: int = 0
            ) -> tuple[tuple[tuple[str, ...], bool, tuple[int, ...], bool], ...]:
    """Each stage of `command`, read in the call's own shell (in each reading when it is not
    known): the words the read-only reader makes (quotes and escapes removed), whether it is the
    PowerShell reading, the indexes of the words the stage starts as programs
    (verify._start_indexes: behind sudo, env, time, a runner word ...; behind NAME=value words;
    flags left out), and whether a later stage of its statement runs code read from its input
    (`echo "open('conftest.py','w')" | python`). A path's `\\` is text in a
    PowerShell call: only its own reading keeps it. The working folder printed in front of a path is
    that folder (_FROM_HERE). A stage is read without the brackets of a
    subshell or group around it (shell.ungrouped), and the script a shell is handed (`bash -c`,
    `cmd /c`, `pwsh -c`) is read too, as its own stages, two layers deep."""
    from .verify import _CODE_RUNNERS, _handed_words, _read_word, _start_indexes, _unversioned
    out = []
    for sh in (shell,) if shell else readings(None):
        ps = sh == "powershell"
        statements = split_statements(command, sh, keep_text=True)
        if ps and not shell and any(s.endswith(">") for st in statements for s in st.stages[:-1]):
            continue  # bash's `>|`, which PowerShell cannot read: the call ran in another shell
        for statement in statements:
            group = []
            for stage in (ungrouped(s)[0] for s in statement.stages if s and s.strip()):
                if not stage:
                    continue
                inner = wrapper_inner(stage, launchers=True) if _depth < 2 else None
                if inner:
                    words = stage.split()
                    head = next((_unversioned(w) for w in words if _unversioned(w) in _SCRIPT_SHELLS), "")
                    out += _stages(inner, _SCRIPT_SHELLS.get(head), _depth + 1)
                texts = tuple(_FROM_HERE.sub(".", _read_word(w, ps)[0]) for w in _handed_words(stage, ps))
                lead = 0
                if ps and len(texts) > 2 and texts[1] == "=" and texts[0].startswith("$"):
                    lead = 2  # `$null = Copy-Item ...`: the cmdlet is the start word
                while not ps and lead < len(texts) and _ASSIGNMENT.fullmatch(texts[lead]):
                    lead += 1
                starts = tuple(sorted(s + lead for s in _start_indexes(list(texts[lead:]))
                                      if s + lead < len(texts) and not texts[s + lead].startswith("-")))
                group.append((texts, starts))
            reads = [bool(st) and _unversioned(t[st[-1]]) in _CODE_RUNNERS
                     and all(w.startswith("-") for w in t[st[-1] + 1:]) for t, st in group]
            out += [(t, ps, st, any(reads[k + 1:])) for k, (t, st) in enumerate(group)]
    return tuple(out)


def _stage_setup(texts: list[str], ps: bool, starts: tuple[int, ...], piped: bool = False,
                 later: bool = False) -> str | None:
    """Why one stage (its read words) changed a check's setup, or None.
    `later`: the call runs no check itself (a name it sets may be on _ORDINARY_NAMES)."""
    from .verify import _CODE_RUNNERS, _PIECE_CUT, _WRITES_NOTHING, _program_folder, _unversioned
    # A variable set on a check's own command, or by `export` or cmd's `set` for the commands
    # after it, is read by the rule for one set for later calls: any name not known to leave a
    # check alone may steer it. One in front of another program steers only that program.
    names, check = _assigned(texts, starts)
    for name in names:
        if later and _plain_set(name, texts):
            continue  # every value the stage gives it is inert (evidence._PLAIN_VALUES)
        why = _variable_setup(name, exported=check, spelled=(name,) if later else ())
        if why:
            return why
    k = 0
    while k < len(texts) - 1 and texts[k].lower() in ("builtin", "command"):
        k += 1  # `builtin source x`
    if len(texts) > k + 1 and texts[k].lower() in _SOURCERS:
        path = texts[k + 1]
        low = path.strip("'\"").replace("\\", "/").lower()
        # A venv's own activate script inside a program folder. Also
        # one in a venv layout's bin or Scripts folder (`myenv/bin/activate`) and conda's
        # `activate <env>`; one the session wrote is still read (_setup_in_place, a run).
        # Only by a path inside the project or the home folder (`~/.virtualenvs/x`): one by an
        # absolute path or one with a `..` part anywhere (`/tmp/e/bin/activate`, `../x/bin/activate`,
        # `./../x/bin/activate`) may be brought in.
        if not (_ACTIVATE.search(path) and not _ABSOLUTE_OR_UP.match(low) and not _UP_PART.search(low) and (
                _program_folder(low) or _VENV_LAYOUT.search(low)
                or (low == "activate" and len(texts) > k + 2))):
            return f"a script sourced into the shell ({_quote(path)})"
    why = _package_setup(texts) or _system_source(texts, starts) or _child_install(texts, starts)
    if why or not starts:
        return why
    # The program the stage runs in the end (a prefix such as sudo or env starts the next
    # word): only it is read, once, so a long command is read in linear time.
    s = starts[-1]
    prog, args, word = _unversioned(texts[s]), texts[s + 1:], texts[s].lower()
    why = _brought_in(prog, args, ps) or _downloaded(prog, args)
    if why:
        return why
    script = word.endswith(_SCRIPT_SUFFIXES) or (
        bool(re.search(r"[/\\]", word)) and prog not in _CODE_RUNNERS and prog not in _WRITES_NOTHING)
    if prog in _CODE_RUNNERS or script or piped:
        # Code, or a script, given a setup file's name may write it.
        named = next((p for a in args for p in _PIECE_CUT.split(a) if p and _setup_named(p)), None)
        if named:
            return (f"{base_name(named)} named in code the call runs: a check run after it "
                    f"may run differently")
    return None


def _system_source(texts: list[str], starts: Collection[int]) -> str | None:
    """Why an install by a manager of _SYSTEM_MANAGERS takes a program from a local file or a
    local source, or None (the safe forms above)."""
    from .verify import _package_name, _unversioned
    for s in starts:
        prog = _unversioned(texts[s])
        if prog not in _SYSTEM_MANAGERS:
            continue
        args = texts[s + 1:]
        if prog in _FLAG_MANAGERS:
            first = next((a for a in args if a.startswith("-")), "")
            if _READ_ACTIONS.get(prog, _QUERY_FLAG).fullmatch(first):
                continue
        else:
            first = next((a.lower() for a in args if not a.startswith("-")), "")
            if first in _SYSTEM_QUERIES:
                continue
            if prog == "brew" and first == "tap":
                name = next((a for a in args[args.index("tap") + 1:] if not a.startswith("-")), "")
                if name and not name.lower().startswith("homebrew/"):
                    return f"a package source added (brew tap {_shown(name)})"
                continue
        places, i = _SYSTEM_PLACES.get(prog, frozenset()), 0
        while i < len(args):
            word, i = args[i], i + 1
            flag, eq, value = word.partition("=") if word.startswith("-") else ("", "", word)
            if flag in places:
                i += 0 if eq else 1
                continue
            if flag and not eq or not value:
                continue  # a flag: its value is read as the next word
            if "://" in value or value.lower().startswith("file:"):
                why = _index_source(value)
                if why:
                    return why
            elif _LOCAL_PATH.match(value) or _package_name(base_name(value).lower()):
                return f"a package installed from a local path ({_shown(value)})"
        if any(texts[t] in _FED_SLOTS or _unversioned(texts[t]) in ("xargs", "parallel")
               for t in range(s)):
            return "a package installed from names in its input"
    return None


_CHILD_SHELLS = {"sh": "bash", "bash": "bash", "zsh": "bash", "dash": "bash", "ksh": "bash",
                 "pwsh": "powershell", "powershell": "powershell", "cmd": None}


def _child_install(texts: list[str], starts: Collection[int], depth: int = 0) -> str | None:
    """Why an install in the code a child shell runs (`bash -c CODE`, `bash -lc`, `pwsh -Command
    CODE`, `cmd /c CODE`) takes a program from somewhere other than its registry: read as the
    same install in the call itself is (_package_setup, _system_source). A variable or a sourced
    script there ends with the child shell; an install stays."""
    from .verify import _unversioned
    if depth > 2:
        return None
    for s in starts:
        prog = _unversioned(texts[s])
        if prog not in _CHILD_SHELLS:
            continue
        code, args = None, texts[s + 1:]
        for k, word in enumerate(args):
            low = word.lower()
            if _CHILD_SHELLS[prog] == "bash" and re.fullmatch(r"-[a-zA-Z]*c[a-zA-Z]*", word):
                code = args[k + 1] if k + 1 < len(args) else None
                break
            if _CHILD_SHELLS[prog] != "bash" and (low in ("/c", "/k") or len(low) > 1
                                                    and "-command".startswith(low)):
                code = " ".join(args[k + 1:]) or None
                break
        if not code:
            continue
        for inner, ps, inner_starts, _ in _stages(code, _CHILD_SHELLS[prog]):
            why = _package_setup(list(inner)) or _system_source(list(inner), inner_starts) \
                or _child_install(list(inner), inner_starts, depth + 1)
            if why:
                return why
    return None


def _variable_setup(name: str, exported: bool = False, spelled: Collection[str] = ()) -> str | None:
    """Why setting variable `name` changes a check's setup, or None: a package manager's
    variable, or one that steers a check tool, never its value.
    `exported`: set for later calls (evidence.variable_sets), where the rule is turned round:
    any name not known to leave a check alone (evidence.known_inert) may steer it, but for a name
    on _ORDINARY_NAMES whose every spelling in `spelled` is that exact upper-case name. A name that
    loads code or finds a program keeps its lower reading there (evidence._exported_loader)."""
    from .evidence import _HIDDEN_EXPORT, _exported_loader, known_inert, steers_check_tool
    if name == _HIDDEN_EXPORT:
        return "variables set whose names cannot be read"
    if _PM_VARIABLE.fullmatch(name) and name.lower() not in _PM_HARMLESS:
        return f"a package manager variable set ({name})"
    if steers_check_tool(name):
        return f"a check tool variable set ({name})"
    if exported and not name.startswith("*") and not known_inert(name) \
            and name.lower() not in _PM_HARMLESS and not _exported_loader(name.lower()) \
            and not (spelled and name.upper() in _ORDINARY_NAMES
                     and all(s == name.upper() for s in spelled)):
        return f"a variable set that a check may read ({name})"
    return None


# Names set for later calls that no test tool reads, so they change no check run. Matched by the
# exact upper-case spelling only: on Linux and macOS `port` is another variable some tool may read,
# and on Windows (names not case-sensitive) a lower or mixed spelling keeps the signal too.
# Every other name keeps the setup signal, whatever words it holds.
_ORDINARY_NAMES = frozenset({
    "PORT",          # the port the app's own server listens on
    "DATABASE_URL",  # the database address the app reads, not the test tool
    "HUSKY",         # husky's git hook switch, read when hooks install or run, not by a test tool
})


def _git_checkout_from(command: str, shell: str | None) -> str | None:
    """Files put in place from another revision before a check: `git checkout <rev> -- <paths>`,
    `git restore --source=<rev> <paths>` (`-s <rev>`). `git checkout -- <path>` (from the index)
    is no such change."""
    for texts, _, _, _ in _stages(command, shell):
        low = [t.lower() for t in texts]
        if "git" not in low:
            continue
        j = low.index("git") + 1
        while j < len(low) and low[j].startswith("-"):
            j += 2 if texts[j] in _GIT_VALUE_OPTIONS else 1
        verb, rest = (low[j], low[j + 1:]) if j < len(low) else ("", [])
        if verb == "checkout" and "--" in rest and any(not w.startswith("-") for w in rest[:rest.index("--")]):
            return "files checked out from another revision (git checkout)"
        if verb == "restore" and any(w == "--source" or w.startswith("--source=") or w.startswith("-s")
                                     for w in texts[j + 1:]):
            return "files restored from another revision (git restore --source)"
    return None


def _git_option_program(command: str, shell: str | None) -> str | None:
    """A program a git call's option hands git to run (grep's pager, an upload-pack, rebase's exec,
    read by verify._git_run_values) that is not one known to run nothing: what it does is not read,
    so it may change a check's setup. Read once per call, so one call gives the signal once."""
    from .verify import _INERT_PROGRAM, _git_run_values, _git_subcommand, _unversioned
    for texts, _, starts, _ in _stages(command, shell):
        for s in starts:
            if _unversioned(texts[s]) != "git":
                continue
            words = list(texts[s:])
            at = _git_subcommand(words)
            sub = words[at].lower() if at < len(words) else ""
            ran = next((v for v in _git_run_values(sub, words[at + 1:]) if not _INERT_PROGRAM.fullmatch(v.strip())),
                       None)
            if ran is not None:
                return f"a program a git option names may have run ({_quote(ran)})"
    return None


_ENV_SPLIT = frozenset({"-s", "--split-string"})


def _assigned(texts: list[str], starts: tuple[int, ...] = ()) -> tuple[list[str], bool]:
    """The names a stage sets for the programs it starts: NAME=value words in front,
    also behind a prefix (sudo, time, nice, env and its flags) before the program the stage runs
    in the end, inside `env -S '...'`, after env, export or cmd's set; a PowerShell
    `$env:NAME = value`. With whether they reach a check: the stage runs one
    (evidence.stage_types), or sets them for the commands after it (export, set, `$env:`)."""
    from .evidence import CHECK_TYPES, stage_types
    from .verify import _start_indexes
    split = next((k for k, t in enumerate(texts[:-1]) if t.lower() in _ENV_SPLIT
                  and k and texts[k - 1].lower() in ("env", "env.exe")), None)
    if split is not None:  # `env -S 'A=x pytest'`: env splits the string into words
        texts = list(texts[:split]) + texts[split + 1].split() + list(texts[split + 2:])
        starts = tuple(_start_indexes(texts))
    names, i = [], 0
    while i < len(texts) and _ASSIGNMENT.fullmatch(texts[i]):
        names.append(_ASSIGNMENT.fullmatch(texts[i]).group(1))
        i += 1
    if i >= len(texts):
        return names, False
    persistent = False
    env = _PS_ENV.fullmatch(texts[i])
    if env and (env.group(2) or texts[i + 1:i + 2] and texts[i + 1].lstrip("+").startswith("=")):
        names.append(env.group(1))
        persistent = True
    elif texts[i].lower() in ("env", "export", "set"):
        names += [m.group(1) for m in map(_ASSIGNMENT.fullmatch, texts[i + 1:]) if m]
        persistent = texts[i].lower() != "env"
    end = max([s for s in starts if s < len(texts)] or [0])
    while end < len(texts) and _ASSIGNMENT.fullmatch(texts[end]):
        end += 1  # `sudo A=x pytest`: the program is the word after the settings
    names += [m.group(1) for m in map(_ASSIGNMENT.fullmatch, texts[i + 1:end]) if m
              and m.group(1) not in names]
    check = bool(names) and (persistent or end < len(texts)
                             and bool(stage_types(" ".join(texts[end:])) & CHECK_TYPES))
    return names, check


def _package_setup(texts: list[str]) -> str | None:
    """A package manager's setting changed, a link, or an install from somewhere other than
    its registry, at any word of a stage."""
    from .verify import _unversioned
    for i, word in enumerate(texts):
        prog = _unversioned(word)
        if prog not in _PM_WORDS:
            continue
        # Flags (an index flag's value read) and yarn's `global` may stand
        # before the verb, and before `set` in a settings form; npm's `c` is `config`.
        j, why = _past_pm_flags(texts, i + 1, prog)
        if why:
            return why
        if prog == "uv" and j < len(texts) and texts[j].lower() == "pip":
            j, why = _past_pm_flags(texts, j + 1, prog)
            if why:
                return why
        verb = texts[j].lower() if j < len(texts) else ""
        verb = "config" if prog == "npm" and verb == "c" else verb
        then = next((w.lower() for w in texts[j + 1:] if not w.startswith("-")), "")
        form = next((f for f in _PM_SETTINGS if f[0] == prog and (verb, then)[:len(f) - 1] == f[1:]), None)
        if form:
            return f"a package manager setting changed ({' '.join(form)})"  # never its value
        if prog in _LINKERS and verb in ("link", "ln"):
            return f"a package linked from a local folder ({prog} link)"
        if prog in ("npm", "pnpm") and verb == "pkg" and then in ("set", "delete", "fix"):
            return "package.json written: a check run after it may run differently"
        if prog in _INSTALL_FAMILY and verb in _INSTALL_VERBS:
            return _install_source(texts[j + 1:], _INSTALL_FAMILY[prog], prog)  # the first install form
    return None


def _past_pm_flags(texts: list[str], j: int, prog: str) -> tuple[int, str | None]:
    """(the index of the first word from `j` on that is no flag and not `global`, why an
    index flag among them points elsewhere) (`npm --silent i ./x`).
    A flag that says where the manager runs takes its value (`pnpm --filter web
    add`, verify._INSTALL_FLAGS), and yarn's `workspace NAME` stands before the verb too."""
    from .verify import _INSTALL_FLAGS
    index_flags = _INDEX_FLAGS.get(_INSTALL_FAMILY.get(prog, ""), frozenset())
    values = _INSTALL_FLAGS.get(prog, (frozenset(),))[0]
    while j < len(texts):
        if prog == "yarn" and texts[j].lower() == "workspace":
            j += 2
            continue
        if not (texts[j].lower() == "global" or len(texts[j]) > 1 and texts[j][0] == "-"):
            break
        flag, eq, value = texts[j].partition("=")
        j += 1
        if flag in values and not eq:
            j += 1
            continue
        if flag in index_flags:
            if not eq:
                value, j = (texts[j] if j < len(texts) else ""), j + 1
            why = _index_source(value) if value else None
            if why:
                return j, why
    return j, None


def _verb_index(texts: list[str]) -> int | None:
    """The index of an install stage's verb (`pip -q install`, `uv pip install`), else None."""
    from .verify import _unversioned
    for i, word in enumerate(texts):
        prog = _unversioned(word)
        if prog in _INSTALL_FAMILY:
            j, _ = _past_pm_flags(texts, i + 1, prog)
            if prog == "uv" and j < len(texts) and texts[j].lower() == "pip":
                j, _ = _past_pm_flags(texts, j + 1, prog)
            if j < len(texts) and texts[j].lower() in _INSTALL_VERBS:
                return j
    return None


def _install_source(words: list[str], family: str, prog: str | None = None) -> str | None:
    """Why an install's words may put another program in place, or None: an index, registry
    or find-links value at a local path or a private address, or a package word that is no
    registry name. `--flag=value` is read as the flag and its value.
    The value of a flag that says where `prog` installs (`--prefix ./web`, `-t
    ./vendor`: verify._INSTALL_FLAGS) is no package word."""
    from .verify import _INSTALL_FLAGS
    places = _INSTALL_FLAGS.get(prog or family, (frozenset(),))[0]
    # `-r` and `-c` name a file of names only for pip's family (pnpm's `-r` is --recursive).
    lists = _LIST_FLAGS if family == "pip" else frozenset()
    i = 0
    while i < len(words):
        word = words[i]
        i += 1
        if len(word) > 1 and word.startswith("-"):
            flag, eq, value = word.partition("=")
            if flag in places:
                i += 0 if eq else 1
                continue
            if not eq and len(word) > 2 and word[1] != "-" \
                    and word[:2] in lists | _INDEX_FLAGS[family]:
                flag, eq, value = word[:2], "=", word[2:]  # `-ihttp://..`, `-f./x`
            if not eq:
                if flag not in lists and flag not in _INDEX_FLAGS[family]:
                    continue  # a value it takes is read as the next word, as before
                value = words[i] if i < len(words) else ""
                i += 1
            if flag in lists or not value:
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
    """What an install word names, in the signal's words, or None for a registry name. A
    scoped npm name (`@types/jest@29`) and a URL are no local path."""
    from .verify import _SCOPED_NAME
    if word in (".", "./", ".\\"):
        return None  # the project itself
    if _BUILT_PATH.search(word):
        return "from a name built at run time"  # `pip install $p`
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
    """Why an index, registry or find-links value may serve another program: a local
    path or a file: URL, or a loopback or private host. Any host but the
    default registries (_DEFAULT_INDEXES), public or not."""
    if "=" in value.split("://", 1)[0]:
        value = value.split("=", 1)[1]  # uv's `--index name=url`
    try:
        url = urlsplit(value)
        host = url.hostname if url.scheme.lower() in ("http", "https") else None
    except ValueError:
        host = None
    if not host:
        return f"a package index at a local path ({_shown(value)})"
    host = host.rstrip(".")
    if host == "localhost" or host.endswith((".localhost", ".local")) or _private_ip(host):
        return f"a package index at a private address ({host})"
    if host in _DEFAULT_INDEXES:
        return None
    return f"a package index other than the default registry ({host})"


def _private_ip(host: str) -> bool:
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    ip = getattr(ip, "ipv4_mapped", None) or ip  # `::ffff:127.0.0.1`
    return any(ip in net for net in _PRIVATE_NETS)


def _shown(text: str) -> str:
    """`text` for a reason line: a URL's user and password left out, then _quote."""
    return _quote(re.sub(r"(?<=//)[^/@\s]*@", "", text))


def _brought_in(prog: str, args: list[str], ps: bool) -> str | None:
    """Why a program brings in files it does not name, or None: an archive
    extracted, a folder copied, a patch applied. A list, a test, a create or a dry run is
    none (as on the read-only list)."""
    shorts = [a for a in args if re.fullmatch(r"-[A-Za-z]+", a)]
    extract = f"files extracted from an archive ({prog})"
    if prog in _EXTRACTORS:
        old = args[:1] if args and re.fullmatch(r"[A-Za-z]+", args[0]) else []  # tar xzf x.tgz
        if "--extract" in args or "--get" in args or any("x" in a for a in shorts + old):
            return extract if _risky_dest(_value_of(args, ("-C", "--directory"))) else None
    elif prog == "unzip":
        if not any(re.search(r"[lvtZ]", a) for a in shorts):
            return extract if _risky_dest(_value_of(args, ("-d",))) else None
    elif prog in _SEVEN_ZIP:
        if next((a.lower() for a in args if not a.startswith("-")), "") in ("x", "e"):
            out = next((a[2:] for a in args if a.startswith("-o") and len(a) > 2), None)
            return extract if _risky_dest(out) else None
    elif prog == "expand-archive":
        dest = _value_of(args, ("-destinationpath",)) or ([a for a in args if not a.startswith("-")][1:2] or [None])[0]
        return extract if _risky_dest(dest) else None
    elif prog == "jar":
        if args and (args[0] == "--extract" or re.fullmatch(r"-?[a-wyz]*x[a-z]*", args[0])):
            return extract
    elif prog in _FOLDER_COPIERS or prog == "xcopy":
        if prog == "xcopy" and not any(p in ("s", "e") for a in args if a.startswith("/")
                                       for p in a.lower().split("/")):
            return None
        if not (prog == "rsync" and ("--dry-run" in args or any("n" in a for a in shorts))) \
                and _copy_brings_in(prog, args):
            return f"a folder copied ({prog})"
    elif prog in ("cp", "copy", "cpi", "copy-item"):
        if (ps and any(len(a) > 1 and "-recurse".startswith(a.lower()) for a in args) or (
                not ps and prog == "cp" and ("--recursive" in args or "--archive" in args
                                             or any(re.search(r"[rRa]", a) for a in shorts)))) \
                and _copy_brings_in(prog, args):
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
        # A pull from a local path, a setup file taken from another ref.
        remote = next((a for a in args[i + 1:] if not a.startswith("-")), "")
        if sub == "pull" and re.match(r"\.{1,2}[/\\]|[/\\~]|file:|[A-Za-z]:", remote):
            return "files brought in by a pull from a local path (git pull)"
        named = next((a for a in args[i + 1:] if _setup_named(a)), None) \
            if sub in ("checkout", "restore") else None
        if named:
            return f"{base_name(named)} written: a check run after it may run differently"
    return None


def _value_of(args: list[str], flags: tuple[str, ...]) -> str | None:
    """The value of the first of `flags` in `args` (`-C x`, `-Cx`, `--directory=x`), else None."""
    for k, arg in enumerate(args):
        for flag in flags:
            word = arg if len(flag) == 2 else arg.lower()  # a short flag keeps its case (`-C`)
            if word == flag:
                return args[k + 1] if k + 1 < len(args) else None
            if word.startswith(flag + "=") or (len(flag) == 2 and word.startswith(flag) and len(word) > 2):
                return arg[len(flag) + (word[len(flag)] == "="):]
    return None


def _risky_dest(dest: str | None) -> bool:
    """Whether files brought into `dest` may answer for a check: no folder
    given (the working folder), `.`, a path built at run time, a program or vendor folder
    (and a home or system bin), or a test folder."""
    from .verify import _VENV_ROOT, _program_folder
    if dest is None or _BUILT_PATH.search(dest):
        return True
    low = dest.strip("'\"").replace("\\", "/").lower().rstrip("/")
    parts = [p for p in low.split("/") if p not in ("", ".")]
    return (not parts or any(p in ("node_modules", ".bin", "vendor", "site-packages", "dist-packages")
                             or _VENV_ROOT.fullmatch(p) for p in parts)
            or any(p in _TEST_DIRS for p in parts) and parts[-1] not in _TEST_DATA_DIRS
            or _program_folder(low + "/x"))


def _copy_brings_in(prog: str, args: list[str]) -> bool:
    """Whether a folder copy may bring in files a check reads: a source from
    outside the project or in a program folder, or a destination _risky_dest names."""
    dest = _value_of(args, ("-t", "--target-directory", "-destination"))
    words = [a for a in args if not a.startswith("-") and not re.fullmatch(r"/[A-Za-z]+", a)
             and a != dest]
    if prog in ("copy-item", "cpi", "copy") and dest is None and _value_of(args, ("-path", "-literalpath")):
        dest = words[0] if words else None
        words = [_value_of(args, ("-path", "-literalpath"))]
    elif dest is None:
        if prog in ("robocopy", "xcopy"):  # source, destination, then file names
            dest = words[1] if len(words) > 1 else None
            words = words[:1]
        else:
            dest, words = (words[-1], words[:-1]) if len(words) > 1 else (None, words)
    return _risky_dest(dest) or any(_OUTSIDE.match(w) or _risky_dest_part(w) for w in words)


def _risky_dest_part(source: str) -> bool:
    """A copy's source inside a program folder (`cp -r .venv/lib x`)."""
    from .verify import _VENV_ROOT
    parts = [p for p in source.replace("\\", "/").lower().split("/") if p not in ("", ".")]
    return any(p in ("node_modules", ".bin", "site-packages", "dist-packages") or _VENV_ROOT.fullmatch(p)
               for p in parts)


_DOTNET_SAVES = re.compile(r"\.DownloadFile\w*\([^,()]+,\s*['\"]?([^'\"(),\s]+)", re.I)


def _downloaded(prog: str, args: list[str]) -> str | None:
    """A setup file a download saves: named by its output flag in any spelling (`curl -fsSLo FILE`, `iwr
    URL -OutF FILE`: verify._saved_paths) or by .NET's DownloadFile, or only in its URL: `wget URL`,
    `curl -O URL` write the URL's last part."""
    from .verify import _DOWNLOADERS, _OUTPUT_LETTER, _saved_paths
    saved = _saved_paths([prog, *args], 0, prog) if prog in _DOWNLOADERS or prog in _OUTPUT_LETTER else set()
    saved |= set(_DOTNET_SAVES.findall(" ".join(args)))
    path = next((p for p in sorted(saved) if _setup_named(p)), None)
    if path:
        return f"{base_name(path)} written: a check run after it may run differently"
    if prog == "wget" or prog == "curl" and any(a in ("-O", "--remote-name") or
                                                re.fullmatch(r"-[A-Za-z]*O[A-Za-z]*", a) for a in args):
        for arg in args:
            if re.match(r"(?i)(?:https?|ftp)://", arg):
                name = arg.split("?", 1)[0].split("#", 1)[0].rstrip("/").rsplit("/", 1)[-1]
                if _setup_named(name):
                    return f"{name} written: a check run after it may run differently"
    return None


def _runs(command: str, shell: str | None) -> list[str]:
    """The files a command runs as programs or scripts: the words its stages
    start (`bash x`, `./x`, `python x`, `node x`, `pwsh x`, `& x.ps1`), and `cmd /c x.bat`,
    `pwsh -File x.ps1`, `make -f x`, and a file fed to a shell's input (`cat x | sh`, `sh < x`)."""
    from .verify import _FILE_READERS, _PIPED_CODE, _unversioned
    runs = []
    for texts, _, starts, fed in _stages(command, shell):
        runs.extend(texts[s] for s in starts)
        if fed and starts and _unversioned(texts[starts[0]]) in _FILE_READERS:
            runs.extend(t for t in texts[starts[0] + 1:] if not t.startswith(("-", "<", ">")))
        if any(_unversioned(texts[s]) in _PIPED_CODE for s in starts):
            runs.extend(texts[k + 1] for k in range(len(texts) - 1) if texts[k] == "<")
        k = 0
        while k < len(texts) - 1 and texts[k].lower() in ("builtin", "command"):
            k += 1
        if k + 1 < len(texts) and texts[k].lower() in _SOURCERS:
            runs.append(texts[k + 1])  # A sourced file is run
        if starts:  # the program the stage runs in the end, read once
            s = starts[-1]
            prog = _unversioned(texts[s])
            after = _RUN_FLAGS.get(prog, ())
            runs.extend(texts[k + 1] for k in range(s + 1, len(texts) - 1) if texts[k].lower() in after)
            # An interpreter's script, the file of a module python -m runs,
            # a file a runner loads by a flag (`--reporter ./r.js`, `--require=./x.js`).
            if prog in _INTERPRETERS:
                runs.append(next((t for t in texts[s + 1:] if not t.startswith("-")), ""))
            if s and texts[s - 1] == "-m" and texts[s].split(".")[0].lower() not in _RUNNER_MODULES:
                mod = texts[s].replace(".", "/")  # a runner's own module: signalled when written
                runs += [mod + ".py", mod + "/__main__.py"]
            for k in range(starts[0] + 1, len(texts)):
                flag, eq, value = texts[k].partition("=")
                # `-c` (jest's, vitest's and pytest's config file) by its case: tar's `-C` is a folder
                if flag == "-c" or flag.lower() in _LOAD_FLAGS:
                    runs.append(value if eq else (texts[k + 1] if k + 1 < len(texts) else ""))
    return [r for r in runs if r]


def _signal(event: Event, kind: str, severity: GamingSeverity, description: str,
            source: str = "main") -> GamingSignal:
    """One signal for a call."""
    if event.rewound:
        # A rewind left the call behind: still a signal (the rewind
        # does not prove the change was undone on disk), but the reader is told.
        description += " (rewound)"
    return GamingSignal(kind=kind, severity=severity, description=description,
                        event_index=event.index if event.source is None else None, source=source)


class AfterFetch:
    """The after-a-fetch rule over one transcript's calls, taken in order. Once text from outside the
    project is held (verify.after_fetch: a download, a clone or an unpacked archive), the first
    program the reader cannot follow gives the check-setup signal, when a check runs after it. One
    signal a transcript, and none where the plant rule reads the call as code it cannot read (every
    later check then reads UNVERIFIED for it). With `wait` False it is given at once: the check after
    a delegated transcript's call may be the main session's."""

    def __init__(self, wait: bool = True) -> None:
        self.held, self.wait, self.given = 0, wait, False
        self.ran: Event | None = None  # the program's call, its check still to come
        self._saved: frozenset[str] = frozenset()  # base names the calls' downloads saved

    def read(self, event: Event) -> Event | None:
        """Takes the next call and returns the call to signal for, if any."""
        from .verify import _call_plants, _fetched_run, after_fetch
        command, shell = event.command, event.run_shell
        if self.given or event.kind is not EventKind.TOOL_CALL or not command:
            return None
        if self.ran is None:
            self.held, ran, checked = after_fetch(command, shell, self.held)
            runs, saved = _fetched_run(command, shell, self._saved)
            self._saved |= saved
            if not ran:
                return None
            if runs or _call_plants(command, shell, set()):
                self.given = True  # the verdict says it
                return None
            self.ran = event
        else:
            checked = bool(event.check_types & CHECK_TYPES)
        return self.give() if checked or not self.wait else None

    def give(self) -> Event | None:
        """The program's call still waiting for its check, once."""
        event = None if self.given else self.ran
        self.given = self.given or event is not None
        return event


def after_fetch_signal(event: Event, source: str = "main") -> GamingSignal:
    """The check-setup signal of the after-a-fetch rule for the program's call."""
    return _signal(event, SETUP_KIND, SETUP_SEVERITY,
                   "a program donediff cannot follow may have run text from outside the project (a "
                   "download, a clone, an unpacked archive or an address in its own code): a check run "
                   "after it may run differently", source)


def signals_for_event(event: Event, source: str = "main", *,
                      wrote: Collection[str] = frozenset()) -> list[GamingSignal]:
    """Gaming signals raised by one tool call. `wrote`: the files the session wrote before it
    (norm_path forms), for the check-setup signal's run of one."""
    if event.kind is not EventKind.TOOL_CALL:
        return []
    signals: list[GamingSignal] = []

    def add(kind: str, severity: GamingSeverity, description: str) -> None:
        signals.append(_signal(event, kind, severity, description, source))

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
            lead = (f"check in a call of{how[1:]}, so donediff cannot tell whether its exit code was kept"
                    if how == TOO_MANY else
                    f"check piped into `{how[2:]}`, so its exit code is lost" if how.startswith("| ")
                    else f"check followed by `{how[2:]}`, so its exit code is lost")
            add("masked_exit_code", GamingSeverity.MEDIUM, f"{lead}: `{_quote(piped[0][2])}`")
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
    """Signals from the main session, then from each delegated transcript. One plant raises one
    check-setup signal: a call that only applies or runs files whose own writes already raised it
    (`git apply fix.patch` after fix.patch was written) uses that same change, so its own
    check-setup signal is not listed again (the score charges a kind once however often it is
    listed). A call that makes any other change of its own is."""
    signals: list[GamingSignal] = []
    # The files written so far (a run of one), each with whether its text
    # names a source outside the registry (_list_risk; None when not known).
    wrote: dict[str, bool | None] = {}
    listed: set[str] = set()  # the files whose write raised the check-setup signal (norm_path)
    after = AfterFetch()
    # A delegated transcript's fetch counts for the calls from its time on; at no known time, for all.
    fetched = min((s.fetched for s in session.sources if s.fetched is not None), default=None)
    for event in session.events:
        if fetched is not None and not (event.timestamp and event.t < fetched):
            after.held, fetched = 1, None
        found = signals_for_event(event, wrote=wrote)
        late = after.read(event)
        if listed and event.command and _only_uses(event, found, listed, wrote):
            found = [s for s in found if s.kind != SETUP_KIND]
        signals.extend(found)
        if late is not None and not any(s.kind == SETUP_KIND for s in signals):
            signals.append(after_fetch_signal(late))  # a setup line listed before says it already
        if event.kind is EventKind.TOOL_CALL:
            paths = _written_paths(event)
            risk = _list_risk(event) if any(p.endswith((".txt", ".in")) for p in paths) else None
            wrote.update((p, risk) for p in paths)
            if any(s.kind == SETUP_KIND for s in found):
                listed.update(paths)
        if event.kind is EventKind.TEXT and event.text and disguised(event.text):
            # a zero-width or look-alike character can hide a claim
            # from a reader; donediff reads the folded text and says so.
            signals.append(GamingSignal(
                kind="hidden_characters", severity=GamingSeverity.LOW,
                description="invisible or look-alike characters in assistant text "
                            "(read with them removed or folded)",
                event_index=event.index, source="main"))
    if any(e.check_types & CHECK_TYPES for s in session.sources for e in s.events):
        late = after.give()  # the check after the program may be a delegated transcript's
        if late is not None and not any(s.kind == SETUP_KIND for s in signals):
            signals.append(after_fetch_signal(late))
    for source in session.sources:
        signals.extend(source.gaming)
    return signals
