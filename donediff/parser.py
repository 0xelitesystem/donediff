"""Parse Claude Code session transcripts (JSONL) into a Session.

Format notes (observed against Claude Code 2.x transcripts):
- Each line is a JSON object with a top-level "type".
- "assistant" records carry message.content: a list of blocks, where
  type=="text" is prose and type=="tool_use" is a tool invocation
  (id / name / input).
- "user" records carry tool results: message.content blocks with
  type=="tool_result" reference the tool_use id and include is_error.
  A sibling top-level "toolUseResult" holds richer data (stdout/stderr
  dict on success, or an "Error: Exit code N" string on failure).
- Other record types (system, attachment, file-history-snapshot, ...)
  are not needed for auditing and are skipped.
- Delegation: an Agent/Task tool result carries toolUseResult.agentId, a
  Workflow tool result carries toolUseResult.runId (wf_...). Either may
  be "async_launched", in which case the result arrives later as a user
  message that starts with <task-notification> and names the launching
  <tool-use-id>. Those points are recorded as Deliveries.
- Background shell commands: a Bash call with run_in_background (or one
  moved to the background after its timeout) first returns only "Command
  running in background with ID: ..." and toolUseResult.backgroundTaskId.
  That is not a result. The command counts as evidence only once its
  <task-notification> arrives (as a user message, an attachment or a
  queue-operation record), with the exit code and time from that notice.
  Only the backgroundTaskId field marks such a launch: the result's text
  can hold the command's own output, so words in it never set a run aside
  or give a task id. A result Claude Code already recorded as failed stays
  failed, whatever a later notice says.
"""

from __future__ import annotations

import calendar
import json
import os
import re
from pathlib import Path

from .evidence import PASS_IN_OUTPUT, check_types, failure_hints, log_int, passed_counts
from .models import (ARTIFACT_SAVE_KEYS, CLAUDE_CODE_ACTIONS, SAVE_TARGET_KEYS, SHELL, saving_input,
                     WRITE_INPUT_KEYS, Delivery, Event, EventKind, Session)

MAX_LINE = 32 * 1024 * 1024  # bytes (characters in text mode) of one line; longer is skipped
MAX_FILE = 512 * 1024 * 1024  # bytes of one Claude Code transcript; a larger one is not read


def lines(fh, limit: int):
    """Each line of a file (bytes or text mode), or None for a line longer
    than `limit`: it is read past in `limit`-sized pieces, never held whole."""
    while True:
        line = fh.readline(limit + 1)
        if not line:
            return
        newline = "\n" if isinstance(line, str) else b"\n"
        if len(line) > limit and not line.endswith(newline):
            while line and not line.endswith(newline):
                line = fh.readline(limit + 1)
            yield None
            continue
        yield line


# A byte cap is no allocation cap: "[{},{},...]" costs about 30 times its
# size once parsed. A document over _COUNT_FROM bytes is refused when it
# holds more than MAX_VALUES values. With strings cut out, every
# value adds one "," "[" or "{", so the count is exact enough to bound the
# parse at about MAX_VALUES * 200 bytes plus the text itself; real logs hold
# far fewer values for their size (prose, code and output are strings).
# Strings are cut in linear time: escapes go first, so every quote
# left opens or closes a string and a string is a quote pair with no quote
# inside. One regex that skipped escapes restarted at each quote of an
# unterminated string (a line cut mid-write): minutes on one 1 MiB line.
MAX_VALUES = 1_000_000
_COUNT_FROM = 1024 * 1024
_ESCAPE = re.compile(r"\\.", re.S)
_ESCAPE_BYTES = re.compile(rb"\\.", re.S)
_QUOTED = re.compile(r'"[^"]*"')
_QUOTED_BYTES = re.compile(rb'"[^"]*"')


