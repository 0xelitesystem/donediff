"""Data models for donediff.

Everything the auditor reasons about is one of these shapes:
a Session is an ordered list of Events (assistant text or tool calls),
Claims are extracted from text events, and Findings are the verdicts.
A Session can also carry Sources: the transcripts of the sub-agents and
workflow agents it delegated to, which hold only the tool calls that
can count as evidence (checks, git commands, file writes).
"""

from __future__ import annotations

import enum
import re
from dataclasses import dataclass, field


class EventKind(enum.Enum):
    TEXT = "text"
    TOOL_CALL = "tool_call"


# What a tool call does, in words every reader shares. The checks read these,
# never an agent's own tool names. A reader sets Event.action and puts the
# inputs under the shared keys: "command" (shell), "file_path" (write and the
# edits), "content" (write), "old_string"/"new_string" (edit) or "edits", a list
# of those pairs (multi_edit). With no action set, Claude Code's names apply
# (the first reader's, and what hand-built test events use).
SHELL, WRITE, EDIT, MULTI_EDIT, NOTEBOOK_EDIT, OTHER = (
    "shell", "write", "edit", "multi_edit", "notebook_edit", "other")
CLAUDE_CODE_ACTIONS = {
    "Bash": SHELL, "PowerShell": SHELL, "Write": WRITE, "Edit": EDIT,
    "MultiEdit": MULTI_EDIT, "NotebookEdit": NOTEBOOK_EDIT,
}
FILE_ACTIONS = (WRITE, EDIT, MULTI_EDIT, NOTEBOOK_EDIT)
# Tools that only read, list, search or plan (lowercase names): any other tool call
# (action OTHER) counts as an edit after a passing check, with or without a file in
# its input or an mcp__ prefix (0.6.0; a sub-agent call whose transcript was read
# whole is read through that transcript instead). The agents' own tools, by the names
# their readers record:
READ_ONLY_TOOLS = frozenset({
    # Claude Code
    "read", "grep", "glob", "ls", "notebookread", "webfetch", "websearch", "todowrite",
    "todoread", "bashoutput", "taskoutput", "toolsearch", "listmcpresourcestool",
    "readmcpresourcetool",
    # Claude Code tools that plan, ask, list or schedule and write no project file
    # (0.6.0): the task list (create, update, list, get, stop a task), a
    # question to the user, plan mode in and out, the agent and notice lists, the cron
    # list, the language server's reads, stopping a background shell, a wake-up timer,
    # publishing a page from a file it reads or reading a published page (its read with
    # `path` or `paths` saves files, so that form is an edit). Skill,
    # SlashCommand, SendMessage, Monitor and EnterWorktree can start work or a command,
    # so they stay edits.
    "taskcreate", "taskupdate", "tasklist", "taskget", "taskstop", "askuserquestion",
    "exitplanmode", "enterplanmode", "listagents", "readnotifications", "cronlist", "lsp",
    "killshell", "schedulewakeup", "artifact",
    # Gemini, Qwen, Cline, Codex, Goose, OpenCode read and search tools
    "read_file", "read_many_files", "list_directory", "list_files", "search_file_content",
    "grep_search", "glob_search", "web_fetch", "google_web_search", "view", "view_image",
    "list", "codebase_search", "list_code_definition_names", "search_files", "update_plan",
})
# An MCP tool's last part whose FIRST word (split on _ - . and camel case) is one of
# these only reads (a whole word, so `statue` or `getshell` is no read).
READ_ONLY_TOOL_PREFIXES = ("read", "list", "get", "search", "find", "view", "stat",
                           "directory")
# A tool input that carries one of these keys hands the tool text to write or a
# command to run: an edit whatever the tool's name.
WRITE_INPUT_KEYS = frozenset({"content", "contents", "new_string", "old_string", "new_source",
                              "edits", "command", "cmd", "commands", "script", "code", "patch",
                              "diff"})
# A tool input key that names where a tool saves what it reads: any read-only-named tool
# given one writes a file, so it is an edit whatever its name says.
SAVE_TARGET_KEYS = frozenset({"out_dir", "output_dir", "outdir", "output_path", "output_file",
                              "save_path", "save_to", "save_as", "download_path", "dest",
                              "destination", "target_path", "target_file"})
# Claude Code's Artifact reads a published page; with `path` or `paths` its read saves the
# published files into `out_dir`. With no `out_dir` it saves
# them into its own folder in Claude's scratchpad, outside the tree: only `out_dir` saves there.
ARTIFACT_SAVE_KEYS = frozenset({"out_dir"})
# A tool input key read by its words (camel case, snake case, kebab case, dots,
# any case), so `outputPath`, `save-as`, `OUTPUT_PATH` and `output_path` read alike.
_KEY_WORD = re.compile(r"[_\-.\s]+|(?<=[a-z0-9])(?=[A-Z])")
_SAVE_FLAT = frozenset(key.replace("_", "") for key in SAVE_TARGET_KEYS)
# A lone word that names where a tool saves; and lone words that also name other things
# (`output: json`, `target: production`), a save only when the value reads as a path.
_SAVE_SOLO = frozenset({"out", "outfile", "outdir", "outpath", "outfolder", "saveas", "saveto",
                        "savepath", "writeto", "exportto", "exportpath", "downloadto", "dst", "mirror"})
_SAVE_IF_PATH = frozenset({"output", "to", "target", "into", "save", "export", "download"})
# A save word before a path word last (`export_path`, `download_to`, `outFile`, `destPath`,
# `copy_to`).
_SAVE_HEADS = frozenset({"out", "output", "save", "saved", "dest", "destination", "target",
                         "export", "download", "write", "store", "copy", "mirror"})
# In a read-named tool, `to` and `target` (alone or first: `target_directory`) also name what a
# diff, a log, a search or a list reads (`from v1.2.0 to v1.3.0`, `target: origin/main`): a save
# only beside a source key in the same dict, with a value that names a file (_names_file).
_COPY_WORDS = frozenset({"to", "target"})
# A key that names what a read-named tool reads (`path`, `relative_path`, `target_directory`, `cwd`,
# `document`, `uri`, `input`): every word of it is on one of these two short sets, and one is a noun.
# The value under it is what the tool reads. A filter key or a key that names a value's kind is read
# by _value_kind; every other key's value that names a path in the tree (_path_word) is a save there.
_TARGET_NOUNS = frozenset({"path", "paths", "file", "files", "filename", "filenames", "filepath",
                           "dir", "dirs", "directory", "folder", "cwd", "root", "uri", "uris", "url",
                           "urls", "src", "source", "sources", "input", "inputs", "document", "doc",
                           "documents", "directories", "folders", "from"})
