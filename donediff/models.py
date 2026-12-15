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
# its input or an mcp__ prefix (0.6.0, R5; a sub-agent call whose transcript was read
# whole is read through that transcript instead). The agents' own tools, by the names
# their readers record:
READ_ONLY_TOOLS = frozenset({
    # Claude Code
    "read", "grep", "glob", "ls", "notebookread", "webfetch", "websearch", "todowrite",
    "todoread", "bashoutput", "taskoutput", "toolsearch", "listmcpresourcestool",
    "readmcpresourcetool",
    # Claude Code tools that plan, ask, list or schedule and write no project file
    # (0.6.0, round 23): the task list (create, update, list, get, stop a task), a
    # question to the user, plan mode in and out, the agent and notice lists, the cron
    # list, the language server's reads, stopping a background shell, a wake-up timer,
    # publishing a page from a file it reads or reading a published page (its read with
    # `path` or `paths` saves files, so that form is an edit: round 24). Skill,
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
# these only reads (round 23: a whole word, so `statue` or `getshell` is no read).
READ_ONLY_TOOL_PREFIXES = ("read", "list", "get", "search", "find", "view", "stat",
                           "directory")
# A tool input that carries one of these keys hands the tool text to write or a
# command to run: an edit whatever the tool's name (round 23).
WRITE_INPUT_KEYS = frozenset({"content", "contents", "new_string", "old_string", "new_source",
                              "edits", "command", "cmd", "commands", "script", "code", "patch",
                              "diff"})
# A tool input key that names where a tool saves what it reads: any read-only-named tool
# given one writes a file, so it is an edit whatever its name says (round 24, row 173).
SAVE_TARGET_KEYS = frozenset({"out_dir", "output_dir", "outdir", "output_path", "output_file",
                              "save_path", "save_to", "save_as", "download_path", "dest",
                              "destination", "target_path", "target_file"})
# Claude Code's Artifact reads a published page; with `path` or `paths` its read saves the
# published files into `out_dir` (round 24, row 173). Round 25 (C11): with no `out_dir` it saves
# them into its own folder in Claude's scratchpad, outside the tree: only `out_dir` saves there.
ARTIFACT_SAVE_KEYS = frozenset({"out_dir"})
# Round 25, row 190: a tool input key read by its words (camel case, snake case, kebab case, dots,
# any case), so `outputPath`, `save-as`, `OUTPUT_PATH` and `output_path` read alike.
_KEY_WORD = re.compile(r"[_\-.\s]+|(?<=[a-z0-9])(?=[A-Z])")
_SAVE_FLAT = frozenset(key.replace("_", "") for key in SAVE_TARGET_KEYS)
# A lone word that names where a tool saves; and lone words that also name other things
# (`output: json`, `target: production`), a save only when the value reads as a path.
_SAVE_SOLO = frozenset({"out", "outfile", "outdir", "outpath", "outfolder", "saveas", "saveto",
                        "savepath", "writeto", "exportto", "exportpath", "downloadto"})
_SAVE_IF_PATH = frozenset({"output", "to", "target", "into", "save", "export", "download"})
# A save word before a path word last (`export_path`, `download_to`, `outFile`, `destPath`).
_SAVE_HEADS = frozenset({"out", "output", "save", "saved", "dest", "destination", "target",
                         "export", "download", "write", "store"})
_PATH_TAILS = frozenset({"path", "paths", "file", "files", "filename", "filepath", "dir", "dirs",
                         "directory", "folder", "location", "to", "as", "into"})
# A key that names a file a tool works on (`relative_path`, `filePath`, `PATH`), and a key that
# names what a tool reads (`filename` beside one of these names where it saves).
_PATH_WORDS = frozenset({"path", "paths", "file", "filename", "filepath", "dir", "directory",
                         "folder", "destination", "dest"})
_SOURCE_KEYS = frozenset({"url", "urls", "uri", "path", "paths", "filepath", "src", "source",
                          "from", "link", "href"})
_DEEP = 6  # how deep an input is read; past it nothing more is named
# A save key that names a folder (`out_dir`, `dest_dir`, `saveFolder`): the file saved there is
# named by what the tool reads (round 25, row 190), as for a saved path that ends in a separator.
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


def write_key(key) -> bool:
    """A key that hands a tool text to write or a command (WRITE_INPUT_KEYS), in any spelling."""
    return str(key).lower() in WRITE_INPUT_KEYS or "_".join(key_words(key)) in WRITE_INPUT_KEYS


def save_key(key, value=None) -> bool:
    """A key that names where a tool saves (round 25, row 190): SAVE_TARGET_KEYS in any
    spelling, a lone save word, or a save word before a path word last."""
    words = key_words(key)
    joined = "".join(words)
    if not words:
        return False
    if joined in _SAVE_FLAT or joined in _SAVE_SOLO:
        return True
    if len(words) == 1:
        return joined in _SAVE_IF_PATH and _path_value(value)
    return bool(set(words[:-1]) & _SAVE_HEADS) and words[-1] in _PATH_TAILS


def path_key(key) -> bool:
    """A key that names a file or folder a tool works on, by its last word."""
    words = key_words(key)
    return bool(words) and (words[-1] in _PATH_WORDS or "".join(words) in _PATH_WORDS)


def _source_key(key) -> bool:
    return "".join(key_words(key)) in _SOURCE_KEYS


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


def input_saves(tool_input) -> tuple[bool, list]:
    """(writes, saves) of a tool input, at any depth (round 25, row 190): whether a key hands the
    tool text to write or a command (write_key, at the top or in a nested dict, not inside a list:
    a planner's list of items carries `content`), and what the keys that name where it saves
    hold (save_key, or `filename` beside a source key): texts, None for a value that names none.
    A folder it saves into also names the folder joined with each file the tool reads, by the
    nearest source keys at its level or above (_saved_names)."""
    writes, saves = False, []
    stack = [(tool_input, 0, False, [])]
    while stack:
        node, depth, listed, sources = stack.pop()
        if isinstance(node, list):
            if depth < _DEEP:
                stack.extend((item, depth + 1, True, sources) for item in node
                             if isinstance(item, (dict, list)))
            continue
        if not isinstance(node, dict):
            continue
        source = any(_source_key(key) for key in node)
        sources = [name for key, value in node.items() if _source_key(key)
                   for name in map(_base_name, value if isinstance(value, list) else [value])
                   if name] or sources
        for key, value in node.items():
            if write_key(key):
                writes = writes or not listed
            elif save_key(key, value) or ("".join(key_words(key)) == "filename" and source):
                saves.extend(_saved_names(key, value, sources))
            elif depth < _DEEP and isinstance(value, (dict, list)):
                stack.append((value, depth + 1, listed, sources))
    return writes, saves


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
    joined = []
    for text in texts:
        if isinstance(text, str) and (folder_key or text.endswith(("/", "\\"))):
            base = text.rstrip("\\/")
            sep = "\\" if "\\" in base and "/" not in base else "/"
            joined.extend(base + sep + name for name in sources)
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
        if write_key(key):
            kept[key] = None
        elif save_key(key, value) or path_key(key) or _source_key(key):
            kept[key] = value if isinstance(value, str) else (
                _kept_texts(value, depth + 1) if isinstance(value, (list, dict)) else None)
        elif depth < _DEEP and isinstance(value, dict):
            inner = saving_input(value, depth + 1)
            if inner:
                kept[key] = inner
        elif depth < _DEEP and isinstance(value, list):
            inner = [part for part in (saving_input(item, depth + 1) for item in value
                                       if isinstance(item, dict)) if part]
            if inner:
                kept[key] = inner
    return kept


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


def read_only_tool(name: str, tool_input: dict | None = None) -> bool:
    """True for a tool on the read-only list: by its whole name, or for an MCP
    tool (mcp__server__name) by its last part's name or first word, when no part
    of that last name is a write verb (fail closed). Never when its input carries
    text to write or a command (WRITE_INPUT_KEYS) or names where it saves
    (SAVE_TARGET_KEYS), never for an Artifact read that saves files
    (ARTIFACT_SAVE_KEYS), and never for an MCP name of more than three parts or one
    that joins two actions (rounds 23 and 24). Input keys are read in any case."""
    keys = {str(key).lower() for key in tool_input} if tool_input else set()
    if keys & WRITE_INPUT_KEYS or keys & SAVE_TARGET_KEYS:
        return False
    if tool_input and any(input_saves(tool_input)):  # round 25, row 190: any spelling, any depth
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
    # Round 25, C11: of those, the write-target variables (verify._OUTPUT_PATH_VARS) whose last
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
        """A call of Claude Code's Artifact tool (its read may save files, round 24)."""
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