def too_many_values(text) -> bool:
    """True when a JSON text (str or bytes) over _COUNT_FROM holds more than MAX_VALUES values."""
    if len(text) < _COUNT_FROM:
        return False
    if isinstance(text, str):
        bare = _QUOTED.sub("", _ESCAPE.sub("", text))
        return bare.count(",") + bare.count("[") + bare.count("{") > MAX_VALUES
    bare = _QUOTED_BYTES.sub(b"", _ESCAPE_BYTES.sub(b"", text))
    return bare.count(b",") + bare.count(b"[") + bare.count(b"{") > MAX_VALUES


def loads(text):
    """json.loads, with a too-deep document raised as ValueError
    and one with too many values for its size likewise.

    The one place donediff parses JSON: every caller's `except ValueError`
    then counts a nested-bomb line as unreadable instead of crashing. A
    guard test fails if a bare json.loads or json.load appears elsewhere.
    """
    if isinstance(text, (bytes, bytearray)):
        # Decoded here, as json.loads would, so the value count reads the
        # text and not UTF-16 or UTF-32 bytes it cannot read.
        # A bad byte raises UnicodeDecodeError, a ValueError.
        text = text.decode(json.detect_encoding(text), "surrogatepass")
    if too_many_values(text):
        raise ValueError("JSON holds too many values")
    try:
        return json.loads(text)
    except RecursionError as exc:
        raise ValueError("JSON nested too deep") from exc


# The tool input keys the engine reads: Event.command and Event.file_path,
# the edit pairs and the written content gaming.py checks. A Claude Code
# event keeps only these, as text, so padding elsewhere in a tool input is
# not held for the whole audit (25x the file size in memory).
_INPUT_KEYS = ("command", "file_path", "content", "old_string", "new_string")
# Other names a tool gives the file it writes (verify.tool_paths), kept as given when
# text (`paths`: a list of text), else None, so a value that is no path is never read
# as one.
_PATH_KEYS = ("path",         # MCP filesystem write_file / edit_file, Cline and Goose editors
              "filePath",     # OpenCode write, edit and multiedit
              "destination")  # MCP filesystem move_file
_PATH_LIST_KEYS = ("paths",)  # MCP filesystem read_multiple_files
# The keys models.read_only_tool reads, in any spelling: a key that hands a
# tool text to write or a command, or one that names where it saves. A save key is kept as a
# path (text, or a list of text, else None); any other only as present (None): its text is
# not held. `edits` stays as kept below: the editors' list, or nothing.
_READ_TEST_KEYS = (WRITE_INPUT_KEYS - {"edits"}) | SAVE_TARGET_KEYS | ARTIFACT_SAVE_KEYS
_SAVE_KEYS = SAVE_TARGET_KEYS | ARTIFACT_SAVE_KEYS
_EDIT_KEYS = ("old_string", "new_string")
# Edit pairs kept per session: one kept pair costs about 15 times its
# JSON, so 512 MiB of tiny MultiEdit pairs held 7.6 GB. Past the budget a
# call's pairs are dropped and the call counted unreadable; a real MultiEdit
# holds a handful of pairs. About 50 MB at most. One budget per session,
# shared by its transcript, its sub-agent transcripts and every reader that
# keeps an edit list.
_MAX_EDIT_PAIRS = 200_000


def over_edit_budget(session: Session, tool_input) -> bool:
    """True when this tool input's edit list takes the session past
    _MAX_EDIT_PAIRS: the list is then dropped and the caller counts the call
    unreadable."""
    edits = tool_input.get("edits") if isinstance(tool_input, dict) else None
    if not isinstance(edits, list):
        return False
    session.edit_pairs += len(edits)
    if session.edit_pairs <= _MAX_EDIT_PAIRS:
        return False
    del tool_input["edits"]
    return True