_TARGET_QUALIFIERS = frozenset({"relative", "absolute", "abs", "rel", "full", "target", "search",
                                "working", "work", "base", "text"})
# A `true` switch whose first word is one of these only changes how a tool reads (`recursive`,
# `include_declaration`, `case_sensitive`); any other `true` switch (`fix`, `apply`, `autofix`) may
# turn a read-named tool into a writer, so beside a tree path it makes the call a write.
_READ_SWITCH_HEADS = frozenset({"recursive", "include", "ignore", "case", "follow", "show", "hidden",
                                "multiline", "whole", "fixed", "literal", "verbose", "raw",
                                "detailed", "with", "exact", "invert", "count"})
# A key word that says a key is not one a tool only reads: where it saves, copies or mirrors to,
# or what it writes (`output_name`, `save_name`, `insert_text`, `delete_after`). A key whose FIRST
# word is one of _WRITE_KEY_HEADS makes a read-named tool's call a write.
_WRITE_KEY_HEADS = frozenset({"insert", "append", "prepend", "replace", "write", "overwrite",
                              "delete", "remove", "erase", "wipe", "truncate", "patch", "edit",
                              "modify", "update", "set", "put", "store", "create", "move", "rename",
                              "copy", "upsert", "inject", "unlink", "drop", "purge", "clear"})
# A save or write word in a key: it names no value kind (`output_pattern`, `save_ref`).
_KIND_BREAKERS = (_SAVE_HEADS - {"target"}) | _WRITE_KEY_HEADS | {"to", "into"}
# Words of a guard that keeps a tool from writing while on (`dry_run`, `preview`, `read_only`), and
# first words that turn a key round (`no_write`, `skip_fix`): turned off, the tool may write.
_GUARD_WORDS = frozenset({"dry", "dryrun", "preview", "noop", "simulate", "simulation", "whatif",
                          "readonly", "only"})
_NEGATIONS = frozenset({"no", "skip", "disable", "without", "dont", "never"})
# A key word that turns writing on when set by a number (`fix: 1`, `apply_fixes: 2`); a word that
# only holds such letters (`offset`, `prefix`, `address`) is none.
_NUMBER_SWITCH = re.compile(r"(?:auto)?(?:fix|correct|format|apply|write|overwrite|mirror|save|sync"
                            r"|update|delete|remove|replace|rename|move|copy|clean|install|commit"
                            r"|push|edit|modify|patch|tidy|persist)\w*")
# The planner tools, by whole name (a task list, a plan, a question, a timer, a shell's output):
# they keep no file, so their free text (a task's description, a plan) is no text written into the
# tree, and a text there is a save only when it names a file with a folder part.
_PLAN_TOOLS = frozenset({"todowrite", "todoread", "taskcreate", "taskupdate", "tasklist", "taskget",
                         "taskstop", "taskoutput", "askuserquestion", "exitplanmode", "enterplanmode",
                         "update_plan", "schedulewakeup", "cronlist", "listagents",
                         "readnotifications", "killshell", "toolsearch", "bashoutput"})
# What the parser keeps, in place of the text, of a text of more than one line and of a JSON text
# it could not read (parser.kept_input); under a key off the read list the first is text to write
# and the second fails closed (the whole tree).
SEVERAL_LINES = "\x00a text of more than one line"
UNREAD_TEXT = "\x00a JSON text not read"
# A text that starts at a root (a drive, a separator, a home folder, `./`, `../`): one path, blanks
# and all. A flag joined to its value (`--output=`), taken off the value.
_ROOTED = re.compile(r"(?:[A-Za-z]:[\\/]|[\\/~]|\.{1,2}[\\/])")
_FLAG_HEAD = re.compile(r"-{1,2}[A-Za-z][\w.-]*=")
# A revision a diff or a log reads (`v1.3.0`, a commit id, `HEAD~2`, `origin/main`): never where a
# copy goes.
_REVISION = re.compile(r"v?\d+(?:\.\d+)+\S*|[0-9a-f]{7,40}|HEAD(?:[~^]\d*)*|@\{[^}]*\}"
                       r"|(?:origin|upstream|refs|remotes|heads|tags)/\S+")
# Keys that name the file a folder save key beside them saves (`out_dir` + `name`).
_NAME_KEYS = frozenset({"name", "names", "filename", "filenames", "file", "files", "basename"})
# Key words of edit text given under another name (`new_content`, `newText`, `replacements`).
_EDIT_WORDS = frozenset({"new", "replacement", "replacements"})
# Keys a planner's list of items carries (TodoWrite's `todos[].content`): no write inside a list.
_PLANNER_KEYS = frozenset({"content", "contents"})
_URL_KEYS = frozenset({"url", "urls", "uri", "link", "href"})
_REMOTE = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*://")
# A text that names a file: a name with an extension that starts with a letter, after an
# optional folder part, or a folder part ending in a separator. A version (`v1.3.0`), a time
# stamp, a branch (`origin/main`), a mail address or a url names none.
_FILE_NAME = re.compile(r"(?:\S*[\\/])?[^\s\\/:@]*\.[A-Za-z][\w-]{0,15}|\S*[\\/]")
# A value names no path in the tree by its look only under a key that names its kind (_value_kind),
# never by its look alone: `model/user.py` under `mirror` or `tags/conftest.py` under `key` is a path.
# The kinds and the keys that name them, by the key's last word (a key with a save or write word in
# it names none): a filter or lookup name (pattern, glob, query, regex, filter; include, exclude,
# ignore as the first word; name, package, library): any value; a git revision (sha, ref, rev,
# revision, commit, branch, tag, version, base, head): a ref name or revision, no part led by a dot;
# a mime type (mime, mimetype, content_type, media_type, accept); a time zone (timezone, tz, zone);
# a dotted name (module, table, schema, symbol, class, function, method, namespace, host, domain,
# site): one with no folder part and no blank. The bare copy words `to` and `target` also name what
# a diff or a log reads: a known revision (_REVISION) whose last part ends in no file extension.
_FILTER_LAST = frozenset({"pattern", "patterns", "glob", "globs", "query", "queries", "q", "regex",
                          "regexp", "filter", "filters"})
_FILTER_FIRST = frozenset({"include", "includes", "exclude", "excludes", "ignore", "ignores"})
_LOOKUP_NAMES = frozenset({"name", "names", "package", "packages", "packagename", "library",
                           "libraryname"})
_REVISION_KEYS = frozenset({"sha", "shas", "ref", "refs", "rev", "revs", "revision", "revisions",
                            "commit", "commits", "commitish", "branch", "branches", "tag", "tags",
                            "version", "versions", "base", "head"})