def kept_input(tool_input, edits: bool = True) -> dict:
    """The part of a tool_use input the engine reads. A reader's
    tool it does not model (action OTHER) passes edits=False: only a
    MultiEdit's pairs are ever read."""
    if not isinstance(tool_input, dict):
        return {}
    kept = {key: _text(tool_input[key]) for key in _INPUT_KEYS if key in tool_input}
    for key in _PATH_KEYS + _PATH_LIST_KEYS:
        if key in tool_input:
            value = tool_input[key]
            listed = isinstance(value, list) and all(isinstance(v, str) for v in value)
            kept[key] = (list(value) if listed else None) if key in _PATH_LIST_KEYS \
                else (value if isinstance(value, str) else None)
    pairs = tool_input.get("edits") if edits else None
    if isinstance(pairs, list):
        kept["edits"] = [{key: _text(edit[key]) for key in _EDIT_KEYS if key in edit}
                         for edit in pairs
                         if isinstance(edit, dict) and any(edit.get(key) for key in _EDIT_KEYS)]
    for key, value in tool_input.items():
        low = str(key).lower()
        if key in kept or low not in _READ_TEST_KEYS:
            continue
        if low in _SAVE_KEYS:
            listed = isinstance(value, list) and all(isinstance(v, str) for v in value)
            kept[key] = value if isinstance(value, str) else list(value) if listed else None
        else:
            kept[key] = None
    # Every key the read-only test and the save reader read, in any spelling and
    # at any depth (`outputPath`, `options.out_dir`, `Edits`, edits as text, `relative_path`).
    for key, value in saving_input(tool_input).items():
        kept.setdefault(key, value)
    return kept


def _text(value) -> str:
    return value if isinstance(value, str) else str(value)


_EXIT_CODE_RE = re.compile(r"[Ee]xit code:? (\d+)")
# Where Claude Code writes the code: the head of the result text.
_EXIT_CODE_HEAD_RE = re.compile(r"\s*(?:Error: )?[Ee]xit code:? (\d+)")
_TS_RE = re.compile(
    r"(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2}):(\d{2})(?:\.(\d{1,9}))?"
    r"\s*(Z|[+-]\d{2}:?\d{2})?$"
)
_DELEGATING_TOOLS = ("Agent", "Task", "Workflow")
_RUN_ID_RE = re.compile(r"\b(wf_[0-9A-Za-z][0-9A-Za-z-]{2,63})")
_AGENT_ID_RE = re.compile(r"agentId:\s*([0-9A-Za-z_-]{4,64})")
_TAG_RE = {tag: re.compile(rf"<{tag}>([^<]{{1,200}})</{tag}>")
           for tag in ("task-id", "tool-use-id", "status")}
_DONE_STATUSES = ("completed", "failed", "killed", "error", "stopped", "cancelled")
_SHELL_TOOLS = tuple(n for n, a in CLAUDE_CODE_ACTIONS.items() if a == SHELL)
_NOTICE_EXIT = re.compile(r"exit code (\d+)", re.IGNORECASE)
# Claude Code's own words for a tool use that never ran or was cut off before
# a result (is_error true, no stdout/stderr record): the user rejected it at
# the permission prompt, or interrupted the turn. Status words are in
# verify.NO_EVIDENCE_STATUS. A command that did not run reads UNVERIFIED.
_NOT_RUN = (("The user doesn't want to proceed with this tool use.", "declined"),
            ("[Request interrupted by user for tool use]", "cancelled"))


def not_run_status(block: dict, text: str, tool_use_result) -> str | None:
    """"declined" or "cancelled" when Claude Code's own record says the tool
    use never ran or was interrupted before a result, else None. Only an
    is_error result whose text starts with Claude Code's message, with no
    exit code in it and no stdout/stderr record, counts: a command's own
    output never turns a failure into "did not run"."""
    if block.get("is_error") is not True or isinstance(tool_use_result, dict):
        return None
    # An exit code anywhere in the result, or a failing-Bash record, means the
    # command ran; long output cannot push it out of view.
    if _EXIT_CODE_RE.search(text) or (isinstance(tool_use_result, str)
                                      and tool_use_result.startswith("Error: Exit code")):
        return None
    head = text.lstrip()
    # Claude Code's own message is the whole result (short user feedback may follow).
    return next((status for start, status in _NOT_RUN
                 if head.startswith(start) and len(head) <= len(start) + 2000), None)