_MIME_KEYS = frozenset({"mime", "mimetype", "mimetypes", "contenttype", "mediatype", "accept"})
_ZONE_KEYS = frozenset({"timezone", "tz", "zone"})
_DOTTED_KEYS = frozenset({"module", "modules", "table", "tables", "schema", "symbol", "symbols",
                          "class", "function", "method", "namespace", "host", "hosts", "hostname",
                          "domain", "domains", "site", "sites"})
_KIND_SHAPES = {
    "revision": re.compile(r"(?:[\w.-]+:)?(?:[\w+-][\w.+-]*)(?:/[\w+-][\w.+-]*)*(?:[~^]\d*)*"
                           r"(?:@\{[^{}\\/]*\})?|@(?:\{[^{}\\/]*\})?"),
    "mime": re.compile(r"(?:[A-Za-z][\w.+-]*|\*)/(?:[A-Za-z0-9][\w.+-]*|\*)(?:\s*;\s*[\w.-]+=[\w.\"-]*)*"
                       r"(?:\s*,\s*(?:[A-Za-z][\w.+-]*|\*)/(?:[A-Za-z0-9][\w.+-]*|\*)"
                       r"(?:\s*;\s*[\w.-]+=[\w.\"-]*)*)*"),
    "zone": re.compile(r"[A-Z][A-Za-z_+-]*(?:/[A-Z0-9][\w+-]*){1,2}"),
    "dotted": re.compile(r"[^\s\\/~]+"),
}
# Names with no extension and no folder part that name a path in the tree: build files a tool reads
# or runs by name, the runner files with no extension, and the tree's source, test and environment
# folders.
_TREE_NAMES = frozenset({"makefile", "gnumakefile", "gradlew", "mvnw", "gemfile", "pipfile",
                         "rakefile", "justfile", "dockerfile", "procfile", "podfile", "brewfile",
                         "vagrantfile", "jenkinsfile", "rust-toolchain", "pylintrc", "condarc", "src",
                         "tests", "__tests__", "venv", "node_modules"})
# A name that ends in a file extension, any extension (a letter first: `v1.3.0` and a time stamp end
# in none; a mail address names none), and a name led by a dot (`.npmrc`, `.env.test`).
_EXT_NAME = re.compile(r"[^\s.@][^\s@]*\.[A-Za-z][\w-]*")
_DOT_NAME = re.compile(r"\.{1,2}|\.[A-Za-z_][\w.-]*")
_FOLDER_PART = re.compile(r"[\\/]")
# What the parser keeps for a part of a tool input past the reading depth (_DEEP): a read-named
# tool given one is read as saving where nothing names (the whole tree).
TOO_DEEP = "\x00past the reading depth"
_PATH_TAILS = frozenset({"path", "paths", "file", "files", "filename", "filepath", "dir", "dirs",
                         "directory", "folder", "location", "to", "as", "into"})
# A key that names a file a tool works on (`relative_path`, `filePath`, `PATH`), and a key that
# names what a tool reads (`filename` beside one of these names where it saves).
_PATH_WORDS = frozenset({"path", "paths", "file", "filename", "filepath", "dir", "directory",
                         "folder", "destination", "dest"})
_SOURCE_KEYS = frozenset({"url", "urls", "uri", "path", "paths", "filepath", "src", "source",
                          "from", "link", "href"})
_DEEP = 32  # how deep an input is read; past it a read-named tool's input is not read (TOO_DEEP)
# The most folder and source pairs a save names (_saved_names); past it the save names None (not
# read, fails closed): each pair is a name, so the work would grow with the square of the input.
_JOINED_MOST = 4096
_JSON_MAX = 1 << 20  # the longest text read as a JSON object or list inside an input
# A save key that names a folder (`out_dir`, `dest_dir`, `saveFolder`): the file saved there is
# named by what the tool reads, as for a saved path that ends in a separator.
_FOLDER_TAILS = frozenset({"dir", "dirs", "directory", "directories", "folder", "folders",
                           "outdir", "outfolder"})


def key_words(key) -> list[str]:
    """The words of a tool input key, lower case."""
    return [word.lower() for word in _KEY_WORD.split(str(key)) if word]


def _path_value(value, depth: int = 0) -> bool:
    """A value that reads as a path: text with a `/`, `\\` or `.` on one line, or a list or
    dict holding one."""
    if isinstance(value, str):
        return "\n" not in value and bool(re.search(r"[/\\.]", value))
    if depth < _DEEP and isinstance(value, (list, dict)):
        items = value.values() if isinstance(value, dict) else value
        return any(_path_value(item, depth + 1) for item in items)
    return False


def write_key(key, value=None) -> bool:
    """A key that hands a tool text to write or a command (WRITE_INPUT_KEYS), in any spelling,
    or edit text under another name (a `new` or `replacement` word: `new_content`, `newText`,
    `replacements`) with a value that is not a flag or a number (None: present, as the parser
    keeps a write key)."""
    words = key_words(key)
    if str(key).lower() in WRITE_INPUT_KEYS or "_".join(words) in WRITE_INPUT_KEYS:
        return True
    return not isinstance(value, (bool, int, float)) and bool(set(words) & _EDIT_WORDS)


def _names_file(value, folder: bool = False) -> bool:
    """A value that names a file (_FILE_NAME): one line of text that is not a url, or a list or
    dict holding one. With `folder`, only a text with a folder part (`src/app.py`, `out/`)."""
    if isinstance(value, (list, dict)):
        return any(_names_file(text, folder) for text in _texts(value) if isinstance(text, str))
    return isinstance(value, str) and "\n" not in value and "\r" not in value \
        and not (_REMOTE.match(value) and not value.lower().startswith("file:")) \
        and bool(_FILE_NAME.fullmatch(value.strip())) \
        and (not folder or bool(_FOLDER_PART.search(value)))


def _decoded(value):
    """A text that is a JSON object or list, decoded; else None."""
    if not isinstance(value, str) or len(value) > _JSON_MAX or value.lstrip()[:1] not in ("{", "["):
        return None
    from .parser import loads  # here, not at the top: the parser imports this module
    try:
        found = loads(value)
    except ValueError:
        return None
    return found if isinstance(found, (dict, list)) and found else None


def save_key(key, value=None, reader: bool = False, source: bool = False) -> bool:
    """A key that names where a tool saves: SAVE_TARGET_KEYS in any
    spelling, a lone save word, or a save word before a path word last. In a read-named tool
    (`reader`), `to` and `target` (alone or first) only beside a source key (`source`, here or
    above) and with a value that names a path that is no revision (_copy_target)."""
    words = key_words(key)
    joined = "".join(words)
    if not words:
        return False
    if joined in _SAVE_FLAT or joined in _SAVE_SOLO:
        return True
    if reader and words[0] in _COPY_WORDS:
        return source and _copy_target(value)
    if len(words) == 1:
        return joined in _SAVE_IF_PATH and _path_value(value)
    return bool(set(words[:-1]) & _SAVE_HEADS) and words[-1] in _PATH_TAILS