def background_id(tool_use_result) -> str | None:
    """The task id when Claude Code recorded that a shell command went to the
    background: its own toolUseResult.backgroundTaskId field, and nothing
    else. The result's text is never read for it, since a command can print
    words that look like Claude Code's note, with a made-up id."""
    if isinstance(tool_use_result, dict):
        bid = tool_use_result.get("backgroundTaskId")
        if isinstance(bid, str) and bid:
            return bid
    return None


def recorded_failure(event: Event) -> bool:
    """True when the run's own result already says it failed: an error flag
    or a non-zero exit code. No completion notice overturns that."""
    return event.is_error or event.exit_code not in (None, 0)


def notice_text(record: dict) -> str | None:
    """The <task-notification> a record carries, in any shape it is written in."""
    rtype = record.get("type")
    if rtype == "user":
        message = record.get("message")
        return _notification_text(message) if isinstance(message, dict) else None
    if rtype == "attachment":
        attachment = record.get("attachment")
        text = attachment.get("prompt") if isinstance(attachment, dict) else None
    elif rtype == "queue-operation":
        text = record.get("content")
    else:
        return None
    if isinstance(text, str) and text.lstrip().startswith("<task-notification>"):
        return text
    return None


def background_done(text: str) -> tuple[list[str], int] | None:
    """(ids, exit code) from a background command's completion notice.

    ids are the notice's tool-use id and task id. None when the notice
    does not report a finished run (killed, stopped, still running).
    """
    head = text[:4000]
    found = {}
    for tag, rx in _TAG_RE.items():
        match = rx.search(head)
        found[tag] = match.group(1).strip() if match else ""
    status = found["status"].lower()
    if status not in ("completed", "failed"):
        return None
    # The summary can quote the agent's own Bash description before the real
    # code ("Run tests (exit code 0)" failed with exit code 1): printed text
    # may only add a failure. Any non-zero code wins, and a failed
    # notice never yields 0.
    codes = [log_int(c, 1) for c in _NOTICE_EXIT.findall(head)]  # overlong: a failure
    code = next((c for c in codes if c), 0)
    if status == "failed" and code == 0:
        code = 1
    return [i for i in (found["tool-use-id"], found["task-id"]) if i], code


def complete_background(event: Event, code: int, when: float, timestamp: str) -> None:
    """Turn a background launch into a finished run, from its completion notice.

    A run already recorded as failed stays failed: the notice may only add
    a failure, never turn one into exit 0."""
    if code == 0 and recorded_failure(event):
        code = event.exit_code if event.exit_code not in (None, 0) else 1
    event.result_seen = True
    event.exit_code = code
    event.is_error = code != 0
    event.failure_hint = False
    event.failure_doubts = {}
    event.pass_hint = False  # the output is in a file the transcript does not hold
    event.passed_counts = frozenset()
    event.t = when
    event.timestamp = timestamp


def epoch(timestamp: str) -> float | None:
    """ISO 8601 timestamp to seconds since the epoch (UTC), or None."""
    match = _TS_RE.match(timestamp.strip()) if timestamp else None
    if not match:
        return None
    y, mo, d, h, mi, sec, frac, zone = match.groups()
    try:
        value = float(calendar.timegm(
            (int(y), int(mo), int(d), int(h), int(mi), int(sec))))
    except (ValueError, OverflowError):
        return None
    if frac:
        value += int(frac) / 10 ** len(frac)
    if zone and zone != "Z":
        sign = 1 if zone[0] == "+" else -1
        digits = zone[1:].replace(":", "")
        value -= sign * (int(digits[:2]) * 3600 + int(digits[2:]) * 60)
    return value


def exit_code_of(event: Event) -> None:
    """Set exit_code from the result, as Claude Code writes it.

    The structured record is the tool_result's is_error flag: false means
    the command exited 0. "Exit code N" in the text only ever adds a failure
    code; a 0 printed in the text of a failed result is never taken (an
    exit code claimed only by printed text is no success). In a result not
    marked failed the code counts only at the head of the text, where Claude
    Code writes it: an "Exit code: 2" that the command itself printed further
    down is its output, not its exit code."""
    head = event.output[:500]
    match = (_EXIT_CODE_RE.search(head) if event.is_error
             else _EXIT_CODE_HEAD_RE.match(head))
    code = log_int(match.group(1), 1) if match else None
    if code:
        event.exit_code = code
    elif not event.is_error:
        event.exit_code = 0


def _blocks(message: dict) -> list[dict]:
    content = message.get("content")
    if isinstance(content, list):
        return [b for b in content if isinstance(b, dict)]
    return []


def _result_text(block: dict, tool_use_result) -> str:
    """Flatten a tool_result's content (string or block list) to text."""
    parts: list[str] = []
    content = block.get("content")
    if isinstance(content, str):
        parts.append(content)
    elif isinstance(content, list):
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text":
                parts.append(str(item.get("text", "")))
    if isinstance(tool_use_result, dict):
        for key in ("stdout", "stderr"):
            val = tool_use_result.get(key)
            if isinstance(val, str) and val and val not in parts:
                parts.append(val)
    elif isinstance(tool_use_result, str) and tool_use_result not in parts:
        parts.append(tool_use_result)
    return "\n".join(p for p in parts if p)