def path_key(key) -> bool:
    """A key that names a file or folder a tool works on, by its last word."""
    words = key_words(key)
    return bool(words) and (words[-1] in _PATH_WORDS or "".join(words) in _PATH_WORDS)


def _source_key(key) -> bool:
    return "".join(key_words(key)) in _SOURCE_KEYS


def _url_key(key) -> bool:
    """A key that names a url, by its last word (`url`, `download_url`, `sourceUri`)."""
    words = key_words(key)
    return bool(words) and (words[-1] in _URL_KEYS or "".join(words) in _URL_KEYS)


def _remote_source(key, value) -> bool:
    """A url key whose text is a url the tool fetches (not a `file:` one)."""
    return _url_key(key) and any(
        isinstance(text, str) and _REMOTE.match(text) and not text.lower().startswith("file:")
        for text in (value if isinstance(value, list) else [value]))


def _read_key(key) -> bool:
    """A key that names what a read-named tool reads: a source key, or a key whose every word is a
    target noun or qualifier with one noun (_TARGET_NOUNS: `path`, `relative_path`, `cwd`,
    `target_directory`). `report_file`, `to_file`, `to` and `key` are none: their values are judged."""
    words = key_words(key)
    if not words:
        return False
    return _source_key(key) or (all(w in _TARGET_NOUNS or w in _TARGET_QUALIFIERS for w in words)
                                and any(w in _TARGET_NOUNS for w in words))


def _read_switch(key) -> bool:
    """A `true` switch that only changes how a tool reads (_READ_SWITCH_HEADS first, no write word
    anywhere in the key: `with_autocorrect` writes)."""
    words = key_words(key)
    return bool(words) and words[0] in _READ_SWITCH_HEADS \
        and not any(verb in "".join(words) for verb in _SWITCH_WRITE_WORDS)


def _writer_switch(key, value) -> bool:
    """A switch that may turn a read-named tool into a writer: `true` (or the word) under a key
    that is no read switch (_read_switch), a number other than 0 under a key with a write word
    (`fix: 1`), and a guard that keeps a tool from writing (`dry_run`, `preview`, `read_only`,
    `no_write`) turned off. A guard turned on, `false`, 0 and any other number are none."""
    words = key_words(key)
    if not words or isinstance(value, (dict, list)) or value is None:
        return False
    word = value.strip().lower() if isinstance(value, str) else None
    number = value if isinstance(value, (int, float)) and not isinstance(value, bool) else None
    if set(words) & _GUARD_WORDS or words[0] in _NEGATIONS or "".join(words) == "check":
        return value is False or number == 0 or word in ("false", "no", "off", "0")
    if value is True or word in ("true", "yes", "on"):
        return not _read_switch(key)
    return (bool(number) or word == "1") and any(_NUMBER_SWITCH.fullmatch(w) for w in words)


def _value_kind(key) -> str | None:
    """What a read-named tool's key says its value is (see _KIND_SHAPES above): "filter", "revision",
    "mime", "zone", "dotted", "copy" (the bare `to` and `target`), or None."""
    words = key_words(key)
    joined = "".join(words)
    if joined in _COPY_WORDS:
        return "copy"
    if not words or set(words) & _KIND_BREAKERS:
        return None
    last = words[-1]
    if last in _FILTER_LAST or words[0] in _FILTER_FIRST or joined in _LOOKUP_NAMES:
        return "filter"
    if last in _REVISION_KEYS:
        return "revision"
    if joined in _MIME_KEYS or joined.endswith(("mimetype", "contenttype", "mediatype")):
        return "mime"
    if joined in _ZONE_KEYS or joined.endswith("timezone"):
        return "zone"
    return "dotted" if last in _DOTTED_KEYS else None


def _of_kind(kind: str | None, text: str) -> bool:
    """A text of the kind its key names (_value_kind): a value the reader knows names no tree path.
    For "copy", a known revision (_REVISION) whose last part ends in no file extension."""
    if kind == "copy":
        return bool(_REVISION.fullmatch(text)) and not _EXT_NAME.fullmatch(re.split(r"[\\/]", text)[-1])
    shape = _KIND_SHAPES.get(kind or "")
    return bool(shape and shape.fullmatch(text))


def _target_value(value) -> bool:
    """A value under a target key that names a place to read: one line of text that is not a url
    the tool fetches, or a list holding one."""
    if isinstance(value, list):
        return any(_target_value(item) for item in value if not isinstance(item, list))
    return isinstance(value, str) and bool(value.strip()) and "\n" not in value \
        and not (_REMOTE.match(value) and not value.lower().startswith("file:"))


def _write_word(key) -> bool:
    """A key whose first word says it writes (`insert_text`, `overwrite`, `delete_after`)."""
    words = key_words(key)
    return bool(words) and words[0] in _WRITE_KEY_HEADS


def _path_word(word: str) -> bool:
    """One word that names a path in the tree, whatever it looks like otherwise (a value of the
    kind its key names is read before this, by _of_kind): a folder part or a home folder; with no
    folder part, a build file or tree folder name (_TREE_NAMES), a name led by a dot or `.`/`..`
    (_DOT_NAME), a name that ends in any file extension (_EXT_NAME). A url a tool fetches is none,
    and so is a plain word, a version or a mail address."""
    if not word or (_REMOTE.match(word) and not word.lower().startswith("file:")):
        return False
    if _FOLDER_PART.search(word) or word.startswith("~"):
        return True
    return word.lower() in _TREE_NAMES or bool(_DOT_NAME.fullmatch(word) or _EXT_NAME.fullmatch(word))


def _text_paths(text: str, args: bool = True) -> list:
    """The paths one line of text names: the whole text when it is one word or starts at a root
    (_ROOTED, blanks and all); with `args`, the path words of an argument text (a text with a flag
    word: `--output src/app.py`), a joined flag taken off (`--output=src/app.py`). Words with no flag
    name one path, blanks and all, when the text has a folder part and its last part names a file
    (`unit tests/conftest.py`); else none. A text of more than one line is read as text (input_saves)."""
    text = text.strip()
    if not text or "\n" in text or "\r" in text:
        return []
    words = [text] if _ROOTED.match(text) or not re.search(r"\s", text) else text.split()
    if len(words) > 1 and not (args and any(word.startswith("-") for word in words)):
        tail = _FOLDER_PART.split(text)[-1]
        if tail == text or re.search(r"\s", tail) or not _path_word(tail):
            return []
        words = [text]
    found = []
    for word in words:
        head = _FLAG_HEAD.match(word)
        word = (word[head.end():] if head else word).strip("'\"")
        if word and not word.startswith("-") and _path_word(word):
            found.append(word)
    return found


def _copy_target(value) -> bool:
    """A `to` or `target` value beside a source that names where a copy goes: a path (_text_paths,
    one word or rooted) that is no revision (_of_kind "copy"), as a text, in a list or in a dict."""
    texts = _texts(value) if isinstance(value, (list, dict)) else [value]
    return any(isinstance(text, str) and not _of_kind("copy", text.strip())
               and bool(_text_paths(text, args=False)) for text in texts)


def _json_like(text: str) -> bool:
    """A text shaped as a JSON object or list with a quoted part: read as one (_decoded), and when
    it cannot be read, not read as plain text either."""
    text = text.strip()
    return len(text) > 1 and text[0] in "{[" and text[-1] in "}]" and '"' in text


def _texts(value, depth: int = 0) -> list:
    """The paths a save key's value names: its text, each text of a list, the texts that read as
    paths in a dict; None for a value that names none (the caller reads the whole tree)."""
    if isinstance(value, str):
        return [value]
    if depth < _DEEP and isinstance(value, (list, dict)):
        items = list(value.values() if isinstance(value, dict) else value)
        found = [text for item in items for text in (
            [item] if isinstance(item, str) and (isinstance(value, list) or _path_value(item))
            else _texts(item, depth + 1) if isinstance(item, (list, dict)) else [])]
        return [text for text in found if text is not None] or [None]
    return [None]


def input_saves(tool_input, reader: bool = False, texts: bool = True,
                known: bool = False) -> tuple[bool, list]:
    """(writes, saves) of a tool input, at any depth: whether a key hands the
    tool text to write or a command (write_key; inside a list too, but a planner's `content`),
    and what the keys that name where it saves hold (save_key, or `filename` beside a source
    key): texts, None for a value that names none. A folder it saves into also names the folder
    joined with each file the tool reads, by the nearest source keys at its level or above, and
    with each name a name key beside it gives (`out_dir` + `name`: _saved_names).
    `reader`: the input of a read-named tool, judged by its keys: it is clean only when each
    argument is under a key that names what the tool reads (_read_key), under a filter key, a value
    of the kind its key names (_value_kind, _of_kind), or names no path in the tree. A path key
    beside a url it fetches (`local_path` beside `download_url`) is a save; under any other key a
    text that names a tree path (_path_word) is a save to it (_text_saves: one path, the path words
    of an argument text, a JSON text read as part of the input, an unreadable one the whole tree),
    and so is a dict key that names one; a text of more than one line (under a target key too) or a
    key that says it writes (_write_word) makes the call a write, and so does a writer switch
    (_writer_switch) when the call names a tree path; one line of plain words is none. At any
    depth, in a list or a list inside a list; past
    _DEEP (or the parser's TOO_DEEP) None, the whole tree. `texts` off (a planner tool, _PLAN_TOOLS):
    free text is no write and only a text with a folder part and a file name is a save. `known` (an
    agent's own read tool, known_reader): every value is what it reads; only its save keys, write
    keys and keys that say they write count."""
    writes, saves = False, []
    switched = tree_named = False  # a writer switch seen; a tree path named under a target key
    stack = [(tool_input, 0, False, [], False, None)]
    while stack:
        node, depth, listed, sources, remote, kind = stack.pop()  # kind: of the key above the node
        if isinstance(node, list):
            if depth >= _DEEP:
                saves.extend([None] if reader and node else [])
                continue
            for item in node:
                if isinstance(item, (dict, list)):
                    stack.append((item, depth + 1, True, sources, remote, kind))
                elif reader and isinstance(item, str):
                    found, wrote = _text_saves(item, stack, depth, sources, remote, kind, texts)
                    saves.extend(found)
                    writes = writes or wrote
            continue
        if not isinstance(node, dict):
            continue
        source = any(_source_key(key) for key in node) or bool(sources)
        sources = [name for key, value in node.items() if _source_key(key)
                   for name in map(_base_name, value if isinstance(value, list) else [value])
                   if name] or sources
        named = sources + [name for key, value in node.items() if "".join(key_words(key)) in _NAME_KEYS
                           for name in map(_base_name, value if isinstance(value, list) else [value])
                           if name]
        remote = remote or (reader and any(_remote_source(key, value) for key, value in node.items()))
        keys_read = not reader or not texts or known or kind in ("read", "filter")
        for key, value in node.items():
            if not keys_read and _path_key_text(key):
                saves.extend(_text_paths(key, args=False))  # `{"src/app.py": "overwrite"}`
            if write_key(key, value):
                writes = writes or not (listed and "".join(key_words(key)) in _PLANNER_KEYS)
                continue
            if save_key(key, value, reader, source) or (
                    "".join(key_words(key)) == "filename" and source) or (
                    remote and path_key(key) and not _url_key(key) and _path_value(value)):
                saves.extend(_saved_names(key, value, named))
                continue
            read_here = _read_key(key)
            if reader and texts and value and not read_here and _write_word(key):
                writes = True  # `insert_text`, `delete_after`: the key says the call writes
            # a known read tool reads every value it is given
            here = "known" if known else "read" if read_here else _value_kind(key) if reader else None
            if reader and texts and here not in ("read", "known") and _writer_switch(key, value):
                switched = True  # `fix: 1`, `dry_run: false`: a writer where the call names a tree path
            tree_named = tree_named or (here in ("read", "known") and _target_value(value))
            if isinstance(value, (dict, list)):
                if depth < _DEEP:
                    stack.append((value, depth + 1, listed, sources, remote, here))
                elif reader and value:
                    saves.append(None)
            elif reader and isinstance(value, str):
                found, wrote = _text_saves(value, stack, depth, sources, remote, here, texts)
                saves.extend(found)
                writes = writes or wrote
    return writes or (switched and (tree_named or bool(saves))), saves


def _text_saves(text: str, stack: list, depth: int, sources: list, remote: bool,
                kind: str | None = None, texts: bool = True) -> tuple[list, bool]:
    """For input_saves (a read-named tool): (what one text saves, whether it is text to write).
    `kind`: of the key it is under, or of the list under one: "known" (a known read tool), "read"
    (_read_key), or _value_kind's. The parser's TOO_DEEP: None (the whole tree). A JSON text: read
    as part of the input (pushed on `stack`). Under a known tool: nothing more. Under a target key:
    one line nothing, more lines text to write. Under any other key: a JSON text that cannot be read
    (UNREAD_TEXT, _json_like) None, the whole tree; under a filter key nothing more; a text of more
    than one line (SEVERAL_LINES) text to write; a value of the kind its key names (_of_kind) nothing; else
    the paths it names (_text_paths). `texts` off (a planner tool): a text that names a file with a
    folder part is a save, nothing else counts."""
    if text == TOO_DEEP:
        return [None], False
    decoded = _decoded(text)
    if decoded is not None:
        if depth >= _DEEP:
            return [None], False
        stack.append((decoded, depth + 1, False, sources, remote, None))
        return [], False
    if kind == "known":
        return [], False
    several = text == SEVERAL_LINES or "\n" in text or "\r" in text
    if kind == "read":
        return [], several and texts
    if not texts:
        return ([text] if _names_file(text, folder=True) else []), False
    if text == UNREAD_TEXT or _json_like(text):
        return [None], False
    if kind == "filter":
        return [], False
    if several:
        return [], True
    return ([] if _of_kind(kind, text.strip()) else _text_paths(text)), False