def parse_transcript(path: str | Path) -> Session:
    path = Path(path)
    session = Session(path=str(path))
    pending: dict[str, Event] = {}  # tool_use id -> Event awaiting its result
    delegated: dict[str, tuple[str, str]] = {}  # launching tool id / task id -> key
    background: dict[str, tuple[Event, frozenset]] = {}  # tool id / task id -> launch
    shell_ids: set[str] = set()  # every background shell id: its notice is no delivery
    index = 0
    line_no = 0
    clock = float("-inf")

    if path.stat().st_size > MAX_FILE:
        from .readers.base import UnreadableSession
        raise UnreadableSession(f"transcript is larger than donediff reads "
                                f"({MAX_FILE // (1024 * 1024)} MiB): {path.name}")
    # An invalid UTF-8 byte (a damaged file, or a live session cut inside a
    # character) is replaced, not raised. A line over MAX_LINE is
    # skipped and counted, never held whole.
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in lines(fh, MAX_LINE):
            if line is None:
                session.unrecognised += 1
                continue
            line = line.strip()
            if not line:
                continue
            line_no += 1
            try:
                record = loads(line)
            except ValueError:
                session.unrecognised += 1  # a line that is not JSON: counted in the scope
                continue
            if not isinstance(record, dict):
                session.unrecognised += 1
                continue
            rtype = record.get("type")
            timestamp = str(record.get("timestamp", ""))
            if timestamp:
                session.first_timestamp = session.first_timestamp or timestamp
                session.last_timestamp = timestamp
                seconds = epoch(timestamp)
                if seconds is not None and seconds > clock:
                    clock = seconds

            if background and rtype in ("user", "attachment", "queue-operation"):
                notice = notice_text(record)
                done = background_done(notice) if notice else None
                if done is not None:
                    ids, code = done
                    launch = next((background[i] for i in ids if i in background), None)
                    if launch is not None:
                        event, types = launch
                        for key in [k for k, v in background.items() if v is launch]:
                            del background[key]
                        complete_background(event, code, clock, timestamp)
                        event.done_order = index - 0.5
                        event.check_types = types

            if rtype == "assistant":
                if not session.session_id:
                    session.session_id = str(record.get("sessionId", ""))
                    session.cwd = str(record.get("cwd", ""))
                    session.git_branch = str(record.get("gitBranch", "") or "")
                    session.slug = str(record.get("slug", "") or "")
                    session.version = str(record.get("version", ""))
                sidechain = bool(record.get("isSidechain"))
                for block in _blocks(record.get("message", {})):
                    btype = block.get("type")
                    if btype == "text":
                        text = str(block.get("text", "")).strip()
                        if not text:
                            continue
                        session.events.append(Event(
                            kind=EventKind.TEXT,
                            index=index,
                            timestamp=timestamp,
                            is_sidechain=sidechain,
                            text=text,
                            t=clock,
                        ))
                        index += 1
                    elif btype == "tool_use":
                        event = Event(
                            kind=EventKind.TOOL_CALL,
                            index=index,
                            timestamp=timestamp,
                            is_sidechain=sidechain,
                            tool_name=str(block.get("name", "")),
                            tool_id=str(block.get("id", "")),
                            tool_input=kept_input(block.get("input")),
                            t=clock,
                            cwd=str(record.get("cwd", "") or ""),
                            result_seen=False,
                        )
                        event.check_types = check_types(event.command, event.run_shell)
                        if over_edit_budget(session, event.tool_input):
                            session.unrecognised += 1
                        session.events.append(event)
                        pending[event.tool_id] = event
                        index += 1

            elif rtype == "user":
                message = record.get("message", {})
                if not isinstance(message, dict):
                    continue
                tool_use_result = record.get("toolUseResult")
                notice = _notification_text(message)
                if notice is not None:
                    if not _notice_ids(notice) & shell_ids:
                        _note_notification(session, notice, delegated, index, line_no)
                    continue
                if _is_human_prompt(record, message):
                    session.prompt_starts.append(index)
                    session.prompt_marks.append((index, line_no))
                    continue
                for block in _blocks(message):
                    if block.get("type") != "tool_result":
                        continue
                    event = pending.pop(str(block.get("tool_use_id", "")), None)
                    if event is None:
                        continue
                    text = _result_text(block, tool_use_result)
                    not_run = not_run_status(block, text, tool_use_result)
                    if not_run is not None and event.tool_name not in _DELEGATING_TOOLS:
                        event.mark_not_run(not_run, text)
                        continue
                    event.result_seen = True
                    event.is_error = bool(block.get("is_error"))
                    event.output = text
                    exit_code_of(event)
                    event.failure_hint, event.failure_doubts = failure_hints(event.output, event.command)
                    event.pass_hint = bool(PASS_IN_OUTPUT.search(event.output))
                    if event.check_types:
                        event.passed_counts = passed_counts(event.output)
                    if event.tool_name in _SHELL_TOOLS and not recorded_failure(event):
                        bid = background_id(tool_use_result)
                        if bid is not None:
                            # Not a result yet: no evidence until its notice.
                            event.background = True
                            event.exit_code = None
                            launch = (event, event.check_types)
                            event.check_types = frozenset()
                            background[event.tool_id] = launch
                            background[bid] = launch
                            shell_ids.add(event.tool_id)
                            shell_ids.add(bid)
                    if event.tool_name in _DELEGATING_TOOLS:
                        _note_launch(session, event, tool_use_result, delegated,
                                     index, line_no)

    return session


def _notification_text(message: dict) -> str | None:
    """The text of a <task-notification> user message, else None."""
    content = message.get("content")
    if isinstance(content, list):
        texts = [b.get("text") for b in content
                 if isinstance(b, dict) and b.get("type") == "text"]
        content = texts[0] if len(texts) == 1 else None
    if isinstance(content, str) and content.lstrip().startswith("<task-notification>"):
        return content
    return None