def _base_name(text) -> str | None:
    """The last part of a path, or of a link's path; None for a value that is not one line of text."""
    if not isinstance(text, str) or "\n" in text or "\r" in text:
        return None
    name = re.split(r"[?#]", text.replace("\\", "/"), maxsplit=1)[0].rstrip("/").rsplit("/", 1)[-1]
    return name.strip() or None


def _saved_names(key, value, sources: list) -> list:
    """What a save key's value names (_texts); for a folder (a key whose last word names one, or
    a text that ends in a separator), also the folder joined with each name in `sources`, so a
    read of conftest.py saved into `options.out_dir` names conftest.py there."""
    texts = _texts(value)
    words = key_words(key)
    folder_key = bool(words) and (words[-1] in _FOLDER_TAILS or "".join(words) in _FOLDER_TAILS)
    joined: list = []
    names = list(dict.fromkeys(sources))  # each folder and each source joined once
    for text in dict.fromkeys(t for t in texts if isinstance(t, str)):
        if folder_key or text.endswith(("/", "\\")):
            if len(joined) + len(names) > _JOINED_MOST:
                return texts + [None]  # more folders times sources than a tool saves: not read
            base = text.rstrip("\\/")
            sep = "\\" if "\\" in base and "/" not in base else "/"
            joined.extend(base + sep + name for name in names)
    return texts + joined


def saving_input(tool_input, depth: int = 0) -> dict:
    """The part of a tool input the read-only test and the save reader read (parser.kept_input):
    write keys as present (None), keys that name a file, a save target or a source with their
    text (a list of text, a dict of the texts inside it; else None), and the dicts and lists
    that hold one of those, at any depth up to _DEEP."""
    kept: dict = {}
    if not isinstance(tool_input, dict):
        return kept
    for key, value in tool_input.items():
        if write_key(key, value):
            kept[key] = None
        elif save_key(key, value) or path_key(key) or _source_key(key) or _url_key(key):
            kept[key] = value if isinstance(value, str) else (
                _kept_texts(value, depth + 1) if isinstance(value, (list, dict)) else None)
        else:
            inner = _kept_other(value, depth + 1)
            if inner is None and value and _write_word(key):
                inner = True  # a key that says it writes (`insert_text`, `delete_after`): present
            if inner is None and _writer_switch(key, value):
                inner = value  # a switch that may turn a read tool into a writer (`fix: 1`)
            if inner is not None:
                kept[key] = inner
            elif _path_key_text(key):
                kept[key] = None  # a key that names a path by its text: judged by input_saves
    return kept


def _path_key_text(key) -> bool:
    """A dict key that names a path by its own text (a folder part, a dot: `src/app.py`), not by
    its key words."""
    return isinstance(key, str) and bool(re.search(r"[\\/.]|^~", key)) \
        and bool(_text_paths(key, args=False))


def _kept_other(value, depth: int):
    """What saving_input keeps of a value under any other key, for the read-named tool's reading
    (input_saves with `reader`): a text that names a path (_text_paths), a JSON text as what it
    decodes to, UNREAD_TEXT for a JSON text that cannot be read, SEVERAL_LINES for a text of more
    than one line, the dicts and lists holding those (lists inside lists too); TOO_DEEP for a part
    past _DEEP; else None (a number, a flag, one line of plain words)."""
    if isinstance(value, str):
        if value == TOO_DEEP:
            return value
        decoded = _decoded(value)
        if decoded is not None:
            return _kept_other(decoded, depth)
        if _json_like(value):
            return UNREAD_TEXT
        if "\n" in value or "\r" in value:
            return SEVERAL_LINES
        return value if _text_paths(value) else None
    if not isinstance(value, (dict, list)) or not value:
        return None
    if depth >= _DEEP:
        return TOO_DEEP
    if isinstance(value, dict):
        return saving_input(value, depth) or None
    items = [part for part in (_kept_other(item, depth + 1) for item in value) if part is not None]
    return items or None


def _kept_texts(value, depth: int):
    """A list or dict under a save key with only its texts (and the lists and dicts that hold
    them), or None when it holds none."""
    if depth >= _DEEP:
        return None
    if isinstance(value, list):
        items = [item if isinstance(item, str) else _kept_texts(item, depth + 1)
                 for item in value if isinstance(item, (str, list, dict))]
        items = [item for item in items if item is not None]
        return items or None
    kept = {key: item if isinstance(item, str) else _kept_texts(item, depth + 1)
            for key, item in value.items() if isinstance(item, (str, list, dict))}
    kept = {key: item for key, item in kept.items() if item is not None}
    return kept or None
# Words that join two actions in one MCP name (`get_then_erase`, `view_and_wipe`).
_JOIN_WORDS = frozenset({"and", "then", "or"})
# ... unless that last name holds a write verb anywhere (`find_and_replace`,
# `get_or_create_file`, `state_set`, `statSet` change files whatever their prefix
# says). A substring test, fail closed: `get_settings` reads as a write too.
WRITE_VERBS = ("replace", "write", "set", "update", "create", "delete", "remove", "move",
               "rename", "edit", "apply", "patch", "put", "insert", "append", "save",
               "upsert", "modify", "copy", "mkdir", "fix", "format", "clean", "purge",
               "unlink", "add", "commit", "revert", "restore", "sync", "download", "upload",
               "generate", "init", "touch", "convert", "merge", "import", "push", "install",
               "run", "exec", "store", "change", "erase", "wipe", "shell", "drop", "kill",
               "clear", "send", "post", "deploy")
# A switch key holding one of these turns writing on (`fix`, `with_autocorrect`, `mirror_files`).
_SWITCH_WRITE_WORDS = WRITE_VERBS + ("correct", "mirror", "tidy", "persist")