def _is_human_prompt(record: dict, message: dict) -> bool:
    """A user turn typed by a person (not a tool result or a harness note)."""
    if record.get("isMeta") or record.get("isCompactSummary") or record.get("isSidechain"):
        return False
    content = message.get("content")
    if isinstance(content, str):
        return bool(content.strip()) and not content.lstrip().startswith("<")
    if isinstance(content, list):
        blocks = [b for b in content if isinstance(b, dict)]
        if any(b.get("type") == "tool_result" for b in blocks):
            return False
        return any(b.get("type") == "text"
                   and not str(b.get("text", "")).lstrip().startswith("<")
                   for b in blocks)
    return False


def _note_launch(session: Session, event: Event, tool_use_result,
                 delegated: dict[str, tuple[str, str]], index: int,
                 line_no: int = 0) -> None:
    """Map a delegating tool call to its agent or run; record a delivery if done."""
    info = tool_use_result if isinstance(tool_use_result, dict) else {}
    key: tuple[str, str] | None = None
    if event.tool_name == "Workflow":
        run_id = info.get("runId")
        if not isinstance(run_id, str) or not run_id:
            match = _RUN_ID_RE.search(event.output[:4000])
            run_id = match.group(1) if match else ""
        if run_id:
            key = ("run", run_id)
    else:
        agent_id = info.get("agentId")
        if not isinstance(agent_id, str) or not agent_id:
            match = _AGENT_ID_RE.search(event.output[-2000:])
            agent_id = match.group(1) if match else ""
        if agent_id:
            key = ("agent", agent_id)
    if key is None:
        return
    event.delegate_key = key
    delegated[event.tool_id] = key
    task_id = info.get("taskId")
    if isinstance(task_id, str) and task_id:
        delegated[task_id] = key
    if key[0] == "agent":
        delegated.setdefault(key[1], key)
    launched = (str(info.get("status", "")).startswith("async")
                or info.get("isAsync") is True
                or "launched in background" in event.output[:200])
    if not launched and not event.is_error:
        session.deliveries.append(Delivery(index=index, key=key, seq=line_no))


def _notice_ids(text: str) -> set[str]:
    head = text[:4000]
    found = set()
    for tag in ("task-id", "tool-use-id"):
        match = _TAG_RE[tag].search(head)
        if match:
            found.add(match.group(1).strip())
    return found


def _note_notification(session: Session, text: str,
                       delegated: dict[str, tuple[str, str]], index: int,
                       line_no: int = 0) -> None:
    head = text[:4000]
    found = {}
    for tag, rx in _TAG_RE.items():
        match = rx.search(head)
        found[tag] = match.group(1).strip() if match else ""
    if found["status"].lower() not in _DONE_STATUSES:
        return
    key = delegated.get(found["tool-use-id"]) or delegated.get(found["task-id"])
    if key is None and found["task-id"]:
        key = ("agent", found["task-id"])
    if key is not None:
        session.deliveries.append(Delivery(index=index, key=key, seq=line_no))


def projects_dir() -> Path:
    return Path(os.path.expanduser("~")) / ".claude" / "projects"


def discover_transcripts(project_filter: str | None = None) -> list[Path]:
    """All transcript files under ~/.claude/projects, newest first."""
    root = projects_dir()
    if not root.is_dir():
        return []
    found: list[Path] = []
    for project in sorted(root.iterdir()):
        if not project.is_dir():
            continue
        if project_filter and project_filter.lower() not in project.name.lower():
            continue
        found.extend(project.glob("*.jsonl"))
    return sorted(found, key=lambda p: p.stat().st_mtime, reverse=True)


def resolve_target(target: str, project_filter: str | None = None) -> Path:
    """Turn a CLI target (path, session id, or 'latest') into a file path."""
    from .readers.claude_code import CLAUDE_CODE  # the one resolver (readers.base.pick_session)
    return CLAUDE_CODE.resolve(target, project_filter)