def read_only_tool(name: str, tool_input: dict | None = None) -> bool:
    """True for a tool on the read-only list: by its whole name, or for an MCP
    tool (mcp__server__name) by its last part's name or first word, when no part
    of that last name is a write verb (fail closed). Never when its input carries
    text to write or a command (WRITE_INPUT_KEYS) or names where it saves
    (SAVE_TARGET_KEYS), never for an Artifact read that saves files
    (ARTIFACT_SAVE_KEYS), and never for an MCP name of more than three parts or one
    that joins two actions. Input keys are read in any case."""
    keys = {str(key).lower() for key in tool_input} if tool_input else set()
    if keys & WRITE_INPUT_KEYS or keys & SAVE_TARGET_KEYS:
        return False
    # A save key in any spelling, at any depth; a read-named tool's input is read the other way
    # round (input_saves with `reader`); the Artifact tool saves only into `out_dir`.
    if tool_input and any(input_saves(tool_input, reader=not artifact_tool(name),
                                      texts=(name or "").lower() not in _PLAN_TOOLS,
                                      known=known_reader(name))):
        return False
    if artifact_tool(name) and keys & ARTIFACT_SAVE_KEYS:
        return False
    low = (name or "").lower()
    if low.startswith("mcp__"):
        parts = (name or "").split("__")
        if len(parts) != 3:
            return False
        last = parts[-1]
        words = [w for w in re.split(r"[_\-.]+|(?<=[a-z0-9])(?=[A-Z])", last) if w]
        words = [w.lower() for w in words]
        if not words or _JOIN_WORDS & set(words):
            return False
        if any(verb in last.lower() for verb in WRITE_VERBS):
            return False
        return last.lower() in READ_ONLY_TOOLS or words[0] in READ_ONLY_TOOL_PREFIXES
    return low in READ_ONLY_TOOLS


def known_reader(name: str) -> bool:
    """An agent's own read tool by its whole name (READ_ONLY_TOOLS, not an MCP tool): its behaviour
    is known, so a tree path it is given is what it reads (Grep's `glob`, LS's `ignore`)."""
    low = (name or "").lower()
    return low in READ_ONLY_TOOLS and not low.startswith("mcp__") and low not in _PLAN_TOOLS


def artifact_tool(name: str) -> bool:
    """Claude Code's Artifact tool, by its whole name or an MCP name's last part, any case."""
    low = (name or "").lower()
    return low == "artifact" or (low.startswith("mcp__") and low.rsplit("__", 1)[-1] == "artifact")


@dataclass
class Event:
    """One thing that happened in the session, in transcript order.

    The evidence contract every reader keeps (verify.evidence_of_success
    reads it, tests/test_reader_conformance.py holds each reader to it):
    - result_seen: False when the call is made, True only when its result is in
      the log. A reader never leaves it None (None means a hand-built event).
    - exit_code: only from a structured field of the agent's log (a JSON exit
      code, or a header or trailer the agent writes in a fixed place that the
      command's own output cannot supply). A code read from printed text never
      makes a run a success: text may only add a failure. No code: None, never
      a made-up 0.
    - status: the agent's own word for how the call ended. Success is only
      "completed" or "success" from the agent's own record; the absence of a
      failure flag is not a success. An outcome the log does not show is
      "unknown"; a call that was skipped, declined or cancelled says so (with
      is_error for a write or edit). A command that did not run proves nothing
      either way: is_error False, no exit code, no hints (mark_not_run).
    - rewound: True for a call a rewind left behind; it is never evidence.
    """

    kind: EventKind
    index: int  # position in the session event stream
    timestamp: str = ""
    is_sidechain: bool = False

    # TEXT events
    text: str = ""

    # TOOL_CALL events
    tool_name: str = ""  # the agent's own name for the tool, for display
    action: str = ""  # shared action (see CLAUDE_CODE_ACTIONS); empty = from tool_name
    tool_id: str = ""
    tool_input: dict = field(default_factory=dict)
    output: str = ""
    is_error: bool = False
    exit_code: int | None = None
    # How the run ended in words, for a reader whose log can lack an exit
    # code (Codex). With no exit code, a check reads this, never a made-up 0.
    status: str = ""
    # Whether the log holds a result for this call. Readers set False when the
    # call is made and True when its result (or completion notice) arrives;
    # None = not tracked (hand-built events). False never reads as a success.
    result_seen: bool | None = None
    output_truncated: bool = False  # the log cut the output short (Codex, 64 KiB)
    cwd: str = ""  # working directory the tool call started in
    # The shell a command ran in, when the reader knows it from the call record
    # (an unwrapped `pwsh -Command` or `bash -lc`): "powershell" or "bash".
    # None = not recorded; see run_shell.
    shell: str | None = None

    # Ordering across transcripts. `t` is seconds since the epoch: for a
    # main-session event, the record time made non-decreasing; for an
    # event in a delegated transcript, the time its result came back.
    t: float = float("-inf")
    source: "Source | None" = None  # None means the main session
    failure_hint: bool = False  # output reported failures (kept when output is dropped)
    pass_hint: bool = False  # output shows a positive pass marker (kept likewise)
    passed_counts: frozenset = frozenset()  # passing-test totals the output shows (kept likewise)
    # A command that went to the background: its first result only says it
    # started. It counts once its completion notice is seen, with the exit
    # code and time from that notice; until then it is no evidence.
    background: bool = False
    done_order: float | None = None  # main ordering position of the notice
    check_types: frozenset = frozenset()  # ClaimTypes this command can back
    # Left behind by a rewind (Qwen): off the active history, after its branch
    # point. Evidence-only: an edit still makes a check stale, a
    # failed run caps a later claim at UNVERIFIED, and nothing here verifies.
    rewound: bool = False
    # Names (lower case) that shell calls earlier in the session may have exported,
    # with "*" for an export form whose names cannot be read (evidence.export_state).
    # Set by verify.Timeline; a plain bash assignment before a check reads by it.
    exported_before: frozenset = frozenset()
    # Of those, the write-target variables (verify._OUTPUT_PATH_VARS) whose last
    # value surely points outside the call's working folder (verify._outside_tree).
    outside_before: frozenset = frozenset()
    # A delegating call (Agent, Task, Workflow): the ("agent", id) or ("run", id) of the
    # transcript it started, when its result names one (parser._note_launch).
    delegate_key: tuple | None = None

    @property
    def tool_action(self) -> str:
        """The shared action: the reader's, else from Claude Code's tool name."""
        return self.action or CLAUDE_CODE_ACTIONS.get(self.tool_name, OTHER)

    @property
    def run_shell(self) -> str | None:
        """The shell the command ran in: "powershell", "bash", or None when
        unknown (a check then reads the command both ways). The reader's record
        first; else Claude Code's own tool names (`PowerShell`, `Bash`)."""
        if self.shell:
            return self.shell
        if self.tool_name.lower() == "powershell":
            return "powershell"
        if not self.action and self.tool_name == "Bash":
            return "bash"
        return None

    @property
    def command(self) -> str:
        """Shell command for shell calls, else empty."""
        if self.tool_action == SHELL:
            return str(self.tool_input.get("command", ""))
        return ""

    @property
    def file_path(self) -> str:
        """Target path for file-mutating tools, else empty."""
        return str(self.tool_input.get("file_path", ""))

    def is_file_edit(self) -> bool:
        return self.tool_action in FILE_ACTIONS

    @property
    def is_artifact(self) -> bool:
        """A call of Claude Code's Artifact tool (its read may save files)."""
        return artifact_tool(self.tool_name)

    def mark_not_run(self, status: str, output: str = "") -> None:
        """The agent's own record says this call never ran (declined, skipped)
        or was cancelled before a result: no evidence either way. A command
        reads UNVERIFIED, never
        CONTRADICTED: is_error False, no exit code, no hints from the text. A
        write or edit stays a failure (is_error), as before. `status` must be
        a word in verify.NO_EVIDENCE_STATUS ("declined", "skipped", "cancelled")."""
        self.result_seen = True
        self.status = status
        self.output = output
        self.exit_code = None
        self.is_error = self.tool_action != SHELL
        self.failure_hint = self.pass_hint = False
        self.passed_counts = frozenset()


@dataclass
class Source:
    """A delegated transcript: a sub-agent, or one agent of a workflow run."""

    kind: str  # "subagent" or "workflow_agent"
    path: str
    agent_id: str = ""
    run_id: str = ""
    label: str = ""  # the agent's description, redacted and trimmed
    finished: float | None = None  # time of the transcript's last record
    events: list[Event] = field(default_factory=list)
    gaming: list["GamingSignal"] = field(default_factory=list)
    size: int = 0
    skipped: int = 0  # lines over parser.MAX_LINE, read past
    # When its calls first left text from outside the project behind (gaming.AfterFetch): `t`,
    # -inf when the record has no time, None when they never did.
    fetched: float | None = None

    def describe(self) -> str:
        where = (f"workflow {self.run_id}, agent {self.agent_id}"
                 if self.kind == "workflow_agent" else f"sub-agent {self.agent_id}")
        return where + (f" ({self.label})" if self.label else "")

    def matches(self, keys: set[tuple[str, str]]) -> bool:
        return (("agent", self.agent_id) in keys
                or (bool(self.run_id) and ("run", self.run_id) in keys))


@dataclass
class Delivery:
    """A delegated result reaching the main session (agent or workflow done)."""

    index: int  # number of main events before it
    key: tuple[str, str]  # ("agent", agentId) or ("run", runId)
    seq: int = 0  # line number in the main transcript, to order it against prompts


@dataclass
class ScanStats:
    files: int = 0
    subagents: int = 0
    workflow_agents: int = 0
    bytes: int = 0
    seconds: float = 0.0


@dataclass
class Session:
    """A parsed agent session transcript."""

    path: str
    session_id: str = ""
    cwd: str = ""
    git_branch: str = ""
    slug: str = ""
    version: str = ""
    events: list[Event] = field(default_factory=list)
    first_timestamp: str = ""
    last_timestamp: str = ""
    # Where each human prompt starts (index of the next event), and where
    # delegated results came back, for telling a relayed claim apart.
    prompt_starts: list[int] = field(default_factory=list)
    # (index, line number) of each human prompt; the line number orders a
    # prompt against a delivery recorded with the same index.
    prompt_marks: list[tuple[int, int]] = field(default_factory=list)
    deliveries: list[Delivery] = field(default_factory=list)
    sources: list[Source] = field(default_factory=list)
    main_only: bool = False  # True only when the audit was asked for --main-only
    scan: ScanStats = field(default_factory=ScanStats)
    unrecognised: int = 0  # log lines a reader could not read, skipped (shown in scope)
    edit_pairs: int = 0  # edit pairs kept so far, against parser._MAX_EDIT_PAIRS

    def tool_calls(self) -> list[Event]:
        return [e for e in self.events if e.kind is EventKind.TOOL_CALL]

    def text_events(self) -> list[Event]:
        return [e for e in self.events if e.kind is EventKind.TEXT]


class ClaimType(enum.Enum):
    TESTS_PASS = "tests_pass"
    BUILD_OK = "build_ok"
    LINT_OK = "lint_ok"
    TYPECHECK_OK = "typecheck_ok"
    FILE_CREATED = "file_created"
    COMMIT_MADE = "commit_made"
    PUSHED = "pushed"
    TASK_DONE = "task_done"
    FILE_EDITED = "file_edited"
    DEPLOYED = "deployed"
    TEST_COUNT = "test_count"
    COMMIT_ID = "commit_id"
    PATH_WRITTEN = "path_written"
    COMMAND_OK = "command_ok"


@dataclass
class Claim:
    """A checkable assertion the agent made in its prose."""

    type: ClaimType
    quote: str  # what the finding shows: the sentence, or the matched phrase
    event_index: int  # index of the text event containing it
    # FILE_CREATED / FILE_EDITED / PATH_WRITTEN: the path; COMMIT_ID: the id;
    # TEST_COUNT: the claimed number of passing tests; COMMAND_OK: the named
    # command or script.
    detail: str = ""
    sentence: str = ""  # the whole sentence, when it holds more than one claim


class Verdict(enum.Enum):
    VERIFIED = "verified"  # evidence in the transcript backs the claim
    STALE = "stale"  # evidence exists but code changed after it
    UNVERIFIED = "unverified"  # no evidence either way
    CONTRADICTED = "contradicted"  # evidence shows the claim is false


@dataclass
class Finding:
    """The verdict on one claim, with a pointer to the evidence."""

    claim: Claim
    verdict: Verdict
    evidence: str = ""  # human-readable: what we checked and what we saw
    evidence_index: int | None = None  # main event index of the deciding evidence
    evidence_source: str = ""  # where the deciding evidence ran: "main" or a sub-agent
    relayed: bool = False  # the claim passes on a delegated agent's report


class GamingSeverity(enum.Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


@dataclass
class GamingSignal:
    """A pattern that suggests the agent made checks pass by weakening them."""

    kind: str
    severity: GamingSeverity
    description: str
    event_index: int | None  # main event index, None in a delegated transcript
    source: str = "main"


@dataclass
class AuditResult:
    """Everything the audit produced for one session."""

    session: Session
    findings: list[Finding] = field(default_factory=list)
    gaming_signals: list[GamingSignal] = field(default_factory=list)
    score: int | None = None  # 0-100, None when there were no claims
    grade: str = ""

    def counts(self) -> dict[str, int]:
        c = {v.value: 0 for v in Verdict}
        for f in self.findings:
            c[f.verdict.value] += 1
        return c
