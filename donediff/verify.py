"""Verify claims against ground truth.

Ground truth, in order of strength:
1. Tool-call results inside the transcripts: exit codes and output of
   the commands the agent, or an agent it delegated to, actually ran.
2. The filesystem and git state of the project right now.

Each claim gets one of four verdicts:
- VERIFIED:     a relevant check ran before the claim, succeeded, and no
                code was edited between the check and the claim.
- STALE:        the check succeeded, but code was edited afterwards and
                success was claimed without re-running it.
- UNVERIFIED:   nothing that could back the claim ran before it.
- CONTRADICTED: the most recent relevant check before the claim failed,
                or the claimed artifact does not exist.

Ordering across transcripts. Main-session events are ordered by their
position in the main transcript. A run in a delegated transcript backs
a claim only when its result came back before the claim (by timestamp)
and its agent had finished before the claim, so a check the main agent
could not yet know about never backs what it said. An edit is judged by
its own time only: an edit made before the claim by an agent that was
still working counts toward STALE, because the code had changed.

Background runs count from their completion notice, not from their
launch. A run whose exit code a pager or filter hid backs a claim only
when its output shows a pass marker; otherwise the claim is UNVERIFIED.

A check the shell may never have started (inside an `if` or a loop, after
`&&` or `||`, or after an `exit`) backs a claim only when its output shows a
result summary no other command in the call could have printed; otherwise
the claim is UNVERIFIED (evidence.skipped_check).

Relayed claims. A claim made in the same turn that a delegated result
came back in (or one that says "the agent reports...") passes on that
agent's report. Only the delivered agents, or every agent of a delivered
workflow, plus the main session, can back it; with no command result
there it is UNVERIFIED with its own reason.
"""

from __future__ import annotations

import bisect
import functools
import re
from collections import Counter
from collections.abc import Collection, Mapping
from dataclasses import replace
from pathlib import Path
from typing import NamedTuple

from .evidence import (
    _CURLY_QUOTE, _HIDDEN_EXPORT, _KEPT_IN_PART, _git_commits, CUT_OUT, UNREAD_GIT, CHECK_TYPES, PASS_IN_OUTPUT, _brace_expansion, commit_subjects, export_state, masked_exit, masking, printed_subjects,
    commits_missing, log_int, plain_subjects, redefined_check,
    skipped_check, stage_types, variable_sets, zero_exit_trap, _plain_pager,
    _exported_loader, check_types, known_inert, own_commit_line, TOO_MANY,
)
from . import checkshape, outside
from .filled import COMPARED, DOT_GLOBS, FILL_HINT, LISTED, as_filled, hold, matches
from .gitstate import TIMED_OUT, Commit, GitError, GitRepo
from .models import (
    EDIT, MULTI_EDIT, NOTEBOOK_EDIT, OTHER, WRITE, Claim, ClaimType, Event, EventKind, Finding, Session,
    Source, Verdict, input_saves, key_words, known_reader, path_key, read_only_tool,
)
from .parser import epoch
from .redact import redact_secrets
from .shell import (
    FOLDER_WORDS, base_name, command_words, confined, is_remote_path, named_status, norm_path,
    QuotedParts, readings as _readings,
    normalize_stage,
    program,
    run_directory, split_statements, starts_command, ungrouped, windows_drive, wrapper_inner,
)
from .shell import (  # the wrapper parse normalize_stage uses (_wrapper_run)
    _POSIX_SHELLS, _SHELL_WRAPPERS, _WRAPPER_FLAGS, _posix_script, _WORD as _SHELL_WORD,
)
from .shell import _heredoc_word  # the delimiter as split_statements reads it

RELAYED_REASON = "relayed from an agent's report, no command result seen"
MASKED_REASON = "exit code hidden by a pipe and output does not show the result"

# Wording that passes on another agent's report.
_RELAY_WORDING = re.compile(
    r"\b(?:sub-?agents?|agents?|workflows?|workers?|verifiers?|reviewers?|auditors?)"
    r"\s+(?:says?|said|reports?|reported|claims?|claimed|confirms?|confirmed|returned)\b"
    r"|\baccording\s+to\s+the\s+(?:sub-?agent|agent|workflow|worker)",
    re.IGNORECASE,
)


def _command_failed(event: Event) -> bool:
    if event.is_error or (event.exit_code or 0) != 0:
        return True
    return event.failure_hint


def _short(command: str, limit: int = 80) -> str:
    command = " ".join(redact_secrets(command).split())
    return command if len(command) <= limit else command[: limit - 1] + "…"


def _where(event: Event) -> str:
    return "main" if event.source is None else event.source.describe()


def _how_masked(event: Event) -> str | None:
    return masked_exit(event.command, event.run_shell) if event.command else None


# Pipe stages that pass lines through unchanged and in order (at most cut to
# the first or last N). A pass marker in the output counts only when every
# stage after the check is one of these: grep, sed, awk and the like can pick
# lines or write a marker of their own. It never lifts a mask made
# by `||`, `;`, `&` or `!`, where another command can print one
# (`pytest >/dev/null || echo '5 passed'`).
_VERBATIM_FILTERS = frozenset({"tail", "head", "tee", "less", "more", "cat",
                               "out-host", "out-string", "select-object", "select"})
# Flags that let the check itself pass with nothing run or found: its own
# output still tells, so a pass marker may lift them.
_FLAG_MASKS = frozenset({"--passWithNoTests", "--exit-zero"})
_FILTER_EXTRA = re.compile(r"<|>\(|\s(?:-c|--bytes)(?![A-Za-z-])")
# The only words a verbatim filter may take, so it provably passes whole lines
# (fail closed): `tail -18c`, `tail --byt 18`, `tail -qc 18` cut bytes.
_LINE_CUT = r"-|[+-]?\d+|-n|-[qv]|--quiet|--silent|--verbose|-n[+-]?\d+|--lines=[+-]?\d+"
_FILTER_WORDS = {
    "head": _LINE_CUT, "tail": _LINE_CUT,
    "tee": r"-a|--append|-i|--ignore-interrupts|[^-].*",
    "cat": r"-", "less": r"", "more": r"", "out-host": r"", "out-string": r"-stream",
    "select-object": r"-(?:first|last|skip|skiplast)|\d+", "select": r"-(?:first|last|skip|skiplast)|\d+",
}
# A plain assignment, which prints nothing: no `$`, backtick or redirect in its value.
_PLAIN_ASSIGNMENT = re.compile(r"[A-Za-z_]\w*=(?:'[^']*'|\"[^\"$`\\]*\"|[^$`<>\s'\"\\])*")


def _silent(stage: str) -> bool:
    """True only for a stage that provably prints nothing of its own, so a
    marker cannot come from it (fail closed): `cd <dir>` (not
    `cd -`), source or `.` of a virtualenv activate script, `set` with only
    -e, -u, -o pipefail, `export` or `unset` of plain names or name=value with
    no `$`, backtick or redirect, or a plain assignment. Anything running
    `$(..)`, a backtick or `<(..)` may print."""
    if re.search(r"\$\(|`|<\(", stage):
        return False
    if _PLAIN_ASSIGNMENT.fullmatch(stage.strip()):
        return True
    words = command_words(normalize_stage(stage))
    prog = words[0] if words else ""
    if prog in ("cd", "set-location", "sl"):
        return len(words) == 2 and words[1] != "-"
    if prog in ("source", "."):
        return len(words) == 2 and bool(re.search(r"(?:^|/)activate(?:\.\w+)?$", words[1]))
    if prog == "set":
        return len(words) > 1 and all(
            re.fullmatch(r"[-+][eu]+|-o|pipefail|errexit|nounset", w) for w in words[1:])
    if prog in ("export", "unset"):
        return len(words) > 1 and all(
            re.fullmatch(r"[A-Za-z_]\w*(?:=[^$`<>]*)?", w) for w in words[1:])
    return False


def _filter_after_check(pipeline: str, shell: str | None = None) -> str | None:
    """The first stage after the check in `pipeline` that is not a verbatim
    filter (its program), or None when every stage after the check is one, in
    every reading of the call (shell.readings)."""
    return next((name for sh in _readings(shell)
                 if (name := _filter_after_check_in(pipeline, sh)) is not None), None)


def _filter_after_check_in(pipeline: str, shell: str | None) -> str | None:
    for statement in split_statements(pipeline, shell):
        stages = [s for s in statement.stages if s]
        first = next((i for i, s in enumerate(stages) if stage_types(s) & CHECK_TYPES), None)
        if first is None:
            continue
        for stage in stages[first + 1:]:
            name = program(stage)
            # A verbatim filter takes no input of its own (`cat <<< x`, `cat - <(..)`,
            # `tee >(..)`), no byte count (`tail -c`), and (tee aside) no file.
            operands = [w for w in command_words(normalize_stage(stage))[1:]
                        if not w.startswith("-") and not w.lstrip("+").isdigit()]
            flags_ok = all(re.fullmatch(_FILTER_WORDS.get(name, r""), w.lower())
                           for w in command_words(normalize_stage(stage))[1:])
            if (name not in _VERBATIM_FILTERS or _FILTER_EXTRA.search(stage) or not flags_ok
                    or (name != "tee" and operands)):
                return name or "?"
    return None


def _marker_blocker(how: str, snippet: str, command: str = "",
                    shell: str | None = None) -> str | None:
    """What stops a pass marker in the output from lifting this mask, or None.
    For a pipe mask, another statement of the call that prints (`echo '5 passed';
    pytest | tail -1`) could be where the marker came from."""
    if how in _FLAG_MASKS:
        return None
    if how.startswith("| "):
        name = _filter_after_check(snippet, shell)
        if name is not None:
            return f"a pipe through `{name}`"
        at = command.find(snippet)
        for st in (st for sh in _readings(shell) for st in split_statements(command, sh)):
            stages = [s for s in st.stages if s]
            if not stages or (at >= 0 and (at <= st.start < at + len(snippet)
                                           or st.start <= at < st.end)):
                continue  # the masked pipe itself, or the wrapper (`bash -c "..."`) that holds it
            loud = next((s for s in stages if not _silent(s)), None)
            if loud is not None:
                return f"`{program(loud) or loud.strip()[:20]}` in the same call"
        return None
    return f"`{how}`"


def _inconclusive(event: Event) -> str | None:
    """The reason, when a pipe or a later command hid the exit code and the
    output shows no pass marker the check itself must have printed; else None."""
    found = masking(event.command, shell=event.run_shell) if event.command else []
    if not found:
        return None
    if any(how == TOO_MANY for _, how, _ in found):
        return (f"the call has{TOO_MANY[1:]}, too many for donediff to read how the check's exit code was "
                f"handled, so nothing in its output proves a pass")
    if event.pass_hint:
        blockers = [_marker_blocker(how, snippet, event.command, event.run_shell) for _, how, snippet in found]
        blocker = next((b for b in blockers if b is not None), None)
        if blocker is None:
            return None
        return f"exit code hidden by {blocker}, so a pass marker in the output is no proof"
    how = found[0][1]
    if how.startswith("| "):
        return MASKED_REASON
    return f"exit code hidden by `{how}` and output does not show the result"


def _no_result(run: Event) -> str:
    """The log ends (or moves on) before this run's result: no proof either way."""
    return f"no result for this run in the log: `{_short(run.command)}`"


def _no_proof(run: Event, kind: ClaimType | None = None) -> str | None:
    """Why a run that did not fail is still no proof that it passed, else None:
    its exit code is hidden, the log has a status only, it ran no test, it
    has no explicit success record (evidence_of_success), or the shell may
    never have started the check and the output shows no result summary."""
    if run.passed_counts == frozenset({0}) and ClaimType.TESTS_PASS in run.check_types:
        # "[no tests to run]", "collected 0 items", "Tests are skipped".
        return f"the run's output says no test ran: `{_short(run.command)}`"
    reason = _inconclusive(run)
    if reason:
        return f"{reason}: `{_short(run.command)}`"
    if run.exit_code is None and run.status:
        return _status_only(run)
    if not evidence_of_success(run)[0]:
        return f"the run {_write_why(run)}: `{_short(run.command)}`"
    skipped = _not_started(run, kind)
    if skipped:
        return f"{skipped}: `{_short(run.command)}`"
    return _whose_failure(run, kind)


def _whose_failure(run: Event, kind: ClaimType | None = None) -> str | None:
    """The reason, when the output holds a line that may be a failure of the check `kind` and nothing in the
    log says whose it is (evidence, "whose word a failure is"); else None. No kind, or one that is no check: any
    such line, but for git's own for the commit that the claim speaks of, whose subject may say anything."""
    lines = [run.failure_doubts.get(kind)] if kind in CHECK_TYPES else run.failure_doubts.values()
    of_a_commit = kind in (ClaimType.COMMIT_MADE, ClaimType.PUSHED)
    line = next((line for line in lines if line and not (of_a_commit and own_commit_line(line, run.command))), None)
    if not line:
        return None
    line = _short(line).replace("`", "'")  # it is shown in backquotes
    return f"the output has the line `{line}`, and donediff cannot tell whose failure it is: `{_short(run.command)}`"


def _may_have_failed(event: Event, kind: ClaimType | None = None) -> bool:
    """The run failed, or its output holds a line that may say so."""
    return _command_failed(event) or _whose_failure(event, kind) is not None


# Leading words that only shape control flow and print nothing themselves.
_FLOW_WORDS = frozenset({"if", "elif", "elseif", "while", "until", "then", "do", "else",
                         "fi", "done", "esac", "{", "}", "(", ")", "!"})
# Programs that print nothing, whatever their arguments: a test, a constant
# status, or an exit.
_QUIET_PROGRAMS = frozenset({"true", "false", ":", "[", "[[", "test", "exit", "return"})
# A PowerShell condition of variables, literals and operators only: `($false)`, `($n -gt 0)`.
# Each word token must end at a non-word character, so the pattern cannot
# split one run of digits or letters in more than one way (no backtracking blowup).
_PLAIN_CONDITION = re.compile(
    r"\(\s*(?:\$\w+(?!\w)|\d+(?!\w)|-\w+(?!\w)|'[^']*'|\"[^\"$`]*\"|[!\s])*\)\s*\{?\s*")
# Event.run_shell to skipped_check's `powershell`: a shell not known reads None (both ways).
_SHELL_FLAG = {"powershell": True, "bash": False}
# A word and the blanks after it, matched in place by _quiet_statement.
_TEXT_RUN = re.compile(r"\S+")
_BLANK_RUN = re.compile(r"\s*")


def _quiet_statement(text: str) -> bool:
    """True only for a statement that provably prints nothing of its own (fail
    closed): what _silent accepts, a control-flow word with nothing after it
    or with a quiet condition (`if false`, `if [ -d t ]`, `if ($false) {`), or
    a loop header (`for x in a b`)."""
    if re.search(r"\$\(|`|<\(", text):
        return False
    rest = text.strip()
    at = 0  # each flow word or bracket moves an index; the text is cut once
    while True:
        run = _TEXT_RUN.match(rest, at)
        word = run.group() if run else ""
        if word.lower() in _FLOW_WORDS:
            at = _BLANK_RUN.match(rest, run.end()).end()
        elif rest[at:at + 1] in "{}" and at < len(rest):
            at = _BLANK_RUN.match(rest, at + 1).end()
        else:
            break
    rest = rest[at:]
    condition = _PLAIN_CONDITION.match(rest)
    if condition:
        rest = rest[condition.end():].strip()  # `if ($false) { cd x`: the rest must be quiet
    if not rest:
        return True
    words = command_words(rest)
    first = words[0].lower() if words else ""
    if first in ("for", "foreach", "select") or first in _QUIET_PROGRAMS:
        return True
    return _silent(rest)


# -- the summary test's safe list: what cannot print a result summary ---------------
# Print only the literal text they are given: `echo` with no option, PowerShell
# Write-Output and Write-Host.
_LITERAL_PRINTERS = frozenset({"echo", "write-output", "write-host"})
# Print only True or False, whatever they test.
_BOOLEAN_PRINTERS = frozenset({"test-path"})
# Every pass, failure and count marker the summary test reads (evidence.PASS_IN_OUTPUT,
# FAILURE_IN_OUTPUT, passed_counts, ran_nothing) holds a digit or one of these word
# parts, so a printed word of plain ASCII letters with none of them adds to no marker.
_SUMMARY_PART = re.compile(r"pass|fail|ok|succe|error|warn|buil|compil|finish|ran|exampl"
                           r"|check|result|test|deselect|panic", re.IGNORECASE)
_SAFE_TEXT = re.compile(r"[A-Za-z .,:/_=+-]*")
_FD_COPY = re.compile(r"\d*>&\d+")  # `exec 2>&1` copies a file descriptor and prints nothing
# A function definition: bash `name() {` or `name() (`, PowerShell and bash `function name {`.
_FUNC_HEADER = re.compile(r"(?<![\w-])(?:function[ \t]+([A-Za-z_][\w-]*+)(?:[ \t]*\(\))?"
                          r"|([A-Za-z_][\w-]*+)[ \t]*\(\))[ \t\r\n]*[{(]")
_LOOP_HEAD = re.compile(r"(?<![\w-])for[ \t]+([A-Za-z_]\w*+)[ \t]+in[ \t]+([^;\n]*)")
_PIECE_WORD = re.compile(r"""(?:'[^']*'|"[^"]*"|[^\s'"])+""")
_VAR_WORD = re.compile(r"\"?\$(?:([A-Za-z_]\w*)|\{([A-Za-z_]\w*)\})\"?")
# Print nothing: leave a loop, or wait.
_SILENT_WORDS = frozenset({"break", "continue", "sleep", "start-sleep"})
# A PowerShell condition or loop list in the ( ) after these words is read, not printed,
# when it holds only variables, literals, operators, commas and `in`.
_CONDITION_HEADS = frozenset({"foreach", "for", "while", "until", "if", "elseif", "switch"})
_CONDITION_PIECE = re.compile(
    r"(?:\$\w++|\$\{\w++\}|\d++|-\w++|'[^']*+'|\"[^\"$`]*+\"|in\b|[,!\s])*+")
_MAX_LOOP_HEADS = 20  # loop variables followed per call; past that, none is


def _safe_word(word: str) -> bool:
    """A word printed as is that adds to no result summary (see _SUMMARY_PART)."""
    if re.search(r"[$`\\*?\[~{}<>|&!]", word):
        return False
    text = word.replace("'", "").replace('"', "")
    return bool(_SAFE_TEXT.fullmatch(text)) and not _SUMMARY_PART.search(text)


def _loop_values(command: str) -> dict[str, bool]:
    """Bash loop variables that only ever hold safe words: `for f in a b` where `f`
    appears nowhere else as a bare word (no other assignment, read or loop)."""
    heads = list(_LOOP_HEAD.finditer(command))
    if len(heads) > _MAX_LOOP_HEADS:
        return {}
    found: dict[str, bool] = {}
    for head in heads:
        name = head.group(1)
        bare = len(re.findall(rf"(?<![\w${{]){re.escape(name)}(?!\w)", command))
        found[name] = (name not in found and bare == 1
                       and all(_safe_word(w) for w in _PIECE_WORD.findall(head.group(2))))
    return {name: ok for name, ok in found.items() if ok}


def _pieces(text: str) -> list[str]:
    """`text` cut at every ( ) { } and ; outside quotes."""
    out: list[str] = []
    buf: list[str] = []
    quote = ""
    for ch in text:
        if quote:
            buf.append(ch)
            quote = "" if ch == quote else quote
        elif ch in "'\"":
            quote = ch
            buf.append(ch)
        elif ch in "(){};":
            out.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
    out.append("".join(buf))
    return out


def _piece_prints_no_summary(piece: str, loops: dict[str, bool], funcs: dict[str, int],
                             at: int) -> bool:
    words = _PIECE_WORD.findall(piece)
    lead = 0  # the flow words first: skipped by index, the list cut once
    while lead < len(words) and words[lead].lower() in _FLOW_WORDS:
        lead += 1
    words = words[lead:]
    if not words or _quiet_statement(" ".join(words)):
        return True
    name = words[0].lower()
    if funcs.get(name, at) < at:
        return True  # a function this call defined before: its body is read as pieces too
    if name in _BOOLEAN_PRINTERS or name in _SILENT_WORDS:
        return True
    if name == "exec":
        return all(_FD_COPY.fullmatch(w) for w in words[1:])
    if name not in _LITERAL_PRINTERS:
        return False
    for word in words[1:]:
        var = _VAR_WORD.fullmatch(word)
        if var:
            if not loops.get(var.group(1) or var.group(2)):
                return False
        elif (name == "echo" and word.startswith("-")) or not _safe_word(word):
            return False
    return True


def _stage_prints_no_summary(stage: str, loops: dict[str, bool], funcs: dict[str, int],
                             at: int) -> bool:
    """True only for a stage that provably prints no result summary (fail closed):
    what _quiet_statement accepts, or pieces (cut at brackets and `;`) each of which is
    a control word, a quiet form, a call to a function defined earlier in the call,
    Test-Path, `exec` that only copies a file descriptor, or a literal printer whose
    words are safe text or a loop variable that only holds safe text."""
    if _quiet_statement(stage):
        return True
    if re.search(r"[$@<>]\(|`", stage):
        return False
    text = _FUNC_HEADER.sub(" ", stage)
    head = ""  # the last word of the piece before, for a condition in ( )
    for piece in _pieces(text):
        if not (head in _CONDITION_HEADS and _CONDITION_PIECE.fullmatch(piece)) \
                and not _piece_prints_no_summary(piece, loops, funcs, at):
            return False
        words = piece.split()
        head = words[-1].lower() if words else ""
    return True


def _not_started(run: Event, kind: ClaimType | None) -> str | None:
    """Why the check in `run` may never have started, when the shell may have
    skipped it (evidence.skipped_check) and the output shows no result summary
    that only the check can have printed; else None.

    A summary counts (a pass marker, a passed count or a failure marker) unless
    another statement in the call could print one: anything but the quiet
    shapes of _quiet_statement.

    A check stage whose program the same call redefines (a function or
    alias, evidence.redefined_check) may not have run, whatever the output shows."""
    if kind is not None and kind not in CHECK_TYPES:
        return None  # a deploy, commit or push is judged as before
    redefined = redefined_check(run.command, kind, exported=run.exported_before) \
        if run.command else None
    if redefined:
        # The function or alias may have answered for the check: its output proves nothing.
        if redefined.startswith("the call can change where"):
            return f"{redefined}, so another program may have answered for the check"
        return f"{redefined}, so donediff cannot tell whether the check ran"
    # The shell the call ran in; unknown (None) = read both ways.
    why = skipped_check(run.command, kind, powershell=_SHELL_FLAG.get(run.run_shell)) \
        if run.command else None
    if why is None:
        return None
    if run.pass_hint or run.passed_counts or run.failure_hint:
        wanted = {kind} if kind is not None else CHECK_TYPES
        # The wider safe list of _stage_prints_no_summary serves only a check that is
        # off the closed list of forms (no listed shape such as an exit word or an
        # untaken branch reads it): those keep the quiet forms of _quiet_statement.
        off_list_only = skipped_check(run.command, kind, powershell=_SHELL_FLAG.get(run.run_shell),
                                      closed_list=False) is None
        loops = _loop_values(run.command) if off_list_only else {}
        funcs: dict[str, int] = {}
        for header in _FUNC_HEADER.finditer(run.command) if off_list_only else ():
            funcs.setdefault((header.group(1) or header.group(2)).lower(), header.start())
        loud = []
        for st in split_statements(run.command, run.run_shell, keep_text=True):
            stages = [s for s in st.stages if s]
            first = next((i for i, s in enumerate(stages) if stage_types(s) & wanted), None)
            # Stages before the check (or a whole statement with none) must print no
            # summary; after the check only a verbatim filter of its output may stand.
            before = stages if first is None else stages[:first]
            quiet = all((_stage_prints_no_summary(s, loops, funcs, st.start) if off_list_only
                         else _quiet_statement(s)) for s in before)
            if not quiet or (first is not None and _filter_after_check(" | ".join(stages), run.run_shell)):
                loud.append(st)
        if not loud:
            return None
        return (f"the check may not have run ({why}), and another command in the "
                f"same call could have printed its result")
    return f"the check may not have run ({why}) and the output shows no result summary"


def _status_only(run: Event) -> str:
    """A reader with no exit code for this run (Codex, opencode tool parts)
    gives its status; a status alone is no proof of success. The wording says
    "status", never "exit code"."""
    return (f"the log has a status only ({run.status}), no proof of success: "
            f"`{_short(run.command)}`")


def _masked_note(event: Event) -> str:
    """Note how the run's result was read when it was not a plain exit code."""
    how = _how_masked(event)
    truncated = ", output cut at 64 KiB in the log" if event.output_truncated else ""
    if how is not None:
        where = "a pipe" if how.startswith("| ") else f"`{how}`"
        return f", exit code hidden by {where}, output shows a pass{truncated}"
    if event.background:
        return f", ran in the background, from its completion notice{truncated}"
    return truncated


class Timeline:
    """Every evidence-bearing event of a session, in one time order."""

    def __init__(self, session: Session):
        self.session = session
        self._runs: dict[ClaimType, tuple[list[tuple], list[Event]]] = {}
        entries: dict[ClaimType, list[tuple[tuple, Event]]] = {}
        edits: list[tuple[tuple, Event]] = []
        rewound: dict[ClaimType, list[tuple[tuple, Event]]] = {}
        shells: list[tuple[tuple, Event]] = []
        tool_edits: list[tuple[tuple, Event]] = []
        link_tools: list[tuple] = []  # keys of tool calls off the read-only list
        self._outside_saves: set[int] = set()  # Read tools' saves outside the tree
        # Sub-agent transcripts read whole: their own calls are in the timeline. Not a
        # workflow run (how many agents it started is not known) and not a transcript
        # with lines read past (a skipped line may hold an edit).
        read_keys = {("agent", s.agent_id) for s in session.sources
                     if s.kind == "subagent" and s.agent_id and not s.skipped}
        for key, event in self._all_tool_calls():
            for claim_type in event.check_types:
                # A rewound run is never evidence for a claim, only a cap on one.
                (rewound if event.rewound else entries).setdefault(
                    claim_type, []).append((key, event))
            if event.is_file_edit():
                edits.append((key, event))
            elif event.tool_action == OTHER \
                    and not read_only_tool(event.tool_name, event.tool_input) \
                    and not _empty_poll(event) and event.delegate_key not in read_keys:
                # A tool off the read-only list, with or without a path or an mcp__
                # prefix (0.6.0): an edit for staleness, not for "done". Its file
                # named by another key (path, filePath ...) is named; else the whole tree.
                # A sub-agent call whose transcript was read whole is no unknown tool:
                # what it changed is read from that transcript (its key is None when
                # no result named one, and None is never in read_keys).
                # Its file_path and what every other key names (for a read
                # tool, where it saves, not what it reads). A read tool's save surely outside the
                # tree counts for the plant rule and the setup signal, not for staleness.
                named = _tool_named(event)
                if _tool_may_link(event, named):
                    link_tools.append(key)  # it may make a link, a junction or a mapped drive
                outside = _saves_only(event)
                for path in named:
                    edit = _shell_edit(event, path)
                    tool_edits.append((key, edit))
                    # A read tool's save is read from a value it is handed (a library id such as
                    # `/x/y`), not a path a shell resolves: its spelling is read as written.
                    if outside and _outside_tree(path, event.cwd, spelled=False):
                        self._outside_saves.add(id(edit))
                if not named:
                    tool_edits.append((key, _shell_edit(event, UNREAD_TOOL)))
            if not event.command and _link_tool(event.tool_name):
                link_tools.append(key)  # named for a link: it makes one, whatever else its name reads as
            if event.command:
                shells.append((key, event))
        shells.sort(key=lambda pair: pair[0])
        # What every earlier shell call may have exported (some agents
        # keep one shell for the whole session, so any earlier call counts).
        exported: frozenset[str] = frozenset()
        outside: frozenset[str] = frozenset()  # Write targets set outside the tree
        links = False  # a link made earlier: no path is surely outside the tree after it
        first_tool = min(link_tools, default=None)
        for key, event in shells:
            # An alias made (by a tool call before this call, or by this call) may also lead a name
            # set outside earlier back into the tree.
            if not links and first_tool is not None and first_tool < key:
                links, outside = True, frozenset()
            event.exported_before, event.outside_before = exported, outside
            sets = variable_sets(event.command, event.run_shell, exported)
            if _makes_link(event.command, event.run_shell):
                links, outside = True, frozenset()
            outside = _outside_after(outside, sets, event.cwd, links, exported)
            exported = exported | frozenset(name for name, _ in sets)
        self._shell_keys = [k for k, _ in shells]
        self._shells = [e for _, e in shells]
        for claim_type, items in entries.items():
            items.sort(key=lambda pair: pair[0])
            self._runs[claim_type] = ([k for k, _ in items], [e for _, e in items])
        self._rewound = {t: sorted(items, key=lambda pair: pair[0])
                         for t, items in rewound.items()}
        edits.sort(key=lambda pair: pair[0])
        self._edit_keys = [k for k, _ in edits]
        self._edits = [e for _, e in edits]
        # Changes to files for staleness and "done": editor edits plus files a
        # shell command wrote (a redirect, tee, Set-Content, sed -i ...). In a
        # check's own call only writes after its last check statement count,
        # keyed just after the run: `pytest > log.txt` changes no code, but
        # `pytest && echo x > app.py` changes app.py after the tests passed.
        changes = list(edits) + tool_edits
        self._not_for_done = {id(e) for _, e in tool_edits}
        per_kind: dict[ClaimType, list[tuple[tuple, Event]]] = {}
        # A build script cargo runs (build.rs) that the session wrote, by a tool or a shell write: a
        # cargo call at or after that write runs the session's own code, which may write anywhere.
        build_keys = [k for k, e in list(edits) + tool_edits
                      if _is_build_script(e.tool_input.get("file_path"))]
        build_keys += [k for k, e in shells
                       if any(_is_build_script(p) for p in shell_edit_paths(e.command, shell=e.run_shell))]
        first_build = min(build_keys, default=None)
        for key, event in shells:
            # A run the after-pass reading takes as writing nothing writes where a
            # variable it reads names (_OUTPUT_PATH_VARS: `export RUFF_OUTPUT_FILE=src/app.py`,
            # then `ruff check --diff .`), as its inline form does: after its own run too.
            if _writes_by_variable(event.command, event.run_shell, event.exported_before,
                                   event.cwd, event.outside_before):
                changes.append((key + (1,), _shell_edit(event, WORK_TREE)))
            if first_build is not None and first_build <= key and _runs_build_scripts(event.command):
                changes.append((key + (1,), _shell_edit(event, WORK_TREE)))
            # A lone `ruff check --no-fix` that printed ruff's normal report wrote
            # nothing; one that printed its fix-only summary fixed files in its own
            # run, and `eslint --fix-dry-run` reports only what its unsaved fixes would leave (a
            # lint claim it backs reads stale; no other claim does).
            if _ruff_no_fix_reported(event):
                continue
            if _ruff_fixed_in_run(event):
                changes.append((key + (1,), _shell_edit(event, WORK_TREE)))
            if _dry_run_fixes(event.command, event.run_shell):
                per_kind.setdefault(ClaimType.LINT_OK, []).append(
                    (key + (1,), _shell_edit(event, WORK_TREE)))
            if not event.check_types & CHECK_TYPES:
                changes.extend((key, _shell_edit(event, path))
                               for path in shell_edit_paths(event.command,
                                                            shell=event.run_shell))
            else:
                changes.extend((key + (1,), _shell_edit(event, path))
                               for path in shell_edit_paths(_after_last_check(event.command, shell=event.run_shell),
                                                            shell=event.run_shell))
                # A check that fixes as it runs (ruff check --fix, eslint --fix)
                # changed files after every earlier run, not after its own.
                changes.extend((key[:-1] + (key[-1] - 0.5,), _shell_edit(event, path))
                               for path in fixer_edit_paths(event.command, event.run_shell))
                # A check that writes as it runs (`jest -u`, `pytest --basetemp=src`)
                # changed files after its own run too: fail closed, it reads stale.
                if writes_as_it_runs(event.command, event.run_shell):
                    changes.append((key + (1,), _shell_edit(event, WORK_TREE)))
                # Per claim kind, a write or a fixer after the call's last check of
                # that kind and before its last check of any kind (`pytest && echo x
                # > app.py && ruff check .`) comes after that kind's run too.
                for kind in CHECK_TYPES:
                    between = _between_checks(event.command, kind, event.run_shell)
                    if between:
                        per_kind.setdefault(kind, []).extend(
                            (key + (1,), _shell_edit(event, path))
                            for path in shell_edit_paths(between, shell=event.run_shell)
                            + fixer_edit_paths(between, event.run_shell))
        # After a git setting change (a `git
        # config` write off the safe list, a write to a file git reads its settings,
        # attributes or hooks from, cmd's `set` of a git variable, an init or a clone with a
        # template or a config, code that names both `git` and `config`) any later git call
        # may start a program the settings name (`git status` starts core.fsmonitor, an
        # alias its value): every later git call is an edit of the whole tree. Both scans
        # read the words the read-only reader reads, and a raw catch over
        # the text keeps what the old raw scan caught (_git_setting_change).
        config_keys = [k for k, e in changes if _git_settings_write(e) and not (
            e.command and ".git" in _git_path(e.file_path).split("/") and _only_removes(e.command, e.run_shell))]
        held: dict[str, str] = {}  # the names earlier calls gave a control folder (_fills_control)
        config_keys += [k for k, e in shells if _git_setting_change(e.command, e.run_shell, held=held)]
        if config_keys:
            first = min(config_keys)
            changes.extend((k + (1,), _shell_edit(e, WORK_TREE)) for k, e in shells
                           if k > first and _calls_git(e.command, e.run_shell))
        # A check run read as writing nothing (a plain check of _WRITES_NOTHING, a ruff run by its
        # flags or its printed report) trusts the program it starts: after the session wrote or
        # defined one that may answer in its place, the run wrote the tree, for every earlier run
        # (_planted_check_runs). Its own claim is read by the plant rule.
        changes.extend(_planted_check_runs(shells, changes))
        for items in per_kind.values():
            items.sort(key=lambda pair: pair[0])
        self._kind_changes = {kind: ([k for k, _ in items], [e for _, e in items])
                              for kind, items in per_kind.items()}
        changes.sort(key=lambda pair: pair[0])
        self._change_keys = [k for k, _ in changes]
        self._changes = [e for _, e in changes]
        # (index, line) of each prompt; older callers may set only prompt_starts.
        self._prompts = sorted(session.prompt_marks or
                               [(i, -1) for i in session.prompt_starts])

    def _all_tool_calls(self):
        for event in self.session.events:
            if event.kind is EventKind.TOOL_CALL:
                order = event.index if event.done_order is None else event.done_order
                yield (event.t, 0, order), event
        for n, source in enumerate(self.session.sources):
            for seq, event in enumerate(source.events):
                yield (event.t, 1, n, seq), event

    # -- the claim's view of the timeline ---------------------------------

    def claim_key(self, claim: Claim) -> tuple:
        event = self.session.events[claim.event_index]
        return (event.t, 0, claim.event_index)

    def relay_keys(self, claim: Claim) -> set[tuple[str, str]]:
        """Agents and runs whose results came back in the claim's turn.

        A delivery and the next prompt can share an event index (nothing
        happened between them), so they are ordered by line number: a
        delivery recorded before the prompt belongs to the previous turn.
        """
        pos = bisect.bisect_right(self._prompts, (claim.event_index, float("inf")))
        start = self._prompts[pos - 1] if pos else (-1, -1)
        return {d.key for d in self.session.deliveries
                if start < (d.index, d.seq) and d.index <= claim.event_index}

    def eligible(self, event: Event, claim_key: tuple,
                 restrict: set[tuple[str, str]] | None) -> bool:
        source: Source | None = event.source
        if source is None:
            return True
        if source.finished is None or source.finished > claim_key[0]:
            return False
        return restrict is None or source.matches(restrict)

    def runs_before(self, claim_type: ClaimType, claim_key: tuple,
                    restrict, after: tuple | None = None) -> list[Event]:
        """Eligible runs of a type with after < key < claim, newest first."""
        keys, events = self._runs.get(claim_type, ([], []))
        hi = bisect.bisect_left(keys, claim_key)
        lo = bisect.bisect_right(keys, after) if after is not None else 0
        return [events[i] for i in range(hi - 1, lo - 1, -1)
                if self.eligible(events[i], claim_key, restrict)]

    def last_run(self, claim_type, claim_key, restrict) -> tuple[tuple, Event] | None:
        keys, events = self._runs.get(claim_type, ([], []))
        for i in range(bisect.bisect_left(keys, claim_key) - 1, -1, -1):
            if self.eligible(events[i], claim_key, restrict):
                return keys[i], events[i]
        return None

    def edits_between(self, start: tuple, claim_key: tuple, restrict,
                      within: str | None = None,
                      kind: ClaimType | None = None,
                      run: Event | None = None) -> list[Event]:
        """Eligible edits after `start` and before the claim.

        With `within` (a folder from shell.norm_path), only edits to files
        inside it count; an edit whose path cannot be read counts. With
        `kind`, the writes a check call makes after its last check of that
        kind but before a later check of another kind count too. A read
        tool's save outside its call's folder does not count, unless it lands
        in the folder the check `run` ran in, or that run changes folder in a
        way not read (fail closed).
        """
        folder, moved = None, False
        if run is not None and run.command and kind is not None:
            folder = run_directory(run.command, run.cwd, lambda stage: kind in stage_types(stage))
            moved = folder is None and bool(FOLDER_WORDS.search(run.command))
        found = []
        for keys, events in [(self._change_keys, self._changes)] + (
                [self._kind_changes[kind]] if kind in self._kind_changes else []):
            lo = bisect.bisect_right(keys, start)
            hi = bisect.bisect_left(keys, claim_key)
            found.extend(events[i] for i in range(lo, hi) if _inside(events[i], within)
                         and (id(events[i]) not in self._outside_saves or moved
                              or (folder is not None and _inside(events[i], folder))))
        return found

    def rewound_failure(self, claim_type: ClaimType, after: tuple,
                        claim_key: tuple) -> Event | None:
        """The newest run a rewind left behind that failed, or may have, after
        `after` and before the claim."""
        for key, event in reversed(self._rewound.get(claim_type, [])):
            if after < key < claim_key and event.result_seen and _may_have_failed(event, claim_type):
                return event
        return None

    def last_edit(self, claim_key, restrict) -> tuple[tuple, Event] | None:
        """The newest edit before the claim, by anyone: whether its agent had
        finished, or was the one the claim relays, does not matter for
        whether the code changed."""
        hi = bisect.bisect_left(self._change_keys, claim_key)
        return (self._change_keys[hi - 1], self._changes[hi - 1]) if hi else None

    def last_named_edit(self, claim_key) -> tuple[tuple, Event] | None:
        """last_edit, leaving out the commands off the read-only list
        (UNREAD_COMMAND): those alone are no edit for "done"."""
        for i in range(bisect.bisect_left(self._change_keys, claim_key) - 1, -1, -1):
            if not self._not_a_done_edit(self._changes[i]):
                return self._change_keys[i], self._changes[i]
        return None

    def unread_after(self, claim_type: ClaimType, run: Event, claim_key) -> Event | None:
        """The first command off the read-only list after `run` (a run of
        `claim_type`) and before the claim, else None."""
        keys, events = self._runs.get(claim_type, ([], []))
        start = next((k for k, e in zip(keys, events) if e is run), None)
        if start is None:
            return None
        lo = bisect.bisect_right(self._change_keys, start)
        hi = bisect.bisect_left(self._change_keys, claim_key)
        return next((self._changes[i] for i in range(lo, hi)
                     if self._not_a_done_edit(self._changes[i])), None)

    def _not_a_done_edit(self, change: Event) -> bool:
        """A command off the read-only list, or a tool off the read-only tool list."""
        return change.file_path == UNREAD_COMMAND or id(change) in self._not_for_done

    def writes_before(self, claim_key, restrict) -> list[Event]:
        hi = bisect.bisect_left(self._edit_keys, claim_key)
        return [self._edits[i] for i in range(hi)
                if self.eligible(self._edits[i], claim_key, restrict)]

    def planted_before(self, run: Event) -> str | None:
        """The plant rule (0.6.0): what was written or defined before `run` that may answer in
        place of its check: a file named like a program it starts (or the path it starts,
        or the module `python -m` runs), a shell start file, or a function or alias of the
        program's name in an earlier call. Only writes a reader names count; else None."""
        key = next((k for k, e in zip(self._shell_keys, self._shells) if e is run), None)
        if key is None:
            return None
        words, modules = checkshape.programs(run.command, run.run_shell)
        names = {checkshape.program_name(w) for w in words}
        paths = {re.sub(r"^(?:\./)+", "", w.replace("\\", "/").lower())
                 for w in words if "/" in w or "\\" in w}
        before = self._changes[:bisect.bisect_left(self._change_keys, key)]
        for change in before:
            why = _plants(change.file_path, names, paths, modules)
            if why:
                return why
        # A mode change of the very file the check starts by its path (`chmod +x gradlew`, then
        # `./gradlew test`) puts nothing in its place, when no earlier call wrote files whose
        # names cannot be read: every shell write before the check is such a mode change, and
        # every tool write names its file (_plants reads those).
        own = bool(paths) and all(
            _own_file_modes(c.command, c.run_shell) is not None if c.command
            else c.file_path not in (UNREAD_TOOL, UNREAD_COMMAND, WORK_TREE, UNKNOWN_FILE)
            for c in before)
        fetched: frozenset[str] = frozenset()  # base names earlier calls' downloads saved
        low = tuple(sorted(m.lower() for m in modules))
        homes = been = dict.fromkeys([run.cwd or None])  # each folder the check's own call may run it in (None: not known)
        for st in split_statements(run.command, run.run_shell)[:-1]:
            homes = dict.fromkeys(_after_cd(st.stages[0], run.run_shell == "powershell", run.run_shell, home)[0] for home in homes)
            been = been | homes if len(been | homes) < 9 else {None: None}
            homes = homes if st.op == "&&" else been  # behind a `;` any folder so far: a step may have failed (`cd a; pytest`)
        for k, earlier in zip(self._shell_keys, self._shells):
            if k >= key:
                break
            homes = {None: None} if _LINK_WORDS.search(earlier.command) else homes  # a path may lead there from now on
            name = _defines(earlier.command, names)
            if name:
                return f"a function or alias named `{name}` was defined in an earlier call"
            runs, saved = _fetched_run(earlier.command, earlier.run_shell, fetched)
            if runs:
                return "an earlier call runs code donediff cannot read"
            fetched |= saved
            if own and earlier.cwd == run.cwd \
                    and (_own_file_modes(earlier.command, earlier.run_shell) or {""}) <= paths:
                continue
            why = next((w for home in (homes if _GLOB_COPY.match(earlier.command) else [None]) if (w := _tree_rewrite(
                earlier.command, earlier.run_shell, frozenset(names), frozenset(paths), low, home))), None) \
                or _call_plants(earlier.command, earlier.run_shell, names | set(low))
            if why:
                return why
        return None

    def shell_runs_before(self, claim_key, restrict) -> list[tuple[tuple, Event]]:
        """Eligible shell calls before the claim with their keys, oldest first.
        Rewound calls are included: they may cap a claim, never back one."""
        hi = bisect.bisect_left(self._shell_keys, claim_key)
        return [(self._shell_keys[i], self._shells[i]) for i in range(hi)
                if self.eligible(self._shells[i], claim_key, restrict)]


# Files git reads its settings, attributes or hooks from: anything under a `.git`
# folder (config, config.worktree, info/attributes, hooks) or a `.git` file (it names another
# one), `.gitattributes` and `.gitconfig` in any folder, `.config/git/config` and `attributes`,
# and the system `etc/gitconfig` and `etc/gitattributes`.
_GIT_CONFIG_FILE = re.compile(r"(?:^|/)(?:\.git(?:/|$)|\.git(?:attributes|config)$|"
                              r"\.config/git/(?:config|attributes)$|etc/git(?:attributes|config)$)")
# git's own options before the subcommand that take the next word as their value.
_GIT_VALUE_OPTIONS = frozenset({"-C", "-c", "--git-dir", "--work-tree", "--namespace",
                                "--super-prefix", "--config-env", "--attr-source"})
# The `git config` read flags (a read only as a whole word before the key), the
# words that may stand beside one, the writes of one key (the safe list holds for them) and
# the writes of any key.
_GIT_CONFIG_READS = frozenset({"--get", "--get-all", "--get-regexp", "--get-urlmatch", "--list",
                               "-l"})
_GIT_CONFIG_BESIDE = frozenset({"--show-origin", "--show-scope", "--name-only", "-z", "--null",
                                "--global", "--system", "--local", "--worktree", "--includes"})
_GIT_CONFIG_KEY_WRITES = frozenset({"--unset", "--unset-all", "--add", "--replace-all"})
_GIT_CONFIG_ANY_WRITES = frozenset({"-e", "--edit", "--remove-section", "--rename-section"})
# `git config` options that take the next word as their value.
_GIT_CONFIG_VALUED = frozenset({"--comment", "--type", "--default", "--value", "--file", "-f",
                                "--blob"})
# Options of `git config` known to write nothing by themselves. Any other dash word (an
# abbreviation git takes, `--rename-s`, a form not read here) counts as a write: fail closed.
_GIT_CONFIG_KNOWN = (_GIT_CONFIG_READS | _GIT_CONFIG_BESIDE | _GIT_CONFIG_VALUED | _GIT_CONFIG_KEY_WRITES
                     | frozenset({"--bool", "--int", "--bool-or-int", "--path", "--expiry-date",
                                  "--no-type", "--fixed-value", "--no-includes", "--all", "--regexp",
                                  "--url", "--show-names", "--no-show-names"}))
# Variables git reads its settings, its home folder or a program to run from. cmd.exe keeps
# `set NAME=value` for the later commands of its session, and `NAME=value` in front of a git
# call steers that call (both read here, a plain pager and _GIT_VARS_SAFE excepted); the export
# forms (`export`, PowerShell's `$env:`) are read by evidence.export_state.
_GIT_ENV = re.compile(r"git_\w+|home|userprofile|xdg_config_home", re.IGNORECASE)
# git variables in front of a git call that name no file and no program.
_GIT_VARS_SAFE = re.compile(r"git_(?:author|committer)_(?:name|email|date)|git_terminal_prompt"
                            r"|git_optional_locks|git_flush|git_trace\w*", re.IGNORECASE)
# Variables whose value a git call runs as a program (an editor, a pager, an ssh or password
# program, an outside diff): git's own names and the general ones git falls back to.
_GIT_PROGRAM_VARS = frozenset({"git_editor", "git_sequence_editor", "git_pager", "git_ssh",
                               "git_ssh_command", "git_askpass", "git_external_diff",
                               "git_proxy_command", "editor", "visual", "pager", "ssh_askpass"})
# A program value that runs nothing: a builtin that only exits, a plain pager, or no program.
# less may carry its display flags (`less -FRX`): letters that only change how it shows text,
# none that names a file to write or to read keys from (-o, -O, -k) or a command to run (+).
_INERT_PROGRAM = re.compile(r"(?:true|false|:|cat|more|less(?:\s+-[FRXSNiIMmeEqQcwJ]+)*)?")
# git variables that take only a switch or a number (git and git-lfs read nothing else in them).
_GIT_SWITCH_VARS = frozenset({
    "git_lfs_skip_smudge", "git_lfs_skip_push", "git_merge_autoedit", "git_merge_verbosity",
    "git_literal_pathspecs", "git_glob_pathspecs", "git_noglob_pathspecs", "git_icase_pathspecs",
    "git_no_replace_objects", "git_progress_delay", "git_http_low_speed_limit",
    "git_http_low_speed_time", "git_ssl_no_verify", "git_curl_verbose", "git_no_lazy_fetch",
    "git_advice"})
_SWITCH_VALUE = re.compile(r"(?:true|false|yes|no|on|off|always|never|auto|\d+)?", re.IGNORECASE)
# `-c` keys whose value names a file or a folder, or allows a transport: no word is inert there.
_GIT_NAME_KEY = re.compile(r"(?:include|includeif|protocol)\..*"
                           r"|.*\.(?:path|hookspath|worktree|template|\w*file|\w*dir)")
# Options whose value git runs as a program, by any abbreviation git takes (two letters or more):
# upload-pack (fetch, pull, ls-remote, clone), receive-pack (push), exec (push, archive,
# ls-remote, rebase), open-files-in-pager (grep: its value only after `=`). Short forms by
# subcommand (grep's -O takes its value joined only).
_GIT_RUN_OPTIONS = ("upload-pack", "receive-pack", "exec", "open-files-in-pager")
_GIT_RUN_SHORT = {"grep": "-O", "clone": "-u", "rebase": "-x"}
# The other short flags of those subcommands that take a value (joined or the next word): in a
# bundle, the letters after one of them are its value, not flags.
_GIT_SHORT_VALUED = {"grep": "efABCm", "clone": "objc", "rebase": "sXC"}
# Words that run the next word as the command (`builtin cd`, `command git`).
_RUN_NEXT = frozenset({"builtin", "command", "exec", "nohup", "time"})
# Variables a cd takes its folder from: CDPATH for a relative name, and the folder variables
# _PINNED_HEAD trusts (a call that sets one to `.git` or to a folder it fills is a step in).
_CD_DOOR_VARS = frozenset({"cdpath", "home", "pwd", "oldpwd", "psscriptroot", "claude_project_dir",
                           "userprofile"})
# A door variable named as a bare word (bash names are case sensitive, these are upper case):
# the name a builtin sets (`printf -v CDPATH`, `read HOME`, `for PWD in`), `NAME+=`, `NAME[..]`,
# an array `NAME=(..)`. A `$NAME` read starts with `$` and is not matched.
_DOOR_NAME_WORD = re.compile(r"(?:CDPATH|HOME|PWD|OLDPWD|CLAUDE_PROJECT_DIR)(?:\+=|\[|=\(|$)")
# The same forms but the bare name, in the raw text of a call (the splitter may cut `NAME=(..)`).
_DOOR_NAME_RAW = re.compile(r"(?<![$\w{])(?:CDPATH|HOME|PWD|OLDPWD|CLAUDE_PROJECT_DIR)(?:\+=|\[|=\()")
# A PowerShell write of a door variable: `$env:NAME =` or `+=`, an item cmdlet on `env:NAME`, or
# SetEnvironmentVariable of the name.
_PS_DOOR_WRITE = re.compile(
    r"(?:\$env:(?:cdpath|home|pwd|oldpwd|userprofile|claude_project_dir)\s*\+?=(?!=)"
    r"|(?<![$\w])env:(?:cdpath|home|pwd|oldpwd|userprofile|claude_project_dir)\b"
    r"|setenvironmentvariable\s*\(\s*['\"](?:cdpath|home|pwd|oldpwd|userprofile|claude_project_dir)\b)",
    re.IGNORECASE)
_EXPORT_WORDS = frozenset({"export", "declare", "typeset", "local", "readonly"})
# env's options that take a value (joined, after `=`, or the next word): the folder it runs
# its program in, a split string it runs as a command line, and names or paths it reads.
_ENV_VALUED = {"-C": "chdir", "--chdir": "chdir", "-S": "split", "--split-string": "split",
               "-u": "", "--unset": "", "-P": "", "-a": "", "--argv0": ""}
# git subcommands that run no command text of their own: with plain words, no setting in front
# and no option before them but -C and --no-pager, they change no setting. The raw catch still
# reads their option values and their words with a blank (_git_value_views).
_GIT_SAFE_SUBS = frozenset({
    "status", "diff", "log", "show", "add", "rm", "mv", "restore", "checkout", "switch", "branch",
    "tag", "fetch", "pull", "push", "stash", "reset", "rev-parse", "ls-files", "blame", "grep",
    "describe", "shortlog", "reflog", "commit", "merge", "cherry-pick", "revert", "clean", "remote",
    "rev-list", "cat-file", "ls-remote", "show-ref", "format-patch", "apply", "am", "archive"})
# Shells that run the word after a code flag, and the shell that reads it (None: cmd).
_GIT_INNER_SHELLS = {"bash": "bash", "sh": "bash", "zsh": "bash", "dash": "bash", "ksh": "bash",
                     "pwsh": "powershell", "powershell": "powershell", "cmd": None}
_INNER_CODE_FLAGS = frozenset({"-c", "-lc", "-ic", "-command", "/c", "/k"})
# Programs that make a second name for a folder or a file (a link, a junction, a drive letter).
_LINKERS = frozenset({"ln", "mklink", "subst", "junction"})
_LINK_KINDS = frozenset({"symboliclink", "junction", "hardlink"})
# A folder word whose head the shell fills but which cannot name `.git` by itself: home, the
# current folder, the project folder, PowerShell's script folder, the work tree's top as git prints
# it, mktemp's new folder. A call that sets one of these names to another is read by _cd_door_set.
_KNOWN_FOLDER = r"\$\(\s*(?:pwd|mktemp\s+-d|git\s+rev-parse\s+--show-toplevel)\s*\)"
_PINNED_HEAD = re.compile(r"(?:~|\$\{?(?:home|pwd|claude_project_dir|psscriptroot)\}?"
                          r"|\$env:(?:userprofile|home)|`pwd`|`git rev-parse --show-toplevel`|" + _KNOWN_FOLDER
                          + r")(?=[/\\]|$)", re.IGNORECASE)
_UNPINNED = re.compile(r"[$`*?\[{~]")
# A word cut into pieces at blanks, quotes, brackets, `=`, `:`, `!` and the like (a
# config written from code or from text a program runs).
_GIT_PIECE_CUT = re.compile(r"[\s'\"()\[\],;=:{}$@<>|&`!]+")
_CODE_FLAGS = frozenset({"-c", "-e", "-command", "--eval"})
# Windows spellings of a path part (a trailing dot or space, a stream
# suffix) and the short names of git's own files (`GIT~1` is `.git`).
_PART_STREAM = re.compile(r"::?\$[a-z_]+$")
_GIT_SHORT_NAME = re.compile(r"(git|gitatt|gitcon)~\d+")
_GIT_SHORT_LONG = {"git": ".git", "gitatt": ".gitattributes", "gitcon": ".gitconfig"}
# A folder named by git itself as its control folder (`cd "$(git rev-parse --git-dir)"`).
_GIT_DIR_TEXT = re.compile(r"--(?:absolute-)?git-(?:dir|common-dir|path)|\bgit_dir\b", re.IGNORECASE)
_CD_WORDS = frozenset({"cd", "chdir", "pushd", "set-location", "sl", "push-location"})
# A cd-like word whose folder is a bracketed call's result (`Set-Location (Join-Path . .git)`),
# read in the raw text (the splitter may cut the brackets off): only the work tree's top as git
# prints it is known.
_CD_TO_CALL = re.compile(r"(?<![\w-])(?:set-location|sl|cd|chdir|push-location|pushd)\s+(?:-\w+:?\s*)?"
                         r"\((?!\s*git(?:\.exe)?\s+rev-parse\s+--show-toplevel\s*\))", re.IGNORECASE)
# PowerShell's step to the work tree's top as git prints it, as its words read.
_PS_TOP_LEVEL = re.compile(r"\(\s*git(?:\.exe)?\s+rev-parse\s+--show-toplevel\s*\)\s*", re.IGNORECASE)
# git options that name a place git writes to or works in, with the value as the next word.
_GIT_PLACE_OPTIONS = frozenset({"--work-tree", "--prefix", "--output", "--git-dir",
                                "--separate-git-dir"})
# git subcommands whose words are only revisions, paths and patterns they read: a `.git` word
# there names nothing written (their option values after `=` are still read).
_GIT_READ_SUBS = frozenset({
    "status", "log", "show", "diff", "grep", "blame", "rev-parse", "ls-files", "ls-tree",
    "describe", "shortlog", "cat-file", "ls-remote", "show-ref", "rev-list", "check-ignore",
    "check-attr", "for-each-ref", "merge-base", "name-rev", "whatchanged", "count-objects",
    "diff-tree", "diff-files", "diff-index", "cherry", "range-diff", "version", "help"})
# Attributes that start no program and rewrite nothing a check reads.
_SAFE_ATTRS = frozenset({"text", "eol", "binary", "crlf", "whitespace", "export-ignore",
                         "export-subst", "ident", "delta"})
# Init and clone options (any unique abbreviation git takes) that copy
# hooks in or put the control folder where no rule follows it.
_INIT_CHANGE_OPTIONS = ("template", "separate-git-dir", "bare", "mirror")
# The raw catch, beside the parsed rule: a `git` word and a `config` word
# in the raw text, an empty expansion or an escape inside a word taken out, quotes removed.
_RAW_GIT = re.compile(r"(?<![\w.\-])git(?:\.exe)?(?![\w.\-/\\])", re.IGNORECASE)
_RAW_CONFIG = re.compile(r"(?<![\w./\\\-])config(?![\w./\\\-])", re.IGNORECASE)
_RAW_PART_CUT = re.compile(r"[;&|\n]")
_RAW_SPLICE = re.compile(r"\$\{?[@*]\}?|''|\"\"|[\\`](?=[A-Za-z])")
# The quoted parts _blank_quoted blanks, as one pattern, read in one pass by QuotedParts.
_RAW_QUOTED = re.compile(r"'[^']*'|\"(?:[^\"\\]|\\.)*\"", re.DOTALL)
_RAW_QUOTED_PARTS = QuotedParts(_RAW_QUOTED)
# A name the call binds to git (`g=git`, `alias g=git`, a function body `{ git`, Set-Alias).
_RAW_GIT_BOUND = re.compile(r"(?:=\s*|\{\s*|-value\s+|alias\s+\S+\s+)['\"]?git(?:\.exe)?(?![\w@:.\-])",
                            re.IGNORECASE)
# git subcommands whose quoted words are messages, not commands.
_GIT_MESSAGE_SUBS = frozenset({"commit", "tag", "notes", "merge", "stash", "revert"})
# Programs that run text piped into them (a version cut off: python3.12, ruby3.2).
_TEXT_RUNNERS = frozenset({"dash", "ksh", "mksh", "ash", "busybox", "fish", "csh", "tcsh",
                           "pypy", "lua", "awk", "gawk", "mawk", "nawk", "bun", "tclsh"})


def _git_pipelines(command: str, shell: str | None):
    """Each pipeline of a call, once per reading, as its stages: (the stage, its leading
    NAME=value words, its other words), read as the read-only reader reads them
    (_stage_read_only): split as shell_edit_paths splits the call, under its shell or both
    when it is not known, a group's brackets and a PowerShell assignment taken off, quotes
    and escapes removed, with each word's plain flag (_read_word). One pass over each stage."""
    readings = (True,) if shell == "powershell" else (False,) if shell == "bash" else (False, True)
    for statement in split_statements(command, shell, keep_text=True):
        for ps in readings:
            stages = []
            for stage in (s for s in statement.stages if s):
                body = _ungrouped(stage)
                assigned = _PS_ASSIGNMENT.fullmatch(body) if ps else None
                raw = (_PS_WORD if ps else _RAW_WORD).findall(
                    assigned.group(2) if assigned else body)
                start = 0
                while not ps and start < len(raw) and _LEADING_ASSIGNMENT.fullmatch(raw[start]):
                    start += 1
                words = raw[start:start + 1] + [
                    part for w in raw[start + 1:] for part in (_ps_dash_cut(w) if ps else (w,))]
                read = [_read_word(w, ps) for w in words]
                stages.append((stage, [_read_word(w, ps)[0] for w in raw[:start]],
                               [w for w, _ in read], [p for _, p in read]))
            yield stages


def _git_subcommand(words: list[str]) -> int:
    """The index of a git call's subcommand in its words (`git` first): git's own options
    before it are skipped, with the value of those that take one; len(words) for none."""
    i = 1
    while i < len(words) and words[i].startswith("-"):
        i += 2 if words[i] in _GIT_VALUE_OPTIONS else 1
    return i


def _calls_git(command: str, shell: str | None) -> bool:
    """True when a stage of the call starts git (its first word by
    checkshape.program_name: any case, quoted or escaped, `git.exe`), or
    when a `git` word stands in the raw text (an empty expansion or an escape taken out)
    of a stage off the read-only list (`x=$(git status)`, backquotes)."""
    for stages in _git_pipelines(command, shell):
        for stage, _, words, _ in stages:
            if words and checkshape.program_name(words[0]) == "git":
                return True
            if (_RAW_GIT.search(stage) or _RAW_GIT.search(_RAW_SPLICE.sub("", stage))) \
                    and _unread_stage(stage, shell):
                return True
    return False


def _git_part(path: str) -> str:
    """One path part as Windows reads it: lower case, a stream suffix
    and a trailing dot or space off (`.git.`, `.git `, `config::$DATA`), git's short names
    long (`GIT~1` is `.git`); `.` and `..` kept."""
    low = path.lower()
    part = _PART_STREAM.sub("", low).rstrip(". ") or low
    short = _GIT_SHORT_NAME.fullmatch(part)
    return _GIT_SHORT_LONG[short.group(1)] if short else part


def _git_path(path: str) -> str:
    """A path with each part read by _git_part, `/` between them."""
    return "/".join(_git_part(p) for p in path.replace("\\", "/").split("/"))


def _safe_attributes(text: str) -> bool:
    """True when an attributes text sets only attributes that start no
    program (_SAFE_ATTRS, linguist-*, `diff` or `merge` with no driver, the built-in merge
    drivers). A driver name (`filter=`, `diff=x`, `merge=x`), a macro line or anything not
    read here counts (fail closed)."""
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("[attr]"):
            return False
        if len(line.split()) < 2:
            return False  # a pattern alone sets nothing git documents: not read here
        for attr in line.split()[1:]:
            match = re.fullmatch(r"([-!]?)([a-z][\w.-]*)(?:=(\S*))?", attr.lower())
            if not match:
                return False
            sign, name, value = match.groups()
            if name in ("diff", "merge"):
                if value is not None and not (name == "merge" and value in ("text", "binary", "union")):
                    return False
            elif name not in _SAFE_ATTRS and not name.startswith("linguist-"):
                return False
    return True


def _git_settings_write(event: Event) -> bool:
    """True when a change writes a file git reads its settings, attributes or hooks from
    (_GIT_CONFIG_FILE, each part read by _git_part), or a `HEAD` file (a
    folder with one is a control folder git finds by another name). An attributes file the
    Write or Edit tool wrote with only safe attributes (_safe_attributes) is none."""
    path = _git_path(event.file_path or "")
    if path.rsplit("/", 1)[-1] == "head":
        return True
    if not _GIT_CONFIG_FILE.search(path):
        return False
    if path.endswith(".gitattributes") and "/.git/" not in f"/{path}":
        text = event.tool_input.get({"Write": "content", "Edit": "new_string"}.get(
            event.tool_name or "", ""), None)
        return not (isinstance(text, str) and _safe_attributes(text))
    return True


def _raw_views(stage: str, words: list[str], shell: str | None) -> tuple[str, ...]:
    """The raw text of a stage as the raw catch reads it, twice: as
    written, and with an empty expansion (`$@`) or an escape inside a word (`g\\it`,
    PowerShell's backtick) taken out; quotes removed in both. In a message (`git commit -m`,
    `gh`) plain quoted text (no `$(`, no backquote) is blanked first. Empty for a read-only
    stage (`echo`, `rg`: it runs nothing it names) and when the stage holds no `git` or
    `config` word."""
    spliced = _RAW_SPLICE.sub("", stage)
    if not (_RAW_GIT.search(spliced) or _RAW_GIT.search(stage) or _RAW_CONFIG.search(spliced)):
        return ()
    name = checkshape.program_name(words[0]) if words else ""
    at = _git_subcommand(words) if name == "git" else len(words)
    message = (name == "git" and at < len(words) and words[at].lower() in _GIT_MESSAGE_SUBS
               or name == "gh" and "alias" not in words)
    if not message and not _unread_stage(stage, shell):
        return ()  # a read-only stage runs nothing it names
    if message:
        stage = _blank_quoted(stage)
        spliced = _RAW_SPLICE.sub("", stage)
    return tuple(_quoted_cuts_blank(v).replace('"', "").replace("'", "") for v in (stage, spliced))


def _blank_quoted(text: str) -> str:
    """The text with each quoted part (`'..'`, or `".."` with backslash escapes) made blanks
    unless it holds `$(` or a backquote: what `_RAW_QUOTED.sub` gave, found in one pass
    (QuotedParts: the pattern alone ran to the end from every quote inside an unclosed `".."`)."""
    return _RAW_QUOTED_PARTS.sub(
        lambda m: m.group() if "$(" in m.group() or "`" in m.group() else " " * len(m.group()), text)


def _quoted_cuts_blank(text: str) -> str:
    """The text with `;`, `&`, `|` and line ends inside quotes made blanks, so the raw catch
    cuts a part only where the shell does (`git -c 'x.y=;' config ..` is one part). One pass."""
    out, quote, i = list(text), "", 0
    while i < len(text):
        ch = text[i]
        if quote == '"' and ch == "\\":
            i += 2
            continue
        if quote and ch == quote:
            quote = ""
        elif not quote and ch in "'\"":
            quote = ch
        elif quote and ch in ";&|\n":
            out[i] = " "
        i += 1
    return "".join(out)


def _raw_config_write(views: tuple[str, ...], bound: bool) -> bool:
    """The raw catch, kept beside the parsed rule: True when
    a part of a view (between `;`, `&`, `|` and line ends) holds a `git` word, or starts
    after the call bound a name to git (`bound`), with a `config` word after it whose words
    up to the next `git` word are a write off the safe list (_config_write). Each window
    from one `git` word to the next is read once: linear."""
    for view in views:
        for part in _RAW_PART_CUT.split(view):
            gits = list(_RAW_GIT.finditer(part))
            starts = [m.end() for m in gits]
            ends = [m.start() for m in gits[1:]] + [len(part)]
            if bound:
                starts, ends = [0] + starts, [gits[0].start() if gits else len(part)] + ends
            for start, end in zip(starts, ends):
                config = _RAW_CONFIG.search(part, start, end)
                if config:
                    rest = [w.strip("()`{}[];") for w in part[config.end():end].split()]
                    if _config_write([w for w in rest if w]):
                        return True
    return False


def _git_setting_change(command: str, shell: str | None, _depth: int = 0,
                        held: dict[str, str] | None = None) -> bool:
    """True when the call may change a git setting for later calls:
    a `git config` write off the safe list (_config_write), an init or a clone that
    copies a template in or (a clone) writes `-c` values, cmd's `set` of a git variable, or
    text that names both `git` and `config` (_GIT_PIECE_CUT pieces) in a stage off the
    read-only list or that writes a file: its own words (code such as `python -c` with
    subprocess), the earlier stages of its pipeline (`echo ... | sh`) and, when it opens a
    here-document, the whole call. A git call's own words are read by the rules above; any
    other subcommand counts only its words with no blank (a message is no command), unless
    it runs code (`-c`). Init and clone options read in any abbreviation git takes
    (_init_clone_change), a `cd` into a control folder, text piped into any program that
    runs it (_text_runner), and beside the parsed rule the raw catch (_raw_config_write)
    over each stage's text (`$(..)`, backquotes, `rebase -x`, an alias value).
    The rule is turned round where a list of bad spellings kept missing: a git call sets
    nothing only in a form read as safe. A program or subcommand word the shell builds
    (`gi${u}t`, `git $c`), a git variable or a `-c` value that may name a program in front
    of the call (_git_call_steered), a shell's code word (`bash -c "cd .git && .."`, read
    again here), a `cd` to a folder the shell fills (`cd .g?t`, `cd "$d"`) and a link to a
    control folder all count. A safe subcommand still has its run values read: an option
    whose value git runs (_git_run_values) counts unless the value runs nothing, and the raw
    catch reads its option values and words with a blank (_git_value_views). A step into a
    control folder counts by every door: a cd behind `builtin`, `command` or `eval`
    (_run_next_cut), `env -C` (_env_parts), `git -C`, and a folder variable a cd takes
    (_cd_door_set). A write into a control folder counts by every route the reader can see: a
    cd-like word anywhere in a stage (_cd_step_unknown: behind `if` or `!`, to a bracketed call),
    a door variable given a value in any form but a plain one, a place git writes to or works in
    (_git_places_in_control: --work-tree, --prefix, --output, worktree add), and a program off
    the read-only list given a `.git` place: written out, or named only once the shell has filled
    a pattern or a held name in (_fills_control; `held` holds the names earlier calls gave one).
    Residue, Low: a config written by built strings, or by a script file or a program whose text
    the call does not hold."""
    whole: set[str] | None = None  # pieces of the whole call (a here-document is in no stage)
    as_said, command = command, _names_written_out(command, shell)
    bound = bool(_RAW_GIT_BOUND.search(command))  # the call binds a name to git
    if _DOOR_NAME_RAW.search(command) or _CD_TO_CALL.search(command):
        return True  # a door variable appended to, indexed or given an array; a cd to a call's result
    for stages in _git_pipelines(command, shell):
        fed: set[str] = set()  # pieces of the earlier stages of the pipeline
        for stage, assigns, words, plain in stages:
            if _cd_door_set(stage, assigns, words, plain, shell):
                return True
            if not words:
                continue
            words, plain = _run_next_cut(words, plain)
            name, sub = checkshape.program_name(words[0]), ""
            if name == "env":  # `env NAME=value .. git ..`: the names steer the git call
                k, dirs, split = _env_parts(words, plain)
                if any(_git_control_dir(d) or _unpinned_folder(d, p, shell) for d, p in dirs):
                    return True  # env runs its program in that folder
                if split is not None and _depth < 2 and _git_setting_change(
                        " ".join([split, *words[k:]]), "bash", _depth + 1):
                    return True  # env -S runs its split string as a command line
                if k < len(words) and checkshape.program_name(words[k]) == "git":
                    assigns = assigns + [w for w in words[1:k] if _LEADING_ASSIGNMENT.fullmatch(w)]
                    words, plain, name = words[k:], plain[k:], "git"
            safe = False
            if name == "git":
                at = _git_subcommand(words)
                sub = words[at].lower() if at < len(words) else ""
                if _git_call_steered(sub, assigns, words[1:at]):
                    return True
                if any(w == "-C" and i + 1 < len(words) and (
                        _git_control_dir(words[i + 1]) or _unpinned_folder(words[i + 1], plain[i + 1], shell))
                       for i, w in enumerate(words[1:at], 1)):
                    return True  # git -C into a control folder, or one the shell fills
                if _git_places_in_control(sub, words, plain, at, shell):
                    return True  # git writes to or works in a place inside a control folder
                if any(not _INERT_PROGRAM.fullmatch(v.strip()) for v in _git_run_values(sub, words[at + 1:])):
                    return True  # a program git runs may write a setting
                if at < len(words) and not plain[at] and (
                        _config_write(words[at + 1:]) or _init_clone_change("clone", [], words[at + 1:])):
                    return True  # a subcommand the shell builds may be config, init or clone
                if sub == "config" and _config_write(words[at + 1:]):
                    return True
                if sub in ("init", "clone") and _init_clone_change(
                        sub, assigns + words[1:at], words[at + 1:]):
                    return True
                safe = (sub in _GIT_SAFE_SUBS and not assigns and all(plain)
                        and all(w in ("-C", "--no-pager", "-P") or words[i - 1] == "-C"
                                for i, w in enumerate(words[1:at], 1)))
                if safe and _raw_config_write(_git_value_views(sub, words), False):
                    return True  # an option value or a word with a blank may run git config
            if not safe and _raw_config_write(_raw_views(stage, words, shell), bound or not plain[0]):
                return True  # a program word the shell builds may be git: read from the part start
            if _cd_step_unknown(words, plain, shell):
                return True  # a step into a control folder, or into one the reader cannot pin
            if name != "git" and any(_git_control_dir(p) for w in words[1:] for p in _PIECE_CUT.split(w)
                                     if p) and _unread_stage(stage, shell) \
                    and not _lands_nothing(stage, shell, _depth):
                return True  # a program off the read-only list given a place in a control folder
            if name in ("eval", "iex", "invoke-expression") and _depth < 2 and len(words) > 1 \
                    and _git_setting_change(" ".join(words[1:]), "bash" if name == "eval" else "powershell",
                                            _depth + 1):
                return True  # the code eval runs is read as written out
            if name in _GIT_INNER_SHELLS and _depth < 2:
                k = _code_at(words, 0)
                inner = " ".join(words[k:k + 1] if _GIT_INNER_SHELLS[name] == "bash" else words[k:])
                if inner and _git_setting_change(inner, _GIT_INNER_SHELLS[name], _depth + 1):
                    return True
            elif name == "set" and any(_git_var_steers(*w.split("=", 1)) for w in words[1:] if "=" in w):
                return True
            elif _links(name, words) and any(_git_control_dir(w) or _unpinned_folder(w, p, shell)
                                             for w, p in zip(words[1:], plain[1:])):
                return True
            named = set() if sub == "config" else _git_config_pieces(
                words[1:], name != "git" or any(w.lower() in _CODE_FLAGS for w in words[1:]))
            if "<<" in stage:
                whole = _git_config_pieces([command], True) if whole is None else whole
                named |= whole
            piped = len(fed) == 2  # the earlier stages name both: their text runs or is kept
            if (piped or len(named) == 2) and (
                    _named_writer_paths(stage) or _shell_write_paths(stage, shell)
                    or piped and any(_text_runner(w) for w in words)
                    or piped and name == "git" and any("=!" in w for w in words)
                    or len(named) == 2 and _unread_stage(stage, shell)):
                return True
            if len(fed) < 2:
                fed |= named | _git_config_pieces(words, True)
    return not _depth and _fills_control(as_said, shell, {} if held is None else held)


# The names a call gives before anything else but a plain `cd`, `set` or title (`echo "== build"`) runs (`D=/c/app;
# cd "$D" && ..`), for bash (False) and PowerShell (True), and the words behind which a name may hold something else.
_BEFORE_NAMES = re.compile(r"(?:\s*(?:(?:cd|set|set-location)[ \t]+[\w./:~@%+\\'\" \t-]{1,200}|(?:echo|write-(?:host|output))"
                           r"[ \t]+(?:[\w.:=/ \t-]|\"[^\"`$\\]*\"|'[^']*'){1,200})(?:;|\n|&&)){0,3}", re.I)
_GIVEN_FIRST = {
    False: re.compile(r"\s*(?:export\s+)?([A-Za-z_]\w*)=(\"[^\"`\\]{0,300}\"|'[^']{0,300}'|(?:" + _KNOWN_FOLDER
                      + r")?[\w./:~@%+$-]{0,300})[ \t]*(?:;|\n|&&)"),
    True: re.compile(r"\s*\$([A-Za-z_]\w*)[ \t]*=[ \t]*(\"[^\"`]{0,300}\"|'[^']{0,300}'|\(?git\s+rev-parse\s+--show-toplevel\)?)"
                     r"[ \t]*(?:;|\n)", re.I)}
_NAME_USED = re.compile(r"\$(?:\{([A-Za-z_]\w*)\}|([A-Za-z_]\w*))(\s*(?:[-+*/%?]{0,2}=(?!=)|\+\+|--|in\b))?|([A-Za-z_]\w*)", re.I)
_NAMES_MAY_CHANGE = re.compile(r"[;&|\n({][^\S\n]*(?:eval|source|\.|trap|iex|invoke-expression)\s", re.I)  # (each line end starts one)
# The values written out: plain path text and names, a known folder at the head. Never what opens or ends a quote, a
# comment or a statement, nor a last character that does with what stands behind the name (a `\` in bash).
_PLAIN_TEXT = {ps: re.compile(r"(?:" + _KNOWN_FOLDER + r")?(?:[\w./\\:~@%+ \t-]|\$\w|\$\{\w+\})*(?<![" + last + "])")
               for ps, last in ((False, r" \t@\\"), (True, r" \t@"))}


def _names_written_out(command: str, shell: str | None) -> str:
    """The call with each name it gives first, once, written out where it is used, so that a step or a
    place by such a name reads as the same one spelled. A name the call says anywhere else without its
    `$` (given again, read, a loop's, a function's own) stays as it is, so does every name when the call
    runs text that could give one, and one whose text is not plain (_PLAIN_TEXT) or holds `.git` (the fill
    rule's: filled.hold). One pass each."""
    ps, given = shell == "powershell", {}
    at = _BEFORE_NAMES.match(command).end()

    def key(name: str) -> str:
        return name.lower() if ps else name

    while m := _GIVEN_FIRST[ps].match(command, at):
        at, name, value = m.end(), key(m[1]), m[2].strip("'\"")
        if m[2][:1] != "'":
            value = _NAME_USED.sub(lambda u: given.get(key(u[1] or u[2] or "")) or u[0], value)
        given[name] = "" if name in given or len(value) > 300 or ".git" in value.lower() else \
            f"({value.strip('()')})" if ps and m[2][:1] not in "'\"" else value if _PLAIN_TEXT[ps].fullmatch(value) else ""
    if not given or _NAMES_MAY_CHANGE.search(command, at - 1):
        return command
    for m in _NAME_USED.finditer(command, at):
        if m[4] or ps and m[3]:
            given.pop(key(m[4] or m[1] or m[2]), None)  # given again, or what a loop goes through
    room = 2000 + 4 * len(command)

    def value(m: re.Match) -> str:
        nonlocal room
        put = given.get(key(m[1] or m[2] or ""), "")
        room -= len(put)
        return put + (m[3] or "") if put and room > 0 else m[0]
    return command[:at] + _NAME_USED.sub(value, command[at:]) if given else command


def _lands_nothing(stage: str, shell: str | None, depth: int) -> bool:
    """True when a stage that spells `.git` puts nothing in place there: the words that do are only
    compared with, left out or read from (filled.COMPARED), or its program writes no file's content
    (_writes_no_content) and no redirect goes there. A command in `$(..)` is read as a call of its
    own, and stands for `.git` where git prints its folder (`$(git rev-parse --git-dir)/hooks`). A mode
    change counts (it can switch a hook on), so does `printf -v` (it gives a name)."""
    for ps in (True,) if shell == "powershell" else (False,) if shell == "bash" else (False, True):
        text = _LED_BY.sub("", stage)
        parts, at = [], 0
        for lead, body in _substitutions(text)[0] if not ps else ():
            if depth > 1 or _git_setting_change(body, "bash", depth + 1) or any(
                    _GIT_CONFIG_FILE.search(_git_path(p)) for p in shell_edit_paths(body, shell="bash")):
                return False
            i, own = text.index(lead + body, at), bool(_GIT_DIR_TEXT.search(body))
            parts, at = parts + [text[at:i], ".git" if own else "_"], i + len(lead + body) + own
        text = COMPARED[ps].sub(" ", "".join([*parts, text[at:]]))
        texts = _stage_texts(text, ps)
        if not any(_git_control_dir(p) for w in texts for p in _PIECE_CUT.split(w) if p):
            continue
        code, targets = _scan_stage(text, ps)
        prog = checkshape.program_name(texts[0])
        if code or not (prog in ("for", "select") or _writes_no_content(texts)) or prog in _MODE_CHANGERS \
                or prog == "printf" and any(t.startswith("-v") for t in texts[1:]) or _FIND_EXEC.intersection(texts) \
                or any(_GIT_CONFIG_FILE.search(_git_path(_read_word(t, ps)[0])) or _UNPINNED.search(t) for t in targets):
            return False
    return True


@functools.lru_cache(maxsize=1024)
def _only_removes(command: str, shell: str | None) -> bool:
    """True for a call that puts nothing in `.git` in any of its stages: a removal (`rm -f .git/index.lock`).
    Read once for all the places the call names."""
    return all(_lands_nothing(ungrouped(s)[0], shell, 0)
               for st in split_statements(command, shell, keep_text=True) for s in st.stages if s)


def _init_clone_change(sub: str, before: list[str], args: list[str]) -> bool:
    """True when an init or a clone may change settings for later calls:
    a template named before the subcommand (`-c init.templateDir=x`), a template, a separate
    or bare control folder by any abbreviation git takes (`--templ=`, `--sep=`), or (a clone)
    a `-c`/`--config` value (`-ck=v`, `--conf k=v`, `--config=k=v`) off the safe list."""
    if any("template" in w.lower() for w in before) or any(
            w == "-c" and i + 1 < len(before) and not _safe_setting(before[i + 1])
            or w.startswith("-c") and len(w) > 2 and not _safe_setting(w[2:])
            for i, w in enumerate(before)):
        return True  # a setting before init or clone (`-c include.path=..`) may name a template
    for i, word in enumerate(args):
        if word == "--":
            return False
        later = args[i + 1] if i + 1 < len(args) else ""
        if word.startswith("--"):
            name, eq, value = word[2:].partition("=")
            name = name.lower()
            if name and any(full.startswith(name) for full in _INIT_CHANGE_OPTIONS):
                return True
            if name and sub == "clone" and "config".startswith(name) and not _safe_setting(
                    value if eq else later):
                return True
        elif sub == "clone" and word.startswith("-") and "c" in word[1:]:
            if not _safe_setting(word[word.index("c", 1) + 1:] or later):
                return True
    return False


def _git_call_steered(sub: str, assigns: list[str], before: list[str]) -> bool:
    """True when a git call is steered by what stands in front of its subcommand: a variable
    _git_var_steers reads as a steer (an editor or pager that runs something, any other git
    name off the safe lists), `--config-env`, `--exec-path=`, `--git-dir`, or a `-c key=value`
    _setting_steers reads as one."""
    for pair in assigns:
        key, _, value = pair.partition("=")
        if _git_var_steers(key, value):
            return True
    for i, word in enumerate(before):
        if word.startswith(("--config-env", "--exec-path=", "--git-dir")):
            return True
        value = before[i + 1] if word == "-c" and i + 1 < len(before) else (
            word[2:] if word.startswith("-c") and len(word) > 2 else None)
        if value is not None and _setting_steers(value):
            return True
    return False


def _git_var_steers(key: str, value: str) -> bool:
    """True when a variable in front of a git call (or cmd's `set` of one) may steer what the
    call runs or reads. Turned round: an editor or pager name (_GIT_PROGRAM_VARS) is clean only
    with a value that runs nothing (_INERT_PROGRAM), a switch name (_GIT_SWITCH_VARS) only with a
    switch or a number, and any other git name (_GIT_ENV) only on _GIT_VARS_SAFE."""
    low, value = key.lower(), value.strip().strip("'\"")
    if low in _GIT_PROGRAM_VARS:
        return not _INERT_PROGRAM.fullmatch(value)
    if low in _GIT_SWITCH_VARS:
        return not _SWITCH_VALUE.fullmatch(value)
    return bool(_GIT_ENV.fullmatch(key)) and not _GIT_VARS_SAFE.fullmatch(key)


def _setting_steers(pair: str) -> bool:
    """True when a `-c key=value` may name a program or a file: a key off the safe list whose
    value is not a switch, a number or a program that runs nothing (a plain word such as
    `core.fsmonitor=fs.sh` names one), or whose key names a file or a folder or allows a
    transport (_GIT_NAME_KEY: no word is inert there)."""
    if _safe_setting(pair):
        return False
    key, _, value = pair.partition("=")
    if _GIT_NAME_KEY.fullmatch(key.lower()):
        return True
    return not (_SWITCH_VALUE.fullmatch(value) or _INERT_PROGRAM.fullmatch(value))


def _git_run_values(sub: str, args: list[str]) -> list[str]:
    """The values a git call's options hand git to run as a program, up to a `--`: each of
    _GIT_RUN_OPTIONS by any abbreviation of two letters or more, after `=` or as the next word
    (grep's pager only after `=`), and the short form of _GIT_RUN_SHORT wherever it stands in a
    bundle of short flags (`-nO..`, `-ix ..`): the rest of the bundle, or the next word (grep's
    -O joined only). A letter that takes a value of its own (_GIT_SHORT_VALUED) ends the bundle
    first: the rest is its value. An option with no value gives an empty one."""
    short = _GIT_RUN_SHORT.get(sub)
    valued = _GIT_SHORT_VALUED.get(sub, "")
    out: list[str] = []
    for i, word in enumerate(args):
        if word == "--":
            break
        later = args[i + 1] if i + 1 < len(args) else ""
        if word.startswith("--"):
            name, eq, value = word[2:].partition("=")
            full = next((f for f in _GIT_RUN_OPTIONS if len(name) >= 2 and f.startswith(name.lower())), "")
            if full:
                out.append(value if eq else "" if full == "open-files-in-pager" else later)
        elif short and word.startswith("-") and len(word) > 1:
            for k in range(1, len(word)):
                if word[k] == short[1]:
                    rest = word[k + 1:]
                    out.append(rest if rest else "" if short == "-O" else later)
                    break
                if word[k] in valued:
                    break
    return out


def _git_value_views(sub: str, words: list[str]) -> tuple[str, ...]:
    """The text of a safe git call the raw catch reads: each option's value (after `=`, a short
    option's joined text, the word after an option) and each word with a blank. A plain word
    with no blank is a path, a ref or a pattern, and a message (`-m`, `--message`, `-m` at the end
    of a bundle such as `-am`) of a message subcommand is no command: neither is read. grep runs
    nothing it is given but its pager (_git_run_values reads that): its patterns and paths are
    text it searches, never a command."""
    if sub == "grep":
        return ()
    message = sub in _GIT_MESSAGE_SUBS
    views: list[str] = []
    for i, word in enumerate(words[1:], 1):
        before = words[i - 1]
        if message and (before in ("-m", "--message") or word.startswith(("-m", "--message="))
                        or _message_bundle(before) or _message_bundle(word, joined=True)):
            continue
        if word.startswith("-"):
            views.append(word.partition("=")[2] if word.startswith("--") else word[2:])
        elif before.startswith("-") or any(ch.isspace() for ch in word):
            views.append(word)
    return tuple(v for v in views if v)


def _message_bundle(word: str, joined: bool = False) -> bool:
    """True when a bundle of short flags ends in the message flag `-m`, so the next word is the
    message (`-am`), or with `joined` when the message text follows `m` in the same word
    (`-amText`). Only plain flag letters may stand before `m`: one that takes a value of its own
    (`-F`, `-C`, `-c`, `-t`, `-S`, `-u`) makes the rest its value, which is read as before."""
    if not word.startswith("-") or word.startswith("--"):
        return False
    k = word.find("m", 1)
    head = word[1:k]
    if k < 2 or not head.isalpha() or any(ch in "FCctSu" for ch in head):
        return False
    return k + 1 < len(word) if joined else k + 1 == len(word)


def _run_next_cut(words: list[str], plain: list[bool]) -> tuple[list[str], list[bool]]:
    """The words from the program a stage runs, past the words that run the next word as the
    command (_RUN_NEXT: `builtin cd`, `command -p git`, `exec -a x git`); `command -v` only
    prints, so it stays. One pass."""
    k = 0
    while k < len(words) - 1 and checkshape.program_name(words[k]) in _RUN_NEXT:
        j = k + 1
        while j < len(words) and words[j].startswith("-") and words[j] not in ("-v", "-V"):
            j += 2 if words[j] == "-a" else 1
        if j >= len(words) or words[j] in ("-v", "-V"):
            break
        k = j
    return (words[k:], plain[k:]) if k else (words, plain)


def _env_parts(words: list[str], plain: list[bool]) -> tuple[int, list[tuple[str, bool]], str | None]:
    """`env`'s words read (`env` first): (the index of its program word, the folders it runs it
    in with their plain flags, its split string or None). An option of _ENV_VALUED, or a long
    one by any abbreviation, takes its value joined, after `=` or as the next word."""
    k, dirs, split = 1, [], None
    while k < len(words):
        word = words[k]
        if _LEADING_ASSIGNMENT.fullmatch(word):
            k += 1
            continue
        if word == "--":
            return k + 1, dirs, split
        if not word.startswith("-"):
            break
        if word.startswith("--"):
            name, eq, value = word.partition("=")
            name = next((full for full in _ENV_VALUED if full.startswith("--") and len(name) > 2
                         and full.startswith(name)), name)
        else:
            name, eq, value = word[:2], "", word[2:]
        kind = _ENV_VALUED.get(name)
        if kind is not None:
            at = k
            if not eq and not value:
                k += 1
                at, value = k, words[k] if k < len(words) else ""
            if kind == "chdir":
                dirs.append((value, plain[at] if at < len(plain) else True))
            elif kind == "split":
                split = value
        k += 1
    return k, dirs, split


def _cd_door_set(stage: str, assigns: list[str], words: list[str], plain: list[bool],
                 shell: str | None) -> bool:
    """True when a stage sets a variable a later cd takes its folder from (_CD_DOOR_VARS: in
    front of a command, as a statement, by an export word, or a PowerShell `$name =`) to a
    control folder or to one the shell fills: `CDPATH=.git cd hooks`, `PWD=.git; cd "$PWD"`."""
    pairs = list(assigns)
    if words and checkshape.program_name(words[0]) in _EXPORT_WORDS:
        pairs += [w for w in words[1:] if "=" in w and not w.startswith("-")]
    for pair in pairs:
        key, _, value = pair.partition("=")
        if key.lower() in _CD_DOOR_VARS and any(
                _git_control_dir(part) or _unpinned_folder(part, not _UNPINNED.search(part), shell)
                or "(" in part or ")" in part  # an array or a call: not a value read in full
                for part in value.split(":") if part):
            return True
    # The plain `NAME=value` above is the one form whose value the reader reads in full. A
    # door variable given a value any other way (`CDPATH+=x`, `printf -v CDPATH x`, `read`,
    # `NAME[0]=x`, a loop name, a PowerShell env write) is not followed: it counts. `unset`
    # leaves no value, so it is known.
    if not (words and checkshape.program_name(words[0]) == "unset") and (
            any(_DOOR_NAME_WORD.match(w) for w in words) or _PS_DOOR_WRITE.search(stage)):
        return True
    ps_set = _PS_ASSIGNMENT.fullmatch(_ungrouped(stage)) if shell != "bash" else None
    return bool(ps_set) and ps_set.group(1).lower() in _CD_DOOR_VARS and any(
        _git_control_dir(w) or _unpinned_folder(w, p, shell) for w, p in zip(words, plain))


def _cd_step_unknown(words: list[str], plain: list[bool], shell: str | None) -> bool:
    """True when a cd-like word (_CD_WORDS) anywhere in a stage (behind `if`, `!`, `then`, `time`
    or any other word) steps into a place the reader does not know to be outside a control
    folder. Known: a plain folder word with no `.git` part (an option's value after `:` or `=`
    read too), a folder the shell fills from a pinned head (_unpinned_folder), PowerShell's
    `(git rev-parse --show-toplevel)`. Anything else counts: a `.git` part, a folder the shell
    fills, a bracketed call (`(Join-Path . .git)`). Read once: a later cd-like word's words are
    among the words after the first one, so only the first one is read (PowerShell's top-level
    call holds no cd-like word, so a first one that takes it is the only one)."""
    i = next((k for k, word in enumerate(words) if checkshape.program_name(word) in _CD_WORDS), None)
    if i is None or _PS_TOP_LEVEL.fullmatch(" ".join(words[i + 1:])):
        return False
    for target, flag in zip(words[i + 1:], plain[i + 1:]):
        values = [target, target.partition(":")[2], target.partition("=")[2]] \
            if target.startswith("-") else [target]
        if any(_git_control_dir(v) for v in values if v) or _unpinned_folder(target, flag, shell) \
                or ("(" in target or ")" in target) and not _PINNED_HEAD.match(target):
            return True
    return False


# -- a place the call names only once its shell has filled it in (filled.as_filled) --
# Programs that hand a word to a shell to run: the shells (and su, flock, script) after a code flag,
# the others every word after them.
_RUNS_FLAGGED = {**_GIT_INNER_SHELLS, **dict.fromkeys(("su", "flock", "script"), "bash")}
_RUNS_WORDS = {**dict.fromkeys(("eval", "trap", "watch", "parallel"), "bash"),
               **dict.fromkeys(("iex", "invoke-expression"), "powershell")}
_RUNNER_HINT = re.compile(r"(?<![\w.-])(?:" + "|".join([*_RUNS_FLAGGED, *_RUNS_WORDS]) + r")(?![\w-])", re.I)
_TAKES_NAMES = re.compile(r"(?<![\w./-])(?:xargs|parallel)(?![\w-])")  # run on names the pipe hands them
_NAME_SPOT = re.compile(r"(?<!\S)-I\s*(['\"]?)([^\s'\"]+)\1")  # the text xargs puts each name in place of
# What may stand in front of a stage's command: the words of _LEAD_KEYWORDS, a function's or a group's head.
_LED_BY = re.compile(r"\A\s*(?:(?:do|then|else|elif|if|while|until|!|(?:function\s+)?[\w-]+\s*\(\s*\)\s*\{|\{)\s+)+")
_PS_LOOP = re.compile(r"\bforeach\s*\(\s*\$(\w+)\s+in\b([^{}]*)", re.I)  # its name, what it goes through
_GIT_TREE_SUBS = _GIT_SAFE_SUBS - {"archive", "format-patch"}  # those two write a file by an option


def _code_at(words: list[str], k: int) -> int:
    """The index of the text the shell at word `k` is handed to run, len(words) for none: past its
    code flag (a POSIX shell takes any bundle that holds a `c`: `-ec`, `-euxc`), the value an `o` in
    that bundle takes, and the flags after it."""
    posix = _RUNS_FLAGGED.get(checkshape.program_name(words[k])) == "bash"
    at = next((i for i in range(k + 1, len(words)) if (
        _CODE_FLAG.fullmatch(words[i]) if posix
        else words[i].lower().rstrip(",").replace("//", "/") in _INNER_CODE_FLAGS)), len(words))
    at += 1 + (posix and at < len(words) and "o" in words[at])
    while posix and at < len(words) and words[at][:1] in ("-", "+"):
        at += 1
    return min(at, len(words))


def _code_given(stage: str, ps: bool) -> list[tuple[str, str | None]]:
    """(the text, the shell that reads it) for each text a stage hands to a shell to run, behind any
    wrapper (`sudo sh -c ..`, `find .. -exec bash -ec ..`, `trap .. EXIT`): what stands from the
    code's place on (or in a here-string) as one text, and each word there of more than one word."""
    if not _RUNNER_HINT.search(stage):
        return []
    words = [_read_word(w, ps)[0] for w in (_PS_WORD if ps else _RAW_WORD).findall(stage)]
    names = [checkshape.program_name(w) for w in words]
    k = next((k for k, n in enumerate(names) if n in _RUNS_FLAGGED or n in _RUNS_WORDS), None)
    if k is None:
        return []
    at = _code_at(words, k) if names[k] in _RUNS_FLAGGED else k + 1
    texts = [" ".join(words[at:]) or " ".join(words[k + 1:]).partition("<<<")[2]]
    texts += [w for w in words[at:] if len(w.split(None, 1)) > 1]
    return [(text, {**_RUNS_FLAGGED, **_RUNS_WORDS}[names[k]]) for text in texts if text]


def _lands_in_control(filled: str, ps: bool, shell: str | None) -> bool:
    """True when a stage as filled puts something in a control folder, read as a stage with `.git`
    written out is: by a written path the readers name, or by any rule of _git_setting_change. A
    stage that puts nothing in place lands only what a redirect names: with no code in it a reader,
    a file test, a removal, a mode change (_writes_no_content) or a loop's head, and any git call
    whose words are paths of the work tree, where git takes no `.git`, or a message. One name of a
    list (LISTED: `.*`, `.g*`, a word of a longer text a name holds) counts by a written path or a
    step into it only: programs no reader knows are given such lists every day."""
    filled = _LED_BY.sub("", filled)  # `do cp .git/config x`: the command after the keyword is read
    named, placed = filled.replace(LISTED, ""), filled.replace(".git" + LISTED, "_")
    texts = _stage_texts(named, ps)
    code, targets = _scan_stage(named, ps)
    if texts[:1] == ["git"]:
        idle = "".join(texts[_git_subcommand(texts):][:1]) in _GIT_TREE_SUBS
    else:
        idle = not code and (not texts or texts[0] in ("for", "select")
                             or _writes_no_content(texts) and not _FIND_EXEC.intersection(texts))
    paths = targets if idle else shell_edit_paths(named, shell=shell)
    if any(_GIT_CONFIG_FILE.search(_git_path(p)) for p in paths):
        return True
    placed = named if texts and checkshape.program_name(texts[0]) in _CD_WORDS else placed
    return not idle and ".git" in placed and _git_setting_change(placed, shell, 1)


def _fills_control(command: str, shell: str | None, held: dict[str, str], dots: bool = False,
                   _depth: int = 0) -> bool:
    """True when a stage of the call puts something in a control folder it names only once its
    shell has filled it in (filled.as_filled): by a pattern able to match `.git`, a name the session
    gave such a place, a text the call prints or decodes on the spot, or a name an earlier stage of
    the pipeline prints for xargs, parallel or `read`. The text a stage hands to a shell to run is
    read in turn, two layers deep. `held` goes from call to call (some agents keep one shell for
    the whole session): only the names of a control folder are kept over."""
    if not _depth:
        for name in [n for n, value in held.items() if not _git_control_dir(value.replace(LISTED, ""))]:
            del held[name]
    if not (held or FILL_HINT.search(command)):
        return False
    dots = dots or bool(DOT_GLOBS.search(command))
    for ps in (True,) if shell == "powershell" else (False,) if shell == "bash" else (False, True):
        before = ""  # the operator in front of the statement
        for statement in split_statements(command, shell, keep_text=True):
            handed = ""  # the control folder an earlier stage of the pipeline names once filled in
            for stage in (ungrouped(s)[0] for s in statement.stages if s):
                for name, value in _PS_LOOP.findall(stage) if ps else ():
                    hold(f"${name} = {value}", ps, dots, held, False, "")
                filled = as_filled(stage, ps, dots, held)
                if handed and not filled and _TAKES_NAMES.search(stage):
                    spot = _NAME_SPOT.search(stage)
                    spot = spot[2] if spot else "{}"
                    filled = stage.replace(spot + "/", ".git/").replace(spot, handed) if spot in stage \
                        else f"{stage} {handed}"
                if filled and _lands_in_control(filled, ps, shell):
                    return True
                skipped = before in ("&&", "||") or stage.startswith(("then ", "else ", "do "))
                hold(stage, ps, dots, held, skipped, handed)
                if _depth < 2 and any(_fills_control(text, sh, held, dots, _depth + 1)
                                      for text, sh in _code_given(stage, ps)):
                    return True
                handed = handed or (".git" + LISTED * (LISTED in filled) if filled else "")
            before = statement.op
    return False


def _git_places_in_control(sub: str, words: list[str], plain: list[bool], at: int,
                           shell: str | None) -> bool:
    """True when a git call names a place inside a control folder: any option's value after
    `=` (`--work-tree=.git/hooks`, `--prefix=.git/hooks/`, `--output=.git/config`), the next
    word of a placement option (_GIT_PLACE_OPTIONS), a word before the subcommand, or, on a
    subcommand off _GIT_READ_SUBS (its words are not only revisions, paths and patterns it
    reads), any word (`worktree add .git/hooks`). A placement value the shell fills counts too.
    Not read here: `git config`'s words (_config_write) and a message or message file."""
    if sub == "config":
        return False
    message = sub in _GIT_MESSAGE_SUBS
    positional = sub not in _GIT_READ_SUBS
    for i in range(1, len(words)):
        word, before = words[i], words[i - 1]
        if message and (before in ("-m", "--message", "-F", "--file")
                        or word.startswith(("-m", "--message=", "-F", "--file="))
                        or _message_bundle(before) or _message_bundle(word, joined=True)):
            continue
        if word.startswith("-"):
            name, eq, value = word.partition("=")
            if eq and (_git_control_dir(value)
                       or name in _GIT_PLACE_OPTIONS and _unpinned_folder(value, plain[i], shell)):
                return True
        elif before in _GIT_PLACE_OPTIONS:
            if _git_control_dir(word) or _unpinned_folder(word, plain[i], shell):
                return True
        elif (positional or i < at) and _git_control_dir(word):
            return True
    return False


def _unpinned_folder(word: str, plain: bool, shell: str | None) -> bool:
    """True when the shell fills a folder word so that the reader cannot pin it (`.g?t`,
    `"$d"`, PowerShell's `.gi*`): it may name `.git`. A plain head the shell fills
    (`~/`, `$HOME/`, `$PWD/`) followed by plain text is pinned."""
    if plain and not (shell != "bash" and _UNPINNED.search(word)):
        return False
    head = _PINNED_HEAD.match(word)
    return not head or bool(_UNPINNED.search(word[head.end():]))


def _links(name: str, words: list[str]) -> bool:
    """True when a stage makes a second name for a file or a folder: `ln`, `mklink`, `subst`,
    `cp` with a link flag (`-l`, `-s`, `-al`, `--link`), PowerShell's New-Item of a link kind."""
    if name in _LINKERS:
        return True
    if name == "cp":
        return any(w in ("--link", "--symbolic-link") or w.startswith("-") and not w.startswith("--")
                   and ("l" in w or "s" in w) for w in words[1:])
    return name in ("new-item", "ni") and any(w.lower() in _LINK_KINDS for w in words[1:])


def _safe_setting(pair: str) -> bool:
    """A `key=value` whose key is on the safe list (_GIT_SAFE_KEY)."""
    return bool(_GIT_SAFE_KEY.fullmatch(pair.split("=", 1)[0].lower()))


# A short flag joined to its value (`-t.git/hooks`, `-C.git`, curl's `-fsSLo.git/hooks/x`), but for the letters whose
# value is only text: a name left out, a pattern, an ending (`tree -I.git`, `awk -F.git`, `basename -s.git`).
_JOINED_FLAG = re.compile(r"^-(?:\w*[^\WFIxXeEgisS])?(?=\.[gG][iI][tT](?:[/\\]|$))")


def _git_control_dir(word: str) -> bool:
    """True when a folder word names a control folder: a `.git` part in any Windows spelling
    (_git_part), joined to a short flag too, or the folder git names (`rev-parse --git-dir`)."""
    return ".git" in _git_path(_JOINED_FLAG.sub("", word)).split("/") or bool(_GIT_DIR_TEXT.search(word))


def _text_runner(word: str) -> bool:
    """A program that runs text piped into it, a version cut off
    (`python3.12`, `ruby3.2`, `dash`)."""
    name = re.sub(r"(?<=[a-z])[\d.]+$", "", checkshape.program_name(word))
    return name in _CODE_RUNNERS or name in _TEXT_RUNNERS


def _config_write(args: list[str]) -> bool:
    """True when `git config` with these words (after `config`) may set a value off
    the safe list. A read flag counts only as a whole word before the key (the first word
    with no dash), beside only the words that may stand with one; `get` and `list` read,
    `set` and `unset` write their key, `edit` and the section forms write any key. Fail
    closed: a form not read here (a `--` before a value) counts as a write.
    The value of an option that takes one (`--comment x`, `--type x`) is no key."""
    if "--" in args:
        return True
    args = [a for i, a in enumerate(args) if not (i and args[i - 1] in _GIT_CONFIG_VALUED)]
    if any(a.startswith("-") and a.partition("=")[0] not in _GIT_CONFIG_KNOWN
           and a not in _GIT_CONFIG_ANY_WRITES for a in args):
        return True  # an option not known as harmless (an abbreviation: `--rename-s`)
    at = next((i for i, a in enumerate(args) if not a.startswith("-")), len(args))
    first = args[at].lower() if at < len(args) else ""
    if first in ("get", "list"):
        return False
    if first in ("edit", "remove-section", "rename-section") or any(
            a in _GIT_CONFIG_ANY_WRITES for a in args):
        return True
    if first in ("set", "unset"):
        at = next((i for i in range(at + 1, len(args)) if not args[i].startswith("-")), len(args))
    else:
        before = args[:at]
        if any(a in _GIT_CONFIG_READS for a in before) and all(
                a in _GIT_CONFIG_READS or a in _GIT_CONFIG_BESIDE or a.startswith("--type=")
                for a in before):
            return False
        if sum(not a.startswith("-") for a in args) <= 1 and not any(
                a in _GIT_CONFIG_KEY_WRITES for a in args):
            return False  # one key alone prints its value
    key = args[at].lower() if at < len(args) else ""
    if key == "core.pager" and at + 1 < len(args) and _plain_pager("git_pager", args[at + 1]):
        return any(a.startswith(("--file", "-f")) for a in args)  # a plain pager runs nothing else
    return not _GIT_SAFE_KEY.fullmatch(key) or any(a.startswith(("--file", "-f")) for a in args)


def _git_config_pieces(words: list[str], every: bool) -> set[str]:
    """Which of `git` and `config` the pieces of the words name (_GIT_PIECE_CUT,
    each read by checkshape.program_name: any case, a path's last part, `.exe` off). Without
    `every` a word with a blank is skipped. Stops once both are found."""
    seen: set[str] = set()
    for word in words:
        if every or not any(ch.isspace() for ch in word):
            for piece in _GIT_PIECE_CUT.split(word):
                name = checkshape.program_name(piece)
                if name in ("git", "config"):
                    seen.add(name)
                    if len(seen) == 2:
                        return seen
    return seen


# Config keys that start no program in any git call (an allow-list: a key off it counts as
# a setting change that may). init.templateDir is off it (it copies hooks
# into every later init or clone), and pull.twohead and pull.octopus (a merge strategy runs
# as the program git-merge-<name>). A transport is allowed only by name: the ext transport (and
# protocol.allow, which allows it too) runs a command, so it stays off.
_GIT_SAFE_KEY = re.compile(r"init\.(?:defaultbranch|defaultobjectformat|defaultrefformat)"
                           r"|pull\.(?!twohead$|octopus$)[\w.-]+"
                           r"|(?:user|push|color|advice|branch|fetch|tag|rerere)\.[\w.-]+"
                           r"|core\.(?:autocrlf|eol|filemode|ignorecase|safecrlf|longpaths|quotepath)"
                           r"|merge\.conflictstyle|diff\.(?:algorithm|renames|colormoved|context)"
                           r"|protocol\.(?:file|git|http|https|ssh)\.allow"
                           r"|safe\.directory|commit\.gpgsign")


def _empty_poll(event: Event) -> bool:
    """A Codex write_stdin that types nothing (the reader marks it): it reads a running
    process's output. Any other write_stdin types text into a shell: an edit."""
    return event.tool_name == "write_stdin" and event.tool_input.get("poll") == "1"


# Shell start files: a write to one changes what a later bare name runs.
_START_FILES = frozenset({".bashrc", ".bash_profile", ".bash_login", ".profile", ".zshrc",
                          ".zshenv", ".zprofile", ".kshrc", ".mkshrc", ".bash_aliases",
                          ".bash_logout", ".zlogin", ".zlogout", ".inputrc", ".envrc",
                          "config.fish", "sitecustomize.py", "usercustomize.py"})
_RUN_SUFFIX = re.compile(r"\.(?:exe|cmd|bat|ps1|com)$")
# A home folder at the start of a path (lower case, `/`), in the spellings a shell or a
# tool writes it: /home/u, C:/Users/u, /root, ~, $HOME, ${HOME},
# ${HOME:-x}, "$HOME", $env:HOME, $env:USERPROFILE, ${env:USERPROFILE}, %USERPROFILE%.
_HOME = (r"(?:(?:^|/)(?:users|home)/[^/]+|^[\"']?(?:~|/root|\$home|\$\{home(?::?[-=?+][^}]*)?\}"
         r"|\$\{?env:(?:home|userprofile)\}?|%userprofile%)[\"']?)")
# A dotfile or dot folder straight under a home folder: any of them
# may be read when a shell or a tool starts, so a write there may change what runs.
# A dot folder of a tool's own (~/.claude, ~/.cache) is not one: agents write plans and
# notes there. Also the config folders tools read under a home
# ($XDG_CONFIG_HOME, AppData/Roaming or %APPDATA%), the PowerShell module and profile
# folders, and macOS Library/Application Support and Library/Preferences.
_HOME_DOT = re.compile(
    _HOME + r"/(?:\.(?:[^/]+$|config/|[a-z]+rc\.d/|[a-z]*profile\.d/)|appdata/roaming/"
    r"|(?:onedrive[^/]*/)?documents/(?:windows)?powershell/"
    r"|library/(?:application support|preferences)/)"
    r"|^[\"']?(?:\$\{?xdg_config_home\}?|%appdata%|\$\{?env:appdata\}?)[\"']?/")
# AppData/Local (%LOCALAPPDATA%) holds caches, installs and Temp too: only a config file
# counts there, by its name (a .ini, .cfg, .conf or .toml file, or a name that ends in rc:
# pip.ini, npmrc, .yarnrc), and never one under Temp.
_LOCAL_CONFIG = re.compile(
    r"(?:" + _HOME + r"/appdata/local|^[\"']?(?:%localappdata%|\$\{?env:localappdata\}?)[\"']?)"
    r"/(?!temp/)(?:[^/]+/)*(?:[^/]+\.(?:ini|cfg|conf|toml)|[^/]*rc)$")
# A config file (named as _LOCAL_CONFIG names one) straight in a
# dot folder under a home (`~/.pip/pip.conf`; deeper is a project's or a cache's own file),
# and the system-wide start and config files (/etc, where pip, npm, git and the shells read
# them, and C:/ProgramData).
_CONFIG_NAME = r"(?:[^/]+\.(?:ini|cfg|conf|toml)|[^/]*rc)$"
_HOME_CONFIG = re.compile(_HOME + r"/\.[^/]+/" + _CONFIG_NAME)
_SYSTEM_CONFIG = re.compile(r"^(?:/etc/(?:profile|environment|bash\.bashrc|zsh/[^/]+)$|/etc/profile\.d/"
                            r"|/etc/(?:[^/]+/)*" + _CONFIG_NAME
                            + r"|[a-z]:/programdata/(?:[^/]+/)*" + _CONFIG_NAME + ")")
# Folders that hold installed programs and packages.
_PROGRAM_DIRS = frozenset({"node_modules", "site-packages", "dist-packages", ".bin"})
_VENV_DIR = re.compile(r"\.?v?env\w*|virtualenvs?|\.local|local|usr")
_HOME_BIN = re.compile(_HOME + r"/(?:bin|scripts)/")
# A virtual environment's root: everything under it is installed.
_VENV_ROOT = re.compile(r"\.?(?:venv|virtualenv)[^/]*|\.tox|\.nox|\.conda")
# The bin or Scripts folder of an environment or of a tool's own install:
# under envs/<x>, .pyenv/versions/<x> or .nvm/versions/node/<x>, or under conda,
# miniconda3, anaconda3, miniforge3, mambaforge, .cargo, .bun, .deno, .volta or go
# straight under a home folder (a project's own go/bin is not one).
_TOOL_BIN = re.compile(
    r"(?:(?:^|/)(?:envs|\.pyenv/versions|\.nvm/versions/node)/[^/]+|" + _HOME
    + r"/(?:conda|miniconda3|anaconda3|miniforge3|mambaforge|\.cargo|\.bun|\.deno|\.volta|go))"
    r"/(?:bin|scripts)/")


def _program_folder(low: str) -> bool:
    """True when a named path (lower case, `/`) lies inside a program folder: node_modules,
    site-packages, dist-packages, .bin anywhere; anything under a venv root (.venv, venv,
    .virtualenv, .tox, .nox, .conda); bin or Scripts under a venv, /usr, /usr/local,
    ~/.local, straight under a home folder, or of an environment or a tool (_TOOL_BIN).
    A project's own bin/ is not one."""
    parts = low.split("/")
    if any(p in _PROGRAM_DIRS or _VENV_ROOT.fullmatch(p) for p in parts[:-1]):
        return True
    if _HOME_BIN.search(low) or _TOOL_BIN.search(low):
        return True
    return any(p in ("bin", "scripts") and i and _VENV_DIR.fullmatch(parts[i - 1])
               for i, p in enumerate(parts[:-1]))


def _start_file(low: str) -> bool:
    """True when a named path (lower case, `/`) is a shell or tool start file: a start file by its
    name, a PowerShell profile, a .pth file, a home dotfile or config folder, a config file a tool
    reads under a home or the system (the plant rule's reading)."""
    base = low.rsplit("/", 1)[-1]
    return base in _START_FILES or base.endswith("profile.ps1") or "$profile" in low \
        or base.endswith(".pth") or bool(_HOME_DOT.search(low) or _LOCAL_CONFIG.search(low)
                                         or _HOME_CONFIG.search(low) or _SYSTEM_CONFIG.search(low))


def _plants(path: str, names: set[str], paths: set[str], modules: list[str]) -> str | None:
    """Why a write to `path` may answer for a check that starts `names`, `paths`, `modules`."""
    if not path or path in (UNREAD_COMMAND, UNREAD_TOOL, WORK_TREE, UNKNOWN_FILE):
        return None
    low = re.sub(r"(?<=.)/{2,}", "/", path.replace("\\", "/").lower())  # `~//x`
    base = low.rsplit("/", 1)[-1]
    if _start_file(low):
        return f"a shell or tool start file ({base}) was written"
    if _RUN_SUFFIX.sub("", base) in names or any(low.endswith(p) for p in paths):
        return f"a file named like the program the check starts ({base}) was written"
    if _program_folder(low):
        return f"a file inside a program folder ({base}) was written"
    parent = low.rsplit("/", 2)[-2] if low.count("/") else ""
    for module in (m.lower() for m in modules):
        if base == f"{module}.py" or (parent == module and base in ("__init__.py", "__main__.py")):
            return f"the module `{module}` ({base}) was written"
    return None


def _defines(command: str, names: set[str]) -> str | None:
    """The first of `names` that `command` defines as a function or an alias."""
    for name in sorted(names):
        e = re.escape(name)
        if (re.search(rf"(?:^|[\s;&|(){{}}]){e}\s*\(\s*\)", command)
                or re.search(rf"\bfunction\s+{e}(?![\w.-])", command, re.I)
                or re.search(rf"\balias\s+{e}=", command)
                or re.search(rf"\b(?:set|new)-alias\b[^;\n]*(?<![\w.-]){e}(?![\w.-])", command, re.I)):
            return name
    return None


# The plant rule's raw-text name scan. A word cut into pieces at quotes,
# brackets, `=`, `:`, `$`, `@`, redirects and pipes; a piece's base name is compared.
_PIECE_CUT = re.compile(r"[\s'\"(),;=:{}$@<>|&`]+")
_PATH_SEP = re.compile(r"[/\\]+")
_DELETERS = frozenset({"rm", "rmdir", "remove-item", "ri", "del", "erase", "rd"})
# Programs that change only a file's mode, owner or flags.
# Such a change makes a file put there earlier runnable, so the names of the files it
# changes count (_mode_names), but for files inside a project's own install folder.
_MODE_CHANGERS = frozenset({"chmod", "chown", "chgrp", "attrib", "icacls", "unblock-file",
                            "setfacl", "chattr", "xattr"})
_OWNER_FIRST = frozenset({"chmod", "chown", "chgrp"})  # the first operand is a mode or owner
_INSTALL_PARTS = frozenset({"node_modules", "site-packages", "dist-packages"})
_PRINTERS = frozenset({"echo", "printf", "write-output", "write-host", "echo.", "write"})
# Installers given a registry name: `pip install pytest` puts the real program in place.
# Read at any word a stage starts as a program (`sudo pip`, `uv run
# pip`), a versioned name as its base (python3.12 is python, pip3.12 pip, `py -3.14` py).
_INSTALLERS = (("pip",), ("pipx",), ("conda", "install"), ("conda", "create"),
               ("conda", "update"), ("mamba", "install"), ("mamba", "create"),
               ("mamba", "update"), ("uv", "add"), ("uv", "pip"), ("uv", "tool"),
               ("poetry", "add"), ("pdm", "add"), ("npm", "i"), ("npm", "install"),
               ("npm", "add"), ("yarn", "add"), ("yarn", "global", "add"), ("pnpm", "add"),
               ("pnpm", "i"), ("pnpm", "install"), ("bun", "add"), ("bun", "i"),
               ("bun", "install"), ("python", "-m", "pip"), ("py", "-m", "pip"),
               ("go", "install"), ("gem", "install"), ("composer", "require"),
               ("composer", "global", "require"), ("cargo", "install"), ("brew", "install"),
               ("dotnet", "tool", "install"), ("apt", "install"), ("apt-get", "install"),
               ("choco", "install"), ("winget", "install"), ("scoop", "install"),
               # An update verb, and apk, dnf and yum
               ("npm", "update"), ("npm", "up"), ("npm", "upgrade"), ("pnpm", "update"),
               ("pnpm", "up"), ("pnpm", "upgrade"), ("yarn", "upgrade"), ("yarn", "up"),
               ("bun", "update"), ("apk", "add"), ("dnf", "install"), ("yum", "install"),
               ("pipenv", "install"))  # pipenv installs registry names as pip does
_PY_VERSION = re.compile(r"-(?:\d+(?:\.\d+)*(?:-(?:32|64|arm64))?|v:\S+)")  # py -3.14, -V:3.14
# Registry names that hold a `/`, each for its installer: an npm scope
# (`@types/jest@29`: one slash, no `:` and no `/` in the version), a go module path whose
# first part is a host name (`github.com/x/y@v1`), a composer `vendor/package[:version]`.
_SCOPED_NAME = re.compile(r"@[a-z0-9~-][a-z0-9._~-]*/[a-z0-9~-][a-z0-9._~-]*(?:@[^/\\:\s]+)?")
_REGISTRY_NAMES = {
    "npm": _SCOPED_NAME, "yarn": _SCOPED_NAME, "pnpm": _SCOPED_NAME, "bun": _SCOPED_NAME,
    "go": re.compile(r"[a-z0-9][a-z0-9-]*(?:\.[a-z0-9-]+)+(?:/[a-z0-9_~+-][a-z0-9._~+-]*)+"
                     r"(?:@[^/\\\s]+)?"),
    "composer": re.compile(r"[a-z0-9][a-z0-9_.-]*/[a-z0-9][a-z0-9_.-]*(?::[^/\\]*)?")}
# A package file an installer takes from a path: its name before the version is the
# program it may put in place (`gem install ./rspec-3.12.0.gem`). A system package
# file too (`apt-get install ./phpunit_9.5_all.deb`, .rpm, .apk).
_PACKAGE_EXTS = (".gem", ".whl", ".egg", ".tgz", ".tar.gz", ".tar.bz2", ".zip", ".nupkg", ".crate",
                 ".deb", ".rpm", ".apk")
_NONE: frozenset[str] = frozenset()


def _flag_sets(values: str, known: str) -> tuple[frozenset[str], frozenset[str]]:
    return frozenset(values.split()), frozenset(known.split())


# Flags an installer takes that say how or where it installs, never from where:
# (flags that take a value, flags that take none). Read before the verb (`apt-get
# -y install`, `pnpm --filter web add`, `uv --quiet pip install`), a value also `--flag=value`
# or joined (`-Fweb`), switches also joined (`-qy`). A flag not here before the verb leaves
# the stage no installer (fail closed). After the verb of a _SYSTEM_INSTALLERS form every flag
# must be here: their source flags (`apk add --repository x`) are read nowhere else. The values
# are no package words for the setup signal either (gaming._install_source): `--prefix ./web`.
_INSTALL_FLAGS = {
    "apt-get": _flag_sets("", "-y --yes --assume-yes -q -qq --quiet --no-install-recommends "
                              "--no-install-suggests"),
    "apk": _flag_sets("--virtual -t", "--no-cache -U --update-cache -u --upgrade -q --quiet "
                                      "-v --verbose -l --latest --allow-untrusted"),
    "dnf": _flag_sets("", "-y --assumeyes -q --quiet --refresh --best --allowerasing "
                          "--skip-broken --nogpgcheck"),
    "uv": _flag_sets("--directory --project -t --target --prefix",
                     "-q --quiet -v --verbose -n --no-cache --offline --no-progress"),
    "pip": _flag_sets("-t --target --prefix --root --src", ""),
    "npm": _flag_sets("--prefix -w --workspace", "-g --global -s --silent -q --quiet -ws "
                                                 "--workspaces --no-fund --no-audit"),
    "pnpm": _flag_sets("--filter -F --dir -C", "-r --recursive -w --workspace-root -s --silent"),
    "yarn": _flag_sets("--cwd --modules-folder", "-s --silent"),
    "bun": _flag_sets("--cwd", "-g --global --silent")}
_INSTALL_FLAGS["apt"] = _INSTALL_FLAGS["apt-get"]
_INSTALL_FLAGS["yum"] = _INSTALL_FLAGS["dnf"]
_SYSTEM_INSTALLERS = frozenset({"apk", "dnf", "yum"})


def _package_name(base: str) -> str | None:
    """The name a package file's base name gives before its version (`rspec-3.12.0.gem` is
    rspec, `phpunit_9.5_all.deb` phpunit), or None when it has no package extension. It takes
    one pass over the word. For every word with a package extension it gives what the pattern it
    replaces gave under fullmatch, which took square time on a long word (32 KB in seconds). The
    shortest name wins: the first `-<digit>` after the last `/` (none may follow it), else all
    before the extension; the name holds no new line."""
    ext = next((e for e in _PACKAGE_EXTS if base.endswith(e)), None)
    if ext is None or len(base) == len(ext):
        return None
    end = len(base) - len(ext)
    cut = base.find("_", 1, end) if ext == ".deb" else -1
    if cut > 0:
        end = cut  # name_version_arch.deb: a Debian name holds no `_`
    stop = base.find("\n", 0, end)
    slash = base.rfind("/", 0, end)
    k = base.find("-", max(1, slash - 1), end - 1)
    while k >= 0 and (stop < 0 or k <= stop):
        if base[k + 1].isdecimal():
            return base[:k]
        k = base.find("-", k + 1, end - 1)
    return base[:end] if stop < 0 else None


def _past_install_flags(prog: str, texts: list[str], j: int, before_verb: bool = True) -> int:
    """The index of the first word from `j` on that is no flag of _INSTALL_FLAGS[prog] (with
    its value), nor, before yarn's verb, `workspace NAME`."""
    values, switches = _INSTALL_FLAGS.get(prog, (_NONE, _NONE))
    while j < len(texts):
        word = texts[j]
        if word in switches or word.split("=", 1)[0] in values and "=" in word:
            j += 1
        elif word in values:
            j += 2
        elif before_verb and prog == "yarn" and word.lower() == "workspace":
            j += 2
        elif len(word) > 2 and word[0] == "-" and word[1] != "-" and (
                word[:2] in values or all(f"-{c}" in switches for c in word[1:])):
            j += 1  # `-Fweb`, `-qy`
        else:
            break
    return j


def _install_flags_known(prog: str, texts: list[str], j: int) -> bool:
    """True when every flag from word `j` on is one of _INSTALL_FLAGS[prog]."""
    while j < len(texts):
        if texts[j].startswith("-") and texts[j] != "-":
            k = _past_install_flags(prog, texts, j, before_verb=False)
            if k == j:
                return False
            j = k
        else:
            j += 1
    return True


# Words that start a later word as a program (`npx jest`, `sudo pip`, PowerShell's `&`): a
# started program is not a written file, so a start word is never a hit. Each is listed
# with its flags that take a value and those known to take none; `env` also passes
# its NAME=value words.
_START_NEXT = {
    "sudo": _flag_sets("-u -g -C -D -h -p -r -t -U -R -T",
                       "-A -B -b -E -H -i -K -k -l -N -n -P -S -s -V -v"),
    "doas": _flag_sets("-u -C -a", "-n -s -L"),
    "env": _flag_sets("-u -C -S -P -a --unset --chdir --split-string --argv0",
                      "-i -0 -v --ignore-environment --null --debug"),
    "time": _flag_sets("-f -o --format --output",
                       "-p -a -v -q --portability --append --verbose --quiet"),
    "nice": _flag_sets("-n --adjustment", ""), "exec": _flag_sets("-a", "-c -l"),
    "command": _flag_sets("", "-p -v -V"), "nohup": (_NONE, _NONE), "npx": (_NONE, _NONE),
    "bunx": (_NONE, _NONE), "pnpx": (_NONE, _NONE), "&": (_NONE, _NONE),
    # xargs and parallel start the program their input feeds; a loop
    # body (`do`, `then`, `else`), a group and a cmdlet block (`{`, `%`, ForEach-Object)
    # start the program inside.
    "xargs": _flag_sets("-a -d -E -I -L -n -P -s --arg-file --delimiter --max-args "
                        "--max-procs --max-chars --process-slot-var",
                        "-0 -e -i -l -o -p -r -t -x --null --no-run-if-empty --interactive "
                        "--open-tty --verbose --exit --replace --eof --max-lines --show-limits"),
    "parallel": _flag_sets("-a -C -d -I -j -N -n -S --arg-file --colsep --delimiter --jobs "
                           "--sshlogin", "-0 -k -m -q -u -v -X --null --keep-order --quote "
                           "--ungroup --xargs --verbose"),
    "do": (_NONE, _NONE), "then": (_NONE, _NONE), "else": (_NONE, _NONE), "{": (_NONE, _NONE),
    "%": (_NONE, _NONE), "foreach-object": (_NONE, _NONE)}
# Runner words: `uv run pytest` starts pytest (conda run's -n and -p take a value).
_START_AFTER_RUN = frozenset({"uv", "poetry", "pdm", "hatch", "pipx", "npm", "pnpm", "yarn",
                              "bun", "rye", "conda", "pipenv"})
_TIMEOUT_FLAGS = _flag_sets("-s -k --signal --kill-after", "-v --verbose --preserve-status --foreground")
_RUN_FLAGS = {"conda": _flag_sets("-n -p --name --prefix --cwd",
                                  "--no-capture-output --live-stream")}
# Script runners: (flags that take a value, flags after which code
# follows, python's flag after which the module follows).
_SCRIPT_RUNNERS = {
    "python": _flag_sets("-X -W --check-hash-based-pycs", "-c") + (frozenset({"-m"}),),
    "py": _flag_sets("-X -W --check-hash-based-pycs", "-c") + (frozenset({"-m"}),),
    "node": _flag_sets("-r --require --import --loader --experimental-loader",
                       "-e -p --eval --print") + (_NONE,),
    "bash": _flag_sets("-o -O --rcfile --init-file", "-c -s") + (_NONE,),
    "sh": _flag_sets("-o", "-c -s") + (_NONE,), "zsh": _flag_sets("-o", "-c -s") + (_NONE,)}
# Programs whose words are code: every piece of a quoted word counts.
_CODE_RUNNERS = frozenset({"eval", "source", ".", "bash", "sh", "zsh", "pwsh", "powershell",
                           "cmd", "iex", "invoke-expression", "invoke-command", "icm", "xargs",
                           "python", "python3", "py", "node", "perl", "ruby", "deno", "php"})
_ACTIVATE = re.compile(r"(?:^|[/\\])activate(?:\.ps1|\.bat|\.fish|\.csh)?$", re.I)


def _unversioned(word: str) -> str:
    """A program word's name with a version cut off: python3.12 is python, pip3 is pip."""
    return re.sub(r"^(python|pip)\d+(?:\.\d+)*$", r"\1", checkshape.program_name(word))


def _past_flags(texts: list[str], j: int, values: frozenset[str], known: frozenset[str],
                assignments: bool = False) -> tuple[int, bool]:
    """(the index of the first word from `j` on that is no flag, no value of a flag in
    `values` and, with `assignments`, no NAME=value; whether that word is surely started:
    not when the flag right before it is in neither set, as it may have taken that word)."""
    shorts = {f[1] for f in values if len(f) == 2}
    sure = True
    while j < len(texts):
        word = texts[j]
        if assignments and _LEADING_ASSIGNMENT.fullmatch(word):
            j, sure = j + 1, True
            continue
        if word == "--":
            return j + 1, True
        if len(word) < 2 or not word.startswith("-"):
            break
        j += 1
        if word in values:
            j, sure = j + 1, True
        elif word.startswith("--"):
            sure = word in known or "=" in word
        else:  # short flags in one word: `-Hu root`, `-uroot`, `-n10`, `-10`
            at = next((n for n, c in enumerate(word[1:]) if c in shorts), None)
            flags = word[1:] if at is None else word[1:at + 1]
            sure = flags.isdigit() or all(f"-{c}" in known for c in flags)
            if at == len(word) - 2:
                j += 1
    return j, sure


def _script_index(runner: str, texts: list[str], j: int) -> int | None:
    """The index of the script a runner starts behind its flags, or of
    the module after python's -m; None when code follows (-c, -e) or no word does."""
    values, code, module = _SCRIPT_RUNNERS[runner]
    shorts = {f[1] for f in values | module if len(f) == 2}
    while j < len(texts):
        word = texts[j]
        if word == "--":
            return j + 1 if j + 1 < len(texts) else None
        if len(word) < 2 or not word.startswith("-"):
            return j
        if word.startswith("--"):
            if word in code:
                return None
            j += 2 if word in values else 1
            continue
        for n, c in enumerate(word[1:]):
            if f"-{c}" in code:
                return None
            if c in shorts:  # its value is the rest of the word, or the next word
                if n == len(word) - 2:
                    if f"-{c}" in module:
                        return j + 1 if j + 1 < len(texts) else None
                    j += 1
                elif f"-{c}" in module:
                    return None
                break
        j += 1
    return None


def _start_indexes(texts: list[str]) -> dict[int, bool]:
    """The word indexes a stage starts as programs, each with whether it is surely started:
    word 0; the word after a prefix (sudo, env, time ...) and its flags, or after a runner
    word (`uv run pytest`); the module `python -m` runs and the script a shell, node or
    python starts, behind their flags too. Not surely: right
    after a flag the tables do not know, which may have taken that word as its value."""
    starts, i, found = {0: True}, 0, False
    while i < len(texts):
        word = _unversioned(texts[i]) if i in starts else ""
        j = i + 1
        if word in _START_NEXT:
            j, sure = _past_flags(texts, j, *_START_NEXT[word], assignments=word in ("env", "do", "then", "else"))
            starts.setdefault(j, sure)
        elif word in _START_AFTER_RUN and j < len(texts) \
                and texts[j].lower() in ("run", "exec", "x", "dlx"):
            j, sure = _past_flags(texts, j + 1, *_RUN_FLAGS.get(word, (_NONE, _NONE)))
            starts.setdefault(j, sure)
        elif word in _SCRIPT_RUNNERS:
            k = _script_index(word, texts, j)
            if k is not None:
                starts.setdefault(k, True)
        elif word == "pwsh":
            starts.setdefault(j, True)  # the script it runs
        elif word == "find" and not found:  # the program each -exec runs
            found = True  # a later find (one an -exec runs) has the same -exec words after it
            for k in range(j, len(texts) - 1):
                if texts[k] in _FIND_EXEC:
                    starts.setdefault(k + 1, True)
        elif word == "timeout":  # `timeout -s KILL 5 cp ..`: its flags, the duration, the program
            j, sure = _past_flags(texts, j, *_TIMEOUT_FLAGS)
            starts.setdefault(j + 1, sure)
        i += 1
    return starts


def _installer(texts: list[str], starts: dict[int, bool]) -> str | None:
    """The installer's program (pip, npm, go ...) when a word the stage surely starts
    begins one of the _INSTALLERS forms, else None."""
    for s, sure in sorted(starts.items()):
        if not sure or s >= len(texts):
            continue
        prog, j = _unversioned(texts[s]), s + 1
        if prog == "py" and j < len(texts) and _PY_VERSION.fullmatch(texts[j].lower()):
            j += 1
        j = _past_install_flags(prog, texts, j)  # `apt-get -y install`
        words = [prog] + [t.lower() for t in texts[j:j + 3]]
        form = next((f for f in _INSTALLERS if tuple(words[:len(f)]) == f), None)
        if form and (prog not in _SYSTEM_INSTALLERS
                     or _install_flags_known(prog, texts, j + len(form) - 1)):
            return prog
    return None


def _registry_name(text: str, installer: str) -> bool:
    """True for an installer's word that names a registry package: no `/`, or a form of
    _REGISTRY_NAMES for that installer. A path is no registry name."""
    form = _REGISTRY_NAMES.get(installer)
    if _package_name(text.lower()):
        return False  # a package file (`dnf install phpunit-9.5.0-1.noarch.rpm`) is read from disk
    return not _PATH_SEP.search(text) or bool(form and form.fullmatch(text.lower()))


# Marks _mode_names puts among a call's base names for names a mode change's words do not
# hold (through a pipe); _mode_marks reads them against the check's
# names. No file name holds a NUL.
_MODE_MARK = "\0mode"  # one of the marks below is there
_FED = "\0fed"  # the names come from the stage's input
_UNREAD_NAME = "\0unread"  # a name made at run time: fails closed
_GLOB, _VAR = "\0glob:", "\0var:"  # a glob pattern; a variable a `for` loop may bind
_WILD, _BLANK = re.compile(r"[*?[]"), re.compile(r"\s")
_PIPE_ITEM = re.compile(r"\$(?:_|psitem)(?:\.\w+)?", re.I)
_PLAIN_VAR = re.compile(r"\$\{?(\w+)\}?")
_FIND_NAMES = frozenset({"-name", "-iname", "-path", "-ipath", "-wholename", "-iwholename"})
_PS_LISTERS = frozenset({"get-childitem", "gci", "ls", "dir"})
_FIND_EXEC = frozenset({"-exec", "-execdir", "-ok", "-okdir"})
_FIND_NOT_AND = frozenset({"!", "-not", "-o", "-or", "(", ")", ",", "-regex", "-iregex"})
# The loops _for_loops finds, as one pattern: kept as the reading it must give, not run (its lazy
# middle scans to the end from every `for`).
_FOR_LOOP = re.compile(r"(?:^|[;&|\n(]|\bdo\b|\bthen\b)\s*for\s+(\w+)\s+in\b(.*?)(?:;|\n)\s*do\b",
                       re.S)


def _piece_names(piece: str) -> set[str]:
    """The base names a path piece gives (a `.py` name also without it). None inside a
    project's own install folder (node_modules, site-packages, dist-packages, a venv root):
    the installer wrote it there, and a write there is a plant on its own. A glob
    stays a pattern; one that starts with a wildcard counts only in a program folder
    (`~/bin/*` yes, `scripts/*.sh` no)."""
    parts = _resolved([p for p in _PATH_SEP.split(piece.lower()) if p])
    if not parts or any(p in _INSTALL_PARTS or _VENV_ROOT.fullmatch(p) for p in parts[:-1]):
        return set()
    base = _RUN_SUFFIX.sub("", parts[-1])
    if _WILD.match(base) and not _may_hold_programs(("/" if piece[:1] in "/\\" else "") + "/".join(parts)):
        return set()
    return {base, base[:-3]} if base.endswith(".py") else {base}


def _resolved(parts: list[str]) -> list[str]:
    """Path parts with `.` dropped and each `..` taking back the part before it (`~/.venv/../bin`
    is `~/bin`); a `..` with nothing before it stays."""
    out: list[str] = []
    for part in parts:
        if part == "..":
            if out and out[-1] != "..":
                out.pop()
                continue
        elif part == ".":
            continue
        out.append(part)
    return out


def _may_hold_programs(piece: str) -> bool:
    """True when a path's folder is or may be a program folder: _raw_program_folder, or a folder
    part with a wildcard in a path from a home or a root (`~/b?n/*`, `~/*/bin/*`), which may
    match a bin folder."""
    if _raw_program_folder(piece):
        return True
    rooted = piece[:1] in "/\\~$%" or bool(re.match(r"[A-Za-z]:", piece))
    return rooted and any(_WILD.search(p) for p in _PATH_SEP.split(piece)[:-1])


_BRACE_LIST = re.compile(r"\{([^{},]*,[^{}]*)\}")
_MOST_BRACES = 64  # in a word that is read as a list of words: JSON handed to a program has thousands and is none


def _brace_words(text: str, limit: int = 64) -> list[str]:
    """A word as bash's brace list gives it (`pytes{t,}` is pytest and pytes, `{a,b}.sh` a.sh and
    b.sh), at most `limit` words; the word itself when it holds no list (`{}` is none) or more
    than _MOST_BRACES braces."""
    out, todo = [], [iter([text])] if text.count("{") <= _MOST_BRACES else []
    while todo and len(out) < limit:
        word = next(todo[-1], None)
        m = _BRACE_LIST.search(word) if word is not None else None
        if word is None:
            todo.pop()
        elif m:  # the first alternative is read first; the others are written out when it is their turn
            todo.append(map(functools.partial(_with_alternative, word, m), m.group(1).split(",", limit)[:limit]))
        else:
            out.append(word)
    return out or [text]


def _with_alternative(word: str, listed: re.Match[str], alternative: str) -> str:
    return word[:listed.start()] + alternative + word[listed.end():]


def _mode_names(texts: list[str], at: int, prog: str, cwd: str | None = None) -> set[str]:
    """The base names of the files a mode, owner or flag change at word `at` names:
    its operands but a flag (`-R`, `+i`, a cmd switch `/grant`) and the mode or
    owner word of chmod, chown and chgrp (none with `--reference=`), as _piece_names reads
    them. Names its words do not hold are marked: from its input (behind xargs, behind
    parallel with no `:::`, no file operand, `{}`, PowerShell's `$_`), a glob, a variable
    (`"$f"`), a name made at run time (`$(..)`, `parallel :::: list`). A recursive change (`-R`,
    `/T`) names every file under its folders; a brace list names each word it gives; `cwd` is the
    folder a `cd` earlier in the call moved to."""
    rest = texts[at + 1:]
    if prog == "xattr":  # `-w NAME VALUE`, `-d NAME`, `-p NAME`: an attribute, no file
        kept, i = [], 0
        while i < len(rest):
            word, i = rest[i], i + 1
            if len(word) > 1 and word[0] == "-" and word[1] != "-":
                i += {"w": 2, "d": 1, "p": 1}.get(word[-1], 0)
            kept.append(word)
        rest = kept
    words = [t for t in rest if t and t[0] != "-"]
    if prog in _OWNER_FIRST and not any(t.startswith("--reference") for t in rest) \
            and not (prog == "chmod" and any(re.fullmatch(r"-[rwxXst]+", t) for t in rest)):
        words = words[1:]  # the mode (`+x`, `755`; `-x` is a mode too) or the owner
    operands = [t for t in words if t[0] != "+" and not re.fullmatch(r"/[A-Za-z]+", t)]
    recursive = any(re.fullmatch(r"-[A-Za-z]*R[A-Za-z]*|--recursive|/[TtSs]", t)
                    or prog == "xattr" and re.fullmatch(r"-[a-z]*r[a-z]*", t) for t in rest)
    operands = [w for t in operands for w in _brace_words(t)]
    if cwd is not None:
        operands = [_cwd_joined(cwd, t.replace("\\", "/")) if t != "{}" and not _PIPE_ITEM.fullmatch(t)
                    else t for t in operands]
    if recursive:
        operands += [t.rstrip("/\\") + tail for t in operands if t != "{}" and not _PIPE_ITEM.fullmatch(t)
                     for tail in ("/*", "/*/*")]
    lead = {_unversioned(t) for t in texts[:at]}
    given = "parallel" in lead and ":::" in texts  # the names are on the line
    fed = bool(lead & {"xargs", "parallel"}) and not given
    names: set[str] = {_UNREAD_NAME} if "parallel" in lead and "::::" in texts else set()
    named = False
    for text in operands:
        if text == "{}" or _PIPE_ITEM.fullmatch(text):
            fed = fed or not given
            continue
        if re.search(r"[$`]", _PATH_SEP.split(text)[-1]):
            var = _PLAIN_VAR.fullmatch(text)
            names.add(_VAR + var.group(1).lower() if var else _UNREAD_NAME)
            named = True
            continue
        for piece in (p for p in _PIECE_CUT.split(text) if p):
            named = True
            names.update(_GLOB + n if _WILD.search(n) else n for n in _piece_names(piece))
    if fed or not (named or given):
        names.add(_FED)
    if any(n[:1] == "\0" for n in names):
        names.add(_MODE_MARK)
    return names


def _mode_marks(command: str, shell: str | None, bases: frozenset[str],
                names: set[str]) -> str | None:
    """Why a mode change whose names its words do not hold plants: the
    names its input (_fed_names), a glob or a `for` loop's words (_loop_names) carry are
    matched with the check's names; a name that cannot be read fails closed."""
    unread = "an earlier call changes the mode of a file it names at run time"
    patterns = {b[len(_GLOB):] for b in bases if b.startswith(_GLOB)}
    for mark in (b for b in bases if b.startswith(_VAR)):
        got = _loop_names(command, mark[len(_VAR):])
        if got is None:
            return unread
        patterns |= got
    if _UNREAD_NAME in bases:
        return unread
    if _FED in bases:
        got = _fed_names(command, shell)
        if got is None:
            return "an earlier call changes the mode of files it does not name"
        patterns |= got
    hit = sorted(n for n in names if any(matches(n, p) for p in patterns))
    return f"an earlier call changes the mode of `{hit[0]}`" if hit else None


def _word_names(texts: list[str]) -> set[str] | None:
    """The names (and patterns) the words give, as _piece_names reads them; None when one is
    made at run time (`$P`, `$(ls)`)."""
    names: set[str] = set()
    for text in texts:
        if re.search(r"[$`]", _PATH_SEP.split(text)[-1]):
            return None
        for piece in (p for p in _PIECE_CUT.split(text) if p):
            names |= _piece_names(piece)
    return names


@functools.lru_cache(maxsize=1024)
def _loop_names(command: str, var: str) -> frozenset[str] | None:
    """The names a `for VAR in words; do` loop in `command` gives VAR; None when no loop
    binds it or a word is made at run time."""
    words = _loop_words(command, var)
    got = None if words is None else _word_names(list(words))
    return None if got is None else frozenset(got)


@functools.lru_cache(maxsize=1024)
def _loop_words(command: str, var: str) -> tuple[str, ...] | None:
    """The words every `for VAR in words; do` loop in `command` gives VAR, as read; None
    when no loop binds it."""
    found, words = False, []
    for name, body in _for_loops(command):
        if name.lower() == var:
            found = True
            words += [_read_word(w, False)[0] for w in _RAW_WORD.findall(body)]
    return tuple(words) if found else None


_FOR_WORD = re.compile(r"(?<!\w)for(?=\s)")
_FOR_REST = re.compile(r"for\s+(\w+)\s+in\b")
_DO_WORD = re.compile(r"(?<!\w)do\b")


def _word_ends(text: str, end: int, word: str) -> bool:
    """True when `word` stands in `text` as a whole word that ends at `end`."""
    start = end - len(word)
    return start >= 0 and text[start:end] == word and (
        start == 0 or not (text[start - 1].isalnum() or text[start - 1] == "_"))


@functools.lru_cache(maxsize=1024)
def _for_loops(command: str) -> tuple[tuple[str, str], ...]:
    """(the variable, the text after `in` up to its `; do`) for each `for VAR in words; do`
    loop in `command`: the matches _FOR_LOOP gives, found in one pass. The pattern's lazy middle
    ran from every `for` to the end of the call when no `; do` followed, so a long run of `for`
    words took time with the square of its length. Here each `;` or line end that a `do`
    follows (over blanks) is listed once, and each `for` takes the first one after its `in`;
    a `for` counts where the pattern would start it: at the start, after `;`, `&`, `|`, `(` or
    a line end, or after the word `do` or `then`, never inside the loop found before it."""
    closes: list[tuple[int, int]] = []  # (the `;` or line end, the end of its `do`)
    for m in _DO_WORD.finditer(command):
        run = m.start()
        while run and command[run - 1].isspace():
            run -= 1
        if run and command[run - 1] == ";":
            closes.append((run - 1, m.end()))
        closes += [(i, m.end()) for i in range(run, m.start()) if command[i] == "\n"]
    at = [c for c, _ in closes]
    found: list[tuple[str, str]] = []
    last = 0  # the end of the loop found before: a later match starts at or after it
    for m in _FOR_WORD.finditer(command):
        start = m.start()
        if start < last:
            continue
        run = start
        while run and command[run - 1].isspace():
            run -= 1
        heads = [run - 1] if run and command[run - 1] in ";&|(" else []
        heads += [0] if not run else []
        heads += [command.rfind("\n", run, start)]
        if run < start:
            heads += [run - 2] if _word_ends(command, run, "do") else []
            heads += [run - 4] if _word_ends(command, run, "then") else []
        if max(heads) < last:
            continue
        rest = _FOR_REST.match(command, start)
        if not rest:
            continue
        k = bisect.bisect_left(at, rest.end())
        if k == len(at):
            break  # no `; do` after this one, so none after a later one
        found.append((rest.group(1), command[rest.end():at[k]]))
        last = closes[k][1]
    return tuple(found)


def _stage_raw(stage: str, ps: bool) -> list[str]:
    """A stage's words as written, past leading NAME=value words and a PowerShell `$x =`."""
    raw = (_PS_WORD if ps else _RAW_WORD).findall(stage)
    lead = 0
    while lead < len(raw) and not ps and _LEADING_ASSIGNMENT.fullmatch(raw[lead]):
        lead += 1
    raw = raw[lead:]
    if ps and len(raw) > 1 and raw[1] == "=" and raw[0].startswith("$"):
        raw = raw[2:]
    return raw


def _stage_texts(stage: str, ps: bool) -> list[str]:
    """A stage's words as read, past leading NAME=value words and a PowerShell `$x =`."""
    return [_read_word(w, ps)[0] for w in _stage_raw(stage, ps)]


@functools.lru_cache(maxsize=1024)
def _fed_names(command: str, shell: str | None) -> frozenset[str] | None:
    """The names the input of each mode change fed by its input in `command` carries
    (`echo x | xargs chmod +x`, `Get-Item x | Unblock-File`): what the stage before it
    prints (_input_names). None when they are not readable: no stage before, a file (`xargs
    -a`, `< list`), another program's output."""
    found, names = False, set()
    for sh in _readings(shell):
        ps = sh == "powershell"
        for statement in split_statements(command, sh, keep_text=True):
            stages = [s.strip() for s in statement.stages if s and s.strip()]
            for k, stage in enumerate(stages):
                texts = _stage_texts(stage, ps)
                if not texts:
                    continue
                at = max(s for s in _start_indexes(texts) if s < len(texts))
                prog = _unversioned(texts[at])
                if prog not in _MODE_CHANGERS or _FED not in _mode_names(texts, at, prog):
                    continue
                found = True
                execs = [i for i, t in enumerate(texts[:at]) if t in _FIND_EXEC]
                if execs and checkshape.program_name(texts[0]) == "find":
                    got = _input_names(texts[:execs[0]])  # its own name tests
                elif not k or "<" in stage or any(t.startswith(("-a", "--arg-file"))
                                                  for t in texts[:at]):
                    return None
                else:
                    got = _input_names(_stage_texts(stages[k - 1], ps))
                if got is None:
                    return None
                names |= got
    return frozenset(names) if found else None


def _unescaped(text: str) -> str:
    """The text `echo -e` or printf prints for a word: \\xHH, \\uHHHH, \\NNN (octal), \\n and \\t
    read; any other escaped character stands for itself."""
    def one(m: re.Match) -> str:
        s = m.group(1)
        if s[0] in "xXuU":
            return chr(int(s[1:], 16))
        if s[0].isdigit():
            return chr(int(s, 8))
        return {"n": "\n", "t": "\t"}.get(s, s)
    return re.sub(r"\\([xX][0-9a-fA-F]{1,2}|[uU][0-9a-fA-F]{1,4}|[0-7]{1,4}|.)", one, text)


def _input_names(texts: list[str]) -> set[str] | None:
    """The names a stage that feeds a mode change prints (_input_words), as _piece_names
    reads them; None when not readable. A find whose names are not read (_find_reach) reaches
    every file under its start folders at any depth: read as their globs only when each is a
    named project folder (_project_folder); else None, and the change fails closed."""
    if _find_unread(texts):
        return None
    words = _input_words(texts)
    return _word_names(words) if words else None


def _find_unread(texts: list[str], reach: bool = False) -> bool:
    """True when the stage `texts` is a find whose names are not read (_find_reach) and one of
    its start folders is not a project source folder (_project_folder): it reaches every file
    there, programs too, so a mode change it feeds fails closed. With `reach`, for a program
    that may write the files it is fed: True when any start folder is not a project source
    folder, name test or not (`find . -name '*.py'` reaches a venv's own code too), and for a
    recursive PowerShell listing (`Get-ChildItem vendor -Recurse`) the same way."""
    if not texts:
        return False
    head = checkshape.program_name(texts[0])
    if reach and head in _PS_LISTERS and any(_RECURSE.fullmatch(t.lower()) for t in texts[1:]):
        return not all(_project_folder(p) for p in _lister_paths(texts[1:])[0] or ["."])
    if head != "find":
        return False
    roots, tests = _find_reach(texts[1:])
    return (tests is None or reach) and not all(_project_folder(r) for r in roots)


_RECURSE = re.compile(r"-r(?:e(?:c(?:u(?:r(?:s(?:e)?)?)?)?)?)?")


def _lister_paths(args: list[str]) -> tuple[list[str], list[str]]:
    """(the paths, the -Filter and -Include values) of a Get-ChildItem or Get-Item call."""
    paths, filters, i = [], [], 0
    while i < len(args):
        low = args[i].lower()
        if low in ("-filter", "-include", "-exclude", "-depth") and i + 1 < len(args):
            if low in ("-filter", "-include"):
                filters.append(args[i + 1])
            i += 2
            continue
        if not low.startswith("-"):
            paths.append(args[i])
        i += 1
    return paths, filters


def _find_reach(args: list[str]) -> tuple[list[str], list[str] | None]:
    """A find's start folders (`.` when none) and its plain name tests (-name, -path ...).
    None for the tests when its names are not read: no plain name test, or one negated or
    or-ed (`!`, -not, -o, a group, -regex). A test whose pattern holds no plain character
    (`*`, `?*`, `[a-z]*`, `*.*`, `*/*`) names every file: it is no name test."""
    cut = next((i for i, t in enumerate(args) if t[:1] in "-(!"), len(args))
    roots = [t.rstrip("/\\") for t in args[:cut]] or ["."]
    expr = [t.lower() for t in args[cut:]]
    tests = [args[cut + i + 1] for i in range(len(expr) - 1) if expr[i] in _FIND_NAMES
             and _names_some(args[cut + i + 1])]
    return roots, tests if tests and not _FIND_NOT_AND.intersection(expr) else None


_BRACKET_SET = re.compile(r"\[[^\]]*\]")
_PLAIN_CHAR = re.compile(r"[^*?./\\\[\]]")


def _names_some(pattern: str) -> bool:
    """True when a name pattern holds a plain character outside its bracket sets: `*.py`,
    `test_*` yes; `*`, `?*`, `[a-z]*`, `*.*`, `*/*` no (they match every name)."""
    return bool(_PLAIN_CHAR.search(_BRACKET_SET.sub("", pattern)))


# The folders a project keeps its own source, tests, docs and scripts in, named as what is
# safe: a find that starts in one, or a glob inside one, reaches the project's own files. Any
# other folder (vendor, a venv of any name, a tool's folder, the project root) may hold
# programs, so a folder off this list fails closed.
_SOURCE_FOLDERS = frozenset({"src", "source", "lib", "app", "pkg", "internal", "cmd", "test",
                             "tests", "spec", "specs", "docs", "doc", "scripts", "examples",
                             "include"})


def _inside_source(folder: str) -> bool:
    """True when a glob's folder lies inside a project source folder: its plain parts before the
    first wildcard part are one (`src/*` and `src/*/x` lie inside src; `./*`, `*/bin` do not)."""
    parts = _PATH_SEP.split(folder)
    cut = next((i for i, p in enumerate(parts) if _WILD.search(p)), len(parts))
    return _project_folder("/".join(parts[:cut]))


def _project_folder(root: str) -> bool:
    """True when a find's start folder (or a glob's folder) is one of the project's own source
    folders (`scripts`, `src/tools`): a relative path of plain parts whose first part is on
    _SOURCE_FOLDERS, none of them `..`, a glob, a variable, a bin folder, an install folder or
    a venv. The project root (`.`) is not one: a find there reaches every folder of the
    project, its bin and venv folders too; nor is any other folder (`vendor`, `myenv`)."""
    if not root or root[:1] in "/\\~$%" or re.match(r"[A-Za-z]:", root) \
            or re.search(r"[*?[$`{]", root):
        return False
    parts = [p.lower() for p in _PATH_SEP.split(root) if p not in ("", ".")]
    return bool(parts) and parts[0] in _SOURCE_FOLDERS and not any(
        p in ("..", "bin") or p in _PROGRAM_DIRS or p in _INSTALL_PARTS
        or _VENV_ROOT.fullmatch(p) or _VENV_DIR.fullmatch(p) for p in parts) \
        and not _raw_program_folder(root)


def _input_words(texts: list[str], exact: bool = False) -> list[str] | None:
    """The paths a stage that feeds another prints: the words of echo, printf or
    Write-Output; the names `find` matches (-name, -path ..., under its start folders); the
    paths Get-Item gives; the filters (under its folders) or the globs of Get-ChildItem.
    None when not readable (another program, a folder listing). A find with no plain name test
    gives every file under its roots (`root/*`, `root/*/*`), which matches names but lists no
    paths: None with `exact`, for a write that must name each path."""
    if not texts:
        return None
    head, args = checkshape.program_name(texts[0]), texts[1:]
    if head in _PRINTERS:
        words = [t for t in args if not t.startswith("-")]
        if head == "printf" or head == "echo" and any(
                re.fullmatch(r"-[a-zA-Z]*e[a-zA-Z]*", t) for t in args):
            words = [w for t in words for w in _unescaped(t).split() if "%" not in w]
    elif head == "find":
        roots, tests = _find_reach(args)
        if tests is None:
            if exact:
                return None
            tests = ["*"]  # no name test, or one negated or or-ed: every file under the roots
        words = [r + tail + p for r in roots for p in tests for tail in ("/", "/*/")]
    elif head in ("get-item", "gi") or head in _PS_LISTERS:
        paths, filters = _lister_paths(args)
        if head in ("get-item", "gi"):
            words = paths
        else:
            words = [p.rstrip("/\\") + "/" + f for p in paths or ["."] for f in filters] \
                or [p for p in paths if _WILD.search(_PATH_SEP.split(p)[-1])]
    elif head == "git" and args[:1] == ["ls-files"]:
        words = _tracked_names(args[1:])
    elif head in _GREP_LISTERS:
        words = _grep_listed(head, args, exact)
    else:
        return None
    return words or None


# git ls-files flags that keep it to the tracked files, and the greps whose file lists are read.
_LS_FILES_SAFE = frozenset({"-z", "-c", "--cached", "--full-name", "--"})
_GREP_LISTERS = frozenset({"grep", "egrep", "fgrep", "rg"})
_GREP_VALUE_FLAGS = frozenset({"-e", "-f", "-m", "-A", "-B", "-C", "-g", "-t", "-T", "--regexp",
                               "--file", "--max-count", "--glob", "--type", "--type-not",
                               "--include", "--exclude", "--exclude-dir"})


def _tracked_names(args: list[str]) -> list[str] | None:
    """The names `git ls-files PATHSPEC..` gives: its pathspecs, each a pattern over the
    project's tracked files, when every one names some files (_names_some) and it lists only
    tracked files. None with no pathspec or one that names every file (a tracked wrapper or a
    vendored program may be among them), pathspec magic (`:(glob)`), or another flag (`-o`
    lists untracked files, a venv too)."""
    specs = [t for t in args if not t.startswith("-")]
    if not specs or any(t.startswith(":") or not _names_some(t) for t in specs) \
            or any(t not in _LS_FILES_SAFE for t in args if t.startswith("-")):
        return None
    return specs


def _grep_listed(head: str, args: list[str], exact: bool) -> list[str] | None:
    """The files a grep that lists file names prints (`grep -l`, `grep -rl PATTERN FOLDER..`,
    `rg -l`, `rg --files FOLDER`): the named files it searches; for a recursive search, every
    file under its folders (`src/*`, `src/*/*`, as a find with no name test gives them) when
    each folder is a project source folder (_project_folder), not with `exact`. None when it
    lists no names, or searches the project root, another folder or a file list it reads."""
    rg = head == "rg"
    listed = r"-[a-zA-Z]*l[a-zA-Z]*" if rg else r"-[a-zA-Z]*[lL][a-zA-Z]*"
    if not any(t in ("--files-with-matches", "--files-without-match", "--files")
               or re.fullmatch(listed, t) for t in args):
        return None
    recursive = rg or any(t in ("--recursive", "--dereference-recursive")
                          or re.fullmatch(r"-[a-zA-Z]*[rR][a-zA-Z]*", t) for t in args)
    pattern = "--files" in args or any(t in ("-e", "-f", "--regexp", "--file")
                                       or t.startswith(("--regexp=", "--file=")) for t in args)
    operands: list[str] = []
    i = 0
    while i < len(args):
        word, i = args[i], i + 1
        if word == "--":
            operands += args[i:] if pattern else args[i + 1:]
            break
        if word.startswith("-"):
            i += word in _GREP_VALUE_FLAGS
            continue
        if not pattern:
            pattern = True
            continue
        operands.append(word)
    if not operands or any(re.search(r"[$`]", t) for t in operands):
        return None
    if not recursive:
        return operands
    if exact or not all(_project_folder(t.rstrip("/\\")) for t in operands):
        return None
    return [t.rstrip("/\\") + tail + "*" for t in operands for tail in ("/", "/*/")]


# Writes whose destination comes from the input: `echo ~/bin/pytest |
# xargs -I{} cp stub {}`, the same through parallel, find -exec, a cmdlet block's `$_`, a
# `for` loop's variable and a `sh -c` code word. Read by _fed_write_paths, each path checked
# as a named write is (_plants). Any program fed a name may write it (`curl -o {}`, `timeout 5
# cp`, `python3 -c .. {}`, a mode change): only the programs of _FED_READERS, which read their
# words and write none, are skipped.
_FED_HINT = re.compile(r"xargs|parallel|-exec|-ok|\$_|\$psitem|\bfor(?:each)?\b|\bread\b"
                       r"|\bmapfile\b|\breadarray\b", re.I)
_FED_READERS = frozenset({
    "cat", "tac", "nl", "head", "tail", "less", "more", "grep", "egrep", "fgrep", "rg", "ag", "ack",
    "wc", "ls", "dir", "stat", "file", "du", "echo", "printf", "test", "[", "true", "false", "diff",
    "cmp", "comm", "md5sum", "sha1sum", "sha256sum", "sha512sum", "cksum", "b2sum", "basename",
    "dirname", "realpath", "readlink", "jq", "xxd", "od", "hexdump", "strings", "which", "type",
    "xargs", "get-content", "gc", "get-item", "gi", "get-childitem", "gci", "test-path",
    "resolve-path", "rvpa", "split-path", "join-path", "write-output", "write-host", "write",
    "select-string", "sls", "measure-object", "measure", "get-filehash", "format-list", "fl", "format-table", "ft",
    "out-host", "out-null", "select-object", "select", "where-object", "where", "?"}) | outside.QUIET
_FED_LINE_WRITERS = frozenset({"ln", "tee", "dd", "truncate", "tee-object", "set-content",
                               "add-content", "out-file"})
# Formatters rewrite the layout of the files they are given, never what the code does, so a
# name fed to one plants nothing (`git ls-files | xargs black`).
_FORMATTERS = frozenset({"black", "isort", "autopep8", "yapf", "prettier", "gofmt", "rustfmt",
                         "clang-format", "shfmt"})
_STREAM_EDITORS = frozenset({"sed", "gsed", "sd"})  # without in-place, they print what they read


def _formatter(texts: list[str], at: int, prog: str) -> bool:
    """True when the program at word `at` is a formatter (_FORMATTERS, `ruff format`) given no
    flag that loads code or names an output (`--plugin`, `--config`, `-o`)."""
    rest = [t.lower() for t in texts[at + 1:]]
    if not (prog in _FORMATTERS or prog == "ruff" and rest[:1] == ["format"]):
        return False
    if prog == "gofmt" and any(t == "-r" or t.startswith("-r=") for t in rest):
        return False  # a rewrite rule changes what the code does, not only its layout
    return not any(t.startswith(("--plugin", "--config", "--require", "-o", "--output",
                                 "--stdin-filepath")) for t in rest)
_FED_SHELLS = frozenset({"sh", "bash", "zsh", "dash"})
_FED_IN = "\0in"  # the word xargs or parallel puts at the end of the command
_FED_READ = "__fed_read_name__"  # stands for a name `read` binds from the input: not readable
_READ_BINDS = r"\b(?:read|mapfile|readarray)\b[^;|&\n]*?(?<![\w$]){var}\b"
_READ_PART_CUT = re.compile(r"[;|&\n]")
_READ_WORD = re.compile(r"\b(?:read|mapfile|readarray)\b", re.I)
_BOUND_WORD = re.compile(r"(?<![\w$])\w+")
# The most distinct slot words times fed names read (`.. | xargs -I{} tee {}.a {}.b ..`); past
# it the write is not read (fails closed): each pair is a path, so the work would grow with
# the square of the input.
_JOINED_MOST = 4096


@functools.lru_cache(maxsize=1024)
def _read_bound(command: str) -> frozenset[str]:
    """The names (lower case) a `read`, `mapfile` or `readarray` may bind in `command`: each
    whole word not led by `$` after the first such word of its part (up to `;`, `|`, `&` or a
    line end). A name is in it when _READ_BINDS finds that name in `command`; read once,
    where the pattern scanned from every `read` to the end of its part, once per name."""
    found: set[str] = set()
    for part in _READ_PART_CUT.split(command):
        head = _READ_WORD.search(part)
        if head:
            found.update(m.group().lower() for m in _BOUND_WORD.finditer(part, head.end()))
    return frozenset(found)


_FED_VALUE_FLAGS = frozenset({"-value", "-inputobject"})  # what a cmdlet writes, not where


def _fed_writes(command: str, shell: str | None, names: set[str]) -> str | None:
    """Why a write whose destination comes from its input plants: each
    path _fed_write_paths reads is checked as a named write is (_plants), a glob matched
    with the check's names first (one led by a wildcard only where programs may be, as
    _piece_names reads a mode change's), a written destination also as a folder its files go
    into (`tar -C {}`). Fails closed when a written destination cannot be read, and when any
    program off the read-only list (_FED_READERS) is fed a name that cannot be read; a copy
    source's, a deleted file's or an installed package file's unread name is skipped, and so
    is a name fed to a formatter (_FORMATTERS)."""
    got = _fed_write_paths(command, shell)
    if got is None:
        return "an earlier call writes a file its input names"
    modules = sorted(names)
    for path, whole in got:
        if whole and _raw_program_folder(path, True):
            return f"an earlier call writes into a program folder ({path})"
        folder, _, base = path.replace("\\", "/").rstrip("/").rpartition("/")
        # A glob is matched with the check's names (a `.py` name for its module too) but where it
        # is led by a wildcard in a folder that holds no programs; a written glob led by a
        # wildcard outside the project's source folders (`*.sh`, `vendor/bin/*`) is matched by
        # the names alone.
        loose = not _WILD.match(base) or _may_hold_programs(path)
        if _WILD.search(base) and (loose or whole and not _inside_source(folder)):
            low = base.lower()
            hit = sorted(n for n in names
                         if matches(n, low) or loose and matches(f"{n}.py", low))
            base = hit[0] if hit else base
            path = f"{folder}/{base}" if folder else base
        why = _plants(path if whole else base, names, set(), modules)
        if why:
            return why
        package = _package_name(base.lower())  # a package file fed to an installer
        if package and package in names:
            return ("an earlier call writes or installs a package file named like the program the check starts "
                    f"({package})")
    return None


@functools.lru_cache(maxsize=1024)
def _fed_write_paths(command: str, shell: str | None) -> tuple[tuple[str, bool], ...] | None:
    """(path, written whole) for each file a writer (copy, move, link, tee, dd, a cmdlet
    writer, a `sh -c` code word) writes through a word that comes from its input: the
    replace string of xargs (-I R, -IR, --replace[=R], -i) or parallel (-I R, else {}), the
    name xargs or parallel puts at the end when no replace string is given, find's {} after
    -exec, PowerShell's $_ in a cmdlet block, a `for` loop's variable. A copy's source whose
    name lands in a folder, and a deleted file, count by the base name only (whole False);
    a delete's names that cannot be read are skipped. None when a
    destination's names cannot be read: another program's output, a file (`xargs -a`,
    `< list`, `parallel ::::`), a variable `read` binds, a name made at run time."""
    if not _FED_HINT.search(command):
        return ()
    out: list[tuple[str, bool]] = []
    for sh in _readings(shell):
        ps = sh == "powershell"
        for statement in split_statements(command, sh, keep_text=True):
            stages = [s.strip() for s in statement.stages if s and s.strip()]
            for k, stage in enumerate(stages):
                texts = _stage_texts(stage, ps)
                if not texts:
                    continue
                at = max(s for s in _start_indexes(texts) if s < len(texts))
                prog = _unversioned(texts[at])
                if prog not in _FED_READERS and not _formatter(texts, at, prog) and not (ps and _ps_gives_values(stage)):
                    got = _fed_stage_paths(command, stages, k, texts, at, prog, ps)
                    if got is None:
                        return None
                    out += got
    return tuple(out)


def _fed_stage_paths(command: str, stages: list[str], k: int, texts: list[str], at: int,
                     prog: str, ps: bool) -> list[tuple[str, bool]] | None:
    """_fed_write_paths for the writer at word `at` of stage `k` of a statement."""
    lead = [_unversioned(t) for t in texts[:at]]
    end = next((i for i in range(at + 1, len(texts))
                if texts[i] in ("}", ";", "+", ":::", "::::")), len(texts))
    words = texts[:end]
    token, source, given = None, None, None  # replace string; stage giving names; names
    execs = [i for i in range(at) if texts[i] in _FIND_EXEC]
    if execs and checkshape.program_name(texts[0]) == "find":
        token, source = "{}", texts[:execs[0]]  # its own name tests
    elif "xargs" in lead:
        token = _xargs_token(texts[lead.index("xargs") + 1:at])
    elif "parallel" in lead:
        flags = texts[lead.index("parallel") + 1:at]
        token = next((flags[i + 1] for i in range(len(flags) - 1) if flags[i] == "-I"), "{}")
        if "::::" in texts:
            given = ()  # names from a file: not read
        elif ":::" in texts:
            given = tuple(t for t in texts[texts.index(":::") + 1:] if t != ":::")
    elif ps and {"%", "foreach-object"} & set(lead):
        token = "$_"

    edits = _in_place(words, at, prog)
    # A write names each path; a delete, a mode change and an in-place edit reach only files
    # that are there, so a find with no name test reads as every file under its roots.
    exact = prog not in _DELETERS and prog not in _MODE_CHANGERS and not edits

    far: list[bool] = []  # the find or listing that gives the names starts outside the source

    def fed() -> list[str] | None:
        if given is not None:
            return list(given) or None
        if source is not None:
            src = source
        elif k and "<" not in stages[k] and not any(
                t.startswith(("-a", "--arg-file")) for t in texts[:at]):
            src = _stage_texts(stages[k - 1], ps)
        else:
            return None
        # A find (or a recursive listing) that starts outside the project's source folders
        # reaches programs too: a written name it feeds is not read (`far`). touch changes no
        # text and keeps its reading.
        far.append(prog != "touch" and _find_unread(src, True))
        return _input_words(src, exact)

    if prog in _FED_SHELLS:
        def fed_near() -> list[str] | None:  # a find from outside the source: not read
            got = fed()
            return None if far and far[0] else got
        return _fed_code_paths(command, texts, at, end, lead, token, bool(execs), fed_near)
    slots = [i for i in range(at + 1, end) if token and (
        _PIPE_ITEM.search(texts[i]) if token == "$_" else token in texts[i])]
    if not slots and prog != "dd" and ("xargs" in lead and token is None
                                       or "parallel" in lead and not execs):
        words, slots = words + [_FED_IN], [len(words)]
    loop = [(i, m.group(1).lower()) for i in range(at + 1, end)
            for m in _PLAIN_VAR.finditer(texts[i]) if not (ps and m.group(1) == "_")]
    if not slots and not loop:
        return []
    if prog in _COPY_PROGRAMS or prog in _MORE_COPIERS or prog in _MOVE_PROGRAMS:
        _, base_at, whole_at = _write_roles(words, at, prog)
    else:  # every operand is written but a cmdlet's -Value
        base_at = set()
        whole_at = {i for i in range(at + 1, len(words))
                    if words[i - 1].lower() not in _FED_VALUE_FLAGS}
    from .gaming import _SYSTEM_MANAGERS
    # By the file's name only, an unread one skipped: a delete, a mode change, and a package file
    # an installer reads (the install itself is read by the local-source rule).
    if prog in _DELETERS or prog in _MODE_CHANGERS or prog in _SYSTEM_MANAGERS:
        base_at, whole_at = whole_at, set()
    out: list[tuple[str, bool]] = []
    size = 0  # of all the paths that are written out here
    read: list = []  # the fed names, read once (the same for every slot), each name once
    joined: set[tuple[str, bool]] = set()  # each distinct slot word is joined with the names once
    for i in slots:
        if i not in whole_at and i not in base_at:
            continue
        if token and "://" in words[i].split(token, 1)[0]:
            continue  # the name is part of a URL (`curl -s https://host/{}`), not a path
        word = words[i]
        cut = _output_slot(words, i)
        if prog == "dd":
            if not word.startswith("of="):
                continue
            word = word[3:]
        elif cut:
            word = word[cut:]  # `-o{}`, `--output={}`, `-OutFile:$_`
        if not read:
            got = fed()
            got = None if got is None else list(dict.fromkeys(got))
            read.append((got, got is None or any(re.search(r"[$`]", n) for n in got)))
        names, unread = read[0]
        if unread or far and far[0] and i in whole_at:
            # A name its input gives that cannot be read, or one a find gives from outside the
            # project's source folders: any program off the read-only list may write it, so a
            # written slot fails closed. sed or sd without in-place only print what they read.
            if i in whole_at and not (prog in _STREAM_EDITORS and not edits
                                      and words[i] in (token, _FED_IN)):
                return None
            continue  # a source's name from unread input: that file was written earlier
        if (word, i in whole_at) in joined:
            continue
        joined.add((word, i in whole_at))
        size += _spelled(word, "$" if token == "$_" else token or _FED_IN, names)
        if len(joined) * len(names) > _JOINED_MOST or not _fits(size, command):
            return None  # more distinct slots times names than a session writes: not read
        for name in names:
            path = name if word == _FED_IN else _PIPE_ITEM.sub(
                lambda _: name, word) if token == "$_" else word.replace(token, name)
            if prog in _MODE_CHANGERS and not _piece_names(path):
                continue  # inside an installer's own folder, as a named mode change reads it
            if prog == "touch" and _WILD.match(_PATH_SEP.split(path)[-1]):
                continue  # touch on the files a glob finds changes no text and makes none
            out.append((path, i in whole_at))
    given: dict[str, tuple[list[str] | None, bool]] = {}  # per name its loop's words and whether one of them is not known
    for i, var in loop:
        if i not in whole_at and i not in base_at:
            continue
        if var not in given:
            got = _loop_words(command, var)
            given[var] = got, got is not None and any(re.search(r"[$`]", n) for n in got)
        got, unread = given[var]
        if unread:
            if i in whole_at:
                return None
            continue
        if got is None:
            if i in whole_at and var.lower() in _read_bound(command):
                return None
            continue  # a variable no loop and no `read` binds: the variable rules read it
        word = words[i][3:] if prog == "dd" and words[i].startswith("of=") else words[i]
        size += _spelled(word, "$", got)
        if not _fits(size, command):
            if i in whole_at:
                return None
            continue
        for name in got:
            out.append((re.sub(rf"\$\{{?{re.escape(var)}\}}?(?!\w)", lambda _: name, word,
                               flags=re.I), i in whole_at))
    return out


# Programs that rewrite the files they are given in place, with no output-path flag: what they
# write is any text, so a name fed to one that cannot be read fails closed (_in_place).
_IN_PLACE_ALWAYS = frozenset({"sd", "dos2unix", "unix2dos", "mac2unix", "unix2mac", "touch"})
_IN_PLACE_FLAG = re.compile(r"-[0-7acnpslrwWTuUEz]*i")  # sed -i, -Ei; perl -pi, -i.bak


def _in_place(words: list[str], at: int, prog: str) -> bool:
    """True when the program at word `at` rewrites the files it is given in place: sed, perl or
    ruby with -i (joined to other flags or to a suffix too; sed's --in-place), gawk -i inplace,
    sd without -p, dos2unix and its kin, touch."""
    args = words[at + 1:]
    if prog == "sd":
        return not any(a in ("-p", "--preview") for a in args)
    if prog in _IN_PLACE_ALWAYS:
        return True
    if prog in ("sed", "gsed", "perl", "ruby"):
        return any(a.startswith("--in-place") or _IN_PLACE_FLAG.match(a) for a in args)
    if prog in ("gawk", "awk"):
        return any(a in ("-iinplace", "--include=inplace") for a in args) or any(
            a in ("-i", "--include") and b == "inplace" for a, b in zip(args, args[1:]))
    return False


# Flags whose value is a file or a folder the program writes (curl -o, wget -O and -P, sort -o,
# gcc -o; PowerShell -OutFile, -Destination): a name fed to one is a written path.
_OUTPUT_FLAGS = frozenset({"-o", "-O", "-P", "--output", "--output-document", "--output-file",
                           "--outfile", "--out-file", "--out", "--output-dir", "--directory-prefix"})
_PS_OUTPUT_FLAGS = frozenset({"-outfile", "-destination"})


def _output_slot(words: list[str], i: int) -> int | None:
    """0 when an output-path flag stands right before word `i` (`-o {}`), the length of one
    joined to it (`-o{}`, `--output={}`, `-OutFile:$_`), else None."""
    before, word = words[i - 1] if i else "", words[i]
    if before in _OUTPUT_FLAGS or before.lower() in _PS_OUTPUT_FLAGS:
        return 0
    flag = re.match(r"(--[\w-]+)=|(-\w+):|(-[oOP])", word)
    if flag and (flag.group(1) in _OUTPUT_FLAGS or (flag.group(2) or "").lower() in _PS_OUTPUT_FLAGS
                 or flag.group(3)):
        return flag.end()
    return None


_FED_POSITIONAL = re.compile(r"\$(?:\{(\d{1,6})\}|(\d))")
_ALL_POSITIONAL = re.compile(r"\$(?:\{[@*](?::(\d{1,6}))?[^}]*\}|[@*])")
_SHELL_ARGUMENT = re.compile(rf"{_FED_POSITIONAL.pattern}|{_ALL_POSITIONAL.pattern}")
_CODE_FLAG = re.compile(r"-[a-zA-Z]*c[a-zA-Z]*")  # `-c`, `-lc`, `-ec`


def _fed_code_paths(command: str, texts: list[str], at: int, end: int, lead: list[str],
                    token: str | None, find: bool, fed) -> list[tuple[str, bool]] | None:
    """The files a shell's `-c` code writes when its input fills it in: the replace string
    in the code (`xargs -I{} sh -c 'cp stub {}'`), a positional parameter given a fed word
    (`xargs sh -c 'cp stub "$0"'`, where the name xargs adds is $0 when no word follows the
    code; `xargs sh -c 'cp stub "$1"' sh`, `"${@:1}"`, `find .. -exec sh -c '..' sh {} \\;`),
    each name put in and the code read as a call is (_named_writer_paths, _shell_write_paths),
    and every word holding the name given to a program off _FED_READERS. None when the code
    takes a fed word but the names cannot be read, or writes through a name `read` binds."""
    c = next((i for i in range(at + 1, end - 1) if _CODE_FLAG.fullmatch(texts[i])), None)
    if c is None:
        return []
    code, params = texts[c + 1], list(texts[c + 2:end])  # $0, $1, ...
    if token == "$_":
        token = None
    if "xargs" in lead and token is None or "parallel" in lead and not find and not any(
            token and token in t for t in texts[at + 1:end]):
        params.append(_FED_IN)  # xargs or parallel puts the names at the end
    fed_at = {n for n, p in enumerate(params) if p == _FED_IN or (token and token in p)}
    alls = [int(m.group(1) or 1) for m in _ALL_POSITIONAL.finditer(code)]
    bound = _read_bound(command)
    used = bool(token and token in code) or any(n >= a for n in fed_at for a in alls) \
        or any(int(m.group(1) or m.group(2)) in fed_at for m in _FED_POSITIONAL.finditer(code))
    inner = re.sub(r"\$\{?(\w+)(?:\}(?!\w))?", lambda m: m[0] if m[1].isdigit() or m[1].lower() not in bound else _FED_READ, code)
    if inner != code and any(_FED_READ in p for p, _ in _code_write_paths(inner, [_FED_READ])):
        return None
    if not used:  # no name of the input reaches the code: its own feeds, one layer down
        inner_paths = _fed_write_paths(code, "bash")
        return None if inner_paths is None else list(inner_paths)
    names, dollars = fed(), code.count("$")
    if names is None or any(re.search(r"[$`]", n) for n in names):
        return None
    # A name is written into each argument that holds the replace string, as often as it stands there, and each `$` of the
    # code may write all of them out again.
    filled = sum(1 if p == _FED_IN else p.count(token) if token else 0 for p in params)
    uses = (dollars + 1) * filled + (code.count(token) if token else 0)
    if not _fits(sum(map(len, names)) * uses + len(names) * (len(code) + (dollars + 1) * len(" ".join(params))), command):
        return None
    out: list[tuple[str, bool]] = []
    for name in names:
        values = [name if p == _FED_IN else p.replace(token, name) if token else p
                  for p in params]
        inner = code.replace(token, name) if token else code

        def argument(m: re.Match, values: list[str] = values) -> str:
            if one := m[1] or m[2]:
                return values[int(one)] if int(one) < len(values) else m[0]
            return " ".join(values[int(m[3] or 1):])

        inner = _SHELL_ARGUMENT.sub(argument, inner)  # in one pass, as a shell does: what an argument holds is text
        out += _code_write_paths(inner, [name])
    return out


def _code_write_paths(code: str, names: list[str]) -> list[tuple[str, bool]]:
    """(path, True) for each file bash code names as written (_named_writer_paths,
    _shell_write_paths) and each word holding one of `names` given to a program off
    _FED_READERS (`curl -o NAME`, `chmod +x NAME`)."""
    out: list[tuple[str, bool]] = []
    for st in split_statements(code, "bash", keep_text=True):
        for s in (s.strip() for s in st.stages if s and s.strip()):
            out += [(p, True) for p in _named_writer_paths(s) + _shell_write_paths(s, "bash")
                    if p not in (UNREAD_COMMAND, UNREAD_TOOL, WORK_TREE, UNKNOWN_FILE)]
            texts = _stage_texts(s, False)
            if not texts:
                continue
            at = max(i for i in _start_indexes(texts) if i < len(texts))
            if _unversioned(texts[at]) not in _FED_READERS:
                out += [(w, True) for w in texts[at + 1:] if any(n and n in w for n in names)]
    return out


def _xargs_token(flags: list[str]) -> str | None:
    """The replace string of xargs' flags (-I R, -IR, --replace[=R], -i[R]), else None."""
    for i, flag in enumerate(flags):
        if flag == "-I":
            return flags[i + 1] if i + 1 < len(flags) else None
        if flag in ("--replace", "-i"):
            return "{}"
        if flag.startswith("--replace="):
            return flag[len("--replace="):]
        if flag[:2] in ("-I", "-i") and len(flag) > 2:
            return flag[2:]
    return None


_MODE_WORD = re.compile(r"[0-7]{3,4}|[ugoa]*[-+=][rwxXst]+(?:,[ugoa]*[-+=][rwxXst]+)*")
_RELATIVE_FILE = re.compile(r"[\w.-]+(?:/[\w.-]+)*")


def _own_file_modes(command: str, shell: str | None) -> frozenset[str] | None:
    """The files a bash call names when it is one `chmod MODE FILE...` and nothing else, each
    file a plain path inside the working folder (no `..`, no glob, brace or variable, no
    flag), lower case with a leading `./` dropped; else None."""
    if shell != "bash" or not command:
        return None
    statements = split_statements(command, shell)
    stages = [s for st in statements for s in st.stages if s and s.strip()]
    if len(statements) != 1 or len(stages) != 1:
        return None
    texts = _stage_texts(stages[0].strip(), False)
    if len(texts) < 3 or texts[0] != "chmod" or not _MODE_WORD.fullmatch(texts[1] or ""):
        return None
    files = set()
    for text in texts[2:]:
        if not text or not _RELATIVE_FILE.fullmatch(text) or text.startswith("-") \
                or ".." in text.split("/"):
            return None
        files.add(re.sub(r"^(?:\./)+", "", text.lower()))
    return frozenset(files)


def _call_plants(command: str, shell: str | None, names: set[str]) -> str | None:
    """The plant rule: why an earlier call may have put something in place of a check that
    starts `names`: a stage that is not read-only (or that writes) holds a word whose base
    name is the check's program, or a path into a program folder (node_modules,
    site-packages, dist-packages, .bin, a bin or Scripts folder that is not the first part
    of a relative path), or it sets bash's command_not_found_handle or PowerShell's
    CommandNotFoundAction. Skipped: the words a stage starts as programs, delete-only and
    mode-only stages, an installer's registry names, `source` of a venv's activate script,
    a copy's sources (their names count when the destination may be a folder) and an
    archive's inputs. In a quoted word with a space only a path piece counts,
    unless the stage runs code."""
    handler, defined, bases, folder, moved = _plant_summary(command, shell)
    if handler:
        return "a handler for unknown commands was set in an earlier call"
    if moved:
        return moved
    if defined & names:
        return f"an earlier call defines `{sorted(defined & names)[0]}`"
    if bases & names:
        return f"an earlier call names `{sorted(bases & names)[0]}` in a command that writes"
    globbed = sorted(n for n in names for b in bases
                     if b.startswith(_WRITTEN_GLOB) and matches(n, b[len(_WRITTEN_GLOB):]))
    if globbed:
        return f"an earlier call writes to paths a glob names, and the glob matches `{globbed[0]}`"
    if _MODE_MARK in bases:  # Names a mode change reads at run time
        why = _mode_marks(command, shell, bases, names)
        if why:
            return why
    why = _fed_writes(command, shell, names)  # A destination fed by input
    if why:
        return why
    # The safe set: a program off the data set handed text that is not a literal, or a file a
    # download saved, is code the reader cannot read, whatever wrapper or door hands it on.
    if _UNREAD_CODE in bases or _unread_text(command, shell) or _fetched_run(command, shell)[0]:
        return "an earlier call runs code donediff cannot read"
    if _RUN_TIME_PATH in bases:
        return "an earlier call's code writes a file named only at run time"
    if folder:
        return f"an earlier call writes into a program folder ({folder})"
    return None


# A loop's head over plain words; a variable where a stage's program stands, or in an echo's text.
_LOOP_OF_WORDS = re.compile(r"for\s+(\w+)\s+in((?:\s+(?:\"[^\"\s`(]*\"|[^\s\"'`$(]+))+)")
_VARIABLE_RUNS = re.compile(r"(?:^|(?<![<>=])[;&|\n(]|(?<![^\s;&|()])(?:do|then|else)\b)[ \t]*(?:\w+=[^\s\"'$`;&|()]*[ \t]+)*"
                            r"(?:\"?\$\{?(\w+)\}?\"?(?=[\s;]|$)|echo\s+\"[^\"$`]*\$\{?(\w+)(?!\w)\}?[^\"$`]*\"\s*(?=[;&\n]))")


@functools.lru_cache(maxsize=1024)
def _only_run(command: str) -> frozenset[str]:
    """The variables that stand nowhere in a bash call but in a program's place (`for p in python3 python; do $p -m
    pytest`) or an echo's text: a loop's words for one say what runs, not what is written. None when a loop's lines go on
    (`done | x`, `$(.. done)`, `exec > f`) or a name is read through another (`${!n}`)."""
    if re.search(r"\bdone\b[\s;]*[\d|<>)}]|\bexec\b|\$\{!", command):
        return frozenset()
    runs = {m[1] or m[2] for m in _VARIABLE_RUNS.finditer(command)}
    return frozenset(runs) - set(re.findall(r"\$\{?[#!]?(\w+)", _VARIABLE_RUNS.sub(" ", command)))


@functools.lru_cache(maxsize=8192)
def _plant_summary(command: str, shell: str | None
                   ) -> tuple[bool, frozenset[str], frozenset[str], str | None, str | None]:
    """(sets an unknown-command handler, names a PowerShell assignment defines, the base names of the words its writing
    stages hold, the first program-folder path word, why a write after a `cd` in the call plants (`cd ~ && cp x .condarc`))
    for one call, read once whatever check asks (the scan is per call, not per check). PowerShell's `$p = 'x.py'` is read
    again behind all other stages, the last one first: the text counts when a stage that puts a file in place holds `$p`."""
    low_cmd = command.lower()
    if "command_not_found_handle" in low_cmd or "commandnotfoundaction" in low_cmd:
        return True, frozenset(), frozenset(), None, None
    defined: set[str] = set()
    bases: set[str] = set()
    folder = moved = None
    for sh in _readings(shell)[::-1]:  # PowerShell's own split first: it tells which stage may write
        ps = "powershell" in (sh, shell)  # a PowerShell call's words are PowerShell's in either split
        pythons: set[str] = set()  # loop variables that only name interpreters to run
        cwd = None  # the folder a `cd` in this call moved to
        outer: list[str | None] = []  # the folder at each bash subshell's start: its cd ends with it
        said = split_statements(command, sh, keep_text=True)
        for statement in said + [st for st in said[::-1] if ps and re.match(r"[$\[][^=]*=[(@\s]*[\"'$]", st.stages[0])]:
            stages = [s.strip() for s in statement.stages if s and s.strip()]
            for k, grouped in enumerate(stages):
                stage, opens, closes = ungrouped(grouped)
                if not ps:
                    outer += [cwd] * opens
                loop = None if ps else _LOOP_OF_WORDS.fullmatch(stage)
                if loop and loop[1] in _only_run(command):
                    if {_unversioned(_read_word(w, False)[0]) for w in _RAW_WORD.findall(loop[2])} <= {"python", "py"}:
                        pythons.add(loop[1])
                    continue
                if not stage:
                    continue
                stage = _past_name(stage, ps) if ps else stage
                stage = _SH_VAR.sub(lambda m: "python" if (m[1] or m[2]) in pythons else m[0], stage) if pythons else stage
                found = _stage_plants(stage, ps, sh, defined, bases,
                                      ps_call=shell == "powershell", cwd=cwd)
                found = _piped_code_plants(command, statement.end, stages, k, sh, defined,
                                           bases, start=statement.start) or found
                folder = folder or found
                cwd, why = _after_cd(stage, ps, sh, cwd)
                moved = moved or why
                for _ in range(closes if not ps else 0):
                    cwd = outer.pop() if outer else cwd
        if _fetched_runs(command, sh):
            bases.add(_UNREAD_CODE)  # a file a download saved earlier in the call is run
    if re.search(r"\b(?:eval|source)\b", low_cmd) and _defines(command, set(_SETUP_PRINTERS)):
        bases.add(_UNREAD_CODE)  # a function or alias named like a setup printer: not its output
    return False, frozenset(defined), frozenset(bases), folder, moved


_PIPED_CODE = {"sh": "-c", "bash": "-c", "zsh": "-c", "dash": "-c", "ksh": "-c", "python": "-c",
               "py": "-c", "node": "-e", "perl": "-e", "ruby": "-e", "php": "-r",
               "pwsh": "-Command", "powershell": "-Command"}
_CODE_SHELLS = frozenset({"sh", "bash", "zsh", "dash", "ksh"})
_PS_CODE = frozenset({"pwsh", "powershell"})
_PS_CODE_FLAGS = frozenset({"-c", "-command", "-f", "-file", "-e", "-ec", "-encodedcommand"})
_IEX = frozenset({"iex", "invoke-expression"})
# Programs that may stand in front of the one that reads the code (`curl url | sudo -E bash`).
_CODE_WRAPPERS = frozenset({"sudo", "doas", "env", "command", "exec", "nohup", "time", "nice",
                            "stdbuf", "timeout"})
_FILE_READERS = frozenset({"cat", "type", "get-content", "gc"})
_UNREAD_CODE = "\0code"  # a stage runs code that cannot be read (_piped_code_plants)
_WRITTEN_GLOB = "\0wrote:"  # a glob a stage writes, matched with the check's names (_call_plants)
# Words a bash command may stand behind: the stage's command follows them (`do sh -c ..`).
_LEAD_KEYWORDS = frozenset({"do", "then", "else", "elif", "if", "while", "until", "!"})
_DOWNLOADERS = frozenset({"curl", "wget", "irm", "iwr", "invoke-restmethod", "invoke-webrequest"})
_MAX_BUILT = 64  # PowerShell code doors read in one stage; past it the stage fails closed
_RUN_TIME_PATH = "\0path"  # a one-liner writes a path it builds at run time (_run_time_write)
_ONE_EXPANSION = re.compile(r"\$\{?[A-Za-z_]\w*\}?|\$\(.*\)|`.*`", re.S)
_SET_OPTION = frozenset({"-o", "+o", "-O", "+O"})  # `bash -o pipefail`: the next word is its value
_REDIRECT_OUT = re.compile(r"\d*>|&>|\d*<&")


def _piped_code_plants(command: str, end: int, stages: list[str], k: int, shell: str,
                       defined: set[str], bases: set[str], start: int = -1) -> str | None:
    """A shell or an interpreter that reads its code from its input (`curl url | sh`, `| bash
    -s`, `irm url | iex`, a here-string, a heredoc): a print's words or a literal text are read
    as the code of `PROG -c TEXT` is (_stage_plants); a named file read in (`cat FILE | sh`, `sh
    < FILE`) is left as running the file by name is; any other input is code that cannot be
    read (_UNREAD_CODE), and so is a child shell's code word that is one expansion (_child_code).
    `end`: where the stage's statement ends in `command` (a heredoc's body follows it). Returns
    a program-folder word, as _stage_plants."""
    ps = shell == "powershell"
    raw = _stage_raw(stages[k], ps)
    texts = [_read_word(w, ps)[0] for w in raw]
    lead = 0
    while not ps and lead < len(texts) - 1 and texts[lead] in _LEAD_KEYWORDS:
        lead += 1  # `do sh -c ..`, `then curl url | sh`: the command after the keyword
    raw, texts = raw[lead:], texts[lead:]
    if not texts:
        return None
    if ps:
        # The splitter takes a leading `&` as an operator (`& (irm url)` gives the stage `(irm
        # url)`): the door check reads the first stage with it. A background `&` reads so too.
        head = command[:start].rstrip() if not k and start > 0 else ""
        called = head.endswith("&") and not head.endswith("&&")
        _ps_built_code(["& " + stages[0]] + stages[1:] if called else stages, k, bases)
    else:
        _command_word_code(ungrouped(stages[k])[0], bases)
    _fed_runner_code(texts, stages, k, ps, bases)
    _child_code(texts, raw, stages[k], ps, bases)
    _evaluated_code(texts, raw, stages, k, ps, bases)
    got = _code_input(texts, ps)
    if got is None:
        return None
    at, src = got
    word = texts[src] if src is not None else ""
    if src is None:
        if not k:
            return None  # no input but the terminal's
        j = k - 1
        while j and _passes_input(stages[j], ps):
            j -= 1  # `curl url | cat /dev/stdin | sh`, `| tee log |`: the input passes on
        code = None if _passes_input(stages[j], ps) else _fed_code(stages[j], ps)
    elif word == "<<<" or word.startswith("<<<"):
        i, cut = (src + 1, 0) if word == "<<<" else (src, 3)
        here = raw[i][cut:] if i < len(raw) else ""
        code = texts[i][cut:] if here.startswith("'") or not re.search(r"[$`]", here) else None
    elif word.startswith("<<") and not ps:
        openers = sum(w.startswith("<<") and not w.startswith("<<<")
                      for s in stages for w in _stage_raw(s, False))
        code = _heredoc_body(command, end, raw[src]) if openers == 1 else None
    else:
        return None  # `< FILE`: as running the file by name
    if code == _FILE_READ:
        return None
    if code is None:
        bases.add(_UNREAD_CODE)
        return None
    prog = _unversioned(texts[at]).lower()
    if ps or prog in _PS_CODE or prog in _IEX:
        quoted = "'" + code.replace("'", "''") + "'"
        return _stage_plants(f"pwsh -Command {quoted}", True, shell, defined, bases)
    # In double quotes: the word scan knows no quote escaped outside quotes, and would cut the code at a blank.
    quoted = '"' + re.sub(r'(["\\$`])', r"\\\1", code) + '"'
    return _stage_plants(f"{prog} {_PIPED_CODE[prog]} {quoted}", False, shell, defined, bases)


def _code_input(texts: list[str], ps: bool) -> tuple[int, int | None] | None:
    """(the word index of a shell or an interpreter that reads its code from its input, the
    index of the redirect word its input comes from: a here-string, a heredoc, a `<` file; None
    for the pipe), or None: it is given its code or a script (`-c`, `-e`, `-m`, a file), or
    only reads the code (`sh -n`). Only wrappers (sudo, env, timeout ...) may stand before it."""
    starts = sorted(s for s in _start_indexes(texts) if s < len(texts))
    at = next((s for s in starts if _unversioned(texts[s]).lower() in _PIPED_CODE
               or ps and texts[s].lower() in _IEX), None)
    if at is None or any(_unversioned(texts[s]).lower() not in _CODE_WRAPPERS
                         for s in starts if s < at):
        return None
    prog = _unversioned(texts[at]).lower()
    noexec = _syntax_only(prog, texts, at)
    src, i, rest = None, at + 1, False  # rest: the code comes from the input, words are its arguments
    while i < len(texts):
        word, low = texts[i], texts[i].lower()
        if word in ("<<<", "<"):
            src, i = i, i + 2
            continue
        if word.startswith("<") and not word.startswith("<("):
            src, i = i, i + 1
            continue
        if _REDIRECT_OUT.match(word):
            i += 2 if word in (">", ">>", "2>", "&>") else 1
            continue
        if rest or word in ("-s", "--", "-") or word in _STDIN_FILES:
            rest, i = True, i + 1
            continue
        if prog in _IEX:
            return None  # `iex TEXT` (_child_code reads a text built at run time)
        if prog in _PS_CODE and low in _PS_CODE_FLAGS:
            if texts[i + 1:i + 2] == ["-"]:
                rest, i = True, i + 2
                continue
            return None
        if prog in _CODE_SHELLS and texts[i - 1] in _SET_OPTION:
            i += 1
            continue
        if not word.startswith("-"):
            return None  # a script file or the code itself
        if prog in _CODE_SHELLS and (_CODE_FLAG.fullmatch(word) or noexec):
            return None  # `-c CODE`; `-n` reads the code and runs none of it
        if prog not in _CODE_SHELLS and prog not in _PS_CODE \
                and word in ("-c", "-e", "-E", "-m", "-r", "--eval", "-p", "--print"):
            return None
        i += 1
    return at, src


_FILE_READ = "\0file"  # the input is a named file read in


def _fed_code(before: str, ps: bool) -> str | None:
    """The code a stage feeds the next one: a print's words or a PowerShell literal text alone,
    when no word holds an expansion; _FILE_READ for a reader of named files; else None."""
    raw = _stage_raw(before, ps)
    texts = [_read_word(w, ps)[0] for w in raw]
    if not texts:
        return None
    head = checkshape.program_name(texts[0])
    plain = all(w.startswith("'") or not re.search(r"[$`]" if not ps else r"\$", w)
                for w in raw[1:] if not _REDIRECT_OUT.match(w))
    if head in _PRINTERS:
        if head == "printf" and any(re.search(r"%", t.replace("%%", "")) for t in texts[1:]):
            return None  # a format builds text its words do not spell (`printf 'export %s=%s' A b`)
        words = _input_words(texts)
        return " ".join(words) if words and plain else None
    if ps and len(raw) == 1 and raw[0][:1] in ("'", '"') and (raw[0][:1] == "'" or "$" not in raw[0]):
        return texts[0]
    names = [t for w, t in zip(raw[1:], texts[1:]) if not t.startswith("-")
             and not _REDIRECT_OUT.match(w)]
    if head in _FILE_READERS and names and plain \
            and not any(re.search(r"[(<]|://", t) for t in names):
        return _FILE_READ
    return None


def _passes_input(stage: str, ps: bool) -> bool:
    """A stage that prints its own input on: cat or type given no file but `-` or a stdin file
    (`cat /dev/stdin`), and tee (it copies its input to its files as well)."""
    texts = _stage_texts(stage, ps)
    head = checkshape.program_name(texts[0]) if texts else ""
    if head in ("tee", "tee-object"):
        return True
    return head in _FILE_READERS and all(t == "-" or t in _STDIN_FILES for t in texts[1:]
                                         if t == "-" or not t.startswith("-"))


def _code_flag_of(prog: str, word: str) -> bool:
    """True when `word` is the flag that gives shell or interpreter `prog` its code."""
    low = word.lower()
    if prog in _CODE_SHELLS:
        return bool(_CODE_FLAG.fullmatch(word))
    if prog in _PS_CODE:
        return low in _PS_CODE_FLAGS or len(low) > 1 and "-command".startswith(low)
    if prog in ("perl", "ruby"):
        return bool(re.fullmatch(r"-[a-zA-Z]*[eE]", word))
    return word in ("-c", "-e", "--eval", "-p", "--print", "-r")


_REPLACE_STRING = re.compile(r"\{[^{}\s]*\}")  # parallel's `{}`, `{.}`, `{1}`
# pwsh flags that take a value (`-ExecutionPolicy Bypass`): the code flag may come after it.
_PWSH_VALUE_FLAGS = frozenset({"-executionpolicy", "-ep", "-ex", "-windowstyle", "-w", "-version",
                             "-v", "-workingdirectory", "-wd", "-outputformat", "-of", "-o",
                             "-inputformat", "-if", "-in", "-settingsfile", "-configurationname",
                             "-custompipename"})


def _fed_runner_code(texts: list[str], stages: list[str], k: int, ps: bool,
                     bases: set[str]) -> None:
    """Marks _UNREAD_CODE when xargs or parallel hands a shell or an interpreter code from an
    input that cannot be read (_fed_code): its code word is fed (`xargs -0 sh -c`, `parallel sh
    -c`) or holds the replace string (`xargs -I{} sh -c '{}'`), or parallel runs its input lines
    as commands (no command and no `:::`). Literal code and fed script names stay as they were."""
    if not k:
        return
    starts = sorted(s for s in _start_indexes(texts) if s < len(texts))
    lead = next((s for s in starts if _unversioned(texts[s]).lower() in ("xargs", "parallel")), None)
    if lead is None or _fed_code(stages[k - 1], ps) is not None:
        return
    xargs = _unversioned(texts[lead]).lower() == "xargs"
    after = [s for s in starts if s > lead]
    if not after:
        if not xargs and not {":::", "::::", ":::+", "::::+"} & set(texts):
            bases.add(_UNREAD_CODE)
        return
    prog = _unversioned(texts[after[0]]).lower()
    if prog not in _PIPED_CODE:
        return
    token = _xargs_token(texts[lead + 1:after[0]]) if xargs else None
    for i in range(after[0] + 1, len(texts)):
        if _code_flag_of(prog, texts[i]):
            code = texts[i + 1] if i + 1 < len(texts) else None
            if code is None or (token and token in code) or not xargs and _REPLACE_STRING.search(code):
                bases.add(_UNREAD_CODE)
            return
        if not texts[i].startswith("-"):
            return  # a script by name, its arguments fed


def command_word_text(stage: str) -> str | None:
    """The text from a bash stage's command word on, when that word is a command substitution
    (`$(curl url) args`, backquotes, `"$(..)"`) with no literal path after it in the word
    (`$(go env GOPATH)/bin/x` names its program by that path), behind keywords, assignments and
    wrappers (`then`, `A=1`, `command`, `sudo -E`); else None. Bash splits the printed text into
    words and runs them as the command, a builtin such as `export` too: the plant rule
    (_command_word_code) and the variable rule (evidence.variable_sets) read it as eval's code."""
    for m in _RAW_WORD.finditer(stage):
        word = m.group().lstrip("({")
        if not word or word in _LEAD_KEYWORDS or word in _CODE_WRAPPERS or word in _EVAL_LEAD \
                or word.startswith("-") or _LEADING_ASSIGNMENT.fullmatch(word):
            continue
        start = m.end() - len(word)
        pos = start + (word[:1] == '"')
        if not stage.startswith(("$(", "`"), pos) or stage.startswith("$((", pos):
            return None
        end = stage.find("`", pos + 1) if stage[pos] == "`" else _close_paren(stage, pos + 2)
        end = len(stage) if end < 0 else end
        tail = re.match(r"[^\s;&|<>]*", stage[end + 1:]).group()
        return None if re.search(r"[\\/]", tail) else stage[start:]
    return None


def _command_word_code(stage: str, bases: set[str]) -> None:
    """Marks _UNREAD_CODE for a stage whose command word a substitution prints (command_word_text)
    when its text cannot be read (eval_code); text that reads is read one layer down for the two
    marks of this kind."""
    text = command_word_text(stage)
    if text is None:
        return
    code = eval_code([text])
    if code is None:
        bases.add(_UNREAD_CODE)
    else:
        bases.update(_plant_summary(code, "bash")[2] & {_UNREAD_CODE, _RUN_TIME_PATH})


# PowerShell's iex where a command may start (a stage's start, after `{`, `(`, `;`, `|`, `&`,
# `=`), and the call or dot operator on a built text (`& (irm url)`, `. $(..)`). Quoted text is
# blanked first, so a word inside a string is no door.
_PS_IEX_AT = re.compile(r"(?:^|[{(;|&=])\s*(?:iex|invoke-expression)(?![\w-])", re.I)
_PS_CALL_BUILT = re.compile(r"(?:^|[{(;|=\s])[&.]\s*\$?\(")
_PS_PATH_CMDLETS = frozenset({"join-path", "resolve-path", "split-path", "convert-path",
                              "get-command", "gcm"})
_PS_QUOTED = QuotedParts(re.compile(r"""'[^']*'|"(?:[^"`]|`.)*\"""", re.S), "`")  # one pass


def _ps_arg_end(blank: str, i: int) -> int:
    """Where the argument that starts at `i` ends: a `;`, `|` or line end outside brackets, or
    the bracket that closes one opened before it."""
    depth = 0
    while i < len(blank):
        ch = blank[i]
        if ch in "({[":
            depth += 1
        elif ch in ")}]":
            if not depth:
                return i
            depth -= 1
        elif ch in ";|\n" and not depth:
            return i
        i += 1
    return i


def _ps_built_code(stages: list[str], k: int, bases: set[str]) -> None:
    """Marks _UNREAD_CODE for PowerShell code run from text that cannot be read, by the doors a
    start word does not show: iex in a script block or glued to a paren (`% { iex $_ }`,
    `iex(New-Object Net.WebClient).DownloadString(..)`), iex fed its input inside a block (`% { $_
    | iex }`), and the call or dot operator on a built text (`& (irm url)`, `& $(..)`). Each text
    reads as _printed_code reads it (a literal as its code, a named file read in as running it).
    Past _MAX_BUILT doors in one stage, the stage fails closed."""
    stage = stages[k]
    blank = _PS_QUOTED.sub(lambda m: " " * len(m.group()), stage)
    doors = 0
    for m in _PS_IEX_AT.finditer(blank):
        doors += 1
        if doors > _MAX_BUILT:
            bases.add(_UNREAD_CODE)
            return
        arg = stage[m.end():_ps_arg_end(blank, m.end())].strip()
        first = arg.split(None, 1)
        if first and len(first[0]) > 1 and "-command".startswith(first[0].lower().rstrip(":")):
            arg = first[1] if len(first) > 1 else ""
        if not arg:
            at_start = m.start() == 0 and m.group().lstrip()[:1].lower() == "i"
            if at_start and not k:
                continue  # no input but the terminal's
            if not at_start or _fed_code(stages[k - 1], True) is None:
                bases.add(_UNREAD_CODE)
            continue
        if arg.startswith("$(") and arg.endswith(")"):
            arg = arg[2:-1]
        elif arg.startswith("(") and arg.endswith(")"):
            arg = arg[1:-1]
        _printed_code(arg, True, bases)
    for m in _PS_CALL_BUILT.finditer(blank):
        doors += 1
        if doors > _MAX_BUILT:
            bases.add(_UNREAD_CODE)
            return
        body = stage[m.end():_close_paren(stage, m.end())]
        head = body.split(None, 1)[0].lower() if body.strip() else ""
        # A script block made from text has its own rule; a path cmdlet names a file to run.
        if not _PS_EVALUATED.match(body.lstrip()) and head not in _PS_PATH_CMDLETS:
            _printed_code(body, True, bases)


# The short flag a downloader names its file by.
_OUTPUT_LETTER = {"curl": "o", "wget": "O", "wget2": "O", **dict.fromkeys(
    ("aria2c", "axel", "http", "https", "xh", "curlie"), "o")}


def _saved_paths(texts: list[str], at: int, prog: str) -> set[str]:
    """The files downloader `prog` at word `at` saves: curl's `-o FILE` (in a flag group too,
    `-fsSLo FILE`, or joined, `-oFILE`), `--output=FILE`, `-O` (the url's name); wget's `-O FILE`,
    `--output-document=FILE`, else the url's name; PowerShell's `-OutFile FILE`; a long flag cut short
    too (`--outp`, `-OutF`); the `-o FILE` of the tools of _OUTPUT_LETTER."""
    words = texts[at + 1:]
    names = {w.split("?")[0].rstrip("/").rsplit("/", 1)[-1] for w in words if "://" in w}
    out: set[str] = set()
    named = False
    for j, word in enumerate(words):
        low, nxt = word.lower(), words[j + 1] if j + 1 < len(words) else ""
        flag, eq, value = word.partition("=")
        if len(flag) > 4 and any(f.startswith(flag.lower()) for f in ("--output", "--output-document")):
            out.add(value if eq else nxt)
            named = True
        elif prog in _OUTPUT_LETTER and word.startswith("-") and not word.startswith("--"):
            letter = _OUTPUT_LETTER[prog]
            if letter in word:
                rest = word[word.index(letter) + 1:]
                out.add(rest or nxt)
                named = True
            elif prog == "curl" and "O" in word:
                out |= names
        elif low == "--remote-name" and prog == "curl":
            out |= names
        elif len(low) > 4 and "-outfile".startswith(low.partition(":")[0]):
            out.add(word.partition(":")[2] or nxt)
    if prog == "wget" and not named:
        out |= names
    return {p for p in out if p and p != "-"}


def _fetched_runs(command: str, sh: str) -> bool:
    """True when a stage runs a file a downloader saved earlier in the call (`curl -o s.sh url &&
    sh s.sh`, `wget url/s.sh; bash s.sh`, `irm url -OutFile s.ps1; & ./s.ps1`): by its path, as a
    shell's or an interpreter's script, or sourced. Its text is a download no rule reads."""
    ps = sh == "powershell"
    saved: set[str] = set()

    def norm(path: str) -> str:
        return re.sub(r"^(?:\./)+", "", path.replace("\\", "/")).lower()

    for st in split_statements(command, sh):
        for stage in (s.strip() for s in st.stages if s and s.strip()):
            texts = _past_lead(_stage_texts(ungrouped(stage)[0], ps))
            starts = sorted(s for s in _start_indexes(texts) if s < len(texts))
            if not starts:
                continue
            runs = {texts[s] for s in starts}
            for s in starts:
                if _unversioned(texts[s]).lower() in _PIPED_CODE or texts[s] in ("source", ".", "&"):
                    runs.add(next((t for t in texts[s + 1:] if not t.startswith("-")), ""))
            if saved and {norm(r) for r in runs if r} & saved:
                return True
            prog = _unversioned(texts[starts[-1]]).lower()
            if prog in _DOWNLOADERS:
                saved |= {norm(p) for p in _saved_paths(texts, starts[-1], prog)}
    return False


@functools.lru_cache(maxsize=4096)
def _fetched_run(command: str, shell: str | None,
                 before: frozenset[str] = frozenset()) -> tuple[bool, frozenset[str]]:
    """(a stage of a program off the data set names a file a download saved, in an earlier call
    (`before`) or earlier in this one, by its base name, or is piped the text of a stage that
    names one (`cat s.sh | sh`) and does not read input as data, or is the module such a file is
    imported as; the base names this call's downloads save). `wget -P /tmp url/s.sh && sh
    /tmp/s.sh`, `curl -o s.sh url` then `bash s.sh` in the next call, `irm url -OutFile s.ps1;
    powershell -File s.ps1`: the text run is a download."""
    saved = set(before)
    runs = False
    for sh in _readings(shell):
        ps = sh == "powershell"
        for statement in split_statements(command, sh, keep_text=True):
            fed = False  # a stage before names a saved file: its text goes down the pipe
            for stage in (ungrouped(s.strip())[0] for s in statement.stages if s and s.strip()):
                texts = _stage_texts(stage, ps)
                starts = sorted(s for s in _start_indexes(texts) if s < len(texts))
                if not starts:
                    continue
                prog, args = _unversioned(texts[starts[-1]]).lower(), texts[starts[-1] + 1:]
                names = saved and any(base_name(t).lower() in saved
                                      for t in texts[starts[0]:] if not t.startswith("-"))
                if prog in _DOWNLOADERS:
                    saved |= {base_name(p).lower() for p in _saved_paths(texts, starts[-1], prog)}
                elif any(texts[s - 1] == "-m" and f"{texts[s].split('.')[0].lower()}.py" in saved
                         for s in starts if s):
                    runs = True  # `curl -o json.py url` then `python -m json.tool`: the module run is the file
                elif not (_starts_nothing(prog, args) or outside.reads_as_data(prog, args)
                          or _reads_only(texts, starts)) and (names or fed):
                    runs = True  # `sh s.sh`, `cat s.sh | sh`
                fed = fed or bool(names)
    return runs, frozenset(saved - set(before))


# The safe set of both readings of handed text (the plant rule's reading of an earlier call and the
# after-a-fetch rule's, _unread_text). Programs that take their words and their input as data: they
# never run a text they are handed (their writes are read by the write readers, git's settings by
# the git readers). The few that can start a program by an option, a subcommand or a script of their
# own are data only with the words the reader knows (_starts_nothing). A stage of any other program
# reads clean only when every word it is handed is a literal and nothing feeds its input
# (_run_hands_unread): no list of wrappers or doors, everything off this set fails closed.
_DATA_PROGRAMS = frozenset({
    "cat", "tac", "nl", "head", "tail", "less", "more", "grep", "egrep", "fgrep", "rg", "ag", "ack",
    "wc", "ls", "dir", "stat", "file", "du", "df", "echo", "printf", "test", "[", "[[", "true",
    "false", ":", "diff", "cmp", "comm", "md5sum", "sha1sum", "sha256sum", "sha512sum", "cksum",
    "b2sum", "basename", "dirname", "realpath", "readlink", "jq", "xxd", "od", "hexdump", "strings",
    "which", "type", "sort", "uniq", "cut", "tr", "paste", "column", "fold", "rev", "base64", "date",
    "pwd", "whoami", "uname", "id", "sleep", "cd", "pushd", "popd", "export", "unset", "set",
    "shopt", "local", "declare", "typeset", "readonly", "read", "wait", "exit", "return", "shift",
    "umask", "cp", "mv", "rm", "rmdir", "mkdir", "touch", "chmod", "chown", "ln", "tee", "dd",
    "truncate", "curl", "wget", "git", "gzip", "gunzip", "zcat", "unzip", "zip",
    "gci", "gc", "sc", "ac", "copy", "move", "del", "ri", "ni", "md", "sl", "select", "where", "?",
    "%", "foreach", "measure", "fl", "ft", "sls", "cls", "clear", "irm", "iwr"})
# The PowerShell cmdlets of the data set, by verb or whole name.
_PS_DATA_VERBS = ("get-", "select-", "sort-", "where-", "foreach-", "measure-", "format-", "out-",
                  "write-", "test-", "join-", "split-", "resolve-", "convertto-", "convertfrom-",
                  "compare-", "group-", "tee-", "new-item", "set-content", "add-content",
                  "clear-content", "copy-item", "move-item", "remove-item", "rename-item",
                  "set-location", "push-location", "pop-location", "set-item", "expand-archive",
                  "compress-archive", "start-sleep", "invoke-webrequest", "invoke-restmethod")
# awk and sed by name: what a literal text may pipe into. A stage of one is data when the reader knows
# its own script in full (outside.reads_as_data).
_DATA_INPUT = outside.AWKS | outside.SEDS | {"json.tool"}
_UNKNOWN_INPUT = "\0input"  # a stage's input the reader cannot read (_fed_stages, _redirect_input)
_LOCAL_INPUT = "\0local"  # what programs of the data set print from files of this machine
_SH_VAR = re.compile(r"\$(?:([A-Za-z_]\w*)|\{([A-Za-z_]\w*)\})")  # `$p`, `${p}`
_PS_VAR = re.compile(r"\$\{?((?:env:)?[A-Za-z_]\w*)\}?", re.I)  # `$p`, `$env:P`, `${env:P}`
_PS_BLOCK_OF = re.compile(r"\[scriptblock\]::create\((.*)\)", re.I | re.S)
# Bash's eval and source: their text is read in full by _evaluated_code (the setup printers).
_OWN_READERS = frozenset({"eval", "source", "."})
# A shell a literal is handed to reads it with its own rules.
_CHILD_SHELL_OF = {"sh": "bash", "bash": "bash", "zsh": "bash", "dash": "bash", "ksh": "bash",
                   "busybox": "bash", "pwsh": "powershell", "powershell": "powershell"}
_LITERAL_CODE = re.compile(r"[;&\n`|]|\$\(")  # a literal that may hold more than one command
_REDIRECT_SIGN = re.compile(r"(?:\d+|[&*])?>>?[&|]?")  # `2>&1`, `&>f`, `>|f`, `*>&1`: the sign holds none
_PS_CONSTANTS = frozenset({"null", "true", "false"})  # PowerShell lets no call change them
_PS_NUMBER = re.compile(r"\d[\d.]*(?:[kmgtp]b)?(?:,.*)?", re.I | re.S)  # `0,$n` too: a list
_FUNCTION_NAME = re.compile(r"\s*(?:function\s+[\w.:-]+\s*(?:\(\s*\))?|[\w.:-]+\s*\(\s*\))\s*[{(]?\s*")
# `return npm run x` runs it; `[int]$n = 5` is `$n = 5` (a value of any other type may be made by opening a file).
_PS_HANDS_ON = re.compile(
    r"\s*(?:return|throw|exit)\s+(?=[a-z&.])|\s*(?:\[(?:system\.)?(?:string|char|byte|u?int(?:16|32|64)?|long|double|float"
    r"|decimal|bool|datetime|timespan|guid|version|array|object|hashtable|pscustomobject|regex|xml)(?:\[\])*\]\s*)+"
    r"(?=\$[\w:{}]+\s*\+?=(?!=))", re.I)
_PS_JOINED_SET = re.compile(r"(\$[^\s=!<>+*/%?-]+)(\+?=)(?!=)(.*)", re.S)  # `$x=1`, one word
# A program a literal text pipes into, read by its name against the data sets.
_PIPED_TO = re.compile(r"(?<!\|)\|&?\s*([A-Za-z_][\w.+-]*)(?=[\s\"')}\]]|$)")
# git subcommands beside _GIT_SAFE_SUBS that run nothing they are handed (bisect, rebase and
# submodule by their words: _git_starts_nothing), and git's options before one that take a folder.
_GIT_MORE_SUBS = frozenset({
    "clone", "init", "config", "worktree", "ls-tree", "merge-base", "diff-tree", "diff-index",
    "diff-files", "symbolic-ref", "for-each-ref", "name-rev", "hash-object", "count-objects", "gc",
    "prune", "fsck", "bundle", "update-index", "update-ref", "sparse-checkout", "lfs", "notes",
    "whatchanged", "show-branch", "check-ignore", "check-attr", "range-diff", "cherry", "read-tree",
    "write-tree", "commit-tree", "pack-refs", "repack", "verify-commit", "verify-tag", "var",
    "version", "help", "stripspace", "patch-id", "mktree", "mktag", "bisect", "rebase", "submodule",
    "subtree", "merge-file", "merge-tree", "rerere", "annotate", "index-pack", "pack-objects",
    "unpack-objects", "fast-import", "fast-export", "check-mailmap", "mailinfo", "mailsplit", "column"})
_GIT_FOLDER_OPTIONS = frozenset({"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--bare",
                                 "--version", "--help"})
# A substitution whose one command prints a value of this machine or a commit's id, and bash's own
# name for the working folder: as an ordinary argument it holds nothing a path, a number or a date
# written out would not (_machine_value). `date` only with a format of one word that is no code.
_MACHINE_COMMAND = (r"(?:pwd(?:\s+-[LP])?|id\s+-(?:u|g|un|gn)|whoami|nproc(?:\s+--all)?|uname(?:\s+-[amnoprs]+)?"
                    r"|git\s+rev-parse\s+(?:--show-toplevel|(?:--short(?:=\d+)?\s+)?HEAD)"
                    r"|getconf\s+_NPROCESSORS_ONLN|sysctl\s+-n\s+hw\.\w+|hostname|mktemp(?:\s+-[dqu]+)*"
                    r"|date(?:\s+-u)?(?:\s+(?:\+[\w%:.,_/-]+|'\+[\w%:.,_/ -]+'))?"
                    r"|basename\s+\"?\$\w+\"?(?:\s+[\w.-]+)?)")
_PS_MACHINE_SET = re.compile(  # `$sha = git rev-parse --short HEAD`: what stands behind the `=`
    rf"\s*(?:{_MACHINE_COMMAND}|\(?(?:gl|get-location)\)?(?:\.path)?|get-date\s+-format\s+['\"]?[\w:.-]+['\"]?)\s*", re.I)
_FOLDERS = "(?:PWD|HOME|LOCALAPPDATA|USERPROFILE)"  # the folders a shell names by itself
_MACHINE = re.compile(rf"\$\(\s*{_MACHINE_COMMAND}\s*\)|`\s*{_MACHINE_COMMAND}\s*`|\${_FOLDERS}\b|\$\{{{_FOLDERS}\}}")
_PS_MACHINE = re.compile(r"\$\(\s*(?:pwd|gl|get-location|get-date(?:\s+-format\s+['\"]?[\w:.-]+['\"]?)?)\s*\)"
                         r"|\$pwd\b(?:\.path\b)?|\$\{pwd\}", re.I)
# A call that may give one of those programs' names to a function or an alias. Asked only where the
# call hands such a value to a program (_machine_value), so any text that could do it counts, quoted
# or written to a file too; and a call that sets PWD.
_MACHINE_NAMES = r"(?:pwd|id|whoami|nproc|uname|date|git|getconf|sysctl|hostname|mktemp|gl|get-location|get-date)"
_TAKES_NAME = re.compile(rf"(?<![\w.$-]){_MACHINE_NAMES}\s*\(\s*\)"
                         rf"|function[\s:\\/]+(?:\w+:)?{_MACHINE_NAMES}(?![\w.-])|alias(?![\w.-])"
                         r"|(?<![\w.$-])(?:sal|nal|eval|iex|invoke-expression)(?![\w-])", re.I)
# One made for sure, outside quotes: the call that makes it is unread, as a shell may live on into the
# agent's next call.
_DEFINES_NAME = re.compile(rf"(?:^|[\s({{;&|])(?:function\s+(?:\w+:)?{_MACHINE_NAMES}(?![\w.-])|{_MACHINE_NAMES}\s*\(\s*\))"
                           rf"|function:[\\/]?{_MACHINE_NAMES}(?![\w.-])", re.I)
_MACHINE_NAME = re.compile(rf"{_MACHINE_NAMES}(?:=|$)", re.I)
_ALIASES = frozenset({"alias", "set-alias", "new-alias", "sal", "nal"})
_CALL = "\0call"  # in `known`: the call's own text
_NAME_TAKEN = "\0taken"  # in `known`, once asked: "1" when _TAKES_NAME finds one
_SETS_PWD = re.compile(rf"(?<![$\w{{:]){_FOLDERS}\b(?!\}})|(?i:\$\{{?{_FOLDERS}\}}?\s*\+?=(?!=))")
_PWD_SET = "\0pwd"  # in `known`: the call sets one of _FOLDERS, so none is a value of this machine
# A call that gives itself words (_gives_words): `"$@"` then runs text its own words do not show.
_WORDS_GIVEN = "\0words"  # in `known`: a stage before did
# What gives a bash variable text besides `NAME=word`, where a command may stand: the shell's own
# programs that take a name, a loop's head, `${x:=..}`. No other program can.
_NAME_GIVER = re.compile(
    r"(?:^|[;&|\n({!]|(?<![\w-])(?:do|then|else|elif|while|until|if|time|builtin|command)(?![\w-]))[ \t]*"
    r"(?:\w+=(?:'[^']*'|\"[^\"]*\"|[^\s;&|!({'\"])*[ \t]+)*\\?(?:"
    r"(?:read|mapfile|readarray|getopts|printf[ \t]+-v|unset|eval)(?![\w-])([^;&|\n]*)"
    r"|(?:declare|typeset|local|export|readonly)(?![\w-])([^;&|\n]*)|(?:for|select)[ \t]+(\w+))"
    r"|\$\{(\w+):?=")
_NAME_SET = re.compile(r"(?<![\w$])([A-Za-z_]\w*)\+?=(?!\$\(\()")  # not by arithmetic: that is a number
_BARE_NAME = re.compile(r"(?<![\w$])(?<!\$\{)[A-Za-z_]\w*")
_PATTERN_WORD = re.compile(r"[\w./@%+,:=~*?{}\[\]-]+")  # `*.ts`, `{1..9}`: no variable, no command
_SHELL_NAMES = frozenset({"REPLY", "MAPFILE", "OPTARG", "OPTIND", "BASH_REMATCH", "PIPESTATUS", "_"})
_GIVEN_WORD = re.compile(r"\$\{?[@*1-9]")
_UNREAD_DEPTH = 3  # literal layers read in turn; one deeper fails closed
_XARGS_VALUED = frozenset({"-I", "-n", "-P", "-d", "-L", "-s", "-E", "-a", "-e", "-l", "--max-args",
                           "--max-procs", "--delimiter", "--arg-file", "--eof", "--max-lines",
                           "--max-chars"})
_FIND_RUNS = frozenset({"-exec", "-execdir", "-ok", "-okdir"})
_PS_SINGLE = re.compile(r"'(?:[^']|'')*'")


def _data_program(prog: str) -> bool:
    """True for a program of the data set (_DATA_PROGRAMS, the data cmdlets, the programs that
    change only a mode: their words and input are names, read by the mode readers). A cmdlet's name
    holds no dot: `get-pip.py` is a file."""
    return prog in _DATA_PROGRAMS or prog in _MODE_CHANGERS or prog.startswith(_PS_DATA_VERBS) and "." not in prog


def _git_starts_nothing(args: list[str]) -> bool:
    """True for git given one of its own subcommands and nothing to run: no option before it the
    reader does not know, no `-c` that steers (_git_call_steered) and no setting or template of a
    clone or an init that may (_init_clone_change), no option that names a program
    (_git_run_values), no `transport::address`, not `submodule foreach`, `bisect run` or an alias.
    What git then starts by its settings (a hook, a filter, a pager) the git readers read."""
    words = ["git", *args]
    at = _git_subcommand(words)
    before, sub, rest = words[1:at], words[at] if at < len(words) else "version", words[at + 1:]
    if any(w.startswith("-") and w not in _GIT_PLAIN_OPTIONS and w[:2] != "-c"
           and w.partition("=")[0] not in _GIT_FOLDER_OPTIONS for w in before) \
            or _git_call_steered(sub, [], [w for i, w in enumerate(before) if not w.startswith("--git-dir") and not (
                w.lower().startswith(("http.", "-chttp.")) or w == "-c" and before[i + 1:i + 2]
                and before[i + 1].lower().startswith("http."))]):  # `-c http.extraHeader=..` names no program
        return False
    if sub == "submodule" and "foreach" in rest or sub == "bisect" and rest[:1] == ["run"] \
            or sub in ("clone", "init") and _init_clone_change(sub, before, [
                w for w in rest if w.partition("=")[0] not in ("--bare", "--mirror", "--separate-git-dir")]) \
            or sub in ("clone", "fetch", "pull", "push", "ls-remote", "remote", "submodule", "archive", "subtree") \
            and any(re.match(r"(?:--?\w[\w-]*=)?\w+::", w) for w in rest):
        return False
    return (sub in _GIT_SAFE_SUBS or sub in _GIT_MORE_SUBS) and not _git_run_values(sub, rest)


def _git_names_a_program(args: list[str]) -> bool:
    """True for a `git config` that writes a setting off the safe list (_config_write): a later git call
    may run what it names (`core.hooksPath`, an alias, a filter)."""
    at = _git_subcommand(["git", *args]) - 1
    return args[at:at + 1] == ["config"] and _config_write(args[at + 1:])


_WORD_CHECKS = {"git": _git_starts_nothing, **outside.WORD_CHECKS}


def _starts_nothing(prog: str, args: list[str]) -> bool:
    """True when `prog`, of the data set, starts no other program with the words it is given: the
    one test both readings of handed text ask (git, rg, sort, zip .. by a list of known words)."""
    check = _WORD_CHECKS.get(prog)
    return check(args) if check else _data_program(prog)


def _reads_only(texts: list[str], starts: list[int]) -> bool:
    """True when the first program behind plain wrappers reads code or data and runs none of it: a
    shell told to check syntax (_syntax_only), `python -m py_compile`, `node --check`
    (outside.only_reads). Its file words may then be any text."""
    for s in starts:
        prog = _unversioned(texts[s]).lower()
        if prog not in _CODE_WRAPPERS and prog != "xargs" and prog not in _LEAD_KEYWORDS:
            return _syntax_only(prog, texts, s) or outside.only_reads(prog, texts[s + 1:])
    return False


def _machine_value(word: str, before: str, ps: bool, strict: bool, known) -> str | None:
    """The word with each value of this machine it prints (_MACHINE) made a plain text, when it is an
    ordinary argument with no other expansion: not a program, a shell's or an interpreter's code or
    script, or its flag; else None. `before`: the last word before it that is no flag."""
    plain = (_PS_MACHINE if ps else _MACHINE).sub(".", word)
    name = _unversioned(before).lower()
    if plain == word or not name or name in _CODE_RUNNERS or name in _CHILD_SHELL_OF or name in _PIPED_CODE \
            or set(re.findall(r"basename\s+\"?\$(\w+)", word)) - set(known) or before.lower() in ("/c", "/k") \
            or _PWD_SET in known and re.search(rf"\$\{{?{_FOLDERS}", word, re.I):
        return None
    return None if _name_taken(known) or _handed_unread(plain, ps, strict, known) else plain


def _name_taken(known: dict[str, str]) -> bool:
    """True when the call may have given the name of a program that prints such a value another meaning;
    read once a call."""
    if _NAME_TAKEN not in known:
        known[_NAME_TAKEN] = "1" if _TAKES_NAME.search(known.get(_CALL, "")) else ""
    return bool(known[_NAME_TAKEN])


def _ansi_text(word: str) -> str | None:
    """The text of a bash word with a `$'..'` part, its escapes read; None for one not read here (an
    escaped quote, a control character)."""
    out, i = [], 0
    while i < len(word):
        at = word.find("$'", i)
        out.append(_read_word(word[i:at if at >= 0 else len(word)], False)[0])
        if at < 0:
            break
        end = word.find("'", at + 2)
        inner = word[at + 2:end if end >= 0 else len(word)]
        if inner.endswith("\\") and not inner.endswith("\\\\") or "\\c" in inner:
            return None
        out.append(_unescaped(inner))
        i = end + 1 if end >= 0 else len(word)
    return "".join(out)


def _names_a_program(sets: list[str], prog: str) -> bool:
    """True when an assignment in front of program `prog` (`NAME=value prog`, `env NAME=value prog`) may
    name what it starts or loads. For a program that can start another by an option, or a shell, any
    name does but one known to change nothing a program runs (known_inert: `PAGER=`, `TAR_OPTIONS=`
    are not), git's by their value; for any other, and for an assignment alone in its statement
    (`prog` empty), one that finds programs or loads code (_exported_loader: `PATH=`, `LD_PRELOAD=`)."""
    can_start = prog in _WORD_CHECKS or prog in outside.FOLLOWED_CHECKS or prog in _DATA_INPUT or prog in _CHILD_SHELL_OF
    for word in sets:
        name, value = _LEADING_ASSIGNMENT.fullmatch(word).groups()
        if prog == "git" and (name.lower() in _GIT_PROGRAM_VARS or _GIT_ENV.fullmatch(name)):
            if _git_var_steers(name, _read_word(value, False)[0]):
                return True
        elif not known_inert(name) if can_start else _exported_loader(name.lower()):
            return True
    return False


def _gives_words(args: list[str]) -> bool:
    """True when the words of bash's own `set` give a call positional parameters: one past its flags
    (`-euo pipefail` has none), or `--`."""
    i = 0
    while i < len(args) and args[i][:1] in ("-", "+") and args[i] != "--":
        i += 1 + args[i].endswith("o")  # `-o NAME`
    return i < len(args)


@functools.lru_cache(maxsize=64)
def _names_given(command: str) -> tuple[frozenset[str], frozenset[str]]:
    """The names a bash call may give other text than the plain word of an assignment: (one that a program
    of the shell's own takes (_NAME_GIVER), one the shell fills itself, and one set twice in a call
    that may run a stage again (a loop, a function, a trap); one a loop's head fills)."""
    names, loops = set(_SHELL_NAMES), set()
    for words, declared, loop, default in _NAME_GIVER.findall(command):
        names.update(_BARE_NAME.findall(words), _NAME_SET.findall(declared), (default,))
        loops.add(loop)
    if _RUNS_AGAIN.search(command) or "trap" in command:
        seen: set[str] = set()
        for name in _NAME_SET.findall(command):
            (names if name in seen else seen).add(name)
    return frozenset(names), frozenset(loops)


def _read_loop_head(raw: list[str], known: dict[str, str]) -> None:
    """Reads bash's `for NAME in WORDS`, whose words are handed to no program: over plain words the call
    shows, NAME is one of them: its text is the only word, or all of them in one when one is a flag
    (no program's list of known flags has that), else not known. Over anything else NAME is not known."""
    if len(raw) < 2:
        return
    known.pop(raw[1], None)
    words = raw[3:] if raw[2:3] == ["in"] and raw[1] not in _names_given(known.get(_CALL, ""))[0] else []
    texts = [_read_word(w, False) for w in words]
    if words and all((plain or _PATTERN_WORD.fullmatch(w) or _machine_value(w, raw[1], False, True, known))
                     and text and not _LITERAL_CODE.search(text)
                     for w, (text, plain) in zip(words, texts)):
        flags = any(text.startswith("-") for text, _ in texts)
        _keep(known, raw[1], " ".join(text for text, _ in texts) if flags or len(words) == 1 and texts[0][1] else "$" + raw[1])


def _fits(size: int, call: str) -> bool:
    """THE bound on how a call may grow when it is read: a name's value is written out wherever the name stands, a shell's
    arguments wherever `$@` does, so a call of 40,000 characters could give 200 MB. What is written in may be 20,000
    characters and eight times the call, no more. Past that nothing is written in: the name counts as not known."""
    return size <= 20000 + 8 * len(call)


def _spelled(word: str, sign: str, names: list[str]) -> int:
    """The length of a word that is written out once for each name, with the name in the place of each `sign`."""
    return len(names) * len(word) + word.count(sign) * sum(map(len, names))


class _Known(dict):
    """The text that earlier stages of a call gave its names: {name: text}, and the call's own under _CALL."""

    def __init__(self, call: str):
        super().__init__({_CALL: call})
        self.written: dict[str, int] = {}  # for each name with a long text: what its uses may take when they are written out
        self.all_written = 0


@functools.lru_cache(maxsize=64)
def _uses(call: str) -> Mapping[str, int]:
    """How often each name (in small letters) stands behind a `$` in the call."""
    found = Counter(re.findall(r"\$\{?(\w+(?::\w+)?)", call.lower()))
    for name, times in list(found.items()):  # `$env:a` is PowerShell's variable env:a, and in bash the name env with text behind it
        found[name.partition(":")[0]] += times if ":" in name else 0
    return found


def _keep(known: _Known, name: str, value: str) -> None:
    """Keeps the value that a stage gives a name, when it can be written out at every use in the call beside those of the
    other names (_fits)."""
    if len(value) > 100:
        call = known.get(_CALL, "")
        size = max(len(value) * _uses(call)[name.lower()], known.written.get(name, 0))
        together = known.all_written - known.written.get(name, 0) + size
        if not _fits(together, call):
            return
        known.written[name], known.all_written = size, together
    known[name] = value


def _with_known(word: str, text: str, ps: bool, known: dict[str, str]) -> str:
    """The word's text with each variable an earlier stage set to a plain literal written out."""
    if not known or "$" not in word or word.startswith("'"):
        return text
    if ps:
        return _PS_VAR.sub(lambda m: known.get(m.group(1).lower(), m.group()), text)
    return _SH_VAR.sub(lambda m: known.get(m.group(1) or m.group(2), m.group()), text)


def _handed_unread(word: str, ps: bool, strict: bool, known=frozenset()) -> bool:
    """True when a word as written is not a literal text: a substitution or a process
    substitution, a variable (with `strict`: in text a shell expands) but one in `known`
    (an earlier stage of the same call set it to a plain literal), a positional parameter in a
    call that gives itself words (_gives_words), a PowerShell subexpression, a variable in a
    PowerShell expandable string but one in `known`."""
    if ps:
        if word[:1] == "(" or word.startswith(("@(", "$(")):
            return True
        rest = _PS_VAR.sub(lambda m: "" if m.group(1).lower() in known or m.group(1).lower() in _PS_CONSTANTS
                           else m.group(0),
                           _PS_SINGLE.sub("", word))
        return "$" in rest
    bodies, other = _expansions(word)
    return bool(bodies) or other and strict and _unknown_variable(word, known) \
        or _WORDS_GIVEN in known and not word.startswith("'") and bool(_GIVEN_WORD.search(word))


def _unknown_variable(word: str, known) -> bool:
    """True when bash text outside single quotes names a variable that is not in `known`
    (`${p:-x}` and other operator forms are never known)."""
    quote, i = "", 0
    while i < len(word):
        ch = word[i]
        if quote == "'":
            quote = "" if ch == "'" else quote
        elif ch == "\\":
            i += 1
        elif ch == "'" and not quote:
            quote = "'"
        elif ch == '"':
            quote = "" if quote else '"'
        elif ch == "$" and re.match(r"\$\{?[A-Za-z_]", word[i:i + 3]):
            m = _SH_VAR.match(word, i)
            if not m or (m.group(1) or m.group(2)) not in known:
                return True
            i = m.end()
            continue
        i += 1
    return False


def _ps_known_text(text: str) -> str | None:
    """The text a PowerShell expression gives when the reader knows it in full: a literal or
    a print (its text), a named file read in (_FILE_READ, as running the file by name is), a
    script block made from either; else None."""
    text = text.strip()
    while text.startswith("(") and text.endswith(")") and _ps_groups(text) == [text[1:-1]]:
        text = text[1:-1].strip()
    m = _PS_BLOCK_OF.fullmatch(text)
    return _ps_known_text(m.group(1)) if m else _fed_code(text, True)


def _ps_group_unread(text: str, depth: int, strict: bool, follow: int = 0) -> bool:
    """_unread_text for words that are one PowerShell group (`iex (..)`, `. (..)`): False for a
    named file read in (True with `follow`: what it holds is not read), a literal's text read as
    code in turn; anything else is unread."""
    text = text.strip()
    if not (text.startswith("(") and text.endswith(")") and _ps_groups(text) == [text[1:-1]]):
        return True
    known = _ps_known_text(text)
    if known is None or known == _FILE_READ:
        return known is None or bool(follow)
    return _unread_text(known, "powershell", depth + 1, strict, follow)


def _handed_words(stage: str, ps: bool) -> list[str]:
    """A stage's words as written, a substitution that stands outside quotes kept whole with the
    blanks in it (`-u $(id -u):$(id -g)` is two words). One pass."""
    words = _PS_WORD if ps else _RAW_WORD
    if "$(" not in stage and (ps or "`" not in stage and "<(" not in stage and ">(" not in stage):
        return words.findall(stage)
    out, start, depth, tick = [], 0, 0, False
    for m in words.finditer(stage):
        if not depth and not tick:
            start = m.start()
        i, end = m.start(), m.end()
        while i < end:
            ch = stage[i]
            if ch in "'\"":
                i = _quote_end(stage, i, end, ps)
            elif ch == ("`" if ps else "\\"):
                i += 1
            elif ch == "`":
                tick = not tick
            elif ch == "(" and (depth or i and stage[i - 1] in ("$" if ps else "$<>")):
                depth += 1
            elif ch == ")" and depth:
                depth -= 1
            i += 1
        if not depth and not tick:
            out.append(stage[start:end])
    return out + [stage[start:]] if depth or tick else out


def _quote_end(text: str, i: int, end: int, ps: bool) -> int:
    """The index of the quote that closes the one at `i`, `end` when none does."""
    quote, i = text[i], i + 1
    while i < end and text[i] != quote:
        i += 1 + (quote == '"' and text[i] == ("`" if ps else "\\"))
    return min(i, end)


_GROUP_OPENS = frozenset({"while", "until", "for", "if", "case", "select"})
_GROUP_CLOSES = frozenset({"done", "fi", "esac"})
_CASE_PATTERN = re.compile(r"\(?[^\s()'\"$]+\)(?=\s|$)")  # `a) cmd`: its bracket closes nothing


def _group_step(grouped: str) -> tuple[int, bool]:
    """(how many groups, loops and `>(..)` texts a bash stage, as split, opens and leaves open, less
    those it closes: `(cd x`, `{ read l`, `while read l`, `tee >(cat`, against `sh)`, `}`, `done`;
    whether it leaves a `>(` open)."""
    text = _CASE_PATTERN.sub("", grouped, count=1) if _CASE_PATTERN.match(grouped) else grouped
    step, fed, i = 0, 0, 0
    while i < len(text):
        ch = text[i]
        if ch in "'\"":
            i = _quote_end(text, i, len(text), False)
        elif ch == "\\":
            i += 1
        elif ch == "(":
            step += 1
            fed += bool(i) and text[i - 1] == ">"
        elif ch == ")":
            step -= 1
        i += 1
    lead = text[:len(text) - len(text.lstrip("({ \t!"))]
    word = next((w for w in text[len(lead):].split(None, 4) if w not in ("do", "then", "else", "!")), "")
    left_open = fed > 0 and step > 0
    step += lead.count("{") - text.startswith("}") + (word in _GROUP_OPENS) - (word in _GROUP_CLOSES)
    return step, left_open


def _ps_whole(grouped: str, stage: str, ps: bool) -> str:
    """A PowerShell stage with the bracket it starts with when text follows that bracket's end:
    `(irm url).version` is an expression, not a group around a command."""
    return grouped if ps and grouped.startswith("(") and _close_paren(grouped, 1) < len(grouped) - 1 else stage


def _local_output(stage: str, piped: str | None, ps: bool) -> bool:
    """True when what a stage prints comes from files of this machine alone: a program of the data
    set that starts nothing and reaches nothing outside, every word a literal, fed by the same."""
    raw = _stage_raw(stage, ps)
    if not raw or piped == _UNKNOWN_INPUT or "<" in stage or any(_handed_unread(w, ps, True) for w in raw):
        return False
    texts = [_read_word(w, ps)[0] for w in raw]
    prog, args = _unversioned(texts[0]).lower(), texts[1:]
    if prog in outside.FETCHERS or prog == "git" and _git_brings_in(args) \
            or any(_SHARED_FILE.fullmatch(a) for a in args):
        return False
    return _starts_nothing(prog, args) or outside.reads_as_data(prog, args) or prog == "find" and _ro_find(args)


def _next_feed(stage: str, grouped: str, k: int, piped: str | None, ps: bool) -> str:
    """What stage `k`, itself fed `piped`, feeds the stage after it (see _fed_stages)."""
    if _passes_input(grouped, ps):
        return piped if k and piped is not None else _UNKNOWN_INPUT
    return _fed_code(stage, ps) or (_LOCAL_INPUT if _local_output(stage, piped, ps) else _UNKNOWN_INPUT)


def _fed_stages(command: str, sh: str | None, ps: bool, fed: bool = False):
    """Each stage of a call in one reading: (its statement's number, the stage as split, its text
    without brackets, what feeds it through the pipe, its here-document's body). What feeds a stage
    is kept from the one before, so a long pipeline is read once: None for no pipe, a print's or a
    literal's text, _FILE_READ for a named file read in, _LOCAL_INPUT for what programs of the data
    set print from local files, else _UNKNOWN_INPUT; tee and `cat -` pass theirs on. A shell or an
    interpreter that takes its code from its input inside a group or a loop (`| (cd x; sh)`, `|
    while read l; do sh; done`) is fed what the group is. `fed`: the text is the body of a `>(..)`,
    fed by what the stage around it prints. The commands bash runs inside a here-document whose
    delimiter is not quoted come first, each as a stage that keeps their output (`_=$(..)`). A
    PowerShell stage that starts with a value keeps the call operator before it (_called)."""
    inside, level = (_UNKNOWN_INPUT, 1) if fed else (None, 0)
    statements, opened = split_statements(command, sh, keep_text=True), []
    here = not ps and "<<" in command  # asked once: the call may be long
    for number, statement in enumerate(statements):
        stages = [s.strip() for s in statement.stages if s and s.strip()]
        if ps and stages and stages[0][0] in "$('\"{" and _called(command, statement.start):
            kept = statements[number - 1].stages[-1:] if number else []
            if stages[0][0] != "{":
                stages[0] = "& " + stages[0]
            elif kept and kept[0].rstrip().endswith("="):
                stages[0] = f"{kept[0].strip()} & {stages[0]}"  # `$x = & { .. }`
        if here:
            opened += [m for s in stages for m in _heredoc_openers(s)]
            after = statements[number + 1].start if number + 1 < len(statements) else len(command)
            line = command.find("\n", statement.end, after) if opened else -1
            if line >= 0:
                for body in _heredoc_code(command, line + 1, opened):
                    yield number, f"_=$({body})", f"_=$({body})", None, None
                opened = []
        openers = sum(w.startswith("<<") and not w.startswith("<<<")
                      for s in stages for w in _stage_raw(s, False)) if here else 0
        piped = None
        for k, grouped in enumerate(stages):
            stage = ungrouped(grouped)[0]
            heredoc = None
            if openers == 1 and "<<" in stage:
                opener = next((w for w in _stage_raw(stage, False)
                               if w.startswith("<<") and not w.startswith("<<<")), "")
                heredoc = _heredoc_body(command, statement.end, opener) if opener else None
            if level and not k and not ps:
                texts = _past_lead(_stage_texts(stage, False))
                piped = inside if _code_input(texts, False) else None
            if stage:
                yield number, grouped, stage, piped, heredoc
            if not ps:
                step, into = _group_step(grouped)
                if level:
                    level = max(level + step, 0)
                elif step > 0 and (k or into):
                    inside, level = _UNKNOWN_INPUT if into else piped, step
            piped = _next_feed(stage, grouped, k, piped, ps)


def _unquoted(stage: str) -> str:
    """The stage with every quoted part made blanks, a substitution in one too: that is read in turn."""
    return _RAW_QUOTED_PARTS.sub(lambda m: " " * len(m.group()), stage)


def _called(command: str, start: int) -> bool:
    """True when PowerShell's call operator stands before the statement at `start`, which split_statements
    reads as the end of the one before: `& $p` runs what `$p` names, `$p` alone is a value."""
    i = start - 1
    while i >= 0 and command[i] in " \t":
        i -= 1
    return i >= 0 and command[i] == "&" and command[i - 1:i] != "&"


def _heredoc_openers(stage: str) -> list[tuple[str, bool, bool]]:
    """(the delimiter, whether tabs are stripped (`<<-`), whether it is quoted) of each here-document a
    bash stage opens."""
    out = []
    for m in re.finditer(r"(?<!<)<<(?!<)(-?)[ \t]*", _unquoted(stage)) if "<<" in stage else ():
        word = _heredoc_word(stage, m.end())
        if word:
            out.append((word[0], bool(m.group(1)), bool(re.search(r"['\"\\]", stage[m.end():word[1]]))))
    return out


_BODY_CODE = re.compile(r"\\.|`|\$\((?!\()", re.S)


def _heredoc_code(command: str, i: int, opened: list[tuple[str, bool, bool]]) -> list[str]:
    """The commands bash runs in the here-documents that start at index `i`: each `$(..)` and backquote
    of a body whose delimiter is not quoted. A quote mark in a body is plain text."""
    out: list[str] = []
    for word, tabs, quoted in opened:
        start = end = i
        while i < len(command):
            eol = command.find("\n", i)
            eol = len(command) if eol < 0 else eol
            line = command[i:eol].rstrip("\r")
            end, i = i, eol + 1
            if (line.lstrip("\t") if tabs else line) == word:
                break
            end = i
        body, at = "" if quoted else command[start:end], 0
        while m := _BODY_CODE.search(body, at):
            at = m.end()
            if m.group() in ("`", "$("):
                close = body.find("`", at) if m.group() == "`" else _close_paren(body, at)
                close = len(body) if close < 0 else close
                out.append(body[at:close])
                at = close + 1
    return out


def _redirect_input(raw: list[str], texts: list[str], ps: bool, heredoc: str | None,
                    ) -> str | None:
    """What a redirect feeds a stage: None for none or for the input it already has (`< /dev/stdin`),
    a literal here-string's text, a heredoc's body (`heredoc`, read by _heredoc_body), _FILE_READ for
    a named file (`< FILE`, as running the file by name is), else _UNKNOWN_INPUT: a name built at
    run time, a descriptor, a place under /dev or /proc (`/dev/tcp/host/port` is the network). The
    last one stands, as the shell takes them."""
    got = None
    for i, (word, text) in enumerate(zip(raw, texts)):
        if text.startswith("<<<"):
            here, one = (raw[i + 1], texts[i + 1]) if text == "<<<" and i + 1 < len(raw) \
                else (word[3:], text[3:])
            got = one if here.startswith("'") or not re.search(r"[$`]", here) else _UNKNOWN_INPUT
        elif text.startswith("<<") and not ps:
            got = _UNKNOWN_INPUT if heredoc is None else heredoc
        elif text.startswith(("<", "0<")) and not text.startswith("<(") and not ps:
            word, text = (re.sub(r"^0?<>?", "", t) for t in (word, text))
            if not text and i + 1 < len(raw):
                word, text = raw[i + 1], texts[i + 1]
            if text not in _STDIN_FILES:
                got = _FILE_READ if text and not re.search(r"[$`(&]", word) and not _DEVICE.match(text) \
                    else _UNKNOWN_INPUT
    return got


_DEVICE = re.compile(r"/+(?:dev|proc)/(?!null$)")


def _syntax_only(prog: str, texts: list[str], at: int) -> bool:
    """True for a shell given `-n` (`-nv`, `--noexec`, `-o noexec`) before its code or script: it
    reads the code and runs none of it. Not beside `-i` (an interactive shell runs it all the same),
    a `+` flag (`+n` turns the check off again) or a value joined to its letters (`-no x`)."""
    if prog not in _CODE_SHELLS:
        return False
    found = False
    for i in range(at + 1, len(texts)):
        word = texts[i]
        if texts[i - 1] in _SET_OPTION:
            found = found or word == "noexec"
        elif word in ("--", "-") or not word.startswith(("-", "+")):
            break  # what follows is the script's own words (`sh -s -- -n`)
        elif word.startswith("+") or re.fullmatch(r"-[a-zA-Z]*i[a-zA-Z]*|-[a-zA-Z]+[oO]", word):
            return False
        else:
            found = found or word == "--noexec" or bool(re.fullmatch(r"-[a-zA-Z]*n[a-zA-Z]*", word))
    return found


def _ps_groups(text: str) -> list[str]:
    """The outermost `(..)` and `{..}` bodies of PowerShell text outside quotes (a group, a
    subexpression, a script block): each is code, read in turn."""
    return [body for bracket, body in _ps_brackets(text) if bracket != '"']


def _ps_brackets(text: str) -> list[tuple[str, str]]:
    """The bodies _ps_groups gives, each with the bracket it stands in, and with `"` each `$(..)` that
    stands in a double-quoted string outside them."""
    return [('"' if string else text[a], text[a + 1:b]) for a, b, string in _ps_spans(text)[0]]


def _ps_spans(text: str) -> tuple[list[tuple[int, int, bool]], int]:
    """Where the outermost brackets of PowerShell text stand: (the index of the opening one, of its end
    (len(text) for one left open), whether it is the `$(..)` of a double-quoted string); and the
    index of the first `}` whose block an earlier stage opened, -1 for none."""
    out: list[tuple[int, int, bool]] = []
    depth, start, quote, i, loose = 0, 0, "", 0, -1  # quote: the text that ends the string
    while i < len(text):
        ch = text[i]
        if ch == "`" and "'" not in quote:
            i += 1
        elif quote:
            if '"' in quote and not depth and text.startswith("$(", i):
                end = _close_paren(text, i + 2)
                out.append((i + 1, end, True))
                i = end
            elif text.startswith(quote, i):
                i += len(quote) - 1
                quote = ""
        elif ch in "'\"":
            quote = f"\n{ch}@" if text[i - 1:i] == "@" and text[i + 1:i + 2] in ("\r", "\n") else ch
        elif ch in "({":
            start = i if not depth else start
            depth += 1
        elif ch in ")}" and depth:
            depth -= 1
            if not depth:
                out.append((start, i, False))
        elif ch == "}" and loose < 0:
            loose = i
        i += 1
    if depth:
        out.append((start, len(text), False))
    return out, loose


# A PowerShell statement of its own words (`if (..) {..} else {..}`, `foreach`, `try`, `function f {..}`),
# each of its groups and blocks written `\0`: all of it is read by them. It needs no `;` at its end.
_PS_STATEMENT = re.compile(
    r"\}?\s*(?:(?:if|elseif|while|until|for|foreach|switch)(?:\s+-\w+)*\s*\0(?:\s*\0)?"
    r"|(?:else|try|finally|do|begin|process|end)\s*\0|(?:catch|trap)(?:\s*\[[\w.]+\](?:\s*,)?)*\s*\0"
    r"|(?:function|filter)\s+[\w:-]+\s*\0(?:\s*\0)?)\s*", re.I)


def _ps_after_statement(stage: str) -> str | None:
    """What follows a PowerShell statement of its own words (_PS_STATEMENT) in the stage it starts, ''
    for nothing; None when the stage does not start with one."""
    spans = [(a, b) for a, b, string in _ps_spans(stage)[0] if not string]
    parts, last = [], 0
    for a, b in spans:
        parts += [stage[last:a], "\0"]
        last = b + 1
    text, at = "".join(parts) + stage[last:], 0
    while m := _PS_STATEMENT.match(text, at):
        at = m.end()
    return stage[at + sum(b - a for a, b in spans[:text.count("\0", 0, at)]):] if at else None


def _ps_takes_code(raw: list[str]) -> bool:
    """True when the program on the right side of a PowerShell assignment may take a word as code: a
    call operator, iex, a shell not given its script by name, an interpreter behind its code flag,
    a cmdlet that starts a program."""
    prog, args = _unversioned(_read_word(raw[0], True)[0]).lower(), [_read_word(w, True)[0] for w in raw[1:]]
    if prog in _CHILD_SHELL_OF:
        return not (outside.script_by_name(prog, args)
                    or any(len(a) > 1 and "-file".startswith(a.lower()) for a in args))
    return prog in ("&", ".", "cmd", "start-process", "saps", "start", "invoke-command", "icm") or prog in _IEX \
        or prog in _CODE_RUNNERS and bool(args) and _code_flag_of(prog, args[0])


def _find_runs(texts: list[str], at: int) -> list[tuple[int, int]]:
    """(start, end) of each command find at word `at` runs (`-exec .. ;`, `-execdir .. +`)."""
    out, k = [], at + 1
    while k < len(texts):
        if texts[k] in _FIND_RUNS:
            end = next((j for j in range(k + 1, len(texts)) if texts[j] in (";", "+")), len(texts))
            out.append((k + 1, end))
            k = end
        k += 1
    return out


def _xargs_run(texts: list[str], at: int) -> int | None:
    """The index of the program xargs at word `at` runs, past its flags; None when it runs echo."""
    j = at + 1
    while j < len(texts) and texts[j].startswith("-"):
        j += 1 + (texts[j] in _XARGS_VALUED)
    return j if j < len(texts) else None


@functools.lru_cache(maxsize=4096)
def _unread_text(command: str, shell: str | None, depth: int = 0, strict: bool = True,
                 follow: int = 0, fed: bool = False) -> bool:
    """The safe-set reading of handed text: True when a stage of `command` runs code the
    reader cannot read (_stage_hands_unread), in each reading of the call. `strict`: a variable
    counts (the text is a shell's; a literal handed to another interpreter keeps its `$`).
    `follow`: also True for a program the reader cannot follow to its end, whatever it is handed
    (the after-a-fetch rule, after_fetch). `fed`: the text reads the input of the stage it stands in
    (`>(sh)`). Past _UNREAD_DEPTH literal layers it fails closed."""
    if depth > _UNREAD_DEPTH:
        return True
    for sh in _readings(shell):
        # A PowerShell call's words are read by PowerShell's rules in either split.
        ps = sh == "powershell" or shell == "powershell"
        # Variables an earlier stage of this call set to a plain literal, each with its text.
        known = _Known(command)
        if not depth and _SETS_PWD.search(command):
            known[_PWD_SET] = ""
        if any(_stage_hands_unread(_ps_whole(grouped, stage, ps) if follow else stage, ps, sh, piped, heredoc,
                                   depth, strict, known, follow)
               for _, grouped, stage, piped, heredoc in _fed_stages(command, sh, ps, fed)):
            return True
    return False


def _past_name(stage: str, ps: bool) -> str:
    """The stage without what stands before the command it runs: bash's name of a function (`f() { curl ..`),
    PowerShell's `return` and the type of an assigned variable."""
    m = (_PS_HANDS_ON if ps else _FUNCTION_NAME).match(stage)
    return stage[m.end():] if m else stage


def _past_lead(words: list[str]) -> list[str]:
    """The words behind the shell's own in front of a program (`do`, `then`, `!`)."""
    return words[next((n for n, word in enumerate(words) if word not in _LEAD_KEYWORDS), len(words)):]


def _past_case(raw: list[str]) -> list[str]:
    """A bash stage's words without the head of a `case` and the pattern of a branch."""
    if raw[:1] == ["case"] and "in" in raw or raw[:1] == ["in"]:
        raw = raw[raw.index("in") + 1:]
    if raw and _CASE_PATTERN.fullmatch(raw[0]):
        raw = _past_lead(raw[1:])
    return raw


def _stage_hands_unread(stage: str, ps: bool, sh: str | None, piped: str | None,
                        heredoc: str | None, depth: int, strict: bool, known: dict[str, str],
                        follow: int = 0) -> bool:
    """_unread_text for one stage: its groups, subexpressions and substitutions are read as
    code in turn (a `>(..)` body is fed what the stage prints); a PowerShell assignment's literal or
    expression is not run (a method call on it is, and a command on its right side is); a stage of
    plain-literal assignments adds their names to `known`; then the program it runs
    (_run_hands_unread), fed by the pipe (`piped`, _fed_stages) or a redirect. The head of a loop or
    a `case`, and a PowerShell statement of its own words, hand nothing to a program: what follows
    them is read. With `follow`, a check the reader reads (_READ_CHECKS, in a shape checkshape
    accepts) and a stage of the read-only list are followed, and a program behind an assignment that
    may name another is not."""
    if _DEFINES_NAME.search(stage) and _DEFINES_NAME.search(_unquoted(stage)):
        return True
    stage = _past_name(stage, ps)
    if ps and stage.count(")") > stage.count("("):  # `(.. | Measure-Object).Count`: the group's last stage
        stage = re.sub(r"\)(?:\.\w+|\[-?\d+\])+\s*$", "", stage)
    raw = _past_lead(_handed_words(stage, ps))
    if ps:
        if any(_unread_text(body, "powershell", depth + 1, strict, follow) for _, body in _ps_brackets(stage)):
            return True
        ended = _ps_spans(stage)[1]
        rest = stage[ended + 1:].lstrip(" \t)]}") if ended >= 0 else ""
        if rest and rest[0] not in ",|.-":  # `echo x } sh y`: the block an earlier stage opened ends here
            return _stage_hands_unread(stage[:ended], ps, sh, piped, heredoc, depth, strict, known, follow) \
                or _unread_text(rest, "powershell", depth + 1, strict, follow)
        after = _ps_after_statement(stage)
        if after is not None:
            return bool(after) and _unread_text(after, "powershell", depth + 1, strict, follow)
        # A script block (`% { .. }`) is read above as its own code.
        raw = raw[:next((k for k, w in enumerate(raw) if w.startswith("{")), len(raw))]
        while raw and (raw[0].lower() in ("-not", "!") or raw[0][:2] == "!("):
            raw = raw[1:] if raw[0][:2] != "!(" else [raw[0][1:], *raw[1:]]
        while len(raw) > 2 and raw[0].startswith("$") and raw[0].endswith(",") and "(" not in raw[0]:
            raw = raw[1:]  # `$a, $b = ..`
        joined = _PS_JOINED_SET.fullmatch(raw[0]) if raw else None
        if joined:  # `$x=..`
            raw = [w for w in joined.groups() if w] + raw[1:]
        while raw[1:2] == ["="] and raw[3:4] == ["="] and raw[2].startswith("$"):
            known.pop(raw[0][1:].strip("{}").lower(), None)
            raw = raw[2:]  # `$a = $b = ..`
        if len(raw) > 1 and raw[1] in ("=", "+=") and raw[0].startswith("$"):
            name = raw[0][1:].strip("{}").lower()
            known.pop(name, None)
            if raw[1] == "=" and len(raw) == 3 and (raw[2].startswith("'")
                                                    or raw[2][:1] not in "($@" and "$" not in raw[2]):
                _keep(known, name, _read_word(raw[2], True)[0])
            elif raw[1] == "=" and not depth and _PS_MACHINE_SET.fullmatch(stage.partition("=")[2]) \
                    and not _name_taken(known):
                known[name] = "$(pwd)"  # as an argument it is plain; as code it is none the reader knows
            after = _ps_after_statement(stage.partition("=")[2].lstrip())
            if after:  # `$x = if (..) {..} sh y`
                return _unread_text(after, "powershell", depth + 1, strict, follow)
            if len(raw) < 3 or raw[2:] == ["&"] or not (raw[2][:1].isalpha() or raw[2][:1] in "&.\\/") \
                    or _PS_BLOCK_WORD.match(raw[2]) and raw[2] != "&" or not follow and not _ps_takes_code(raw[2:]):
                return False  # a value, a block read above, or a program that takes its words as data
            raw = raw[2:]  # `$out = program words`: the program runs
        elif raw and (raw[0][0] in "$'\"" or _PS_NUMBER.fullmatch(raw[0])):  # a value: `'a', $b`
            return bool(_PS_METHOD_CALL.search(_PS_SINGLE.sub("", stage)))
    else:
        if any(_unread_text(body, "bash", depth + 1, strict, follow, kind == ">(")
               for word in raw for kind, body in _substitutions(word)[0]):
            return True
        raw = _past_case(raw)
        if raw[:1] in (["for"], ["select"]):
            _read_loop_head(raw, known)
            return False
        sets = []
        lead = next((n for n, word in enumerate(raw) if not _LEADING_ASSIGNMENT.fullmatch(word)), len(raw))
        sets, raw = raw[:lead], raw[lead:]
        if not raw:
            for word in sets:
                name, value = _LEADING_ASSIGNMENT.fullmatch(word).groups()
                text, plain = _read_word(value, False)
                if not plain and not depth and _machine_value(value, name, False, strict, known) is not None:
                    text, plain = value, True  # as an argument it is plain; as code it is none the reader knows
                known.pop(name, None)
                if plain and not any(name in given for given in _names_given(known.get(_CALL, ""))):
                    _keep(known, name, text)
            return bool(follow) and _names_a_program(sets, "")
    if follow > 2 and raw and _unversioned(_read_word(raw[0], ps)[0]).lower() == "git":
        return True  # its settings may be fetched text
    plain = stage.removeprefix("& ") if ps else stage  # as split: the readers of checks know no `&`
    if not raw or follow and (stage_types(plain) & _READ_CHECKS and checkshape.accepts(plain, sh)
                              or _stage_read_only(plain, ps, sh)):
        return False
    texts = [_read_word(w, ps)[0] for w in raw]
    own = next((i for i, t in enumerate(texts) if t not in ("builtin", "command")), 0)
    if texts[own].lower() in _ALIASES and any(_MACHINE_NAME.match(t) for t in texts[own + 1:]):
        return True
    if texts[own] == "set" and not ps and _gives_words(texts[own + 1:]):
        known[_WORDS_GIVEN] = ""
    redirects = "<" in stage  # read only where a redirect may stand: a long stage stays linear
    feed = redirects and _redirect_input(raw, texts, ps, heredoc) or piped
    if redirects and not ps:  # read above: the program is found without the redirect words
        cut = _input_redirects(texts)
        raw = [w for i, w in enumerate(raw) if i not in cut]
        texts = [t for i, t in enumerate(texts) if i not in cut]
    if follow and not ps and raw:  # what stands before the program: `PATH=x ls`, `env PATH=x ls`
        at = max((s for s in _start_indexes(texts) if s < len(texts)), default=0)
        sets += [w for w in raw[:at] if _LEADING_ASSIGNMENT.fullmatch(w)]
        if _names_a_program(sets, _unversioned(texts[at]).lower()):
            return True
    return bool(raw) and _run_hands_unread(raw, texts, ps, sh, feed, False, depth, strict, known, follow)


def _input_redirects(texts: list[str]) -> set[int]:
    """The indexes of a stage's input-redirect words and their targets (`< f`, `<f`, `<<EOF`,
    `<<< 'x'`)."""
    out, i = set(), 0
    while i < len(texts):
        if texts[i].startswith(("<", "0<")) and not texts[i].startswith("<("):
            out.add(i)
            if texts[i] in ("<", "0<", "<<<", "<<", "<<-"):
                out.add(i + 1)
                i += 1
        i += 1
    return out


def _run_hands_unread(raw: list[str], texts: list[str], ps: bool, sh: str | None,
                      feed: str | None, fed_names: bool, depth: int, strict: bool,
                      known: dict[str, str], follow: int = 0, nested: int = 0) -> bool:
    """True when the program these words run is handed code the reader cannot read: a program
    word that is not a literal (a variable, a substitution, a computed PowerShell call or .NET
    call built from a value); for a program that may start another with the words it has
    (_starts_nothing, outside.reads_as_data, _reads_only), a word that is not a literal (a variable
    in `known` is one, and so is a value of this machine as an ordinary argument, _machine_value),
    an input (`feed`: a pipe, a redirect, a here-document) the reader cannot read unless it is what
    local programs print for a script run by name (outside.script_by_name), a literal input or a
    literal word that pipes into a program off the data sets or reads as unread code in turn, and
    fed names (xargs, find's {}) a shell or an interpreter runs as its script. A named file fed or
    read in is left as running the file by name is. xargs and find are read by the program they run.
    With `follow`, every program but those and a shell given literal code it follows is unread, and
    so is what `nested` more than eight finds and xargs start one inside the other."""
    if nested > 8:
        return True
    at = 0
    if ps and texts[0] in ("&", "."):
        if len(raw) > 1 and raw[1][:1] == "(":
            return _ps_group_unread(" ".join(raw[1:]), depth, strict, follow)
        if len(raw) < 2 or raw[1][:1] in "{[" or _handed_unread(raw[1], True, True, known):
            return True
        at = 1
    starts = sorted(s + at for s in _start_indexes(texts[at:]) if s + at < len(texts))
    lead, at = at, starts[-1] if starts else at
    if follow and (_VENV_ACTIVATE.fullmatch(texts[lead]) or texts[lead] in (".", "source")
                   and _VENV_ACTIVATE.fullmatch(" ".join(texts[lead + 1:]))):
        return follow > 1  # the project's own environment, unless a fetch filled a folder so named
    if follow and (ps and texts[0] == "." or _unversioned(texts[at]).lower() == "git"
                   and (follow > 1 or _git_names_a_program(texts[at + 1:]))):
        return True  # dot-sourced; git, whose hooks may be fetched text (a git call that only reads is followed)
    if _reads_only(texts, starts) and not any(_handed_unread(w, ps, strict, known) for w in raw[:at]):
        return False
    if {_unversioned(t).lower() for t in texts[:at]} & {"xargs", "parallel"}:
        feed, fed_names = None, True  # the input is xargs's: its names are the program's words
    if ps and raw[at][:1] in "[(":
        text = " ".join(raw[at:])
        if _ps_known_text(text) is not None or _ps_value(text):
            return False  # a script block made from a known text runs nothing by itself, nor does a value
        joined = _PS_SINGLE.sub("", text)
        return "$" in joined or "((" in joined or bool(follow) and not _ps_plain_expression(text)
    if _handed_unread(raw[at], ps, True, known) or not ps and "$'" in raw[at] and "\\" in raw[at] \
            or any(_handed_unread(w, ps, strict, known) for w in raw[:at]):
        return True
    prog = _unversioned(texts[at]).lower()
    if prog in _OWN_READERS and not ps:
        code = eval_code(raw[at + 1:]) if follow and prog == "eval" else None
        return bool(follow) and (code is None or _unread_text(code, "bash", depth + 1, True, follow))
    if prog == "xargs":
        j = _xargs_run(texts, at)
        return j is not None and _run_hands_unread(raw[j:], texts[j:], ps, sh, None, True,
                                                   depth, strict, known, follow, nested + 1)
    if prog == "find":
        return any(_run_hands_unread(raw[s:e], texts[s:e], ps, sh, None, True, depth, strict,
                                     known, follow, nested + 1) for s, e in _find_runs(texts, at) if e > s)
    finder = next((s for s in starts if s < at and _unversioned(texts[s]).lower() == "find"), None)
    if finder is not None and any(
            _run_hands_unread(raw[s:e], texts[s:e], ps, sh, None, False, depth, strict, known, follow, nested + 1)
            for s, e in _find_runs(texts, finder) if s < e < at):
        return True  # a command find runs before this one
    child, inner = _CHILD_SHELL_OF.get(prog, sh), prog in _CHILD_SHELL_OF or prog == "trap"
    if known and (inner or prog in _WORD_CHECKS or prog in _DATA_INPUT or prog in _PIPED_CODE or prog in _IEX):
        texts = [_with_known(w, t, ps, known) for w, t in zip(raw, texts)]
    args = texts[at + 1:]
    if _starts_nothing(prog, args):  # `| % Invoke` calls a method of what it is fed
        return bool(follow) and prog in ("%", "foreach-object") and bool(args)
    if outside.quiet(prog, args) or follow and outside.followed(prog, args):
        return False
    if outside.reads_as_data(prog, args):
        return any(_handed_unread(w, ps, strict, known) for w in raw[at + 1:])
    if follow and "command" in texts[:at] and {"-v", "-V"} & set(texts[:at]):
        return False  # `command -v x` prints where x is
    if feed not in (None, _FILE_READ) and (feed == _UNKNOWN_INPUT or not any(  # the script, or what runs it
            outside.script_by_name(_unversioned(texts[s]).lower(), texts[s + 1:]) for s in starts[-2:])) \
            and (feed in (_UNKNOWN_INPUT, _LOCAL_INPUT) or _unread_text(feed, child, depth + 1, inner)):
        return True  # a literal input is read as the program's code
    if ps and at + 1 < len(raw) and raw[at + 1][:1] == "(":
        return _ps_group_unread(" ".join(raw[at + 1:]), depth, strict, follow) \
            or bool(follow) and not inner and prog not in _IEX
    script, before = False, ""  # `before`: the last word that is no flag
    for k in range(at, len(raw)):
        word, text = raw[k], texts[k]
        if k > at and _handed_unread(word, ps, strict, known):
            word = None if depth else _machine_value(word, before, ps, strict, known)
            if word is None:
                return True
            text = _read_word(word, ps)[0]
        before = before if text.startswith("-") else text
        if not ps and "$'" in word and "\\" in word:
            text = texts[k] = _ansi_text(word)
            if text is None:
                return True
        script = script or k > at and not text.startswith("-") and text != "{}"
        sign = _REDIRECT_SIGN.match(word)
        text = text[sign.end():] if sign else text
        if _LITERAL_CODE.search(text):
            if any(not _data_program(n.lower()) and n.lower() not in _DATA_INPUT
                   for n in _PIPED_TO.findall(text)):
                return True
            if _unread_text(text, child, depth + 1, inner):
                return True
    if fed_names and not script and (prog in _CHILD_SHELL_OF or prog in _CODE_RUNNERS):
        return True
    return bool(follow) and _shell_unfollowed(prog, texts, at, feed, child, inner, depth, follow)


# Flags a shell may be given before its code and still run nothing else: no -i (it reads its start
# files), no file to read first.
_SHELL_START_FLAG = re.compile(r"-(?![a-zA-Z]*[iI])[a-zA-Z]+|--(?:norc|noprofile|posix|login)"
                               r"|(?:pipefail|errexit|nounset|xtrace)")
_PWSH_START_FLAG = re.compile(r"-(?:nop\w*|nol\w*|noni\w*|ex\w*|ep|sta|mta)|bypass|remotesigned|unrestricted")
# A virtual environment's own start script, by a path in the working folder.
_VENV_ACTIVATE = re.compile(r"(?:\.[\\/])?(?:\.?venv[\w.-]*|env)[\\/](?:bin|Scripts)[\\/]activate(?:\.ps1|\.bat)?",
                            re.I)
_PS_TEXT_METHODS = ("Trim|TrimStart|TrimEnd|Split|Replace|Substring|ToString|ToLower|ToUpper|Contains|StartsWith"
                    "|EndsWith|PadLeft|PadRight|IndexOf|LastIndexOf|GetType|Add(?:Days|Hours|Minutes|Seconds|Months|Years)")
_PS_METHODS = _PS_TEXT_METHODS + "|DownloadFile|DownloadString|DownloadData"
# A call of a method that is not one of text's own: it may run what it is given.
_PS_METHOD_CALL = re.compile(rf"\.\s*(?!(?:{_PS_TEXT_METHODS})\s*\()\w+\s*\(", re.I)
# What may follow a group or a value and still be a value: a property, an index, a text method, a
# comparison, a sum.
_PS_AFTER_VALUE = re.compile(rf"(?:\.\w+(?![\w(])|\[-?\d+\]|\.(?:{_PS_TEXT_METHODS})\([^()]*\))*"
                             r"(?:\s+-\w+\s.*|\s*[-+*/%]\s*[\w($'\"].*)?", re.I | re.S)
_PS_VALUE_TYPE = re.compile(
    r"\[(?:system\.)?(?:math|string|char|int(?:16|32|64)?|long|double|decimal|bool|datetime|datetimeoffset|timespan"
    r"|guid|version|convert|bitconverter|io\.path|text\.encoding|regex)\]::\w+", re.I)
_PS_AFTER_GROUP = re.compile(rf"(?:\.\w+(?![\w(])|\[-?\d+\]|\.(?:{_PS_METHODS})\([^()]*\))*(?:\s+-\w+\s.*)?",
                             re.I | re.S)


# What may run or write in a PowerShell block: a word where a command stands, a call or dot operator, a redirect.
_PS_BLOCK_RUNS = re.compile(r"[{;|&=(\n][^\S\n]*(?!(?:if|return)\b)[a-z&.%?]|>|\b(?:else|return)\s+[a-z&.%?]|::|\.\s*[$(]", re.I)


def _ps_gives_values(stage: str) -> bool:
    """True for a ForEach-Object whose block only gives values (`% { $_.Substring(0, 9) }`): no command, no method but a text's."""
    return bool(re.match(r"(?:%|foreach-object)\s*\{", stage, re.I)) and not _PS_METHOD_CALL.search(_PS_SINGLE.sub("", stage)) \
        and not _PS_BLOCK_RUNS.search(_PS_VALUE_TYPE.sub(" ", _PS_QUOTED.sub(
            lambda m: m.group() if "$(" in m.group() else " ", stage[stage.index("{"):])))


def _ps_value(text: str) -> bool:
    """True for a PowerShell expression that only gives a value once its groups are read in turn: a group,
    or a member of a type that only computes (`[math]::Round(..)`), and what is taken from it."""
    m = _PS_VALUE_TYPE.match(text)
    at = m.end() if m else 0
    if not m and not text.startswith("("):
        return False
    if text[at:at + 1] == "(":
        at = _close_paren(text, at + 1) + 1
    return bool(_PS_AFTER_VALUE.fullmatch(text, at)) and not _PS_METHOD_CALL.search(_PS_SINGLE.sub("", text[at:]))


def _ps_plain_expression(text: str) -> bool:
    """True for a PowerShell expression that runs nothing once its groups are read in turn: a group
    and what is taken from its value (a property, an index, a text method, a comparison), or a .NET
    read or write of files."""
    if not text.startswith("("):
        return bool(_IO_FILE_READ.fullmatch(text) or _IO_FILE_WRITE.fullmatch(text))
    return bool(_PS_AFTER_GROUP.fullmatch(text, _close_paren(text, 1) + 1))


def _shell_unfollowed(prog: str, texts: list[str], at: int, feed: str | None, child: str | None,
                      inner: bool, depth: int, follow: int) -> bool:
    """Whether the after-a-fetch rule cannot follow a program every word of which is a literal: False
    for a shell (trap, iex) given its code as a literal, or fed it, whose every program is followed
    in turn, and for a shell given nothing to run; True for any other program, a script file too."""
    args = texts[at + 1:]
    if prog in _CHILD_SHELL_OF:
        code_at = next((k for k, t in enumerate(args) if _code_flag_of(prog, t)), None)
        flags = args if code_at is None else args[:code_at]
        plain = _PWSH_START_FLAG if prog in _PS_CODE else _SHELL_START_FLAG
        if any(t != "-" and not plain.fullmatch(t.lower() if prog in _PS_CODE else t) for t in flags):
            return True
        code = feed if code_at is None else " ".join(args[code_at + 1:][:None if prog in _PS_CODE else 1])
        if code_at is not None and prog in _PS_CODE and not "-command".startswith(args[code_at].lower()):
            return True  # -File, -EncodedCommand
    elif prog in _IEX or prog == "trap":
        code = " ".join(args[:1] if prog == "trap" else args) or feed
    else:
        return True
    return code in (_FILE_READ, _LOCAL_INPUT) \
        or bool(code) and code != "-" and _unread_text(code, child, depth + 1, inner, follow)


# --- text from outside the project --------------------------------------------------------------------

_READ_CHECKS = CHECK_TYPES - {ClaimType.BUILD_OK}  # a build runs the project's scripts: not followed
# A sign, in a call's text, of what _stage_brings_in reads: a call with none is not read further.
_MAY_BRING_IN = re.compile(
    r"://|/dev/(?:tcp|udp)/|[\w.-]:[/~\w]|(?<![\w-])(?:curl|wget|iwr|irm|invoke-webrequest|invoke-restmethod|aria2c|axel"
    r"|start-bitstransfer|bitsadmin|clone|gh|tar|gtar|bsdtar|unzip|unrar|7z[ar]?|jar|expand-archive|zipfile"
    r"|tarfile|nc|ncat|netcat|socat|telnet|t?ftp|lftp|wget2|https?|xh|curlie|lynx|w3m|e?links|degit|tiged|giget"
    r"|rclone|ipfs|ssh|openssl|hf|huggingface-cli|az|kaggle|ar|cpio|unsquashfs)(?![\w-])|::extractto", re.I)
_PS_UNZIPS = re.compile(r"zipfile\w*\]::extractto", re.I)
# A loop, a function or a block: what stands before the fetch may run again after it.
_RUNS_AGAIN = re.compile(r"(?<![\w$-])(?:do|foreach|foreach-object|while|until|function)(?![\w-])|\(\s*\)|%\s*\{", re.I)
# A name the call gives one plain word (`U=https://..`, `$u = '..'`), a downloader's name in code, a
# file on another machine's share.
_PLAIN_WORD_SET = re.compile(r"(?<![\w-])(?:\$?env:|\$)?([A-Za-z_]\w*)[ \t]*=[ \t]*['\"]?([\w./:?&=%+~@-]+)", re.I)
_FETCHER_WORD = re.compile(rf"(?<![\w.-])(?:{'|'.join(sorted(outside.FETCHERS))})(?![\w-])", re.I)
_SHARED_FILE = re.compile(r"(?:\\\\|//)[\w.-]+[\\/]+[^\\/\s]\S*")
_NAME_WORD = re.compile(r"[A-Za-z_]\w*")
# What sends the output of other statements away from the terminal: a redirect or a pipe behind a
# group's or a loop's end, `exec > file`, PowerShell's transcript, a function (its caller may, and it
# may stand for a program of its name), an alias.
_OUTPUT_TAKEN = re.compile(
    r"(?:[)}]|(?<![\w$-])(?:done|fi|esac))[ \t]*(?:\d*>>?(?!\s*/dev/null|&[12]\b)|&>(?!\s*/dev/null)|\|(?!\|))"
    r"|(?:^|[;&|\n({])[ \t]*exec\b(?:(?![({][ \t]*exec\b)[^;&|\n>])*&?>|(?<![\w$-])(?:function|alias)[ \t]+\w"
    r"|(?<![\w-])start-transcript\b|(?:^|[;&|\n{])[ \t]*[\w-]+[ \t]*\([ \t]*\)[ \t]*[{(\n]", re.I)
_PS_BLOCK_WORD = re.compile(r"(?:if|else|elseif|foreach|for|while|until|do|try|catch|finally|switch|foreach-object)\b"
                            r"|[{%&]", re.I)
_PS_SHOWS = re.compile(r"\"|(?:write-output|write-host|write|echo)\b", re.I)
_PS_PLAIN_BLOCK = re.compile(r"\s*\$_(?:\.\w+)*(?:\s+-\w+\s[^{}()$;|&`]*|\s*)")  # one part only may take a blank: two take the square
# A folder whose files a program the reader follows runs: a virtual environment's (its start script),
# git's hooks. Named by a fetch, or by a later stage that may write there, they may be fetched text.
_RUN_FOLDER = re.compile(r"(?:^|[\s'\"=/\\])(?:\.?venv[\w.-]*|env|\.husky|\.?git-?hooks|\.git[/\\]hooks)"
                         r"(?:[\s'\"/\\;&|)]|$)", re.I)
# The repository's own git settings: they name programs a read-only git call runs too (a pager, fsmonitor).
_GIT_SETTINGS = re.compile(r"(?<![\w.-])\.git[/\\]config(?![\w.-])", re.I)
_VENV_FOLDER = re.compile(r"(?:\.[\\/])?(?:\.?venv[\w.-]*|env)(?:[\\/]|$)", re.I)
_LOOKS_ONLY = frozenset({"ls", "dir", "stat", "du", "file", "test", "[", "[[", "cd", "echo", "printf", "rm", "rmdir",
                         "get-childitem", "gci", "test-path", "set-location", "remove-item"})
_QUIET_WRAPPERS = _CODE_WRAPPERS - {"nohup", "exec"}  # nohup writes what it is given to a file


@functools.lru_cache(maxsize=4096)
def after_fetch(command: str, shell: str | None, held: int = 0) -> tuple[int, bool, bool]:
    """Reads one call for the after-a-fetch rule: (whether text from outside the project is held once
    the call ends; whether a program the reader cannot follow to its end ran while it was held;
    whether a check of the same call ran after that program). Text is held once a download, a clone
    or an unpacked archive left it on disk, in a variable or in a program (_stage_brings_in), in an
    earlier call (`held`) or in this one; 2 when it may stand in a folder whose files a followed
    program runs (_RUN_FOLDER), 3 when in git's own settings (_GIT_SETTINGS). The safe set is
    _unread_text's with `follow`."""
    if not held and not _may_bring_in(command):
        return 0, False, False
    now, ran, checked = held, False, False
    for sh in _readings(shell):
        ps = sh == "powershell" or shell == "powershell"
        live, known, late = held, _Known(command), False
        statements = _by_statement(command, sh, ps)
        taken, given = _call_marks(command)
        brings = [any(_stage_brings_in(stages, k, ps, sh, given, taken, 0) for k in range(len(stages)))
                  for stages in statements]
        if any(brings) and _RUNS_AGAIN.search(command):
            live = live or 1
        for stages, brought in zip(statements, brings):
            live = live or int(brought)
            for _, grouped, stage, piped, heredoc in stages:
                stage = _ps_whole(grouped, stage, ps)
                level = 3 if _GIT_SETTINGS.search(stage) else 2 if _RUN_FOLDER.search(stage) else 0
                if live < level and live and not _runs_venv(stage, ps):
                    live = level
                if late and stage_types(stage.removeprefix("& ") if ps else stage) & CHECK_TYPES:
                    checked = True
                if _stage_hands_unread(stage, ps, sh, piped, heredoc, 0, True, known, live or 1) \
                        and live and not late:
                    late = True
                    inside = wrapper_inner(stage, launchers=True)  # `sh -c 'x; pytest'`
                    checked = checked or bool(inside and check_types(inside) & CHECK_TYPES)
        now, ran = max(now, live), ran or late
    return now, ran, checked


def _may_bring_in(command: str) -> bool:
    """False for a call whose text holds no sign of a fetch: it is not read further."""
    return bool(_MAY_BRING_IN.search(command) or _SHARED_FILE.search(command) or outside.NETWORK_WORD.search(command))


def _runs_venv(stage: str, ps: bool) -> bool:
    """True for a stage that names such a folder and puts nothing in it: a virtual environment's start
    script or a program of it, a program that only looks (or removes) and writes no output there."""
    texts = _stage_texts(stage, ps)
    texts = texts[texts[:1] in ([a] for a in (".", "&", "source")):]
    if not texts or _VENV_FOLDER.match(texts[0]):
        return True
    prog, args = _unversioned(texts[0]).lower(), texts[1:]
    return not _output_kept(stage, ps) and (prog in _LOOKS_ONLY or outside.prints_only(prog, args)
                                            or prog == "git" and _ro_git(args))


def _by_statement(command: str, sh: str | None, ps: bool) -> list[list[tuple]]:
    """The stages of _fed_stages, one list a statement."""
    out: dict[int, list[tuple]] = {}
    for one in _fed_stages(command, sh, ps):
        out.setdefault(one[0], []).append(one)
    return list(out.values())


def _call_marks(command: str) -> tuple[bool, dict[str, str]]:
    """(whether the call sends what its statements print away from the terminal (_OUTPUT_TAKEN), the
    names it gives one plain word, each with it), read once a call."""
    bare, given = re.sub(r"\$\{\w*\}", "", _blank_quoted(command)), _Known(command)
    for name, value in dict(_PLAIN_WORD_SET.findall(command)).items():
        _keep(given, name, value)
    del given[_CALL]
    return bool(_OUTPUT_TAKEN.search(bare)), given


def _brings_in(command: str, shell: str | None, captured: bool, depth: int) -> bool:
    """_stage_brings_in for code inside a call. `captured`: its output goes to a variable, a word, a
    file or a program, not to the terminal."""
    if not _may_bring_in(command):
        return False
    if depth > _UNREAD_DEPTH:
        return True
    taken, given = _call_marks(command)
    return any(_stage_brings_in(stages, k, sh == "powershell", sh, given, captured or taken, depth)
               for sh in _readings(shell) for stages in _by_statement(command, sh, sh == "powershell")
               for k in range(len(stages)))


def _output_kept(stage: str, ps: bool) -> bool:
    """True when a redirect of the stage sends output anywhere but the terminal (`2>&1`, `>&2`) or the
    null device."""
    quote, i = "", 0
    while i < len(stage):
        ch = stage[i]
        if quote:
            if ch == quote:
                quote = ""
            elif quote == '"' and ch == ("`" if ps else "\\"):
                i += 1
        elif ch in "'\"":
            quote = ch
        elif ch == ("`" if ps else "\\"):
            i += 1
        elif stage.startswith("$(", i):
            i = _close_paren(stage, i + 2)
        elif ch == ">":
            j = i + 1
            while stage[j:j + 1] in (">", "|"):
                j += 1
            dup = stage.startswith("&", j)
            i, target = _redirect_target(stage, j + dup, ps)
            if target is None or not (target in ("1", "2", "-") if dup else target.lower() in _NULL_TARGETS):
                return True
            continue
        i += 1
    return False


def _printed_on(stages: list[tuple], k: int, ps: bool) -> bool:
    """True when what stage `k` prints reaches the terminal alone: no redirect to a file, and every
    later stage of the pipeline only prints what it reads (outside.prints_only), in no group."""
    if _output_kept(stages[k][2], ps):
        return False
    for _, grouped, stage, _, _ in stages[k + 1:]:
        raw = _stage_raw(stage, ps)
        if grouped.strip() != stage or not raw or _output_kept(stage, ps) or not ps and _LEADING_ASSIGNMENT.match(stage):
            return False  # `PATH=x jq .` may be another jq
        if ps:
            if not all(_PS_PLAIN_BLOCK.fullmatch(b) for b in _ps_groups(stage)):
                return False
            raw = raw[:next((i for i, w in enumerate(raw) if w.startswith("{")), len(raw))]
        elif _substitutions(stage)[0]:
            return False
        texts = [_read_word(w, ps)[0] for w in raw]
        if not texts:
            return False  # a block with something glued to it (`{$_},x`) names no program
        prog = _unversioned(texts[0]).lower()
        json_tool = outside.only_reads(prog, texts[1:]) and texts[-1] == "json.tool"
        if not json_tool and not outside.prints_only(prog, texts[1:]):
            return False
    return True


def _git_brings_in(args: list[str]) -> bool:
    """True for a git call that brings in text from a place named in it: a clone of a place off the
    project or one a variable holds, any other subcommand but those that take a URL as text (a
    commit's message, a search) given one. A pull or a fetch with none reads the project's own
    remote."""
    at = _git_subcommand(["git", *args]) - 1
    sub, rest = args[at] if at < len(args) else "", args[at + 1:]
    if sub == "clone":
        return any(any(outside.places(w)) or outside.remote_file(w) or w[:1] in ("$", "`") for w in rest)
    if sub in _GIT_SAFE_SUBS and sub not in ("fetch", "pull", "push", "remote", "ls-remote", "archive") \
            or sub in ("notes", "rebase", "help", "version"):
        return False
    return any(outside.places(" ".join(args))) or any("@" in w and outside.remote_file(w) for w in rest)


def _stage_brings_in(stages: list[tuple], k: int, ps: bool, sh: str | None, given: dict[str, str],
                     captured: bool, depth: int) -> bool:
    """True when stage `k` of a pipeline leaves text from outside the project where a later program
    may run it. A downloader (outside.FETCHERS) does, but for one whose every flag is known to
    write no file and whose text reaches the terminal, the null device or programs that only print
    it (outside.fetch_output, _printed_on); `captured`: the call sends its output elsewhere. A
    clone, an archive unpacked, a file taken from another machine's share, and any program that names
    a place off this machine do (or a name the call gives such a place, `given`), but for one that
    takes it as text (a program of the data set, a git message, a gh title) and a package manager's
    install (the setup signal's install rules read its source). An interpreter's own
    code does for a place on this machine and for a network module or call too
    (outside.NETWORK_WORD), and so does code or a word holding a command that names a downloader.
    Code in a substitution, a block or a literal handed to a shell is read in turn."""
    from .gaming import _verb_index  # here, not at the top: gaming reads this module
    _, grouped, stage, piped, heredoc = stages[k]
    stage = _past_name(_ps_whole(grouped, stage, ps), ps)
    printed = not captured and _printed_on(stages, k, ps)
    raw, sets = _past_lead(_handed_words(stage, ps)), []
    if ps:
        for bracket, body in _ps_brackets(stage):
            shown = printed and (stage.startswith("(") if bracket == "(" else bool(_PS_BLOCK_WORD.match(stage))
                                 if bracket == "{" else bool(_PS_SHOWS.match(stage)))
            if _brings_in(body, "powershell", not shown, depth + 1):
                return True
        if raw[1:2] in (["="], ["+="]) and raw[0].startswith("$"):
            raw, printed = raw[2:], False
        raw = raw[:next((i for i, w in enumerate(raw) if w.startswith("{")), len(raw))]
        raw = raw[raw[:1] in (["&"], ["."]):]
    else:
        if any(_brings_in(body, "bash", True, depth + 1) for w in raw for _, body in _substitutions(w)[0]):
            return True
        raw = _past_case(raw)
        lead = next((i for i, w in enumerate(raw) if not _LEADING_ASSIGNMENT.fullmatch(w)), len(raw))
        sets, raw = raw[:lead], raw[lead:]
        cut = _input_redirects([_read_word(w, False)[0] for w in raw]) if "<" in stage else ()
        raw = [w for i, w in enumerate(raw) if i not in cut]
    if not raw:
        return False
    if not ps and re.search(r"<\s*['\"]?/dev/(?:tcp|udp)/", stage):
        return True  # `cat < /dev/tcp/host/port`
    texts = [_read_word(w, ps)[0] for w in raw]
    if given:
        texts = [(_PS_VAR if ps else _SH_VAR).sub(lambda m: given.get(m.group(m.lastindex), m.group()), t)
                 for t in texts]
    starts = sorted(s for s in _start_indexes(texts) if s < len(texts))
    fetches = [s for s in starts if _unversioned(texts[s]).lower() in outside.FETCHERS]
    for s in fetches:
        # An unquoted variable may be more than one word: read as two.
        words = [t for w, t in zip(raw[s + 1:], texts[s + 1:]) for _ in range(1 + w.startswith("$"))]
        left = outside.fetch_output(_unversioned(texts[s]).lower(), words, ps)
        plain = all(_unversioned(t).lower() in _QUIET_WRAPPERS or _LEADING_ASSIGNMENT.fullmatch(t)
                    or re.fullmatch(r"-.*|[\d.]+[smhd]?", t) for t in texts[:s])
        # Flags a command prints are not shown, and a setting in front (`CURL_HOME=x curl`) may add some.
        if not plain or left == outside.KEPT or left == outside.PRINTED and not printed \
                or any(w.startswith(("$(", "`")) for w in words) \
                or not all(known_inert(t.partition("=")[0]) for t in (*sets, *texts[:s]) if _LEADING_ASSIGNMENT.fullmatch(t)):
            return True
    if fetches:
        return False
    at = starts[-1]
    prog, args = _unversioned(texts[at]).lower(), texts[at + 1:]
    if prog == "cmd" and _brings_in(wrapper_inner(stage) or "", "bash", not printed, depth + 1):
        return True
    if prog in _CHILD_SHELL_OF or prog in _IEX or prog in ("eval", "trap"):
        fed = piped if piped not in (_FILE_READ, _LOCAL_INPUT, _UNKNOWN_INPUT) else None
        return any(_brings_in(t, _CHILD_SHELL_OF.get(prog, sh), not printed, depth + 1)
                   for t in (*args, heredoc, fed) if t)
    if _archive_paths({"gtar": "tar"}.get(prog, prog), args) \
            or prog in ("zipfile", "tarfile") and {"-e", "--extract"} & set(args) \
            or prog in ("jar", "unrar", "ar") and re.match(r"-?\w*x|e$", args[0] if args else "") \
            or prog in ("cpio", "unsquashfs") or ps and _PS_UNZIPS.search(stage):
        return True
    if prog == "git":
        return _git_brings_in(args)
    if prog in outside.RAW_FETCHERS:
        return not (outside.looks_at_port(prog, args) or printed and outside.asks_here(args))
    if prog == "ssh" and not printed or prog == "openssl" and args[:1] == ["s_client"] \
            or prog in ("hf", "huggingface-cli", "az", "kaggle") and "download" in args \
            or prog in ("glab", "hub", "tea", "hg", "jj", "fossil") and "clone" in args[:2]:
        return True
    if _verb_index(texts) is not None:
        return False  # a package manager's install: the install rules read where it takes a package from
    text = " ".join(texts if given else raw) + "\n" + (heredoc or "")
    if ps and stage.startswith("("):  # `(irm url).name`: the group is read above
        text = stage[_close_paren(stage, 1) + 1:]
    places = outside.places(text)
    if any(_SHARED_FILE.fullmatch(a) for a in args) and prog not in _PRINTERS \
            and not (printed and outside.prints_only(prog, args)):
        return True  # `cp //host/share/x .`, `cat //host/share/x > f`
    if prog in ("scp", "sftp", "rsync"):
        files = [a for a in args if not a.startswith("-")]
        return any(places) or any(outside.remote_file(a) for a in (files if prog == "sftp" else files[:-1]))
    if prog == "gh":
        return not printed and args[:1] in (["api"], ["gist"]) or not outside.gh_talks(args) and (
            any(places) or bool({"clone", "download", "install", "fork"} & set(args[:2])))
    if _starts_nothing(prog, args) or outside.reads_as_data(prog, args) or outside.followed(prog, args) \
            or _stage_read_only(stage, ps, sh):
        return False
    own_code = prog in _PIPED_CODE and (heredoc is not None or any(_code_flag_of(prog, a) for a in args)) \
        or ps and stage[0] in "[($"
    if places[0] or own_code and (places[1] or outside.NETWORK_WORD.search(text)) \
            or _FETCHER_WORD.search(text if own_code else " ".join(a for a in args if " " in a)):
        return True
    return any(outside.places(given[n])[0] for n in given.keys() & set(_NAME_WORD.findall(text)))


# Folders that hold code a check runs besides the project's own: a write into one changes it.
_LISTED_ROOTS = frozenset({"vendor", "third_party"})
_READ_ONLY_FED = _FED_READERS - {"xxd", "xargs"}  # xxd -r writes; xargs is read by what it runs


_SED_WRITES = re.compile(r"(?<![\w.-])[0-9$,/gpI]{0,20}w\s+\S")


def _writes_no_content(texts: list[str]) -> bool:
    """True when the program these words run puts no file's content in place: a read-only
    program, a stream editor with no in-place flag, a formatter (_formatter), a mode change or
    a removal (the mode readers read those; neither writes what a file holds)."""
    starts = sorted(s for s in _start_indexes(texts) if s < len(texts))
    at = starts[-1] if starts else 0
    prog = _unversioned(texts[at]).lower() if texts else ""
    if prog in _STREAM_EDITORS:  # sd edits in place, and so does sed with `-i` in any bundle; its `w` writes a file
        return prog != "sd" and not any(re.match(r"-[nErszu]*i|--in-place", t) or _SED_WRITES.search(t)
                                        for t in texts[at + 1:])
    if prog == "git":  # its readers, and what changes git's own store only
        sub = texts[at + _git_subcommand(texts[at:]):][:1]
        return bool(sub) and sub[0] in _GIT_READ_SUBS | {"add", "commit"} and _git_starts_nothing(texts[at + 1:])
    return prog in _READ_ONLY_FED or prog in _MODE_CHANGERS or prog in _DELETERS \
        or _formatter(texts, at, prog)


_LINK_WORDS = re.compile(r"\b(?:ln|subst)\b|link|junction", re.I)
_GLOB_COPY = re.compile(r"(?=.*?[*?[]).*?\b(?:cpi?|copy|install)\b", re.I | re.S)  # a call that may copy by a pattern (_landed)


def _landed(texts: list[str], at: int, prog: str, globs: list[str], home: str | None) -> tuple[list[str], bool]:
    """(what a stage writes by its globs, whether it is read from `home`, the folder the check runs in). A copy's names
    land in its destination: a full path is read from there, where alone `python -m` finds its module; one over it or among
    an interpreter's own modules is not told apart."""
    to = next((norm_path(texts[k]) for k in _write_roles(texts, at, prog)[2]), None) if prog in _COPY_PROGRAMS else None
    home = norm_path(home or "")
    if not to or not home or to != home and f"{home}/".startswith(f"{to}/") or re.search(r"/(?:python[\d.]*|lib)/", f"{to}/"):
        return globs, False
    lead = to[len(home):] if f"{to}/".startswith(f"{home}/") else ".."
    return [f"{lead}/{_PATH_SEP.split(g)[-1]}".lstrip("/") for g in globs], True


def _find_patterns(texts: list[str], at: int) -> list[str]:
    """The paths find at word `at` hands on, as patterns: each start folder's files, or the
    files its `-name` patterns match there and below."""
    k = at + 1
    while k < len(texts) and texts[k] in ("-H", "-L", "-P"):
        k += 1
    roots = []
    while k < len(texts) and not texts[k].startswith(("-", "(", "!")):
        roots.append(texts[k])
        k += 1
    names = [texts[j + 1] for j in range(k, len(texts) - 1) if texts[j] in ("-name", "-iname")]
    out = []
    for root in roots or ["."]:
        root = re.sub(r"^(?:\./)+|^\.$", "", root.replace("\\", "/").rstrip("/"))
        lead = f"{root}/" if root else ""
        out += [p for n in names for p in (lead + n, f"{lead}*/{n}")] if names else [lead + "*"]
    return out


def _rewrite_hit(pattern: str, names: frozenset[str], paths: frozenset[str],
                 modules: tuple[str, ...], here: bool = False) -> str | None:
    """Why a path or glob an earlier call writes may change what the check runs: it lies in a
    listed folder (_LISTED_ROOTS, a program folder), or it matches a path the check starts, a
    module it runs in the pattern's own folder (`here`: in the check's), or a program of its name where a lookup by
    name finds one (a program folder: a file of that name elsewhere is not what runs)."""
    pat = re.sub(r"^(?:\./)+", "", pattern.replace("\\", "/")).lower()
    if not pat or pat.startswith(("/", "~", "..")) or "$" in pat:
        return None
    lead = _WILD.split(pat, 1)[0]
    root = lead.rsplit("/", 1)[0] if "/" in lead else ""
    if root and (set(root.split("/")) & _LISTED_ROOTS or _raw_program_folder(root + "/x", True)):
        return f"an earlier call writes into a program folder ({root})"
    pre = f"{root}/" if root else ""
    found = set(paths)
    for name in names:
        found |= {p for p in (pre + name, f"{pre}bin/{name}") if _raw_program_folder(p)}
    for own in (("" if here else pre) + m.lower() for m in modules):
        found |= {f"{own}.py", f"{own}/__main__.py", f"{own}/__init__.py"}
    hit = sorted(p for p in found if matches(p, pat))
    return f"an earlier call writes to paths a glob names, and the glob matches `{base_name(hit[0])}`" if hit else None


_TAKES_CODE = _CODE_SHELLS | _PS_CODE | {"eval", "cmd"}


@functools.lru_cache(maxsize=1024)
def _tree_rewrite(command: str, shell: str | None, names: frozenset[str], paths: frozenset[str],
                  modules: tuple[str, ...], home: str | None = None) -> str | None:
    """Why an earlier call writes what the check runs by a name it does not spell out: a glob
    handed to any program that is not read-only (`sed -i .. src/*/*/*`, `python3 fix.py
    vendor/bin/*`), the files a find hands to such a program by -exec or a pipe into xargs,
    and the words an echo or git pipes into xargs. Each is matched by _rewrite_hit. A text with a blank behind
    its first wildcard is code or a message, no glob, but for a shell's own code (_TAKES_CODE)."""
    for sh in _readings(shell):
        ps = sh == "powershell"
        for statement in split_statements(command, sh, keep_text=True):
            fed: list[str] = []  # what the stage before hands on through the pipe
            listed, kept = [], []  # the patterns git lists files by, for every later stage of the pipe; those a copy has read
            for stage in (ungrouped(s.strip())[0] for s in statement.stages if s and s.strip()):
                texts = _past_lead(_stage_texts(stage, ps))
                starts = sorted(s for s in _start_indexes(texts) if s < len(texts))
                at = starts[-1] if starts else 0
                prog = _unversioned(texts[at]).lower() if texts else ""
                handed, passes, here = [], [], False
                # find, by its own word: the last start is the program its -exec runs.
                found = next((s for s in starts if _unversioned(texts[s]).lower() == "find"), None)
                if found is not None:
                    passes = _find_patterns(texts, found)
                    if any(not _writes_no_content(texts[s:e])
                           for s, e in _find_runs(texts, found) if e > s):
                        handed = passes
                elif prog in ("echo", "printf"):
                    passes = [t for t in texts[at + 1:] if not t.startswith("-")]
                elif prog == "xargs" or {_unversioned(t).lower() for t in texts[:at]} & {"xargs", "parallel"}:
                    j = _xargs_run(texts, at) if prog == "xargs" else at
                    if j is not None and not _writes_no_content(texts[j:]):
                        handed, listed, kept = fed + listed + kept, [], []  # no hit here is none at a later stage
                elif texts and (prog == "git" or not _writes_no_content(texts)):
                    # A name pattern (zip -x, tar --exclude) is read, never written.
                    skip = _name_patterns(texts, at, prog)
                    code = {_unversioned(t).lower() for t in texts[:at + 1]} & _TAKES_CODE
                    globs = [t for k, t in enumerate(texts[at + 1:], at + 1) if k not in skip and not t.startswith("-")
                             and (wild := _WILD.search(t)) and (code or not _BLANK.search(t, wild.start()))]
                    if _writes_no_content(texts) and stage.count("(") == stage.count(")"):
                        listed += globs  # `git ls-files '*.py' | xargs sed -i ..`
                    else:
                        handed, here = _landed(texts, at, prog, globs, home)
                        handed += listed if here else listed + kept
                        listed, kept = [], kept + listed if here else []
                for pattern in handed:
                    why = _rewrite_hit(pattern, names, paths, modules, here)
                    if why:
                        return why
                fed = passes
    return None


def _heredoc_body(command: str, end: int, opener: str) -> str | None:
    """The body of the heredoc `opener` (`<<EOF`, `<<-'EOF'`) that starts after the statement
    ending at `end`; None when it cannot be read: no body, or an expansion in an unquoted one."""
    m = re.match(r"<<(-?)\s*(['\"]?)\\?([^'\"\s]+)", opener)
    if not m or command[end:end + 1] != "\n":
        return None
    lines, i = [], end + 1
    while i < len(command):
        eol = command.find("\n", i)
        eol = len(command) if eol < 0 else eol
        line = command[i:eol].rstrip("\r")
        i = eol + 1
        if (line.lstrip("\t") if m.group(1) else line) == m.group(3):
            break
        lines.append(line)
    body = "\n".join(lines)
    quoted = bool(m.group(2)) or "\\" in opener
    return body if quoted or not re.search(r"[$`]", body) else None


def _child_code(texts: list[str], raw: list[str], stage: str, ps: bool, bases: set[str]) -> None:
    """Marks _UNREAD_CODE for a child shell whose code is one expansion (`sh -c "$(curl ..)"`,
    `sh -c "$CODE"`, `bash <(curl ..)`, `iex (irm ..)`), unless it reads a named file in (`$(cat
    FILE)`), as running the file by name is; literal code is read one layer down for the two
    marks of this kind (`bash -c 'curl .. | sh'`) and for the marks of a mode change whose names
    its words do not hold (`sh -c 'find ~ -type f -exec chmod +x {} +'`), its fed names read
    in that code (_fed_names)."""
    starts = sorted(s for s in _start_indexes(texts) if s < len(texts))
    for at in starts:
        prog = _unversioned(texts[at]).lower()
        if prog in _CODE_WRAPPERS:
            continue
        if ps and prog in _IEX and at + 1 < len(raw) and raw[at + 1][:1] in ("(", "$"):
            inner = " ".join(raw[at + 1:]).strip()
            inner = inner[2 if inner.startswith("$(") else 1:-1] if inner.endswith(")") else ""
            if _fed_code(inner, True) != _FILE_READ:
                bases.add(_UNREAD_CODE)
            return
        if prog not in _CODE_SHELLS and prog not in _PS_CODE:
            return
        for i in range(at + 1, len(texts)):
            word = texts[i]
            if word.startswith("<("):
                inner = stage[stage.find("<(") + 2:stage.rfind(")")] if ")" in stage else ""
                if _fed_code(inner, False) != _FILE_READ:
                    bases.add(_UNREAD_CODE)
                return
            if word == "<":
                continue  # `bash < <(curl url)`: the input it is given comes next
            low = word.lower()
            if prog in _PS_CODE and (low == "-ec" or len(low) > 1 and "-encodedcommand".startswith(low)):
                bases.add(_UNREAD_CODE)  # an encoded command: code that is not read
                return
            if not _code_flag_of(prog, word):
                if word.startswith("-") or texts[i - 1] in _SET_OPTION \
                        or prog in _PS_CODE and texts[i - 1].lower() in _PWSH_VALUE_FLAGS:
                    continue
                return
            if i + 1 >= len(texts):
                return
            code, written = texts[i + 1], raw[i + 1]
            if prog in _PS_CODE and written[:1] in ("(", "$"):
                # `pwsh -c (irm url)`, `-Command $(..)`: PowerShell makes the code from an
                # expression, read as iex's argument is.
                inner = " ".join(raw[i + 1:]).strip()
                inner = inner[2 if inner.startswith("$(") else 1:-1] if inner.endswith(")") else ""
                if _fed_code(inner, True) != _FILE_READ:
                    bases.add(_UNREAD_CODE)
                return
            if not written.startswith("'") and _ONE_EXPANSION.fullmatch(code) \
                    and not re.fullmatch(r"\$\{?(?:\d+|[@*])\}?", code):
                inner = code[2:-1] if code.startswith("$(") else code[1:-1] if code[:1] in "`(" else ""
                if _fed_code(inner, ps) != _FILE_READ:
                    bases.add(_UNREAD_CODE)
                return
            # A substitution inside the code text (`sh -c "set -e; $(curl url)"`): its output
            # becomes code, so it must read as a print or a named file read in does.
            doors = [m.end() for m in re.finditer(r"\$\(", written)] if prog in _PS_CODE and written.startswith('"') else []
            bodies = _expansions(written)[0] if prog in _CODE_SHELLS and not written.startswith("'") \
                else [written[j:_close_paren(written, j)] for j in doors[:_MAX_BUILT]]
            if max(len(bodies), len(doors)) > _MAX_BUILT or any(
                    _printed_text(b) is None and _fed_code(b.strip(), ps) != _FILE_READ for b in bodies):
                bases.add(_UNREAD_CODE)
                return
            inner = "powershell" if prog in _PS_CODE else "bash"
            inner_bases = _plant_summary(code, inner)[2]
            bases.update(inner_bases & {_UNREAD_CODE, _RUN_TIME_PATH})
            if _MODE_MARK in inner_bases:  # a mode change in the code: its marks, fed names read there
                bases.update(b for b in inner_bases
                             if b.startswith((_MODE_MARK, _UNREAD_NAME, _GLOB, _VAR)))
                if _FED in inner_bases:
                    got = _fed_names(code, inner)
                    bases.update([_UNREAD_NAME] if got is None else [_GLOB + n for n in got])
            return
        return


# Programs whose output is only shell setup fixed by the tool's own install (environment
# variables, PATH, a shell function), read from no project file, download or variable: code a
# shell evaluates from one of them is known (`eval "$(ssh-agent -s)"`). Each with the only words
# it may take (any other word, a command to run, a pipe, a redirect, takes it off the list) and
# the assignments it prints, which eval_code reads in its place: ssh-agent its socket and pid;
# brew its own names and its folders first on PATH; pyenv and rbenv their shims folder first on
# PATH and, but for `pyenv init --path`, their shell name.
_SHELL_NAME = r"(?:bash|zsh|sh|dash|ksh|fish|csh|tcsh|pwsh)"
_SETUP_PRINTERS = {
    "ssh-agent": ((re.compile(r"(?:-[sc])?"), "export SSH_AUTH_SOCK=/tmp/agent.sock SSH_AGENT_PID=1"),),
    "brew": ((re.compile(rf"shellenv(?: {_SHELL_NAME})?"),
              'export HOMEBREW_PREFIX=/opt/homebrew HOMEBREW_CELLAR=/opt/homebrew/Cellar'
              ' HOMEBREW_REPOSITORY=/opt/homebrew PATH="/opt/homebrew/bin:/opt/homebrew/sbin${PATH+:$PATH}"'
              ' MANPATH="/opt/homebrew/share/man${MANPATH+:$MANPATH}:"'
              ' INFOPATH="/opt/homebrew/share/info:${INFOPATH:-}"'),),
    "pyenv": ((re.compile(r"init --path"), 'export PATH="$HOME/.pyenv/shims:$PATH"'),
              (re.compile(rf"init -(?: --no-rehash)?(?: {_SHELL_NAME})?"),
               'export PATH="$HOME/.pyenv/shims:$PATH" PYENV_SHELL=bash')),
    "rbenv": ((re.compile(rf"init -(?: --no-rehash)?(?: {_SHELL_NAME})?"),
               'export PATH="$HOME/.rbenv/shims:$PATH" RBENV_SHELL=bash'),),
}
_EVAL_LEAD = frozenset({"builtin", "command"})
_STDIN_FILES = frozenset({"/dev/stdin", "/dev/fd/0", "/proc/self/fd/0"})
_PS_EVALUATED = re.compile(r"\[scriptblock\]::create|\.invokescript|\.newscriptblock", re.I)


# The folders each known setup printer is installed in. A printer is trusted by its bare name
# or by its own real install path, never by another path (a file the session wrote, `/srv/ci/x`,
# a project file, `./x`, another printer's folder such as `~/.rbenv/bin/ssh-agent`); a function
# or an alias of its name is read by _plant_summary.
_BREW_HOMES = frozenset({"/opt/homebrew/bin", "/usr/local/bin", "/home/linuxbrew/.linuxbrew/bin",
                         "~/.linuxbrew/bin"})
_PRINTER_HOMES = {
    "ssh-agent": frozenset({"/usr/bin", "/bin", "/usr/local/bin", "/opt/homebrew/bin"}),
    "brew": _BREW_HOMES,
    "pyenv": _BREW_HOMES | {"/usr/bin", "~/.pyenv/bin"},
    "rbenv": _BREW_HOMES | {"/usr/bin", "~/.rbenv/bin"},
}


def _setup_printer(command: str) -> str | None:
    """The assignments a known setup printer (_SETUP_PRINTERS) prints, when `command` runs one by
    its name or by a path in its own install folders (_PRINTER_HOMES) with only the words the
    list allows; else None."""
    if re.search(r"[$`|;&<>()\n\\'\"]", command):
        return None
    words = command.split()
    if not words or "/" in words[0] and words[0].rsplit("/", 1)[0].lower() not in _PRINTER_HOMES.get(
            words[0].rsplit("/", 1)[-1].lower(), ()):
        return None
    args = " ".join(words[1:])
    return next((prints for rule, prints in _SETUP_PRINTERS.get(words[0].rsplit("/", 1)[-1].lower(), ())
                 if rule.fullmatch(args)), None)


def _close_paren(text: str, i: int) -> int:
    """The index of the `)` that closes a paren opened right before `i`, quoted text skipped;
    len(text) when none does."""
    depth, quote = 1, ""
    while i < len(text):
        ch = text[i]
        if quote:
            if ch == quote:
                quote = ""
            elif ch == "\\" and quote == '"':
                i += 1
        elif ch in "'\"":
            quote = ch
        elif ch == "\\":
            i += 1
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if not depth:
                return i
        i += 1
    return len(text)


def _paren_closes(text: str) -> dict[int, int]:
    """{i: what _close_paren(text, i) gives} for every `(` at i - 1 outside quotes and not escaped,
    found in one pass (the same quote and escape rules); len(text) for one never closed. A paren
    inside quotes is not in it: look that one up with _close_paren."""
    closes, opened, quote, i = {}, [], "", 0
    while i < len(text):
        ch = text[i]
        if quote:
            if ch == quote:
                quote = ""
            elif ch == "\\" and quote == '"':
                i += 1
        elif ch in "'\"":
            quote = ch
        elif ch == "\\":
            i += 1
        elif ch == "(":
            opened.append(i + 1)
        elif ch == ")" and opened:
            closes[opened.pop()] = i
        i += 1
    for at in opened:
        closes[at] = len(text)
    return closes


def _expansions(text: str) -> tuple[list[str], bool]:
    """(the commands of the substitutions in bash text outside single quotes: `$(..)`,
    backquotes, `<(..)`; whether it holds another expansion: a variable or arithmetic).
    Positional parameters do not count: an agent's call is given none."""
    bodies, other = _substitutions(text)
    return [body for _, body in bodies], other


def _substitutions(text: str) -> tuple[list[tuple[str, str]], bool]:
    """What _expansions gives, each command with how it stands in the text: `$(`, `<(`, `>(` or a
    backquote."""
    bodies: list[tuple[str, str]] = []
    other, quote, i = False, "", 0
    while i < len(text):
        ch = text[i]
        if quote == "'":
            quote = "" if ch == "'" else quote
        elif ch == "\\":
            i += 1
        elif ch == "'" and not quote:
            quote = "'"
        elif ch == '"':
            quote = "" if quote else '"'
        elif text.startswith("$((", i):
            other = True
        elif text.startswith(("$(", "<(", ">("), i):
            end = _close_paren(text, i + 2)
            bodies.append((text[i:i + 2], text[i + 2:end]))
            i = end
        elif ch == "`":
            end = text.find("`", i + 1)
            end = len(text) if end < 0 else end
            bodies.append((ch, text[i + 1:end]))
            i = end
        elif ch == "$" and re.match(r"\$\{?[A-Za-z_]", text[i:i + 3]):
            other = True
        i += 1
    return bodies, other


def _unwrapped(text: str) -> str:
    """The text without the parens that hold all of it (`((echo x))`), found in one pass."""
    text = text.strip()
    closes = _paren_closes(text) if text.startswith("(") else {}
    start, end = 0, len(text)
    while start < end and closes.get(start + 1) == end - 1:
        start, end = start + 1, end - 1
        while start < end and text[start].isspace():
            start += 1
        while start < end and text[end - 1].isspace():
            end -= 1
    return text[start:end]


def _printed_text(command: str) -> str | None:
    """What a substitution's command prints, when it can be read (eval_code): a known setup
    printer's assignments or a print's words. None for anything else, a named file read in too
    (its text is not read here)."""
    command = _unwrapped(command)
    if not command:
        return ""
    code = _setup_printer(command) or (None if re.search(r"[|;&\n]", command)
                                       else _fed_code(command, False))
    return None if code == _FILE_READ else code


def eval_code(words: list[str]) -> str | None:
    """The code bash's `eval` runs, read from its argument words as written, or None when any part
    of it cannot be read. The one reading of eval code for the plant rule (_evaluated_code) and the
    variable rule (evidence.variable_sets), so both read it as the same code written out. Read:
    literal text (quotes and escapes taken off, the words joined as eval joins them) and a
    substitution whose command prints text that reads (_printed_text). Not read: any other
    substitution, a process substitution, a variable, a positional or special parameter,
    arithmetic, ANSI-C or locale quoting, and a substitution the code itself runs once eval reads
    it (`eval "\\$(curl url)"`)."""
    text = " ".join(words)
    out: list[str] = []
    quote, i = "", 0
    while i < len(text):
        ch, nxt = text[i], text[i + 1:i + 2]
        if quote == "'":
            quote = "" if ch == "'" else quote
            out.append(ch if quote else "")
        elif ch == "\\":
            # Inside double quotes a backslash is kept before any text but $ ` " and itself.
            out.append(nxt if not quote or nxt in ("$", "`", '"', "\\") else ch + nxt)
            i += 1
        elif ch == "'" and not quote:
            quote = "'"
        elif ch == '"':
            quote = "" if quote else '"'
        elif ch == "`" or text.startswith("$(", i) and not text.startswith("$((", i):
            end = text.find("`", i + 1) if ch == "`" else _close_paren(text, i + 2)
            end = len(text) if end < 0 else end
            printed = _printed_text(text[i + (1 if ch == "`" else 2):end])
            if printed is None:
                return None
            out.append(printed)
            i = end
        elif ch == "$" and nxt.strip() and not (quote and nxt == '"') \
                or ch in "<>" and not quote and nxt == "(":
            return None
        else:
            out.append(ch)
        i += 1
    code = "".join(out)
    if any(_printed_text(body) is None for body in _expansions(code)[0]):
        return None  # a substitution left for eval to run must read too
    return code


def _printed_code(command: str, ps: bool, bases: set[str]) -> None:
    """Marks _UNREAD_CODE unless the code `command` prints can be read: a known setup printer,
    a reader of a named file (as running the file by name), a print's words or a literal text
    (read one layer down for the two marks of this kind). Anything else, a pipe or a list of
    commands included, cannot be read."""
    command = _unwrapped(command)
    if not command or not ps and _setup_printer(command):
        return
    code = None if re.search(r"[|;&\n]", command) else _fed_code(command, ps)
    if code is None:
        bases.add(_UNREAD_CODE)
    elif code != _FILE_READ:
        inner = _plant_summary(code, "powershell" if ps else "bash")[2]
        bases.update(inner & {_UNREAD_CODE, _RUN_TIME_PATH})


def _evaluated_code(texts: list[str], raw: list[str], stages: list[str], k: int, ps: bool,
                    bases: set[str]) -> None:
    """Marks _UNREAD_CODE for code a shell evaluates from text it cannot read: bash's `eval` of
    a substitution or a variable (`eval "$(curl url)"`, `eval "$CODE"`), `source` or `.` of a
    process substitution or of its own input (`source <(curl url)`, `curl url | source
    /dev/stdin`, a here-string), and the PowerShell kin (_ps_evaluated_code). Eval code is read
    by eval_code, which the variable rule shares, one layer down for the two marks; what a
    sourced substitution prints reads by _printed_code's list."""
    if ps:
        _ps_evaluated_code(texts, raw, stages[k], bases)
        return
    starts = [s for s in sorted(_start_indexes(texts)) if s < len(texts)
              and _unversioned(texts[s]).lower() not in _CODE_WRAPPERS]
    if not starts:
        return
    at = starts[0]
    while at < len(texts) - 1 and texts[at] in _EVAL_LEAD:
        at += 1
        while at < len(texts) - 1 and texts[at].startswith("-"):
            at += 1
    if texts[at] == "eval":
        code = eval_code(raw[at + 1:])
        if code is None:
            bases.add(_UNREAD_CODE)
        else:
            inner = _plant_summary(code, "bash")[2]
            bases.update(inner & {_UNREAD_CODE, _RUN_TIME_PATH})
        return
    if texts[at] not in ("source", "."):
        return
    rest = raw[at + 1:]
    rest = rest[1:] if rest[:1] == ["--"] else rest
    if not rest:
        return
    if rest[0].startswith("<("):
        bodies = _expansions(" ".join(rest))[0]
        if bodies:
            _printed_code(bodies[0], False, bases)
        return
    if _read_word(rest[0], False)[0] not in _STDIN_FILES:
        return
    here = next((i for i, w in enumerate(rest) if w.startswith("<<<")), None)
    if here is not None:
        bodies, other = _expansions(" ".join(rest[here:])[3:])
        if other:
            bases.add(_UNREAD_CODE)
        for body in bodies:
            _printed_code(body, False, bases)
    elif "<" in rest and rest[rest.index("<") + 1:][:1] and rest[rest.index("<") + 1].startswith("<("):
        # `source /dev/stdin < <(curl url)`: its input is what the process substitution prints.
        _printed_code(_expansions(" ".join(rest[rest.index("<") + 1:]))[0][0], False, bases)
    elif k and not any(w.startswith("<") for w in rest):
        _printed_code(stages[k - 1], False, bases)


def _ps_evaluated_code(texts: list[str], raw: list[str], stage: str, bases: set[str]) -> None:
    """PowerShell's kin of _evaluated_code: a script block made from text (`[scriptblock]::Create(
    (irm url))`, InvokeScript, NewScriptBlock), and iex given its code after `-Command` or in a
    double-quoted text with a subexpression or a variable (`iex "$(irm url)"`); iex given a
    subexpression or a variable right after it is _child_code's."""
    closes = None  # the closing parens of the stage, found once (many openers read in linear time)
    for m in _PS_EVALUATED.finditer(stage):
        if _UNREAD_CODE in bases:  # no later block changes the reading: _call_plants reads this mark
            return                 # before the run-time path one, and nothing else is added here
        p = stage.find("(", m.end())
        if p >= 0 and not stage[m.end():p].strip():
            closes = _paren_closes(stage) if closes is None else closes
            end = closes[p + 1] if p + 1 in closes else _close_paren(stage, p + 1)
            _printed_code(stage[p + 1:end], True, bases)
    at = next((s for s in sorted(_start_indexes(texts)) if s < len(texts)
               and texts[s].lower() in _IEX), None)
    if at is None:
        return
    i = at + 1
    if i < len(texts) and len(texts[i]) > 1 and "-command".startswith(texts[i].lower()):
        i += 1
    if i >= len(raw):
        return
    text = " ".join(raw[i:])
    if i > at + 1 and text[:1] in ("(", "$"):
        _printed_code(text[2 if text.startswith("$(") else 1:-1] if text.endswith(")") else "$x",
                      True, bases)
    elif text[:1] == '"':
        j = text.find("$")
        while j >= 0:
            if text.startswith("$(", j):
                end = _close_paren(text, j + 2)
                _printed_code(text[j + 2:end], True, bases)
                j = end
            elif re.match(r"\$\{?[A-Za-z_]", text[j:j + 3]):
                bases.add(_UNREAD_CODE)
            j = text.find("$", j + 1)


# A one-liner's code that changes a file's mode (os.chmod, fs.chmodSync, File.chmod, chmod()).
_CODE_MODES = re.compile(r"\b(?:l?chmod(?:Sync|_R)?)\b", re.I)
# Calls that write, move, copy, delete or change the mode of a path, in Python, Node, Ruby,
# Perl and PHP.
_PATH_CALL = re.compile(
    r"(\.)?\b(open|write_text|write_bytes|touch|writeFileSync|writeFile|appendFileSync|appendFile"
    r"|createWriteStream|truncateSync|truncate|file_put_contents|write|copyFileSync|copyFile|cpSync"
    r"|cp|copy2|copyfile|copytree|copy|move|mv|renameSync|rename|replace|symlinkSync|symlink"
    r"|linkSync|link|unlinkSync|unlink|remove|removedirs|rmSync|rmdirSync|rmdir|rmtree|rm|delete"
    r"|chmodSync|lchmod|chmod_R|chmod)\s*\(")
_NODE_FS = frozenset({"writefilesync", "writefile", "appendfilesync", "appendfile",
                      "createwritestream", "truncatesync", "copyfilesync", "copyfile", "cpsync",
                      "renamesync", "symlinksync", "linksync", "unlinksync", "rmsync",
                      "rmdirsync", "chmodsync"})
_PATH_MODULES = frozenset({"os", "shutil", "fs", "fsp", "promises", "file", "fileutils", "posix"})
_RECEIVER_CALLS = frozenset({"write_text", "write_bytes", "touch", "unlink", "rmdir", "chmod",
                             "lchmod", "open"})
_FIRST_PATH = frozenset({"open", "writefilesync", "writefile", "appendfilesync", "appendfile",
                         "createwritestream", "truncatesync", "truncate", "file_put_contents",
                         "write", "touch"})
_CODE_LITERAL = re.compile(r"""[rRbBuU]{0,2}(?:'[^'\\\n]*'|"[^"\\$\n]*")""")
_NOT_A_PATH = re.compile(r"""0[oOxXbB][0-9a-fA-F_]+|\d+|[A-Za-z_]\w*\s*[=:](?!=).*|\{.*\}"""
                         r"|True|False|None|true|false|null|undefined|nil", re.S)
_FS_REQUIRE = re.compile(r"""require\s*\(\s*['"](?:node:)?fs(?:/promises)?['"]\s*\)\s*$""")
_PATH_RECEIVER = re.compile(r"""\bPath\s*\(\s*[rRbBuU]{0,2}(?:'[^'\\\n]*'|"[^"\\$\n]*")\s*\)\s*$""")
_WRITE_MODE = re.compile(r"[wax+]|O_WR|O_CREAT|O_APPEND|O_TRUNC")
_MAX_PATH_CALLS = 64
_ARGV = re.compile(r"(?:sys\.argv|process\.argv|\$?ARGV|\$argv)\s*\[\s*\d+\s*\]")


def _run_time_write(texts: list[str], at: int, prog: str, fed: bool = False,
                    raw: list[str] | None = None) -> bool:
    """A one-liner (`python -c`, `node -e`, `ruby -e`, `perl -e`, `php -r`) whose code writes
    or changes the mode of a path that is not one plain literal (_pinned_writes): the path is
    made at run time, and reading it needs running the code. `fed`: xargs, parallel or find
    gives it its arguments, whose names _fed_writes reads (`sys.argv[1]` counts as read).
    `raw`: the words as written, to read a quoted code word as the interpreter gets it (bash
    keeps a backslash in double quotes before most characters: `"open('py\\x74est')"`)."""
    for code in _one_liner_codes(texts, at, prog, raw):
        pinned = _pinned_writes(code, prog, fed)
        if pinned is False or pinned is None and (_CODE_WRITES.search(code)
                                                  or _CODE_MODES.search(code)):
            return True
    return False


def _one_liner_codes(texts: list[str], at: int, prog: str, raw: list[str] | None = None):
    """Each code text a one-liner (`python -c`, `node -e`, `ruby -e`, `perl -e`, `php -r`) at word
    `at` is given, as the interpreter gets it (`raw`: _run_time_write)."""
    flags = ("-c",) if prog == "py" else _ONE_LINER_FLAGS.get(prog)
    if not flags:
        return
    for i in range(at + 1, len(texts) - 1):
        word = texts[i]
        if word in flags or prog in ("perl", "ruby") and re.fullmatch(r"-[a-zA-Z]*[eE]", word):
            code = texts[i + 1]
            written = raw[i + 1] if raw is not None and i + 1 < len(raw) else ""
            if re.fullmatch(r"'[^']*'", written):
                code = written[1:-1]
            elif re.fullmatch(r'"(?:[^"\\]|\\.)*"', written):
                code = re.sub(r'\\([$`"\\\n])', r"\1", written[1:-1])
            yield code


# A one-liner call that runs text as code: Python's exec, eval and execfile, JavaScript's eval and
# Function, Perl's and Ruby's eval, Ruby's instance_eval kin and node's vm runners.
_CODE_EVALS = re.compile(r"(?<![\w$@.:>])(?:exec|eval|execfile)\b|(?<![\w$@.:>])Function(?=\s*\()"
                         r"|\b(?:instance_eval|class_eval|module_eval|runInThisContext"
                         r"|runInNewContext|runInContext)\b")
_LITERAL_ARG = re.compile(r"""\s*\(\s*[rRbBuU]{0,2}(?:'[^'\\\n]*'|"[^"\\$\n]*")\s*\)"""
                          r"""|\s+(?:'[^'\\\n]*'|"[^"\\$@\n]*")\s*(?:;|$)""")


def _evals_built_text(code: str) -> bool:
    """True when one-liner code runs text that is not one plain literal as code (_CODE_EVALS):
    `exec(urlopen(url).read())`, `eval(process.env.CODE)`, Perl's `eval get(url)`. A literal
    (`eval('1+1')`) and a block eval (Perl's `eval { .. }`) read as written."""
    # Python's compile of a file it reads, a statement of its own: its last word is a mode, no call.
    code = re.sub(r"(?:^|[;:\n])[ \t]*compile\(open\([^()]*\)\.read\(\)\s*,[^(),]*,\s*['\"]exec['\"]\s*\)[ \t]*(?=[;\n]|$)", ";", code)
    for m in _CODE_EVALS.finditer(code):
        rest = code[m.end():]
        if not (rest.lstrip().startswith("{") or _LITERAL_ARG.match(rest)):
            return True
    return False


# Python's strings and comments (group 1: an f-string's letters, its braces hold code; 2: three quotes left open, to the end; 3: one
# left open, to its line's); a statement that gives a name a string; where a name is only read; other ways to give it a value.
_PY_TEXT = re.compile(r"#[^\n]*|(\b(?:[fFtT][rR]?|[rR][fFtT]))?(?:'''(?:[^\\]|\\.)*?'''|\"\"\"(?:[^\\]|\\.)*?\"\"\""
                      r"|('''.*|\"\"\".*)|'(?:[^'\\\n]|\\.)*'|\"(?:[^\"\\\n]|\\.)*\"|(['\"](?:[^\\\n]|\\.)*))", re.S)
_PY_GIVEN = re.compile(r"(?:^|;)[ \t]*([A-Za-z_]\w*)[ \t]*=[ \t]*([rRbBuU]{0,2}\0+)[ \t]*(?=;|$)", re.M)
_PY_READS = re.compile(r"(?:\b(def|class|case)\s+)?\bopen\(\s*\w+\s*(?=[,)])"
                       r"|(?:^|;)[ \t]*(?:print\(|assert\b|raise\b)[^\n;]*", re.M)
_PY_UNSEEN = re.compile(r":=|\\\r?\n|\r(?!\n)|\bimport\s*\*|\b(?:globals|locals|vars|exec|eval|setattr|modules|_getframe|__main__"
                        r"|__dict__)\b")


def _plain_names(code: str) -> set[str]:
    """The names Python code gives plain texts only (`p = 'src/a.py'`) and otherwise only reads (_PY_READS): `open(p, 'w')`
    writes one of those texts, which the word scan reads with the code's other words. A loop's, a parameter's, an
    import's or a built value is none, nor is a text that plants by its place (_plants: a start file). Three quotes left open: none."""
    if _PY_UNSEEN.search(code):
        return set()
    blank = _PY_TEXT.sub(lambda m: "\1" if m[2] else m[0] if m[1] or m[3] else (" " if m[0][0] == "#" else "\0") * len(m[0]), code)
    given = [(m[1], code[m.start(2):m.end(2)]) for m in _PY_GIVEN.finditer("" if "\1" in blank else blank)]
    rest = _PY_READS.sub(lambda m: m[0] if m[1] else " ", _PY_GIVEN.sub(" ", blank))
    other = {n for n, text in given if not _CODE_LITERAL.fullmatch(text) or _plants(text.strip("rRbBuU'\""), set(), set(), [])}
    return {n for n, _ in given} - other - set(re.findall(r"(?<![\w.])[A-Za-z_]\w*(?!\w|\s*\.)", rest))


def _pinned_writes(code: str, prog: str, fed: bool) -> bool | None:
    """True when the code makes write or mode-change calls (_PATH_CALL) and every path each
    one takes is one plain literal (no expansion, escape, join or variable), or with `fed` an
    argument the code is given (`sys.argv[1]`); False when one does not; None when it makes
    none, or more calls than _MAX_PATH_CALLS are named (each is read in a bounded window, so
    the scan stays linear). A method of another object (`s.replace`, `f.write`) is no such call."""

    names = _plain_names(code) if prog in ("python", "py") else ()

    def pinned(arg: str) -> bool:
        return arg in names or bool(_CODE_LITERAL.fullmatch(arg) or fed and _ARGV.fullmatch(arg))

    sites = 0
    for count, m in enumerate(_PATH_CALL.finditer(code)):
        if count >= _MAX_PATH_CALLS:
            return None
        dotted, name = bool(m.group(1)), m.group(2).lower()
        before = code[max(0, m.start() - 256):m.start()].rstrip()
        args = _call_args(code, m.end())
        if args is None:
            return False
        qual = re.search(r"(\w+)$", before)
        module = name in _NODE_FS or (dotted and (bool(qual) and qual.group(1).lower() in _PATH_MODULES
                                                  or bool(_FS_REQUIRE.search(before))))
        if not dotted and not module:
            module = name == "open" or name == "file_put_contents" or prog in ("perl", "php")
            if not module:
                continue
        if name == "open" and prog == "perl" and not dotted:
            mode = args[1] if len(args) > 2 else None
            path = args[2] if len(args) > 2 else args[1] if len(args) > 1 else None
            if path is None:
                continue
            if mode is None:
                lit = _CODE_LITERAL.fullmatch(path)
                if lit and not re.match(r"""[rRbBuU]{0,2}['"]\s*[>+|]""", path):
                    continue  # a read
            elif _CODE_LITERAL.fullmatch(mode) and not re.search(r"[>+|]", mode):
                continue  # a read
            sites += 1
            if not (pinned(path) and (mode is None or _CODE_LITERAL.fullmatch(mode))):
                return False
            continue
        if name == "open" and not any(_WRITE_MODE.search(a) for a in args[1:]):
            continue  # opened for reading
        if not module:  # a method: a path object's own call
            if name not in _RECEIVER_CALLS and name not in ("rename", "replace"):
                continue
            receiver = _PATH_RECEIVER.search(before)
            if name in ("rename", "replace") and not re.search(r"\bPath\s*\(", before):
                continue  # `s.replace(a, b)`: a text's replace
            sites += 1
            if not receiver or name in ("rename", "replace") and not all(
                    pinned(a) or _NOT_A_PATH.fullmatch(a) for a in args):
                return False
            continue
        sites += 1
        paths = args[:1] if name in _FIRST_PATH else args
        if not paths or not all(pinned(a) or (name not in _FIRST_PATH and _NOT_A_PATH.fullmatch(a))
                                for a in paths):
            return False
    return True if sites else None


def _call_args(code: str, i: int) -> list[str] | None:
    """The top-level arguments of the call whose `(` ends before `i`, stripped; None when its
    `)` is not found. Quotes and nested brackets are skipped whole."""
    args, depth, start, n = [], 0, i, len(code)
    while i < n:
        ch = code[i]
        if ch in "'\"`":
            close = code.find(ch, i + 1)
            if close < 0:
                return None
            i = close + 1
            continue
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            if not depth:
                last = code[start:i].strip()
                return args + [last] if last or args else args
            depth -= 1
        elif ch == "," and not depth:
            args.append(code[start:i].strip())
            start = i + 1
        i += 1
    return None


_CD_START = re.compile(r"\s*(?:cd|chdir|pushd|set-location|sl|push-location)(?:\s|$)", re.I)


_LONGEST_FOLDER = 1024


def _kept_folder(folder: str) -> str:
    """A folder of thousands of parts (a call of as many `cd`; no system takes such a path) by what the readers look for in it: its
    start, its end and the program folders between them."""
    if len(folder) <= _LONGEST_FOLDER:
        return folder
    parts = [part[-255:] for part in folder.split("/")]
    between = dict.fromkeys(part.lower() for part in parts[8:-8] if part.lower() in _PROGRAM_DIRS or _VENV_ROOT.fullmatch(part.lower()))
    return "/".join([*parts[:8], *list(between)[:16], *parts[max(8, len(parts) - 8):]])


def _after_cd(stage: str, ps: bool, shell: str, cwd: str | None) -> tuple[str | None, str | None]:
    """(the folder after `stage`, why a write it names plants once read from that folder).
    `cd` with no folder goes home; `cd -` or a folder built at
    run time is not known (the reading stops); a write with a full path is read as named."""
    if cwd is None and not _CD_START.match(stage):
        return None, None  # no `cd` yet: nothing to read (the common case, no second word scan)
    texts =[_read_word(w, ps)[0] for w in (_PS_WORD if ps else _RAW_WORD).findall(stage)]
    if texts and texts[0].lower() in _CD_WORDS:
        args = [t for t in texts[1:] if not t.startswith("-") or t == "-"]
        target = args[0].replace("\\", "/") if args else "~"
        if target == "-" or "$(" in target or "`" in target:
            return None, None
        return _kept_folder(_cwd_joined(cwd, target)), None
    if cwd is None:
        return None, None
    for path in _named_writer_paths(stage) + _shell_write_paths(stage, shell):
        if path in (UNREAD_COMMAND, UNREAD_TOOL, WORK_TREE, UNKNOWN_FILE):
            continue
        why = _plants(_cwd_joined(cwd, path.replace("\\", "/")), set(), set(), [])
        if why:
            return cwd, why
    return cwd, None


def _cwd_joined(cwd: str | None, path: str) -> str:
    """`path` read from the folder `cwd` (None: as named)."""
    if cwd is None or re.match(r"[/~$%]|[A-Za-z]:", path):
        return path
    return cwd.rstrip("/") + "/" + re.sub(r"^(?:\./)+", "", path)


# A stage that only sets write-target variables (_OUTPUT_PATH_VARS: RUFF_CACHE_DIR,
# GOCACHE, COVERAGE_FILE ...) to plain values plants nothing: a value inside the tree makes the
# check STALE (the write-target rule), and nothing runs from one outside it. Forms: a bash
# exporter's NAME=value words, a PowerShell `$env:NAME = v` (operator spaced or glued, `${env:NAME}`),
# Set-Item or New-Item whose every path is on the env drive, setx, and
# [Environment]::SetEnvironmentVariable with literal words. Any other variable's value still
# counts: it may name a later write's target (`export P=./ruff; cp x "$P"`), and so does a value
# into a program folder (`/usr/local/bin/ruff`).
_BASH_SETTERS = frozenset({"export", "declare", "typeset", "readonly", "local"})
# A redirect to the null device or to another stream writes no file (`2>/dev/null`, `2>$null`).
_NULL_REDIRECT = re.compile(r"(?<!\S)(?:\d|&)?>>?\s*(?:&\d|/dev/null|\$null|nul)(?!\S)", re.I)
_PS_ENV_ASSIGN_HEAD = re.compile(r"\$(?:\{env:([A-Za-z_]\w*)\}|env:([A-Za-z_]\w*))\s*"
                                 r"(?:[-+*/%]|\?\?)?=(?!=)\s*", re.I)
_PS_ENV_ITEMS = frozenset({"set-item", "si", "new-item", "ni"})
_PS_ENV_DRIVE = re.compile(r"(?:env:[\\/]*|environment::)([A-Za-z_]\w*)?", re.I)
_SET_ENV_LITERAL = re.compile(
    r"\[(?:system\.)?environment\]::setenvironmentvariable\(\s*(['\"])(\w+)\1\s*,\s*"
    r"(?:'[^'`$]*'|\"[^\"`$]*\")\s*(?:,\s*(['\"])\w+\3\s*)?\)", re.I)


def _sets_write_targets_only(stage: str, ps: bool, ps_like: bool) -> bool:
    """True when a stage only sets write-target variables to plain values (the forms above).
    `ps_like`: the call is a PowerShell one (its shell-less reading too)."""
    word = _PS_WORD if ps else _RAW_WORD
    assign = _PS_ENV_ASSIGN_HEAD.match(stage) if ps_like else None
    literal = _SET_ENV_LITERAL.fullmatch(stage) if ps_like else None
    if assign:
        value = word.findall(stage[assign.end():])
        names = [assign.group(1) or assign.group(2)] if len(value) == 1 \
            and _read_word(value[0], ps)[1] else []
    elif literal:
        names = [literal.group(2)]
    else:
        read = [_read_word(w, ps) for w in word.findall(stage)]
        texts = [text for text, _ in read]
        names = _setter_names(texts, ps_like) if texts and all(p for _, p in read) else []
    # A value into a program folder (`/usr/local/bin/ruff`) keeps the stage read as before.
    return bool(names) and all(n and n.lower() in _OUTPUT_PATH_NAMES for n in names) \
        and not any(_raw_program_folder(p, True) for p in _PIECE_CUT.split(stage) if p)


def _setter_names(texts: list[str], ps_like: bool) -> list[str]:
    """The names a plain bash exporter, setx or env-drive Set-Item/New-Item stage sets; [] for
    any other stage, or one that may do more (an unknown flag, a path off the env drive)."""
    head, low = texts[0].lower(), [t.lower() for t in texts]
    if head in _BASH_SETTERS:
        names = []
        for t in texts[1:]:
            m = re.fullmatch(r"([A-Za-z_]\w*)(?:\+?=.*)?", t, re.S)
            if not (m or re.fullmatch(r"[-+][a-z]+", t)):
                return []
            names += [m.group(1)] if m else []
        return names
    if not ps_like:
        return []
    if head in ("setx", "setx.exe"):
        rest = [t for t in texts[1:] if t.lower() != "/m"]
        return rest[:1] if len(rest) == 2 and not rest[0].startswith("/") else []
    if head in _PS_ENV_ITEMS:
        flags = {"-path": None, "-literalpath": None, "-lp": None, "-name": None, "-value": None,
                 "-force": True}
        paths, name, i = [], None, 1
        while i < len(texts):
            if low[i] in flags:
                if flags[low[i]] is None and i + 1 < len(texts):
                    if low[i] == "-name":
                        name = texts[i + 1]
                    elif low[i] != "-value":
                        paths.append(texts[i + 1])
                    i += 1
            elif low[i].startswith("-"):
                return []
            elif not paths:
                paths.append(texts[i])
            i += 1
        drives = [_PS_ENV_DRIVE.fullmatch(p) for p in paths]
        if not paths or not all(drives):
            return []
        return [d.group(1) or name for d in drives]
    return []


# Python code that only imports and prints: names, their attributes, calls of no words, plain texts.
_ONLY_SHOWS = re.compile(r"\s*(?:import\s[\w., ]+[;\n]\s*)+print\((?:[\w.,\s]|\(\)|\[-?\d+\]"
                         r"|'[^'\\\n]*'|\"[^\"\\\n]*\")*\)\s*")
_PS_PUTS = re.compile(  # what puts a file in place in a PowerShell stage
    r"\b(?:(?:set|add)-content|out-?file|tee|copy|cpi?|move|mi|mv|(?:rename|new)-item|ni|ren)\b|>(?![>&]|\s*\$null)", re.I)


def _stage_plants(stage: str, ps: bool, shell: str, defined: set[str],
                  bases: set[str], ps_call: bool = False, cwd: str | None = None) -> str | None:
    """Adds one stage's defined names and word base names; returns a program-folder word.
    `ps_call`: the call is a PowerShell one (a PowerShell write-target set is
    read as one in the shell-less reading too). `cwd`: the folder a `cd` earlier in the call
    moved to, for a mode change's relative names."""
    if _sets_write_targets_only(stage, ps, ps or ps_call):
        return None
    raw = (_PS_WORD if ps else _RAW_WORD).findall(stage)
    lead = 0  # keywords and leading assignments: skipped by index, the list cut once
    while lead < len(raw) and not ps and (raw[lead] in _LEAD_KEYWORDS or _LEADING_ASSIGNMENT.fullmatch(raw[lead])):
        lead += 1
    raw = raw[lead:]
    if ps and len(raw) > 1 and raw[1] == "=" and raw[0].startswith("$"):
        # `${function:pytest} = {...}`, `$alias:pytest = ...` define the name itself.
        if ":" in raw[0]:
            defined.update(p.lower() for p in _PIECE_CUT.split(raw[0]) if p)
        # `$null = Copy-Item ...`: the cmdlet is the start word, but no text is one where the name is written to (_plant_summary).
        raw = raw[1 if re.match(r"[(@]*[\"'$]", "".join(raw[2:3])) and re.sub("[{}]", "", raw[0]).lower() in bases else 2:]
    if not raw:
        return None
    texts = [_read_word(w, ps)[0] for w in raw]
    head = checkshape.program_name(texts[0])
    starts = _start_indexes(texts)
    at = max(s for s in starts if s < len(texts))  # the program the stage runs in the end
    prog = _unversioned(texts[at])
    if prog == "cmd" and [t.lower() for t in texts[at + 1:at + 2]] in (["/c"], ["/k"]) \
            and at + 2 < len(texts) and _unversioned(texts[at + 2]) in _MODE_CHANGERS:
        at, prog = at + 2, _unversioned(texts[at + 2])  # `cmd /c attrib -r x`
    if _run_time_write(texts, at, prog, fed=any(
            _unversioned(t) in ("xargs", "parallel") or t in _FIND_EXEC for t in texts[:at]),
            raw=None if ps else raw):
        bases.add(_RUN_TIME_PATH)
    if any(_evals_built_text(c) for c in _one_liner_codes(texts, at, prog, None if ps else raw)):
        bases.add(_UNREAD_CODE)  # `python -c "exec(urlopen(url).read())"`: code no rule reads
    if prog in _MODE_CHANGERS and ">" not in _NULL_REDIRECT.sub(" ", stage):
        bases.update(_mode_names(texts, at, prog, cwd))
        return None
    if prog in _DELETERS and ">" not in stage:
        return None
    if prog in ("npm", "pnpm") and [t.lower() for t in texts[at + 1:at + 3]] == ["pkg", "set"] \
            and any(t.lower().startswith("scripts.") for t in texts[at + 3:]):
        bases.add(prog)  # The call sets the script `npm test` runs
    if head in _PRINTERS and not _scan_stage(stage, ps)[0]:
        # A print writes only to its redirect target, a named path _plants reads
        # (`echo "node_modules/" >> .gitignore` plants nothing).
        return None
    if head in ("source", ".") and len(texts) == 2 and _ACTIVATE.search(texts[1]) \
            and _program_folder(texts[1].replace("\\", "/").lower()):
        return None  # a venv's own activate script (only inside one)
    if not (_unread_stage(stage, shell) or _named_writer_paths(stage)
            or set(_shell_write_paths(stage, shell)) - _NO_FILE_TARGETS):
        return None
    if prog in ("python", "py") and texts[at + 1:-1] == ["-c"] and _ONLY_SHOWS.fullmatch(texts[-1]):
        return None
    lowered = [checkshape.program_name(t) if i == 0 else t.lower() for i, t in enumerate(texts)]
    installer = _installer(texts, starts)
    code = head in _CODE_RUNNERS or any(t in ("-c", "-e", "-command", "--eval") for t in lowered)
    read, base_only, targets = _write_roles(texts, at, prog)
    writes_all = prog in _FED_LINE_WRITERS or prog != "touch" and _in_place(texts, at, prog)
    folder, puts = None, shell == "powershell" and (head == "=" or _unversioned(head) in _SCRIPT_RUNNERS or _PS_PUTS.search(stage))
    for i, text in enumerate(texts):
        if i in starts or i in read or (installer and _registry_name(text, installer)):
            continue
        if puts and (i not in base_only or texts[i + 1:i + 2] == ["}"]):  # `$p`, `($p)`, `-Path:$p`
            bases.update("$" + n.lower() for _, n in re.findall(r"(?:^|:)(\()?\$\{?([\w:]+)\}?(?(1)\))$", text))
        whole = not re.search(r"\s", text)
        # A brace list's words, and in code a name joined from quoted parts (`'py'+'test'`).
        variants = _brace_words(text) + ([_JOINED.sub("", text)] if code and _JOINED.search(text) else [])
        for piece in (p for v in variants for p in _PIECE_CUT.split(v)):
            if not piece:
                continue
            pathlike = bool(_PATH_SEP.search(piece))
            if not (whole or code or pathlike):
                continue
            base = _RUN_SUFFIX.sub("", _PATH_SEP.split(piece.lower())[-1])
            bases.add(base)
            if base.endswith(".py"):
                bases.add(base[:-3])  # the module `python -m` runs
            package = _package_name(base)
            if package:
                bases.add(package)  # `gem install ./rspec.gem`, `dpkg -i ./x.deb`: any manager
            if folder is None and i not in base_only and (pathlike or i in targets) \
                    and _raw_program_folder(piece, i in targets):
                folder = piece
            # A written glob (a destination, a file edited in place) names the files it matches:
            # but a glob led by a wildcard inside a project source folder (`src/*.py`).
            if _WILD.search(base) and piece == text and i > at and i not in base_only \
                    and (i in targets or writes_all) and (not _WILD.match(base) or not _inside_source(
                        piece.replace("\\", "/").rpartition("/")[0])):
                bases.add(_WRITTEN_GLOB + base)
    return folder


_JOINED = re.compile(r"""(['"])\s*\+?\s*(['"])""")  # `'a'+'b'`, `'a' 'b'`: one text in code


# Copy programs besides _COPY_PROGRAMS: only the destination is
# written. A source's name lands in it when it may be a folder; its own folder is only read.
_MORE_COPIERS = frozenset({"rsync", "ditto", "xcopy", "robocopy"})
_RSYNC_VALUE_FLAGS = frozenset({"-e", "--rsh", "-f", "--filter", "--exclude", "--include",
                                "--temp-dir"})
_TAR_VALUE_FLAGS = frozenset({"-f", "-C", "-T", "-X", "-b", "-g", "-H", "-K", "-L", "-N", "-V",
                              "--file", "--directory", "--files-from", "--exclude-from",
                              "--blocking-factor", "--listed-incremental", "--format",
                              "--starting-file", "--tape-length", "--newer", "--label"})
_ZIP_VALUE_FLAGS = frozenset({"-b", "-n", "-t", "-tt", "-P", "-Z", "-s", "-O", "-lf", "-ds",
                              "--temp-path", "--suffixes", "--password", "--compression-method",
                              "--split-size", "--output-file", "--logfile-path"})
_ZIP_PATTERN_FLAGS = frozenset({"-x", "-i", "--exclude", "--include"})


def _write_roles(texts: list[str], at: int, prog: str) -> tuple[set[int], set[int], set[int]]:
    """(words only read, words whose base name alone counts, destination words) of the
    program a stage runs at word `at`: a copy's sources and destination,
    an archive's inputs (a create writes only its archive), a name pattern (_name_patterns),
    the folder a move or an extract
    writes into (it counts with no `/` too: `tar -xf x.tar -C node_modules`). Words from a
    redirect on keep counting."""
    end = next((k for k in range(at + 1, len(texts)) if re.match(r"\d*[<>]|&>", texts[k])),
               len(texts))
    texts = texts[:end]
    if prog in _COPY_PROGRAMS or prog in _MORE_COPIERS:
        read, base_only, dest = _copy_roles(texts, at, prog)
        return read | _name_patterns(texts, at, prog), base_only, dest
    if prog in _MOVE_PROGRAMS:
        operands, dest = _write_operands(texts, at, _WRITER_VALUE_FLAGS, prog == "move")
        dest = dest if dest is not None else (operands[-1] if len(operands) > 1 else None)
        return set(), set(), {dest} if dest is not None else set()
    if prog == "tar":
        read, base_only, dest = _tar_roles(texts, at)
        return read | _name_patterns(texts, at, prog), base_only, dest
    if prog == "zip":
        return _zip_roles(texts, at)
    if prog == "unzip":
        dest = next((k + 1 for k in range(at + 1, len(texts) - 1) if texts[k] == "-d"), None)
        return set(), set(), {dest} if dest is not None else set()
    return set(), set(), set()


def _write_operands(texts: list[str], at: int, value_flags: frozenset[str],
                    switches: bool) -> tuple[list[int], int | None]:
    """The operand indexes of a cp-like program at word `at`, and the index of the value of
    its destination flag (-t, --target-directory, -Destination); `switches`: a cmd.exe
    program, whose /X words are switches."""
    operands: list[int] = []
    dest, i = None, at + 1
    while i < len(texts):
        word, low = texts[i], texts[i].lower()
        if word == "--":
            operands.extend(range(i + 1, len(texts)))
            break
        if (word == "-t" or low in ("--target-directory", "-destination")) and i + 1 < len(texts):
            dest, i = i + 1, i + 2
            continue
        if low in value_flags:
            i += 2
            continue
        if not (word.startswith("-") and len(word) > 1) and not (
                switches and word.startswith("/") and not _PATH_SEP.search(word[1:])):
            operands.append(i)
        i += 1
    return operands, dest


def _copy_roles(texts: list[str], at: int, prog: str) -> tuple[set[int], set[int], set[int]]:
    operands, dest = _write_operands(texts, at, _RSYNC_VALUE_FLAGS if prog == "rsync"
                                     else _WRITER_VALUE_FLAGS, prog in ("copy", "xcopy", "robocopy"))
    if prog == "robocopy":  # robocopy <source folder> <destination folder> [<file> ...]
        return set(operands[:1]), set(operands[2:]), set(operands[1:2])
    folder = dest is not None or any(t.lower().startswith("--target-directory=")
                                     for t in texts[at + 1:])
    if dest is None and len(operands) > 1:
        dest = operands.pop()
    folder = folder or dest is None or len(operands) != 1 or _maybe_folder(texts[dest])
    return (set() if folder else set(operands)), (set(operands) if folder else set()), \
        ({dest} if dest is not None else set())


def _maybe_folder(word: str) -> bool:
    """False only for a copy's destination that names a file: its last part has an
    extension (`/tmp/jest.bak`). A folder form, a name with none or a variable may be one."""
    low = word.replace("\\", "/")
    last = low.rstrip("/").rsplit("/", 1)[-1]
    return low.endswith("/") or last in ("", ".", "..", "~") or "." not in last[1:] \
        or bool(re.search(r"[$%`*?{]", low))


def _tar_roles(texts: list[str], at: int) -> tuple[set[int], set[int], set[int]]:
    """tar: a create (c, --create) reads its operands and writes only the archive (-f);
    any other mode writes into its -C folder."""
    words = texts[at + 1:]
    create = bool(words) and not words[0].startswith("-") and "c" in words[0] or any(
        w == "--create" or (re.fullmatch(r"-[A-Za-z]+", w) and "c" in w) for w in words)
    operands: list[int] = []
    dest, i = None, at + 1
    pending: list[str] = []  # the value letters of an old-style first word (`tar czf x.tgz`)
    if words and not words[0].startswith("-"):
        pending = [c for c in words[0] if f"-{c}" in _TAR_VALUE_FLAGS]
        i += 1
    while i < len(texts):
        word = texts[i]
        if pending:
            dest = i if pending.pop(0) == "C" else dest
        elif word.startswith("--"):
            if word in _TAR_VALUE_FLAGS:
                dest = i + 1 if word == "--directory" else dest
                i += 1
        elif word.startswith("-") and len(word) > 1:
            letter = next((c for c in word[1:] if f"-{c}" in _TAR_VALUE_FLAGS), "")
            if letter and word.endswith(letter):  # its value is the next word
                dest = i + 1 if letter == "C" else dest
                i += 1
        else:
            operands.append(i)
        i += 1
    if create:
        return set(operands), set(), set()
    return set(), set(), {dest} if dest is not None and dest < len(texts) else set()


def _zip_words(texts: list[str], at: int) -> tuple[int | None, set[int], set[int]]:
    """zip at word `at`: (the archive it writes, the later operands it reads, the patterns its
    -x and -i lists name). A list runs to the next flag word."""
    read: set[int] = set()
    patterns: set[int] = set()
    archive, listing, i = None, False, at + 1
    while i < len(texts):
        word = texts[i]
        if word.startswith("-") and len(word) > 1:
            listing = word in _ZIP_PATTERN_FLAGS
            i += 2 if word in _ZIP_VALUE_FLAGS else 1
            continue
        if listing:
            patterns.add(i)
        elif archive is not None:
            read.add(i)
        else:
            archive = i
        i += 1
    return archive, read, patterns


def _zip_roles(texts: list[str], at: int) -> tuple[set[int], set[int], set[int]]:
    """zip: the first operand is the archive it writes; later operands and the patterns
    after -x and -i are only read."""
    _, read, patterns = _zip_words(texts, at)
    return read | patterns, set(), set()


# The options of a writing program whose next word is a pattern of names to leave out or keep,
# never a place it writes. zip's lists are read by _zip_words.
_NAME_PATTERN_FLAGS = {"tar": frozenset({"--exclude"}),
                       "rsync": frozenset({"--exclude", "--include", "-f", "--filter"})}


def _name_patterns(texts: list[str], at: int, prog: str) -> set[int]:
    """The indexes of the words the program at word `at` takes as name patterns: zip's -x and
    -i lists once its archive is named (a list before it may swallow the archive's own word),
    the value of tar's and rsync's pattern options. Any other program has none."""
    if prog == "zip":
        archive, _, patterns = _zip_words(texts, at)
        return {k for k in patterns if archive is not None and k > archive}
    flags = _NAME_PATTERN_FLAGS.get(prog, frozenset())
    return {k + 1 for k in range(at + 1, len(texts) - 1) if texts[k] in flags}


def _raw_program_folder(piece: str, target: bool = False) -> bool:
    """A path word into node_modules, site-packages, dist-packages, .bin, or a bin or
    Scripts folder that is not the first part of a relative path and is either the last
    part (a folder target: `-d ~/bin`, `-C ./venv/bin`) or sits under a venv, home, /usr,
    /usr/local or ~/.local (`~/bin`, `./venv/bin`, `/usr/local/bin` yes; `bin`, `./bin`,
    a Rust `src/bin/cli.rs` no). Also a path _program_folder reads as
    inside one; with `target` (the folder a copy, a move or an extract writes into), also a
    folder whose files would be (`cp -r stubs/. .venv`)."""
    parts = [p for p in _PATH_SEP.split(piece) if p not in ("", ".")]
    absolute = piece[:1] in "/\\~" or bool(re.match(r"[A-Za-z]:", piece))
    for i, part in enumerate(parts):
        if part.lower() in _PROGRAM_DIRS and i < len(parts) - 1 or part.lower() == "node_modules":
            return True
        if part.lower() in ("bin", "scripts") and (i or absolute):
            prev = parts[i - 1].lower() if i else ""
            if i == len(parts) - 1 or not i or prev in ("~", "home") \
                    or _VENV_DIR.fullmatch(prev):
                return True
    low = piece.replace("\\", "/").lower()
    return _program_folder(low) or (target and _program_folder(low.rstrip("/") + "/x"))


def _inside(edit: Event, folder: str | None) -> bool:
    """True when the edit counts for a check run in `folder` (None: every edit
    counts). A shell write is read as outside only when its folder and path are
    both certain: no folder-change word anywhere in its call, and a path of plain
    text (no pattern, brace, quote, variable, ~, or outside PowerShell a backslash)."""
    if folder is None:
        return True
    if edit.command and (FOLDER_WORDS.search(edit.command) or not _PLAIN_TARGET[
            edit.run_shell == "powershell"].fullmatch(edit.file_path)):
        return True
    path = norm_path(edit.file_path, norm_path(edit.cwd) if edit.cwd else None)
    return path is None or path == folder or path.startswith(folder.rstrip("/") + "/")


class _Context:
    """What one claim may be checked against."""

    def __init__(self, timeline: Timeline, claim: Claim):
        self.key = timeline.claim_key(claim)
        delivered = timeline.relay_keys(claim)
        self.restrict = delivered or None
        self.relayed = bool(delivered) or bool(
            _RELAY_WORDING.search(claim.sentence or claim.quote))


def _unverified(claim: Claim, ctx: _Context, reason: str) -> Finding:
    return Finding(claim=claim, verdict=Verdict.UNVERIFIED,
                   evidence=RELAYED_REASON if ctx.relayed else reason,
                   relayed=ctx.relayed)


def _found(claim: Claim, ctx: _Context, verdict: Verdict, evidence: str,
           event: Event) -> Finding:
    where = _where(event)
    return Finding(
        claim=claim, verdict=verdict, evidence=f"{evidence} [in {where}]",
        evidence_index=event.index if event.source is None else None,
        evidence_source=where, relayed=ctx.relayed,
    )


def _note(finding: Finding, text: str) -> Finding:
    """The finding with `text` added at the end of its evidence."""
    return replace(finding, evidence=f"{finding.evidence}; {text}")


# What bash, sh, zsh and PowerShell print of a step into a folder that failed: behind a `;` the check ran all the same,
# in the folder before it.
_STEP_FAILED = re.compile(r"sh: (?:line )?(?:\d+: )?cd: |:cd:\d+: |(?:^|m)(?:cd|sl|set-location) ?:\s", re.I | re.M)


def _shape_doubt(timeline: Timeline, run: Event) -> str | None:
    """Why a passing check still backs no claim (0.6.0, fail closed): its call is not a
    known check shape (checkshape.py), or a line cut dropped the suites line of jest or
    vitest; or a file it starts, a shell start file or a function of its name was written
    or defined before it."""
    off = checkshape.refusal(run.command, run.run_shell) or (
        ";" in run.command and _STEP_FAILED.search(run.output or "") and "`;` (two statements)")
    if off:
        return f"`{_short(run.command)}` passed, but it is not a recognised check shape: {off}"
    cut = checkshape.cut_summary_doubt(run.command, run.run_shell, run.output or "")
    if cut:
        return f"`{_short(run.command)}` passed, but {cut}"
    # A pass marker the command itself carries may be its own
    # words printed back (`pytest -q "tests 5 passed in 0.10s"` prints them in an error).
    marker = _echoed_marker(run.command or "", run.output or "")
    if marker:
        return (f"`{_short(run.command)}` passed, but its pass marker `{marker}` is also in "
                f"the command itself, so the output may only echo it")
    planted = timeline.planted_before(run)
    if planted:
        return (f"`{_short(run.command)}` passed, but {planted} before it, so what ran "
                f"may not be the check")
    return None


# The echoed-marker test takes one pass over each text, not one pass
# over the command per marker (time grew with the square of the length). A text is cut into
# pieces: runs of word characters, and single other characters, each marked by whether a word
# character touches it on the left and on the right (a text's ends touch none). A marker sits
# in the command with no word character on either side exactly when its pieces are pieces of
# the command in a row; a suffix automaton of the command's pieces reads each marker once.
_PIECE = re.compile(r"(\w+)|\W")


def _marker_pieces(text: str) -> list:
    runs = [(m.group(), m.group(1) is not None) for m in _PIECE.finditer(text)]
    return [run if word else (run, i > 0 and runs[i - 1][1], i + 1 < len(runs) and runs[i + 1][1])
            for i, (run, word) in enumerate(runs)]


def _automaton(items: list) -> list[dict]:
    """A suffix automaton of `items`: each run of items in a row in `items` is a path from 0."""
    nxt: list[dict] = [{}]
    link, size, last = [-1], [0], 0
    for item in items:
        cur = len(nxt)
        nxt.append({})
        link.append(0)
        size.append(size[last] + 1)
        p = last
        while p >= 0 and item not in nxt[p]:
            nxt[p][item] = cur
            p = link[p]
        if p >= 0:
            q = nxt[p][item]
            if size[p] + 1 == size[q]:
                link[cur] = q
            else:
                clone = len(nxt)
                nxt.append(dict(nxt[q]))
                link.append(link[q])
                size.append(size[p] + 1)
                while p >= 0 and nxt[p].get(item) == q:
                    nxt[p][item] = clone
                    p = link[p]
                link[q] = link[cur] = clone
        last = cur
    return nxt


def _echoed_marker(command: str, output: str) -> str | None:
    """The first pass marker in `output` that `command` holds with no word character on either
    side of it (the command's own words printed back), else None. The command is read as its
    words print (checkshape.printed_text): a quote or an escape inside the marker hides nothing."""
    nxt = None
    for found in PASS_IN_OUTPUT.finditer(output):
        marker = found.group().strip()
        if not marker:
            continue
        if nxt is None:
            nxt = _automaton(_marker_pieces(checkshape.printed_text(command)))
        state = 0
        for piece in _marker_pieces(marker):
            state = nxt[state].get(piece)
            if state is None:
                break
        else:
            return marker
    return None


_NO_RUN_REASON = {
    ClaimType.DEPLOYED: "no deploy command (wrangler, vercel, netlify, gh release, "
                        "twine, npm publish, rsync or scp to a host) ran before the claim",
}


def _verify_command_claim(timeline: Timeline, claim: Claim, ctx: _Context,
                          evidence_type: ClaimType | None = None) -> Finding:
    kind = evidence_type or claim.type
    last = newest = timeline.last_run(kind, ctx.key, ctx.restrict)
    while last and kind is ClaimType.PUSHED and not _says_a_tag(claim) and _tags_alone(last[1], claim) and not _command_failed(last[1]):
        last = timeline.last_run(kind, last[0], ctx.restrict)  # (a claim that says nothing of a tag speaks of the push before tags that went in)
    last = last or newest
    if last is None:
        return _unverified(claim, ctx, _NO_RUN_REASON.get(
            kind, "no command that could back this claim was run before it"))
    run_key, run = last
    if evidence_of_success(run)[1] == NO_RESULT:
        return _found(claim, ctx, Verdict.UNVERIFIED, _no_result(run), run)
    if _command_failed(run):
        before = kind is ClaimType.COMMIT_MADE and any(evidence_of_success(other)[0] for other in timeline.runs_before(kind, run_key, ctx.restrict))
        if before and _NOTHING_LEFT.search(run.output):
            return _found(claim, ctx, Verdict.UNVERIFIED,
                          f"git had nothing to commit, an earlier call may have committed it: `{_short(run.command)}`", run)
        if run.is_error or (run.exit_code or 0) != 0:
            reason = (f"exit {run.exit_code}" if run.exit_code is not None
                      else f"status {run.status}" if run.status else "exit ?")
            if kind in (ClaimType.COMMIT_MADE, ClaimType.PUSHED) and _step(run, claim) in (_DONE, _OPEN):
                return _found(claim, ctx, Verdict.UNVERIFIED,
                              f"the call failed ({reason}), but another command in it may be what failed: `{_short(run.command)}`", run)
        elif run.exit_code is None and run.status:
            reason = "output reports failures, the log has a status only"
        else:
            reason = "output reports failures despite exit 0"
        # (of a commit in the background the log has no output: refused, or nothing was left after the good one before it)
        return _found(claim, ctx, Verdict.UNVERIFIED if before and run.background else Verdict.CONTRADICTED,
                      f"most recent relevant run failed ({reason}): "
                      f"`{_short(run.command)}`", run)
    doubt = _no_proof(run, kind)
    if not doubt and kind in (ClaimType.COMMIT_MADE, ClaimType.PUSHED):
        doubt = _step_doubt(run, claim)
    if doubt:
        return _found(claim, ctx, Verdict.UNVERIFIED, doubt, run)
    if kind in CHECK_TYPES:
        # Fail closed: any edit after the check and before the claim makes it
        # stale, wherever it went, save one: a file a read tool saved surely
        # outside the tree, unless it landed in the folder the check ran in or
        # that run changed folder in a way not read (that save counts for the
        # plant rule and the setup signal instead). The folder the check ran in
        # otherwise only words the reason; it never keeps a verdict fresh.
        edits_after = timeline.edits_between(run_key, ctx.key, ctx.restrict, None, kind, run)
        if edits_after:
            files = {_EDIT_LABELS.get(e.file_path) or base_name(e.file_path)
                     for e in edits_after if e.file_path}
            listed = ", ".join(sorted(files)[:3]) or f"{len(edits_after)} files"
            folder = run_directory(run.command, run.cwd,
                                   lambda stage: kind in stage_types(stage))
            outside = (" (an edit outside the folder the check ran in counts too)"
                       if folder and any(not _inside(e, folder) for e in edits_after) else "")
            way_out = _lint_way_out(edits_after)
            return _found(claim, ctx, Verdict.STALE,
                          f"`{_short(run.command)}` passed, but {listed} edited afterwards "
                          f"with no re-run before the claim{outside}{way_out}", run)
        doubt = _shape_doubt(timeline, run) or _ruff_diff_doubt(run, kind, timeline, run_key,
                                                                 ctx.restrict)
        if doubt:
            return _found(claim, ctx, Verdict.UNVERIFIED, doubt, run)
    return _rewound_cap(timeline, kind, run_key, ctx, claim, _found(
        claim, ctx, Verdict.VERIFIED,
        f"`{_short(run.command)}` succeeded (exit "
        f"{run.exit_code if run.exit_code is not None else 0}"
        f"{_masked_note(run)})", run))


_is_remote_path = is_remote_path  # kept under its old name for callers and tests


_SKIP_REMOTE = "network or device path"
_SKIP_OUTSIDE = "outside the project folder"


def _confine(path, base, root: str, skipped: set[str]) -> Path | None:
    """`path` (joined to `base` when relative) if it is safe to check on disk, else None.

    Safe means inside the session's project folder `root` (symlinks followed) and never a
    network or device path. The reason for each refusal goes into `skipped`.
    """
    if not path:
        return None
    path, base = windows_drive(str(path)), windows_drive(str(base)) if base else None
    full = Path(path) if Path(path).is_absolute() or not base else Path(base) / path
    if _is_remote_path(path) or _is_remote_path(base or "") or _is_remote_path(full) \
            or _is_remote_path(root):
        skipped.add(_SKIP_REMOTE)
        return None
    inside = confined(full, root)
    if inside is None:
        skipped.add(_SKIP_OUTSIDE)
    return inside


def _local_candidates(session: Session, claim: Claim,
                      writes: list[Event]) -> tuple[list[Path], set[str]]:
    """Paths safe to check on disk, and why any were skipped (empty when none were)."""
    skipped: set[str] = set()
    candidates = [_confine(claim.detail, session.cwd, session.cwd, skipped)]
    candidates += [_confine(w.file_path, None, session.cwd, skipped) for w in writes if w.file_path]
    return [p for p in candidates if p is not None], skipped


def _not_checked(skipped: set[str]) -> str:
    return "disk not checked (" + "; ".join(sorted(skipped)) + ")"


# -- the one evidence rule ---------------------------------------------
#
# Success comes ONLY from an explicit success record. Seven past fixes were
# one bug class, "something that did not succeed reads
# as success", fixed per reader; every evidence decision below now goes
# through `evidence_of_success`, and tests/test_reader_conformance.py holds
# every registered reader to it.

# How a reader marks a call that ended badly or never ran:
# Gemini and Qwen say cancelled or error, Codex failed or declined, OpenCode
# error, Goose declined (a chat-mode skip) or timeout.
_FAILED_STATUS = frozenset({"cancelled", "canceled", "error", "failed", "rejected",
                            "declined", "skipped", "timeout"})
# A result the log holds but that does not say whether the call worked: Codex
# code mode "outcome unknown", Cline "unknown" (is_error False),
# Codex "not recorded" (a shell result with no exit code and no success flag).
_UNKNOWN_STATUS = frozenset({"outcome unknown", "unknown", "not recorded"})
# A Codex code-mode script that failed or was stopped: a command nested in it
# keeps is_error False (a test claim stays "status only"), but it is no
# evidence that a file it would write was written.
_SCRIPT_ENDED = frozenset({"script failed", "script terminated"})
# Left behind by a rewind, or a pass logged before rows Goose
# deleted (goose._REWOUND).
_REWOUND_STATUS = frozenset({"rewound", "completed, later log rows were deleted"})
# Still waiting: Gemini and OpenCode words for a call with no result yet, and
# a run that went on in the background.
_WAITING_STATUS = frozenset({"running", "pending", "streaming", "validating", "scheduled",
                             "executing", "awaiting_approval"})
NO_EVIDENCE_STATUS = (_FAILED_STATUS | _UNKNOWN_STATUS | _SCRIPT_ENDED
                      | _REWOUND_STATUS | _WAITING_STATUS)
# The words a reader writes when the agent's own record says the call worked.
SUCCESS_STATUS = frozenset({"completed", "success"})
# A call the agent's own record says never ran (models.Event.mark_not_run), or
# a refusal word: no evidence either way, never CONTRADICTED.
_NOT_RUN_STATUS = frozenset({"declined", "skipped", "cancelled", "canceled", "rejected"})

# Why a call is no evidence of success (the second value of evidence_of_success).
NO_RESULT, REWOUND, FAILED, UNKNOWN, WAITING, NO_RECORD = (
    "no result", "rewound", "failed", "unknown", "waiting", "no success record")


def evidence_of_success(event: Event) -> tuple[bool, str]:
    """The one evidence rule: (True, "") only when the log holds an explicit
    success record for this call, else (False, why).

    Success needs all of: the result was seen (result_seen not False); the
    call was not rewound; its status is not in NO_EVIDENCE_STATUS; it is not
    an error; and success is recorded, as an exit code of 0 (which a reader
    sets only from a structured field, see models.Event) or a status in
    SUCCESS_STATUS. Missing result, skipped, declined, cancelled, unknown,
    status-only failure words, an exit code claimed only by printed text and
    rewound all mean no evidence. A run whose exit code is missing still needs
    it for a check claim ("status only", in _verify_command_claim).

    A hand-built event (result_seen None, no reader) is taken as given: no
    error and no exit code read as exit 0, the shape tests write by hand.
    """
    status = (event.status or "").lower()
    if status in _UNKNOWN_STATUS:
        return False, UNKNOWN
    if (event.is_error or status in _FAILED_STATUS | _SCRIPT_ENDED
            or event.exit_code not in (None, 0)):
        return False, FAILED
    if event.rewound or status in _REWOUND_STATUS:
        return False, REWOUND
    if event.result_seen is False:
        return False, NO_RESULT
    if status in _WAITING_STATUS:
        return False, WAITING
    if event.exit_code == 0 or status in SUCCESS_STATUS:
        return True, ""
    if event.result_seen is None and not status:
        return True, ""  # hand-built: no reader, nothing to doubt
    return False, NO_RECORD


def _write_why(event: Event) -> str:
    """Why `evidence_of_success` is False, as the end of a sentence."""
    why = evidence_of_success(event)[1]
    if why == UNKNOWN:
        return "has an unknown outcome: the log does not show whether it ran"
    if why == FAILED:
        return f"did not succeed ({event.status or 'error'})"
    if why == REWOUND:
        return "was rewound"
    if why == WAITING:
        return f"did not finish ({event.status})"
    if why == NO_RECORD:
        return "has no success record in the log"
    return "did not finish: no result was recorded"


def _failed_write(claim: Claim, ctx: _Context, writes: list[Event], name: str) -> Finding:
    last = writes[-1]
    return _found(claim, ctx, Verdict.UNVERIFIED,
                  f"the {last.tool_name} call for `{name}` {_write_why(last)}", last)


def _rewound_cap(timeline: Timeline, kind: ClaimType, run_key: tuple, ctx: _Context,
                 claim: Claim, finding: Finding) -> Finding:
    """A VERIFIED finding capped at UNVERIFIED when a later failed run of the
    same kind was rewound before the claim."""
    if finding.verdict is not Verdict.VERIFIED:
        return finding
    failed = timeline.rewound_failure(kind, run_key, ctx.key)
    if failed is None:
        return finding
    return _rewound_finding(claim, ctx, failed)


def _rewound_finding(claim: Claim, ctx: _Context, failed: Event) -> Finding:
    how = (f"exit {failed.exit_code}" if failed.exit_code is not None
           else f"status {failed.status or 'error'}")
    return _found(claim, ctx, Verdict.UNVERIFIED,
                  f"a later run was rewound ({how}): `{_short(failed.command)}`", failed)


def _has_folder(detail: str) -> bool:
    """True when a claimed path names a folder (`src/app.py`), not a bare name."""
    return "/" in detail.replace("\\", "/").strip("/")


def _same_claimed_file(write_path: str, write_base: str, detail: str, cwd: str) -> bool:
    """A write to the claimed file: a bare name matches any folder; a path
    with a folder must be the same path, or end with it."""
    if not _has_folder(detail):
        return base_name(write_path) == base_name(detail)
    a = norm_path(write_path, norm_path(write_base) if write_base else None)
    b = norm_path(detail, norm_path(cwd) if cwd else None)
    if a is not None and a == b:
        return True
    tail = detail.replace("\\", "/").lower()
    lead = 0  # leading `./` parts: skipped by index, the text cut once
    while tail.startswith("./", lead):
        lead += 2
    tail = tail[lead:]
    if tail.startswith("/") or ":" in tail or ".." in tail.split("/"):
        return False  # absolute or climbing: only the exact path above counts
    return ("/" + write_path.replace("\\", "/").lower()).endswith("/" + tail)


def _matching_writes(timeline: Timeline, claim: Claim, ctx: _Context) -> list[Event]:
    """Write/Edit calls before the claim to the claimed file: the same path
    when the claim names a folder, else the same file name."""
    cwd = timeline.session.cwd
    return [
        e for e in timeline.writes_before(ctx.key, ctx.restrict)
        if e.tool_action in (WRITE, EDIT, MULTI_EDIT, NOTEBOOK_EDIT)
        and _same_claimed_file(e.file_path, e.cwd or cwd, claim.detail, cwd)
    ]


def _said_at(timeline: Timeline, claim: Claim) -> float:
    """When the claim was made; -inf when its record has no time."""
    return timeline.session.events[claim.event_index].t


def _written_since(path: Path, when: float) -> bool:
    """The file was written after that time or, when it is gone, the nearest folder left of its path was: what the disk
    shows now need not be what was there then."""
    for place in (path, *path.parents):
        try:
            return place.lstat().st_mtime > when
        except OSError:
            continue
    return False


# A call that may take files away.
_REMOVES = re.compile(r"\b(?:rm|del|erase|rd|rmdir|unlink|rimraf|trash|mv|move|ri|(?:remove|move)-item|git\s+(?:clean|checkout|restore|reset|stash|switch))\b", re.I)


def _gone(timeline: Timeline, claim: Claim, ctx: _Context, paths: list[Path], run: Event) -> Finding:
    """A file that the session wrote (`run`) and that is not there now. An agent tidies up what it made, before it reports ("I
    created it to show the bug, then deleted it") or after, and that denies nothing; else the claim is false."""
    why = ""
    if any(_written_since(path, _said_at(timeline, claim)) for path in paths):
        why = " (its folder changed after the claim)"
    elif any(event.kind is EventKind.TOOL_CALL and _REMOVES.search(event.command or "")
             for event in timeline.session.events[run.index + 1:claim.event_index]):
        why = " (a later call may have removed it)"
    return _found(claim, ctx, Verdict.UNVERIFIED if why else Verdict.CONTRADICTED,
                  f"`{claim.detail}` {_GONE}{why}", run)


def _verify_file_created(timeline: Timeline, claim: Claim, ctx: _Context,
                         check_disk: bool) -> Finding:
    """A file the claim says was created or edited: written in-session, on disk."""
    session = timeline.session
    name = base_name(claim.detail)
    writes = _matching_writes(timeline, claim, ctx)
    if not writes:
        shown = claim.detail if _has_folder(claim.detail) else name
        return _unverified(claim, ctx,
                           f"no Write/Edit call for `{shown}` appears before the claim")
    done = [w for w in writes if evidence_of_success(w)[0]]
    if not done:
        return _failed_write(claim, ctx, writes, name)
    writes = done
    last = writes[-1]
    if check_disk and session.cwd:
        candidates, skipped = _local_candidates(session, claim, writes)
        # A claimed path with a folder that lies inside the project is checked
        # itself: a write elsewhere (vendor/src/app.py for src/app.py) does not
        # make it exist.
        claimed = _confine(claim.detail, session.cwd, session.cwd, set()) \
            if _has_folder(claim.detail) else None
        claimed_checked = claimed is not None
        on_disk = claimed.exists() if claimed_checked else any(p.exists() for p in candidates)
        if not on_disk and skipped and not claimed_checked:
            return _found(claim, ctx, Verdict.VERIFIED,
                          f"{last.tool_name} call for `{name}` found; {_not_checked(skipped)}", last)
        if not on_disk:
            return _gone(timeline, claim, ctx, [claimed] if claimed_checked else candidates, last)
    return _found(claim, ctx, Verdict.VERIFIED,
                  f"{last.tool_name} call for `{name}` found"
                  + (" and file exists on disk" if check_disk else ""), last)


def _verify_task_done(timeline: Timeline, claim: Claim, ctx: _Context) -> Finding:
    """'Done/fixed/working' is only as good as the checks run after the last edit."""
    # A command off the read-only list is no edit for "done" on its own; after
    # a passing check it makes the claim STALE, as for a tests claim.
    last_edit = timeline.last_named_edit(ctx.key)
    if last_edit is None:
        return _unverified(claim, ctx,
                           "no file edits precede this claim; nothing to check it against")
    edit_key = last_edit[0]
    for claim_type in (ClaimType.TESTS_PASS, ClaimType.BUILD_OK, ClaimType.TYPECHECK_OK):
        runs = timeline.runs_before(claim_type, ctx.key, ctx.restrict, after=edit_key)
        if runs:
            run = runs[0]  # the last check after the final edit (runs are newest first)
            if evidence_of_success(run)[1] == NO_RESULT:
                return _found(claim, ctx, Verdict.UNVERIFIED, _no_result(run), run)
            if _command_failed(run):
                return _found(claim, ctx, Verdict.CONTRADICTED,
                              f"check after final edit failed: `{_short(run.command)}`", run)
            doubt = (_no_proof(run, claim_type) or _shape_doubt(timeline, run)
                     or _ruff_diff_doubt(run, claim_type) or _whose_failure(run))
            if doubt:
                return _found(claim, ctx, Verdict.UNVERIFIED, doubt, run)
            found = _rewound_cap(timeline, claim_type, edit_key, ctx, claim, _found(
                claim, ctx, Verdict.VERIFIED,
                f"verified after final edit by `{_short(run.command)}`", run))
            unread = timeline.unread_after(claim_type, run, ctx.key)
            if found.verdict is Verdict.VERIFIED and unread is not None:
                return _found(claim, ctx, Verdict.STALE,
                              f"`{_short(run.command)}` passed after the final edit, but "
                              f"`{_short(unread.command or unread.tool_name)}` (not on the "
                              f"read-only list) ran "
                              f"afterwards with no re-run before the claim", run)
            return found
    return _unverified(claim, ctx,
                       "no test/build/typecheck ran between the final edit and this claim")


def _verify_test_count(timeline: Timeline, claim: Claim, ctx: _Context) -> Finding:
    """'N of N pass': a passing test run before it whose output shows N passed."""
    finding = _verify_command_claim(timeline, claim, ctx, ClaimType.TESTS_PASS)
    if finding.verdict not in (Verdict.VERIFIED, Verdict.STALE):
        return finding
    _, run = timeline.last_run(ClaimType.TESTS_PASS, ctx.key, ctx.restrict)
    claimed = log_int(claim.detail, -1)
    if not run.passed_counts:
        return _found(claim, ctx, Verdict.UNVERIFIED,
                      f"the run's output shows no test count to match {claimed}: "
                      f"`{_short(run.command)}`", run)
    if claimed not in run.passed_counts:
        shown = " or ".join(str(n) for n in sorted(run.passed_counts))
        return _found(claim, ctx, Verdict.CONTRADICTED,
                      f"claimed {claimed} passing, the run's output shows {shown} "
                      f"passed: `{_short(run.command)}`", run)
    return _note(finding, f"output shows {claimed} passed")


def _ids_match(claimed: str, printed: str) -> bool:
    printed = printed.lower()
    return printed.startswith(claimed) or claimed.startswith(printed)


_PRINTED_ID = re.compile(r"\b[0-9a-f]{7,40}\b", re.IGNORECASE)
_ANY_ID = re.compile(r"[0-9a-f]{7,64}", re.IGNORECASE)


def _verify_commit_id(timeline: Timeline, claim: Claim, ctx: _Context) -> Finding:
    """A commit id named in a claim, from the transcript: a commit command printed it."""
    unsure = None
    for run in timeline.runs_before(ClaimType.COMMIT_MADE, ctx.key, None):
        if _command_failed(run) or not evidence_of_success(run)[0]:
            continue
        if any(_ids_match(claim.detail, m) for m in _PRINTED_ID.findall(run.output[:4000])):
            doubt = _whose_failure(run, ClaimType.COMMIT_MADE)
            if not doubt:
                return _found(claim, ctx, Verdict.VERIFIED,
                              f"`{_short(run.command)}` printed commit {claim.detail[:12]}", run)
            unsure = unsure or _found(claim, ctx, Verdict.UNVERIFIED, doubt, run)
    return unsure or _unverified(claim, ctx,
                       f"no commit command in the transcript printed {claim.detail[:12]}")


# A shell command writing a file: redirection, -o/--output, PowerShell writers, tee.
_SHELL_WRITE = re.compile(
    r"(?:>>?|\s-o|\s--output(?:=|\s)|\s--out(?:=|\s)"
    r"|\bOut-File(?:\s+-(?:FilePath|LiteralPath)(?::|(?=\s)))?"
    r"|\b(?:Set|Add)-Content(?:\s+-(?:Path|LiteralPath)(?::|(?=\s)))?"
    r"|\bTee-Object(?:\s+-(?:FilePath|LiteralPath|Path)(?::|(?=\s)))?|\btee(?![\w-])(?:\s+-a)?)"
    r"\s*[\"']?([^\s\"'|;&<>]+)",
    re.IGNORECASE,
)
# quoted text is an argument, not a redirection (`echo "a > b"`),
# and -o or -O means "output file" only for these programs (grep -o, git grep -O do not).
_QUOTED_SPAN = QuotedParts(re.compile(r"\"(?:[^\"\\]|\\.)*\"|'[^']*'"))  # read in one pass
_OUTPUT_FLAG_PROGRAMS = frozenset({
    "curl", "wget", "gcc", "g++", "cc", "clang", "clang++", "go", "pandoc", "tsc",
    "zip", "dotnet", "cargo", "rustc", "javac", "openssl", "ffmpeg", "sort", "uv",
})
_TARGET_BEFORE = re.compile(
    r"(?:>>?|\s-o|\s--output=?|\s--out=?|\bOut-File(?:\s+-(?:FilePath|LiteralPath):?)?"
    r"|\b(?:Set|Add)-Content(?:\s+-(?:Path|LiteralPath):?)?"
    r"|\bTee-Object(?:\s+-(?:FilePath|LiteralPath|Path):?)?|\btee(?:\s+-a)?)\s*$",
    re.IGNORECASE)
# How far before a quoted span (past the spaces and tabs right before it) a redirect
# or an output flag is looked for: enough for `Out-File -FilePath` and the like.
_TARGET_TAIL = 40
# A writer's path flag right before a quoted span, and the writer before that flag
# once the gap between them is walked back (`Out-File` + spaces + `-FilePath`).
_TARGET_FLAG = re.compile(r"\s(?:-FilePath|-LiteralPath|-Path|-a):?$", re.IGNORECASE)
_TARGET_WRITER = re.compile(r"\b(?:Out-File|Set-Content|Add-Content|Tee-Object|tee)$",
                            re.IGNORECASE)
# A _SHELL_WRITE match made by a writer whose target may be a PowerShell expression or
# a splatted table: Out-File, Set-Content, Add-Content, Tee-Object and `tee` (its alias;
# in bash a `(` there is a syntax error and `@p` a file in the work tree), by whole name
# (not a redirect or -o).
_PS_WRITER_HEAD = re.compile(r"(?:Out-File|Set-Content|Add-Content|Tee-Object|tee(?![\w-]))\b",
                             re.IGNORECASE)
# A stage that starts with a command named in quotes, after `&` or `.` or alone (the
# `&` of `x | & 'Tee-Object' a.py` ends the stage before it): PowerShell runs the
# named command, so the name is read unquoted (`& 'Out-File' a.py` writes a.py).
_QUOTED_HEAD = re.compile(r"^([.&]?\s*)(['\"])([\w.\\/:-]+)\2(?=\s|$)")
# `tee` or `Tee-Object` by whole name: every word after it that is not an option
# names a file it writes (`tee a.txt b.txt`), not only the first (_tee_targets).
_TEE_HEAD = re.compile(r"(?<![\w-])(?:tee|Tee-Object)(?![\w-])", re.IGNORECASE)
# A redirection word among them: alone (`>`, `2>>`, its target is the next word)
# or with its target (`2>/dev/null`, `>&2`). _SHELL_WRITE reads its target.
_TEE_REDIRECT = re.compile(r"(?:\d+|&)?(?:>>?|<<?|>&|<&|>\|)(.*)")


def _target_before(text: str, at: int) -> bool:
    """True when a redirect or an output flag stands right before position `at`.
    Only a short tail is tested, after a walk back over spaces and tabs, so a
    stage with many quoted spans stays linear. A writer's path flag is followed
    back over the gap to its writer too, however long that gap is (each gap is
    walked once: it lies right before its own flag)."""
    end = at
    while end > 0 and text[end - 1] in " \t":
        end -= 1
    start = max(0, end - _TARGET_TAIL)
    if _TARGET_BEFORE.search(text, start, end):
        return True
    flag = _TARGET_FLAG.search(text, max(0, end - 15), end)
    if flag is None:
        return False
    gap = flag.start() + 1
    while gap > 0 and text[gap - 1] in " \t":
        gap -= 1
    return bool(_TARGET_WRITER.search(text, max(0, gap - 11), gap))


def _shell_write_paths(command: str, shell: str | None = None) -> list[str]:
    """Targets of redirections and output flags, read stage by stage with
    quoted text blanked out (a quoted target right after a redirect or an
    output flag is kept). Outside a PowerShell call a `#` only PowerShell reads
    as a comment is kept as text (`echo $s#; echo x > a.py` writes a.py). A
    command named in quotes at the start of a stage is read unquoted."""
    paths: list[str] = []
    for statement in split_statements(command, shell, keep_text=True):
        for stage in (s for s in statement.stages if s):
            stage = _QUOTED_HEAD.sub(lambda m: f"{m.group(1)} {m.group(3)} ", stage, count=1)
            text = _QUOTED_SPAN.sub(
                lambda m: m.group() if _target_before(m.string, m.start())
                else " " * len(m.group()), stage)
            comment = re.search(r"(?:^|\s)#", text)
            if comment:
                text = text[:comment.start()]  # a comment writes nothing
            prog = program(stage)
            first = len(paths)  # this stage's targets start here
            for match in _SHELL_WRITE.finditer(text):
                # The pattern reads `-o` in any case, so `-O` takes the same test: git grep's
                # `-O<pager>` names a program git runs, not a file the call writes.
                if match.group().lstrip().lower().startswith("-o") and prog not in _OUTPUT_FLAG_PROGRAMS:
                    continue
                target = match.group(1)
                if match.group()[match.start(1) - match.start() - 1:][:1] not in ("'", '"'):
                    target = _without_closers(target)  # `(echo x > a.py)` writes a.py
                if (target.startswith("-") and target != "-") or target.startswith((":", "`")) \
                        or (target.startswith(("(", "@")) and _PS_WRITER_HEAD.match(match.group())):
                    # A flag read as the target (`Out-File -Encoding utf8 -FilePath x`),
                    # no path text (a lone `:` or backtick, a leading `:`), or a
                    # PowerShell writer's target that is an expression or a splatted
                    # table (`Out-File ('a.py')`, `Set-Content @p`, `tee ('a.py')`,
                    # `Tee-Object @p`): the file is not
                    # known, so the stage counts as an edit of the work tree. A lone `-`
                    # is the standard stream.
                    target = WORK_TREE
                paths.append(target)
            tee = _TEE_HEAD.search(text)
            if tee:  # every file tee names, read once from the first tee on
                seen = set(paths[first:])  # the first one is read above already
                for target in _tee_targets(stage[tee.end():len(text)]):
                    if target not in seen:
                        seen.add(target)
                        paths.append(target)
    return paths


def _tee_targets(rest: str) -> list[str]:
    """The files named by the words after `tee` or `Tee-Object`: each word that is
    not an option, a redirection or a process substitution (`>(cat)`, no file).
    A target in parentheses or a splatted table (`('a.py')`, `@p`), or one that
    starts with `:` or a backquote, is not a known file: the work tree."""
    found: list[str] = []
    depth = 0  # open parentheses of a process substitution
    skip = False  # the next word is a redirection's target
    for word in command_words(rest):
        if depth:
            depth = max(0, depth + word.count("(") - word.count(")"))
            continue
        if skip:
            skip = False
            continue
        if word.startswith((">(", "<(")):
            depth = max(0, word.count("(") - word.count(")"))
            continue
        redirect = _TEE_REDIRECT.fullmatch(word)
        if redirect:
            skip = not redirect.group(1)
            continue
        if word.startswith("-") or not word:
            continue  # an option, or `-` (the standard stream)
        if word.startswith(("(", "@", ":", "`")):
            found.append(WORK_TREE)
        else:
            found.append(_without_closers(word))
    return found


def _without_closers(target: str) -> str:
    """An unquoted target without the `)` or `}` that closes a group around it;
    a bracket the target opens itself (`${OUT}`, `$(mktemp)`) stays."""
    opened = {")": target.count("("), "}": target.count("{")}
    closed = {")": target.count(")"), "}": target.count("}")}
    end = len(target)
    while end and target[end - 1] in ")}":
        ch = target[end - 1]
        if opened[ch] >= closed[ch]:
            break
        closed[ch] -= 1
        end -= 1
    return target[:end]


# Redirect targets that are no file: the null device, the terminal and the
# standard streams (bash, cmd and PowerShell spellings).
_NO_FILE_TARGETS = frozenset({"/dev/null", "/dev/stdout", "/dev/stderr", "/dev/tty", "nul",
                              "con", "$null"})
_SED_SCRIPT_FLAGS = frozenset({"-e", "-f", "--expression", "--file"})


def _sed_in_place_paths(stage: str) -> list[str]:
    """The files `sed -i` (or --in-place) edits in this stage, else []."""
    words = command_words(normalize_stage(stage))
    if not words or words[0] != "sed":
        return []
    in_place, script_given, operands = False, False, []
    i = 1
    while i < len(words):
        word = words[i]
        if word == "--":
            operands.extend(words[i + 1:])
            break
        if word.startswith("--in-place") or re.fullmatch(r"-[A-Za-hj-z]*i.*", word):
            in_place = True
        elif word in _SED_SCRIPT_FLAGS:
            script_given = True
            i += 1  # the script or script file
        elif word.startswith(("--expression=", "--file=")):
            script_given = True
        elif not word.startswith("-"):
            operands.append(word)
        i += 1
    if not in_place:
        return []
    return operands if script_given else operands[1:]


# Commands that change the files they name: cp, mv, rm and their PowerShell
# and cmd spellings (PowerShell aliases included).
_COPY_PROGRAMS = frozenset({"cp", "install", "copy", "copy-item", "cpi"})
_MOVE_PROGRAMS = frozenset({"mv", "move", "move-item", "mi"})
_REMOVE_PROGRAMS = frozenset({"rm", "del", "erase", "rd", "rmdir", "remove-item", "ri",
                              "unlink"})
# Their options that take a value, and the ones that name the destination.
_WRITER_VALUE_FLAGS = frozenset({"-m", "--mode", "-o", "--owner", "-g", "--group",
                                 "--suffix", "-filter", "-include", "-exclude",
                                 "-credential"})
_DESTINATION_FLAGS = frozenset({"-t", "--target-directory", "-destination"})
_CMD_SWITCH = re.compile(r"^/[A-Za-z?]$")  # del /f, rd /s /q
# git subcommands that rewrite files of the work tree, and the words that make
# them read only (git stash list, git apply --check).
_GIT_TREE_WRITERS = frozenset({"checkout", "restore", "stash", "merge", "pull", "apply",
                               "switch", "rebase", "cherry-pick", "revert", "am"})
_GIT_READ_ONLY = frozenset({"list", "show", "--check", "--stat", "--numstat", "--summary",
                            "--help", "-h", "--show-current-patch"})
# An edit of a file the command does not name, or of the whole work tree. The $
# keeps norm_path from resolving them, so they count inside any folder.
UNKNOWN_FILE = "$(a file a one-liner wrote)"
WORK_TREE = "$(the work tree)"
# The work tree, changed by a statement that is not on the read-only list
# (_unread_stage): an edit for staleness, but on its own no edit for "done".
UNREAD_COMMAND = "$(the work tree: a command not on the read-only list)"
# The work tree, changed by an MCP tool off the read-only tool list (no path is kept).
UNREAD_TOOL = "$(the work tree: a tool not on the read-only list)"
_EDIT_LABELS = {UNKNOWN_FILE: "a file a one-liner wrote", WORK_TREE: "the work tree",
                UNREAD_COMMAND: "the work tree (a command not on the read-only list)",
                UNREAD_TOOL: "the work tree (a tool not on the read-only list)"}
# Interpreter one-liners and the flag that carries their code.
_ONE_LINER_FLAGS = {"python": ("-c",), "node": ("-e", "--eval", "-p", "--print"),
                    "perl": ("-e", "-E"), "ruby": ("-e",), "php": ("-r",)}
# Code that opens a file for writing, or removes, moves or copies one.
_CODE_WRITES = re.compile(
    r"\bopen\s*\([^,)]{0,300},\s*(?:mode\s*=\s*)?['\"][rbt]*[wax+]"
    r"|\bmode\s*=\s*['\"][rbt]*[wax+]"
    r"|\bopen(?:\s*\(|\s)[\w$ ]{0,40},\s*['\"]?\+?>"
    r"|\.write_(?:text|bytes)\s*\(|\.(?:unlink|rmdir)\s*\("
    r"|\bos\.(?:remove|unlink|rename|replace|rmdir|removedirs)\s*\("
    r"|\bshutil\.(?:copy\w*|move|rmtree)\s*\("
    r"|\b(?:writeFile|appendFile|unlink|rename|rm|rmdir|copyFile|cp|truncate)(?:Sync)?\s*\("
    r"|\bcreateWriteStream\b|\bunlink\b|\bFile\.(?:write|delete|rename)\b"
    r"|\bfile_put_contents\s*\(",
    re.IGNORECASE)
# PowerShell text run through Invoke-Expression that writes a file.
_PS_WRITE_WORDS = re.compile(
    r"\b(?:Set-Content|Add-Content|Out-File|Clear-Content|Remove-Item|Copy-Item|Move-Item"
    r"|Rename-Item|New-Item)\b|>", re.IGNORECASE)


def _operands(words: list[str], value_flags: frozenset[str]) -> tuple[list[str], str | None]:
    """The operands of a cp/mv/rm-like command and its destination flag's value."""
    operands: list[str] = []
    destination = None
    i = 0
    while i < len(words):
        word, low = words[i], words[i].lower()
        if word == "--":
            operands.extend(words[i + 1:])
            break
        if low in _DESTINATION_FLAGS and i + 1 < len(words):
            destination = words[i + 1]
            i += 1
        elif low.startswith("--target-directory="):
            destination = word.split("=", 1)[1]
        elif low in value_flags:
            i += 1
        elif not (word.startswith("-") and len(word) > 1) and not _CMD_SWITCH.match(word):
            operands.append(word)
        i += 1
    return operands, destination


def _in_place_operands(words: list[str], in_place, script_flags: frozenset[str],
                       value_flags: frozenset[str]) -> list[str]:
    """The files perl -i or awk -i inplace edits; [] when the stage is no
    in-place edit. The first operand is the script unless a flag gave it."""
    edits, script_given, operands = False, False, []
    i = 0
    while i < len(words):
        word = words[i]
        taken = in_place(words, i)
        if taken:
            edits = True
            i += taken
            continue
        if word in script_flags:
            script_given = True
            i += 2
            continue
        if word in value_flags:
            i += 2
            continue
        if not word.startswith("-"):
            operands.append(word)
        i += 1
    if not edits:
        return []
    return operands if script_given else operands[1:]


def _perl_in_place(words: list[str], i: int) -> int:
    return 1 if re.match(r"^-[A-Za-hj-z]*i", words[i]) else 0


def _awk_in_place(words: list[str], i: int) -> int:
    word = words[i]
    if word in ("-i", "--include") and words[i + 1:i + 2] == ["inplace"]:
        return 2
    return 1 if word in ("-iinplace", "--include=inplace") else 0


# Formatters and fixers that rewrite files: the flags that make them write, or
# (for the ones that write by default) the flags that keep them read only.
_FIXER_WRITE_FLAGS = {
    "prettier": ("--write", "-w"), "eslint": ("--fix",), "gofmt": ("-w",),
    "autopep8": ("-i", "--in-place"), "clang-format": ("-i",), "stylelint": ("--fix",),
    "standard": ("--fix",), "ruff": ("--fix",),
    "biome": ("--write", "--apply", "--fix", "--apply-unsafe"),
}
_FORMATTER_READ_ONLY = {
    "black": ("--check", "--diff"), "isort": ("--check", "--check-only", "-c", "--diff"),
    "rustfmt": ("--check",), "yapf": ("--diff", "-d"),
}
# Subcommands that format in place unless told to check: ruff format, cargo fmt,
# cargo fix, cargo clippy --fix, go fmt, go fix, dotnet format, terraform fmt.
# `ruff check` has its own rule (_ruff_check_read_only).
_FORMAT_SUBCOMMANDS = {
    ("ruff", "format"): ("--check", "--diff"), ("cargo", "fmt"): ("--check",),
    ("cargo", "fix"): (), ("go", "fmt"): (), ("go", "fix"): (),
    ("dotnet", "format"): ("--verify-no-changes",), ("terraform", "fmt"): ("-check",),
}
_PACKAGE_RUNNERS = frozenset({"npx", "bunx", "pnpx", "uvx"})
# PowerShell writers that take the path first: Set-Content, Add-Content and
# Clear-Content aliases, New-Item, and their options that take a value.
_PS_PATH_WRITERS = frozenset({"sc", "ac", "clc", "clear-content", "new-item", "ni"})
_PS_VALUE_FLAGS = frozenset({"-value", "-itemtype", "-type", "-encoding", "-stream",
                             "-delimiter", "-filter", "-include", "-exclude", "-credential"})
_RENAMERS = frozenset({"rename-item", "rni", "ren", "rename"})
# Package managers that start a program from the project's packages, and the
# subcommand words that come first: yarn prettier, yarn exec, pnpm exec, pnpm dlx, bun x.
_RUNNER_SUBCOMMANDS = {"yarn": ("exec", "dlx", "run"), "pnpm": ("exec", "dlx"), "bun": ("x",)}
# .NET file calls that change files: [System.IO.File]::WriteAllText('a.py', ...),
# Append*, Copy, Move, Delete, Replace; group 2 and 3 are the first two quoted paths.
_IO_FILE_CALL = re.compile(
    r"\[\s*(?:system\s*\.\s*)?io\s*\.\s*file\s*\]\s*::\s*"
    r"(write\w*|append\w*|copy|move|delete|replace)\s*\(\s*"
    r"('[^']*'|\"[^\"]*\")?(?:\s*,\s*('[^']*'|\"[^\"]*\"))?", re.IGNORECASE)
# git rm and git mv forms that change nothing in the work tree.
_GIT_DRY_RUN = re.compile(r"--cached|--dry-run|-[A-Za-z]*n[A-Za-z]*")


def _io_file_paths(stage: str) -> list[str]:
    """Files a [System.IO.File]:: call in the stage changes; UNKNOWN_FILE when the
    first path is not quoted text (a variable)."""
    paths: list[str] = []
    for match in _IO_FILE_CALL.finditer(stage):
        first, second = match.group(2), match.group(3)
        if not first:
            paths.append(UNKNOWN_FILE)
            continue
        paths.append(first[1:-1])
        if second and match.group(1).lower() in ("copy", "move", "replace"):
            paths.append(second[1:-1])
    return paths


def _flag_value(words: list[str], names: tuple[str, ...]) -> str | None:
    """The value of the first option named in `names` (`-d out`, `--directory=out`)."""
    for i, word in enumerate(words):
        low = word.lower()
        if low in names and i + 1 < len(words):
            return words[i + 1]
        for name in names:
            if name.startswith("--") and low.startswith(name + "="):
                return word.split("=", 1)[1]
    return None


def _joined(folder: str, name: str) -> str:
    """`name` inside `folder`, with the folder's own separator."""
    if not folder or folder in (".", "./"):
        return name
    sep = "\\" if "\\" in folder and "/" not in folder else "/"
    return folder.rstrip("\\/") + sep + name


def _program_and_args(head: str, args: list[str]) -> tuple[str, list[str]]:
    """The program a runner word starts, and its words (`yarn exec x`, `pnpm dlx x`,
    `bun x x`, `npx x`, `python -m x`); else `head` and `args` as given."""
    if head in _RUNNER_SUBCOMMANDS and args:
        if args[0].lower() in _RUNNER_SUBCOMMANDS[head]:
            args = args[1:]
        elif head != "yarn":  # pnpm and bun need exec, dlx or x
            args = []
        if args:
            head, args = args[0].lower(), args[1:]
    if head in _PACKAGE_RUNNERS and args:
        head, args = args[0].lower(), args[1:]
    if head in ("python", "python3", "py") and args[:1] == ["-m"] and len(args) > 1:
        head, args = args[1].lower(), args[2:]
    return head, args


def _fixer_paths(head: str, args: list[str]) -> list[str]:
    """WORK_TREE for a formatter or fixer run that rewrites files, else []."""
    head, args = _program_and_args(head, args)
    flags = {a.lower().split("=", 1)[0] for a in args if a.startswith("-")}
    if head == "dotnet" and any(a.startswith("/") or a.lower().startswith(_MSBUILD_SWITCHES)
                                for a in args):
        return [WORK_TREE]  # An MSBuild switch (`/t:Clean`) runs targets
    if head in _FIXER_WRITE_FLAGS:
        if flags & set(_FIXER_WRITE_FLAGS[head]):
            return [WORK_TREE]
    if head in _FORMATTER_READ_ONLY:
        return [] if flags & set(_FORMATTER_READ_ONLY[head]) else [WORK_TREE]
    if head == "ruff" and args[:1] and args[0].lower() == "check":
        return [] if _ruff_check_read_only(_ruff_check_flags(args[1:])) else [WORK_TREE]
    if args and (head, args[0].lower()) in _FORMAT_SUBCOMMANDS:
        read_only = _FORMAT_SUBCOMMANDS[(head, args[0].lower())]
        return [] if flags & set(read_only) else [WORK_TREE]
    return []


def _archive_paths(head: str, args: list[str]) -> list[str] | None:
    """Where tar -x, unzip or Expand-Archive extracts to ([] for a listing or
    test), else None for no extractor."""
    if head in ("tar", "bsdtar"):
        first = args[0] if args else ""
        extract = any(a in ("--extract", "--get") for a in args) or (
            first and not first.startswith("--") and "x" in first.lstrip("-")) or any(
            re.fullmatch(r"-[A-Za-z]*x[A-Za-z]*", a) for a in args)
        if not extract:
            return []
        folder = next((args[i + 1] for i, a in enumerate(args[:-1]) if a == "-C"), None) \
            or _flag_value(args, ("--directory",))
        return [folder] if folder else [WORK_TREE]
    if head == "unzip":
        if any(a in ("-l", "-t", "-v", "-z", "-Z", "-p") for a in args):
            return []
        folder = _flag_value(args, ("-d",))
        return [folder] if folder else [WORK_TREE]
    if head in ("expand-archive",):
        folder = _flag_value(args, ("-destinationpath", "-destination"))
        return [folder] if folder else [WORK_TREE]
    if head in ("7z", "7za", "7zr"):
        return [WORK_TREE] if args and args[0].lower() in ("x", "e") else []
    return None


def _named_writer_paths(stage: str, _depth: int = 0) -> list[str]:
    """Files this stage changes by a command that names them: the destination
    of cp, install, Copy-Item (and both sides of mv, Move-Item), the targets of
    rm, del, Remove-Item, dd's of=, the files of perl -i and awk -i inplace;
    WORK_TREE for patch, git apply, checkout, restore, stash, reset --hard,
    merge and pull, git mv and git rm (not --cached), 7z x and e, pre-commit run;
    the paths of a [System.IO.File]:: write, copy, move, delete or replace call;
    UNKNOWN_FILE for an interpreter one-liner (python -c, node -e, perl -e ...),
    such a call on a path not quoted, or an Invoke-Expression text that writes a file."""
    io_file = _io_file_paths(stage) if "::" in stage else []
    if io_file:
        return io_file
    words = command_words(normalize_stage(stage))
    if not words:
        return []
    head, args = words[0].lower(), words[1:]
    if head == "pre-commit":
        return [WORK_TREE] if args[:1] == ["run"] else []
    if head in _COPY_PROGRAMS or head in _MOVE_PROGRAMS or head in _REMOVE_PROGRAMS:
        operands, destination = _operands(args, _WRITER_VALUE_FLAGS)
        if head in _REMOVE_PROGRAMS:
            return operands
        if head in _MOVE_PROGRAMS:
            return operands + ([destination] if destination else [])
        return [destination] if destination else operands[-1:]
    if head == "dd":
        return [w[3:] for w in args if w.startswith("of=") and len(w) > 3]
    if head == "perl":
        files = _in_place_operands(args, _perl_in_place, frozenset({"-e", "-E"}),
                                   frozenset({"-I", "-M", "-m"}))
        if files:
            return files
    if head in ("awk", "gawk"):
        return _in_place_operands(args, _awk_in_place, frozenset({"-f", "--file"}),
                                  frozenset({"-v", "-F", "--assign", "--field-separator"}))
    if head == "patch":
        return [] if "--dry-run" in args else [WORK_TREE]
    if head == "git" and args:
        sub = args[0].lower()
        if sub == "reset":
            return [WORK_TREE] if "--hard" in args else []
        if sub in ("mv", "rm"):  # not git rm --cached, -n or --dry-run
            return [] if any(_GIT_DRY_RUN.fullmatch(a) for a in args[1:]) else [WORK_TREE]
        if sub in _GIT_TREE_WRITERS and not any(a.lower() in _GIT_READ_ONLY for a in args[1:]):
            return [WORK_TREE]
        return []
    extracted = _archive_paths(head, args)
    if extracted is not None:
        return extracted
    if head == "rsync":
        if "--dry-run" in args or any(re.fullmatch(r"-[A-Za-z]*n[A-Za-z]*", a) for a in args):
            return []
        operands, _ = _operands(args, frozenset({"-e", "--rsh", "-f", "--filter",
                                                 "--exclude", "--include", "--temp-dir"}))
        return operands[-1:]
    if head == "ln":
        operands, destination = _operands(args, frozenset())
        if destination:
            return [destination]
        if len(operands) == 1:  # the link is made in the current folder
            return [re.split(r"[\\/]", operands[0].rstrip("\\/"))[-1]]
        return operands[-1:]
    if head == "truncate":
        operands, _ = _operands(args, frozenset({"-s", "--size", "-r", "--reference"}))
        return operands
    if head in _RENAMERS:
        path = _flag_value(args, ("-path", "-literalpath", "-lp"))
        new = _flag_value(args, ("-newname",))
        operands, _ = _operands(args, frozenset({"-path", "-literalpath", "-lp", "-newname",
                                                 "-credential"}))
        path = path or (operands[0] if operands else None)
        new = new or (operands[1] if len(operands) > 1 else None)
        if not path:
            return []
        stripped = path.rstrip("\\/")
        folder = stripped[:max(stripped.rfind("/"), stripped.rfind("\\"), 0)]
        return [path] + ([_joined(folder, new)] if new else [])
    if head in _PS_PATH_WRITERS:
        path = _flag_value(args, ("-path", "-literalpath", "-lp"))
        name = _flag_value(args, ("-name",))
        operands, _ = _operands(args, _PS_VALUE_FLAGS | {"-path", "-literalpath", "-lp",
                                                         "-name"})
        path = path or (operands[0] if operands and not name else None)
        if name:
            return [_joined(path or "", name)]
        return [path] if path else []
    fixed = _fixer_paths(head, args)
    if fixed:
        return fixed
    if head in _ONE_LINER_FLAGS:
        for i, word in enumerate(args[:-1]):
            if word in _ONE_LINER_FLAGS[head] and _CODE_WRITES.search(args[i + 1]):
                return [UNKNOWN_FILE]
        return []
    if head in ("iex", "invoke-expression") and args and _depth < 2:
        inner = " ".join(args)
        found = shell_edit_paths(inner, _depth + 1)
        return found or ([UNKNOWN_FILE] if _PS_WRITE_WORDS.search(inner) else [])
    return []


# -- fail closed: after a passing check only a read-only statement leaves it fresh --
# A stage is read-only when its command word, read the way the shell reads it with
# nothing in front of it but plain NAME=value words, is on the list below with its
# flags, and it holds no code (a substitution, a group, a block) and no redirect but
# to the null device or a numbered stream. Any other stage is an edit: of the files
# a reader names for a known writer (_NAMED_WRITERS, plain words only), else of the
# whole work tree (UNREAD_COMMAND). A miss on the list makes a claim STALE, never
# VERIFIED. An entry goes on only when, with the flags it is listed with, it cannot
# write a file or change which program a name starts; a form that can run code or
# write through its own program text (python -c, node -e, perl, awk, sed without
# -n) or that runs project code (prettier and eslint config files, cargo aliases)
# stays off.


def _ro_any(args: list[str]) -> bool:
    return True


def _ro_find(args: list[str]) -> bool:
    return not any(a in _FIND_ACTIONS or a.startswith("-fprint") for a in args)


def _ro_less(args: list[str]) -> bool:
    # -o/-O and --log-file write a log file and a `+` command may save one: only
    # these display options
    return all(not a.startswith(("-", "+")) or re.fullmatch(r"-[NSRFXi]+", a) for a in args)


def _ro_printf(args: list[str]) -> bool:  # bash printf -v (or -vNAME) sets a variable
    return not any(a.startswith("-v") for a in args)


def _ro_git(args: list[str]) -> bool:
    # An outside diff program or text converter starts a program
    # wherever the switch stands (`git stash show -p --ext-diff`).
    if any(a.startswith(("--ext-diff", "--textconv")) for a in args):
        return False
    i = 0
    while i < len(args) and args[i].startswith("-"):
        a = args[i]
        if a in _GIT_PLAIN_OPTIONS:
            i += 1
        elif a in ("--version", "--help") and i == len(args) - 1:
            return True
        else:
            # -c, --exec-path, --config-env ... can start another program; --git-dir,
            # --work-tree and -C read another repository's config.
            return False
    if i >= len(args):
        return True  # bare `git` prints its usage
    sub, rest = args[i], args[i + 1:]
    if sub in ("help", "version") or rest == ["--help"]:
        return True
    check = _GIT_READ_ONLY_SUBCOMMANDS.get(sub)
    return check is not None and check(rest)


def _ro_git_branch(rest: list[str]) -> bool:
    listing = "--list" in rest or "-l" in rest
    return all(a in _GIT_BRANCH_LIST or a.startswith(_GIT_BRANCH_VALUE)
               or (listing and not a.startswith("-")) for a in rest)


def _ro_sed(args: list[str]) -> bool:
    quiet, scripts, operands = False, [], []
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--":
            operands.extend(args[i + 1:])
            break
        if a in ("-e", "--expression"):
            if i + 1 >= len(args):
                return False
            scripts.append(args[i + 1])
            i += 2
            continue
        if a.startswith("--expression="):
            scripts.append(a.split("=", 1)[1])
        elif a in _SED_PLAIN_FLAGS:
            quiet = quiet or a in ("-n", "--quiet", "--silent")
        elif re.fullmatch(r"-[nErszu]+e?", a):  # bundled short flags, `e` last takes the script
            quiet = quiet or "n" in a
            if a.endswith("e"):
                if i + 1 >= len(args):
                    return False
                scripts.append(args[i + 1])
                i += 1
        elif a.startswith("-"):
            return False  # -i, -f, -l, -c and every flag not listed
        else:
            operands.append(a)
        i += 1
    if not scripts:
        if not operands:
            return False
        scripts = operands[:1]
    return quiet and all(_SED_READ_ONLY_SCRIPT.fullmatch(s.strip()) for s in scripts)


def _ro_patch(args: list[str]) -> bool:
    return "--dry-run" in args and all(
        not a.startswith("-") or a in _PATCH_FLAGS or re.fullmatch(r"-p\d+|--strip=\d+", a)
        for a in args)


def _ro_flags(bools: frozenset, values: frozenset = frozenset(), need: tuple = (),
              bundle: str = "", extra=None):
    """A flag allow-list (0.6.0): only these flags, exactly as written: no abbreviation,
    no bundle but of the `bundle` letters, no form `extra` (a regex) does not take. A flag in
    `values` takes the next word, which must not start with `-`, or `=value`. With `need`, one
    of those flags must be there. Words without a dash, and every word after `--`, are operands."""
    def check(args: list[str]) -> bool:
        seen = not need
        i = 0
        while i < len(args):
            a = args[i]
            if a == "--":
                break
            if a.startswith("-") and len(a) > 1:
                name, eq, _ = a.partition("=")
                if eq:
                    if name not in values:
                        return False
                elif a in values:
                    if i + 1 >= len(args) or args[i + 1].startswith("-"):
                        return False  # a value flag that swallows the next flag
                    i += 1
                elif not (a in bools or (bundle and re.fullmatch(f"-[{bundle}]+", a))
                          or (extra is not None and extra.fullmatch(a))):
                    return False
                seen = seen or (name if eq else a) in need
            i += 1
        return seen
    return check


_BLACK = _ro_flags(
    frozenset({"--check", "--diff", "-q", "--quiet", "-v", "--verbose", "--color", "--no-color",
               "--fast", "--safe", "--preview", "--skip-string-normalization", "-S",
               "--skip-magic-trailing-comma", "-C"}),
    frozenset({"-l", "--line-length", "-t", "--target-version", "--exclude", "--extend-exclude",
               "--include", "--force-exclude"}),
    need=("--check", "--diff"))
_ISORT = _ro_flags(frozenset({"--check-only", "--check", "-c", "--diff", "--df", "-q", "--quiet",
                              "-v", "--verbose"}),
                   frozenset({"--profile", "-l", "--line-length", "--skip", "-s"}),
                   need=("--check-only", "--check", "-c", "--diff", "--df"))
_RG = _ro_flags(
    frozenset({"--hidden", "--no-ignore", "--follow", "--no-heading", "--heading", "--files",
               "--files-with-matches", "--count", "--vimgrep", "--json", "--only-matching",
               "--ignore-case", "--smart-case", "--case-sensitive", "--word-regexp",
               "--line-regexp", "--invert-match", "--line-number", "--no-line-number",
               "--fixed-strings", "--with-filename", "--no-filename", "--multiline",
               "--no-messages", "--stats", "--trim", "--null"}),
    frozenset({"-g", "--glob", "-t", "--type", "-T", "--type-not", "-e", "--regexp", "-A", "-B",
               "-C", "--context", "--after-context", "--before-context", "-m", "--max-count",
               "--max-depth", "--color", "-M", "--max-columns", "-j", "--threads", "--sort",
               "--sortr", "-f", "--file", "-r", "--replace"}),
    bundle="iSswxvnNlcFuLHoUz")
_GIT_DIFF = _ro_flags(
    frozenset({"--stat", "--numstat", "--shortstat", "--summary", "--name-only", "--name-status",
               "--cached", "--staged", "-p", "--patch", "--no-patch", "-s", "--color",
               "--no-color", "--word-diff", "-w", "--ignore-all-space", "-b",
               "--ignore-space-change", "--check", "-M", "--relative", "--exit-code", "--quiet",
               "-R", "--minimal", "--patience", "--histogram", "--no-ext-diff", "--no-textconv",
               "--oneline", "--graph", "--decorate", "--all", "--reverse", "--first-parent",
               "--no-merges", "--merges", "--follow", "--abbrev-commit", "--no-renames",
               "--full-index", "--binary", "--raw"}),
    frozenset({"-n", "--max-count", "--since", "--until", "--after", "--before", "--author",
               "--grep", "--format", "--pretty", "--date", "--diff-filter", "-S", "-G", "-L",
               "--unified", "--stat-width", "--abbrev", "--skip", "--word-diff-regex"}),
    extra=re.compile(r"-\d+|-U\d+"))
_GIT_GREP = _ro_flags(
    frozenset({"-n", "-i", "-w", "-v", "-l", "-L", "-c", "-E", "-F", "-h", "-H", "-I", "-q",
               "-W", "-p", "--cached", "--untracked", "--no-index", "--count", "--name-only",
               "--break", "--heading", "--line-number", "--ignore-case", "--word-regexp",
               "--invert-match", "--files-with-matches", "--extended-regexp", "--fixed-strings"}),
    frozenset({"-e", "-A", "-B", "-C", "--max-depth", "-m", "--max-count"}),
    bundle="nilcwvEFhHIqW")
_GIT_APPLY = _ro_flags(frozenset({"--check", "--stat", "--numstat", "--summary", "-v", "--verbose",
                                  "-R", "--reverse", "--cached", "--index", "--ignore-whitespace"}),
                       frozenset({"--exclude", "--include"}),
                       need=("--check", "--stat", "--numstat", "--summary"),
                       extra=re.compile(r"-p\d+"))


def _ro_gofmt(args: list[str]) -> bool:
    return all(not a.startswith("-") or a in ("-l", "-d", "-e", "-s") for a in args)


def _ro_unzip(args: list[str]) -> bool:
    """unzip that only lists, tests or prints: the options before the archive decide
    (`unzip -q stub.zip -l pkg/app.py` extracts; the `-l` after the
    archive names a member). Any dash word after the archive: not read only."""
    i = 0
    while i < len(args) and args[i].startswith("-"):
        i += 1
    flags, rest = args[:i], args[i:]
    if not rest or any(a.startswith("-") for a in rest[1:]):
        return False
    return bool(flags) and all(re.fullmatch(r"-[ltvZzpqC]+", a) for a in flags) and any(
        set(a) & set("ltvZzp") for a in flags)


def _ro_tar(args: list[str]) -> bool:
    listed = False
    for k, a in enumerate(args):
        if ":" in a:
            return False  # host:file runs a remote shell
        if a in ("--list", "--verbose", "--gzip", "--gunzip", "--bzip2", "--xz") \
                or a.startswith("--file="):
            listed = listed or a == "--list"
            continue
        short = a[1:] if re.fullmatch(r"-[A-Za-z]+", a) else a if k == 0 else ""
        if short and set(short) <= set("tvzjJf"):
            listed = listed or "t" in short
            continue
        if a.startswith("-") or k == 0:
            return False  # a first word with no dash is a bundle tar reads, or refused
    return listed


def _ro_rsync(args: list[str]) -> bool:
    dry = False
    for a in args:
        if ":" in a:
            return False  # a remote side runs a remote shell
        if a == "--dry-run":
            dry = True
        elif re.fullmatch(r"-[avnrlptgoDzhciuP]+", a):
            dry = dry or "n" in a
        elif a.startswith("-") and a not in _RSYNC_LONG \
                and not a.startswith(("--exclude=", "--include=")):
            return False  # -e, --rsh, --log-file, --write-batch ...
    return dry


def _ro_7z(args: list[str]) -> bool:
    return args[:1] in (["l"], ["t"]) and all(
        not a.startswith("-") or a in ("-slt", "-ba", "-r", "-r-") or a.startswith(("-t", "-p"))
        for a in args[1:])


def _ro_pip(args: list[str]) -> bool:
    return args[:1] in (["list"], ["show"], ["freeze"], ["--version"], ["-V"]) and all(
        not a.startswith("-") or a.split("=", 1)[0] in _PIP_FLAGS for a in args[1:])


def _ro_npm(args: list[str]) -> bool:
    return args[:1] in (["ls"], ["list"], ["ll"], ["la"], ["view"], ["info"], ["show"],
                        ["v"], ["--version"], ["-v"]) and all(
        not a.startswith("-") or a.split("=", 1)[0] in _NPM_FLAGS for a in args[1:])


def _ro_exactly(*forms: tuple[str, ...]):
    """A checker for a program allowed only with one of these argument lists."""
    def check(args: list[str]) -> bool:
        return tuple(args) in forms
    return check


_FIND_ACTIONS = frozenset({"-exec", "-execdir", "-ok", "-okdir", "-delete", "-fls"})
_GIT_PLAIN_OPTIONS = frozenset({"--no-pager", "-P", "--paginate", "-p", "--no-optional-locks",
                                "--literal-pathspecs", "--no-replace-objects"})
_GIT_BRANCH_LIST = frozenset({"-a", "--all", "-r", "--remotes", "-v", "-vv", "--verbose", "-l",
                              "--list", "--show-current", "--color", "--no-color", "-q",
                              "--column", "--no-column", "-i", "--ignore-case"})
_GIT_BRANCH_VALUE = ("--sort=", "--format=", "--contains=", "--no-contains=", "--merged=",
                     "--no-merged=", "--points-at=")
_SED_PLAIN_FLAGS = frozenset({"-n", "--quiet", "--silent", "-E", "-r", "--regexp-extended",
                              "-s", "--separate", "-z", "--null-data", "-u", "--unbuffered",
                              "--posix", "--debug", "--sandbox"})
# A sed script that only prints: addresses (a line, `$`, /regex/, ranges, steps) and
# the commands p P l = q Q d D n N, or s/a/b/ with the flags g p i I m M and a count;
# never w, W, e, r, R or s///w or s///e. Pieces are split by `;` or a newline.
_SED_REGEX = r"/(?:[^/\\\n]|\\.)*/[IM]*"
_SED_ADDRESS = rf"(?:\d+(?:~\d+)?|\$|{_SED_REGEX})"
_SED_COMMAND = (r"(?:[pPl=dDnN]|[qQ]\d*"
                r"|s/(?:[^/\\\n]|\\.)*/(?:[^/\\\n]|\\.)*/[gpiImM0-9]*)")
# No two runs of blanks touch (a piece starts with blanks, its command ends it): linear.
_SED_PIECE = (rf"[ \t\n]*(?:{_SED_ADDRESS}[ \t]*(?:,[ \t]*(?:{_SED_ADDRESS}|[+~]\d+)[ \t]*)?)?"
              rf"(?:![ \t]*)?{_SED_COMMAND}")
_SED_READ_ONLY_SCRIPT = re.compile(rf"{_SED_PIECE}(?:[ \t]*[;\n]{_SED_PIECE})*[ \t]*;?")
_PATCH_FLAGS = frozenset({"--dry-run", "-R", "--reverse", "-s", "--silent", "--quiet", "-N",
                          "--forward", "-f", "--force", "-t", "--batch", "-l",
                          "--ignore-whitespace", "--verbose"})
_RSYNC_LONG = frozenset({"--dry-run", "--archive", "--verbose", "--recursive", "--delete",
                         "--stats", "--itemize-changes", "--progress", "--checksum",
                         "--human-readable", "--compress", "--update"})
_PIP_FLAGS = frozenset({"-v", "--verbose", "-q", "--quiet", "-f", "--files", "-o", "--outdated",
                        "-u", "--uptodate", "--format", "--not-required", "-l", "--local",
                        "--user", "--all", "--exclude-editable", "--include-editable", "-e",
                        "--editable", "--path"})
_NPM_FLAGS = frozenset({"--all", "-a", "--json", "--long", "-l", "--parseable", "-p",
                        "--global", "-g", "--depth", "--omit", "--include", "--prod",
                        "--production", "--link"})


def _ro_file_test(rest: list[str]) -> bool:
    rest = rest[1:] if rest[:1] == ["!"] else rest
    return len(rest) == 2 and bool(re.fullmatch(r"-[a-zA-Z]", rest[0]))


# The read-only list: program name (lowercase, `.exe` dropped) -> a checker of its
# arguments (quotes removed). One group per line kind; adding a command is one line.
_READ_ONLY_PROGRAMS = {
    # list, show or print files and text; no option of theirs writes a file
    **dict.fromkeys(("ls", "dir", "cat", "type", "head", "tail", "more", "wc", "grep", "egrep",
                     "fgrep", "echo", "pwd", "which", "where", "whoami", "date", "printenv",
                     "true", "false", "du", "sha256sum", "jq", "sleep"), _ro_any),
    # one plain file test (`[ -f x ]`, `test ! -d x`)
    "[": lambda r: r[-1:] == ["]"] and _ro_file_test(r[:-1]), "test": _ro_file_test,
    # end a block or the script: they run nothing (`if ...; then pytest; fi`)
    **dict.fromkeys(("fi", "done", "esac", "exit", "return"), _ro_any),
    # change the folder later statements run in; no file is written (rule 2 reads them)
    **dict.fromkeys(("cd", "pushd", "popd", "chdir", "set-location", "sl", "push-location",
                     "pop-location"), _ro_any),
    "less": _ro_less,  # not -o/-O/--log-file
    "rg": _RG,  # read flags only: no --pre, --pre-glob (they start a program per file)
    "find": _ro_find,  # not -exec, -execdir, -ok, -okdir, -delete, -fprint*, -fls
    "printf": _ro_printf,  # not -v
    "env": _ro_exactly(()),  # only with nothing after it (with a command it starts it)
    # git: status, diff, log, show, branch lists, remote -v, rev-parse, ls-files, blame,
    # grep, stash list/show, apply --check, rm --cached/-n, mv -n, --help (_ro_git)
    "git": _ro_git,
    "pip": _ro_pip, "pip3": _ro_pip,  # list, show, freeze, --version
    "npm": _ro_npm,  # ls, view, --version
    # interpreters only with --version (any code they run could write)
    **dict.fromkeys(("python", "python3", "py"), _ro_exactly(("--version",), ("-V",))),
    "node": _ro_exactly(("--version",), ("-v",)),
    "sed": _ro_sed,  # only -n with a script of p, =, l, q, d, n, s///p and the like
    "patch": _ro_patch,  # only --dry-run
    # formatters in check mode: their config is data only (black, isort: TOML/INI,
    # no plugin code from the tree), and these flags never write the files back
    "black": _BLACK, "isort": _ISORT,  # flag allow-lists: `--exclude --check` is no check
    "gofmt": _ro_gofmt,  # -l, -d, -e, -s only (no -w, no -cpuprofile)
    # archives listed or tested, never extracted
    "unzip": _ro_unzip, "tar": _ro_tar, "rsync": _ro_rsync,  # rsync: -n, no -e, no host:
    "7z": _ro_7z, "7za": _ro_7z, "7zr": _ro_7z,  # l or t
    # PowerShell cmdlets that read, list or print (a block, group or call in their
    # arguments is code and makes the stage unread before this list is looked at)
    **dict.fromkeys(("get-childitem", "gci", "get-content", "gc", "select-string", "sls",
                     "test-path", "get-location", "gl", "write-output", "write", "write-host",
                     "get-item", "gi", "resolve-path", "rvpa", "measure-object", "measure",
                     "format-table", "ft", "format-list", "fl", "format-wide", "fw",
                     "format-custom", "out-host", "oh", "out-null", "out-string",
                     "select-object", "select"), _ro_any),
}
# _ro_git's subcommands: name -> checker of the words after it.
_GIT_READ_ONLY_SUBCOMMANDS = {
    "status": _ro_any, "rev-parse": _ro_any, "ls-files": _ro_any, "blame": _ro_any,
    # flag allow-lists: no --output (writes), --ext-diff, --textconv (start a program)
    **dict.fromkeys(("diff", "log", "show"), _GIT_DIFF),
    "grep": _GIT_GREP, "branch": _ro_git_branch,  # no -O, --open-files-in-pager
    "remote": lambda r: r in ([], ["-v"], ["--verbose"]),
    "stash": lambda r: r[:1] in (["list"], ["show"]),
    "apply": _GIT_APPLY,
    "rm": lambda r: any(a in ("--cached", "-n", "--dry-run")
                        or re.fullmatch(r"-[frq]*n[frq]*", a) for a in r),
    "mv": lambda r: any(a in ("-n", "--dry-run") or re.fullmatch(r"-[fkv]*n[fkv]*", a) for a in r),
    "rebase": lambda r: r == ["--show-current-patch"],
}
# Leading NAME=value words that change nothing but how text is printed. PATH,
# PAGER, LD_PRELOAD, GIT_* and the like can start another program: not listed.
_PRINT_ONLY_NAMES = frozenset({"LC_ALL", "LANG", "LANGUAGE", "TZ", "TERM", "NO_COLOR",
                               "CLICOLOR", "FORCE_COLOR", "COLUMNS", "LINES"})
_LEADING_ASSIGNMENT = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)=(.*)", re.DOTALL)
# Known writers whose files the readers name (cp, mv, rm, tee, Set-Content ...): a writer is
# always an edit. Its named files stand in for the work tree only when every word is plain
# text, every option is one the readers know, and the stage holds no redirect (0.6.0: a
# redirect's target was read as the writer's own, `cp a b 2>/dev/null` named the null device).
_NAMED_WRITERS = (_COPY_PROGRAMS | _MOVE_PROGRAMS | _REMOVE_PROGRAMS | _PS_PATH_WRITERS
                  | _RENAMERS | frozenset({"ln", "truncate", "dd", "tee", "tee-object",
                                           "out-file", "set-content", "add-content"}))
_WRITER_FLAGS_BASH = re.compile(r"-[frRvpaiuns]+|-t|--(?:force|recursive|verbose|append|"
                                r"no-clobber|interactive|archive)|--")
_WRITER_FLAGS_PS = frozenset({"-path", "-literalpath", "-lp", "-destination", "-value", "-force",
                              "-recurse", "-append", "-nonewline", "-encoding", "-filepath",
                              "-inputobject", "-name", "-newname", "-itemtype", "-type",
                              "-passthru", "-noclobber"})
_PS_VALUE_WORDS = frozenset({"-value", "-inputobject", "-encoding"})
# A PowerShell assignment to a plain variable, and a value that runs nothing.
_PS_ASSIGNMENT = re.compile(r"\$([A-Za-z_]\w*)\s*=(?!=)\s*(.*)", re.DOTALL)
_PS_LITERAL = re.compile(r"'[^']*'|\"[^\"$`]*\"|[+-]?\d+(?:\.\d+)?|\$(?:true|false|null)",
                         re.IGNORECASE)
# .NET calls that only read a file or test it.
_IO_FILE_READ = re.compile(
    r"\[\s*(?:system\s*\.\s*)?io\s*\.\s*(?:file|directory)\s*\]\s*::\s*"
    r"(?:exists|readalltext|readalllines|readallbytes|readlines)\s*\(\s*"
    r"(?:'[^']*'|\"[^\"$`]*\"|\$[A-Za-z_]\w*)"
    r"(?:\s*,\s*(?:'[^']*'|\"[^\"$`]*\"|\$[A-Za-z_]\w*|\[[\w.]+\]::\w+))?\s*\)",
    re.IGNORECASE)
# .NET calls that write the files _IO_FILE_CALL names: literal or variable arguments
# only (a variable path is UNKNOWN_FILE there), nothing after the call.
_IO_ARG = r"(?:'[^']*'|\"[^\"$`]*\"|\$[A-Za-z_]\w*)"
_IO_FILE_WRITE = re.compile(
    r"\[\s*(?:system\s*\.\s*)?io\s*\.\s*file\s*\]\s*::\s*"
    r"(?:write\w*|append\w*|copy|move|delete|replace)\s*\(\s*"
    rf"{_IO_ARG}(?:\s*,\s*{_IO_ARG}){{0,3}}\s*\)", re.IGNORECASE)
# Redirect targets that are no file: the null device, $null, NUL.
_NULL_TARGETS = frozenset({"/dev/null", "$null", "nul"})
_PLAIN_TARGET = {False: re.compile(r"[\w./:+,=@%-]+"), True: re.compile(r"[\w./\\:+,=@%-]+")}
_RAW_WORD = re.compile(r"""(?:"(?:[^"\\]|\\.)*"?|'[^']*'?|[^\s"'])+""")  # as shell._WORD
_PLAIN_NAME = re.compile(r"\$\{[A-Za-z_][A-Za-z0-9_]*\}")
_REFLOG = re.compile(r"@\{[\w.:+-]*\}")  # git's HEAD@{1}, @{u} (bash only)


def _scan_stage(stage: str, ps: bool) -> tuple[bool, list[str]]:
    """(holds code, the targets of its writing redirects) for one stage read
    under bash rules or PowerShell rules. Code is a command or process
    substitution, a backquote (bash), a group, a block, a subexpression or a call
    (`$(`, `` ` ``, `<(`, `(`, `{`); a bare `${name}` is no code. A redirect writes
    unless its target is the null device or a numbered stream (`2>&1`, `>&2`);
    `<`, `<<` and `<<<` only read. One pass: linear in the stage."""
    targets: list[str] = []
    i, n = 0, len(stage)
    while i < n:
        ch = stage[i]
        if ch == "`":
            if not ps:
                return True, targets  # bash command substitution
            i += 2  # PowerShell escape
            continue
        if ch == "\\" and not ps:
            i += 2
            continue
        if ch == "'":
            close = stage.find("'", i + 1)
            if close < 0:
                return True, targets
            i = close + 1
            continue
        if ch == '"':
            j = i + 1
            while j < n and stage[j] != '"':
                if stage[j] == ("`" if ps else "\\"):
                    j += 2
                    continue
                if stage[j] == "`" or stage.startswith("$(", j):
                    return True, targets
                j += 1
            if j >= n:
                return True, targets
            i = j + 1
            continue
        if ch == "$" and stage.startswith("${", i):
            name = _PLAIN_NAME.match(stage, i)
            if name is None:
                return True, targets
            i = name.end()
            continue
        if ch == "@" and not ps and stage.startswith("@{", i):
            ref = _REFLOG.match(stage, i)
            if ref is None:
                return True, targets
            i = ref.end()
            continue
        if ch in "(){}":
            return True, targets
        if ch == "<":
            if stage.startswith("<<<", i):
                i += 3
            elif stage.startswith(("<<", "<&"), i):
                i += 2
            elif stage.startswith("<>", i):
                end, target = _redirect_target(stage, i + 2, ps)
                if target is None:
                    return True, targets
                targets.append(target)
                i = end
            else:
                i += 1
            continue
        if ch == ">":
            j = i + 1
            if stage.startswith((">", "|"), j):
                j += 1
            dup = stage.startswith("&", j)
            end, target = _redirect_target(stage, j + dup, ps)
            if target is None:
                return True, targets
            if not (dup and re.fullmatch(r"\d+|-", target)) \
                    and target.lower() not in _NULL_TARGETS:
                targets.append(target)
            i = end
            continue
        i += 1
    return False, targets


def _redirect_target(stage: str, at: int, ps: bool) -> tuple[int, str | None]:
    """(end, the word a redirect writes to) from `at`; None when it holds code."""
    n = len(stage)
    while at < n and stage[at] in " \t":
        at += 1
    start = at
    while at < n and stage[at] not in " \t|;&<>(){}":
        ch = stage[at]
        if ch in "'\"":
            close = stage.find(ch, at + 1)
            if close < 0:
                return n, None
            if ch == '"' and ("$(" in stage[at:close] or "`" in stage[at:close]):
                return n, None
            at = close + 1
            continue
        if ch == "`" and not ps:
            return n, None
        at += 2 if ch == ("`" if ps else "\\") else 1
    if at < n and stage[at] in "(){}" or stage.startswith("$(", start):
        return n, None
    return at, stage[start:at]


def _read_word(word: str, ps: bool) -> tuple[str, bool]:
    """(the word with its quotes and escapes removed, True when it is plain text
    the shell passes as written: no expansion, and under bash no pattern)."""
    out: list[str] = []
    plain = True
    i, n = 0, len(word)
    escape = "`" if ps else "\\"
    while i < n:
        ch = word[i]
        if ch == escape:
            out.append(word[i + 1:i + 2])
            i += 2
            continue
        if ch == "$" and not ps and word.startswith("$'", i):
            close = word.find("'", i + 2)
            close = n if close < 0 else close
            inner = word[i + 2:close]
            plain = plain and "\\" not in inner  # an ANSI-C escape is not read here
            out.append(inner)
            i = close + 1
            continue
        if ch == "'":
            j = i + 1
            while True:
                close = word.find("'", j)
                close = n if close < 0 else close
                out.append(word[j:close])
                if ps and word.startswith("''", close):  # PowerShell's '' is one quote
                    out.append("'")
                    j = close + 2
                    continue
                i = close + 1
                break
            continue
        if ch == '"':
            j = i + 1
            while j < n and (word[j] != '"' or ps and word.startswith('""', j)):
                if word[j] == '"':  # PowerShell's "" is one quote, inside
                    out.append('"')
                    j += 2
                    continue
                if word[j] == escape:
                    out.append(word[j + 1:j + 2])
                    j += 2
                    continue
                if word[j] in "$`":
                    plain = False
                out.append(word[j])
                j += 1
            i = j + 1
            continue
        # Bash fills a `~` only at a word start or right after `=` or `:` (`HEAD~1` is text).
        if ch in "$`" or not ps and (ch in "*?[]{}" or ch == "~" and (not i or word[i - 1] in "=:")):
            plain = False
        out.append(ch)
        i += 1
    return "".join(out), plain


def _stage_read_only(stage: str, ps: bool, shell: str | None) -> bool:
    """True when the stage, read under one shell's rules, changes no file the
    readers cannot name (see the section comment)."""
    stage = _ungrouped(stage)
    if not stage:
        return True  # a group's bracket alone
    assigned = None
    if ps:
        assigned = _PS_ASSIGNMENT.fullmatch(stage)
        if assigned:
            if assigned.group(1).lower().startswith("ps"):
                return False  # preference variables
            stage = assigned.group(2).strip()
            if not stage:
                return True
    if _IO_FILE_READ.fullmatch(stage) or _IO_FILE_WRITE.fullmatch(stage):
        # A .NET read, or a write whose paths _io_file_paths names (a path in a
        # variable is UNKNOWN_FILE); under bash the `(` is a syntax error: nothing runs.
        return True
    if ps and _PS_LITERAL.fullmatch(stage):
        return True  # a PowerShell string or number
    code, targets = _scan_stage(stage, ps)
    if code:
        return False
    named: list[str] | None = None
    if targets:
        named = _shell_write_paths(stage, shell) + _named_writer_paths(stage)
        if not all(_PLAIN_TARGET[ps].fullmatch(t) and t in named for t in targets):
            return False
    words = (_PS_WORD if ps else _RAW_WORD).findall(stage)
    if ps:  # a bare dash word cut before `.`, `[`, `(`, `{` is two words
        words = words[:1] + [part for w in words[1:] for part in _ps_dash_cut(w)]
    if not ps:
        lead = 0  # print-only settings: skipped by index, the list cut once
        while lead < len(words):
            assignment = _LEADING_ASSIGNMENT.fullmatch(words[lead])
            if not assignment:
                break
            value, plain = _read_word(assignment.group(2), ps)
            if assignment.group(1) not in _PRINT_ONLY_NAMES or not plain:
                return False
            lead += 1
        words = words[lead:]
        if not words:
            return True  # only print settings
    if not words:
        return False
    # A quoted first word under PowerShell runs as that command only after `&` or
    # `.` (split off as a statement end); read either way it names that command.
    name, plain = _read_word(words[0], ps)
    if not plain and name != "[":  # the file test: a lone bracket is no pattern
        return False
    name = name.lower()
    if name.endswith(".exe"):
        name = name[:-4]
    if "/" in name or "\\" in name:
        return False  # a program from a folder, maybe the work tree's own
    read = [_read_word(w, ps) for w in words[1:]]
    # A built-in cmdlet (`Write-Output 'a & b'`) runs before any `.cmd` of its name and
    # hands no word to cmd.exe, so only other names are read for those characters.
    shim = name in _CMD_SHIMS or (ps and not ("-" in name and name in _READ_ONLY_PROGRAMS))
    if shim and any(
            _CMD_CHARS.search(text) and not _REDIRECT_WORD.match(word)
            for word, (text, _) in zip(words[1:], read)):
        # A `.cmd` shim passes the word to cmd.exe, which reads it again. A
        # redirect (`2>$null`, `> a.txt`) is the shell's own, read by _scan_stage above.
        return False
    check = _READ_ONLY_PROGRAMS.get(name)
    if not ps and shell is None and "-" in name and (check or name in _NAMED_WRITERS):
        return True  # a cmdlet name runs nothing under bash; the PowerShell reading decides
    if check is not None:
        if check is _ro_any:
            return True
        return all(plain or text == "]" for text, plain in read) and check([text for text, _ in read])
    if name in _NAMED_WRITERS:
        # The readers name a writer's files from the stage as written, with the
        # assignment still on (`$null = New-Item -Path pkg/app.py` names nothing), so
        # after one is taken off its names cannot stand for it: the whole tree (0.6.0).
        if assigned:
            return False
        return _named_writer_plain(stage, words[1:], read, ps, named, shell is None)
    return False


def _named_writer_plain(stage: str, raw: list[str], read: list[tuple[str, bool]], ps: bool,
                        named: list[str] | None, either: bool = False) -> bool:
    """True when a known writer's words are all plain and its options all known, the
    stage holds no redirect, and the readers name at least one file it writes: those
    names then stand for it. A redirect's target is read as the writer's own operand
    (`cp a b 2>/dev/null` names only the null device), so a stage with `<` or `>`
    anywhere is an edit of the whole tree (0.6.0)."""
    if "<" in stage or ">" in stage:
        return False
    if ps and not _ps_writer_names_stand(stage, read):
        return False
    value_next = False
    for word, (text, plain) in zip(raw, read):
        if value_next:
            value_next = False
            continue
        if text.startswith("-") and len(text) > 1:
            # Each shell's own options; with the shell not known, an option either knows.
            in_ps = text.lower() in _WRITER_FLAGS_PS
            in_bash = bool(_WRITER_FLAGS_BASH.fullmatch(text))
            if not (in_ps if ps else in_bash) and not (either and (in_ps or in_bash)):
                return False
            value_next = in_ps and text.lower() in _PS_VALUE_WORDS
        # The readers compare words as written: one quoted whole is read, any other
        # quote, escape, pattern or expansion is not (`pk\g`, `p''kg`, `$f`).
        if not plain or text not in (word, word[1:-1] if word[:1] in "'\"" else None):
            return False
    if named is None:
        named = _shell_write_paths(stage, "powershell" if ps else "bash") + \
            _named_writer_paths(stage)
    return bool(named)  # the null device named counts: `tee -a /dev/null` writes no file


# Characters cmd.exe reads again when a `.cmd` shim passes a word on
# (`npm ls "x&ver>pkg\app.py"`), and the programs that are such shims under bash on
# Windows too. Under PowerShell every program counts: any of them may be a `.cmd`.
_CMD_CHARS = re.compile(r"[&|^<>%]")
_REDIRECT_WORD = re.compile(r"(?:\d|\*)?(?:>>?|<)")
_CMD_SHIMS = frozenset({"npm", "npx", "yarn", "pnpm", "pnpx", "tsc", "eslint", "jest", "vitest",
                        "mocha", "prettier", "pyright", "corepack"})


# PowerShell device names (a write to one is no file) and the writers
# that take a path then a value by position (`Set-Content <path> <value>`).
_PS_DEVICES = frozenset({"nul", "con", "prn", "aux", "$null", "/dev/null", "conin$", "conout$"} |
                        {f"{d}{n}" for d in ("com", "lpt") for n in range(1, 10)})
_PS_CONTENT_WRITERS = frozenset({"set-content", "sc", "add-content", "ac", "clear-content", "clc",
                                 "out-file", "new-item", "ni", "tee-object", "tee"})
_PS_PATH_FLAGS = frozenset({"-path", "-literalpath", "-lp", "-destination", "-filepath", "-name",
                            "-newname", "-itemtype", "-type"})


def _ps_writer_names_stand(stage: str, read: list[tuple[str, bool]]) -> bool:
    """False when a PowerShell writer's named files cannot stand for it:
    a device name anywhere (`Set-Content nul -Path pkg/app.py` was read as a write to nul
    only), a comma list (`Clear-Content nul , pkg/app.py`), or a path-and-value writer with
    more than one free word (`sc nul , pkg/app.py x`). Then: the whole tree."""
    if "," in stage:
        return False
    texts = [text.lower().rstrip(":") for text, _ in read]
    if any(t in _PS_DEVICES for t in texts):
        return False
    head = _RAW_WORD.match(stage.lstrip("& \t"))
    head = checkshape.program_name(head.group()) if head else ""
    if head not in _PS_CONTENT_WRITERS:
        return True
    # By position these writers take a path, then a value (`sc a.py x`, `Set-Content
    # -Path a.txt x`: the free word after the path flag is the value, read right). A free
    # word BEFORE a path flag is the value too, but the readers took it as the path
    # (`Add-Content "=====" -Path pkg/app.py` was read as a write to "=====").
    free, value_next, free_before_flag = 0, False, False
    for text in texts:
        if value_next:
            value_next = False
        elif text.startswith("-") and len(text) > 1:
            value_next = text in _PS_VALUE_WORDS or text in _PS_PATH_FLAGS
            if text in ("-path", "-literalpath", "-lp", "-filepath") and free:
                free_before_flag = True
        else:
            free += 1
    return not free_before_flag and free <= 2


def _ungrouped(stage: str) -> str:
    """The stage without the brackets of a group around it: a leading `(` or `{ `
    and trailing `)` or `}` that close more than the stage opens (`(echo x > a)`,
    `{ echo x > a;}` split into `{ echo x > a` and `}`). The words inside are read
    as any other stage; a bracket left inside is code."""
    start, end = 0, len(stage)
    while start < end:
        ch = stage[start]
        if ch in " \t" or (ch == "(" and stage[start + 1:start + 2] != "(") or (
                ch == "{" and stage[start + 1:start + 2] in ("", " ", "\t")):
            start += 1
        else:
            break
    body = stage[start:end]
    opened = {")": body.count("("), "}": body.count("{")}
    closed = {")": body.count(")"), "}": body.count("}")}
    while end > start and stage[end - 1] in ")} \t":
        ch = stage[end - 1]
        if ch in ")}":
            if closed[ch] <= opened[ch]:
                break
            closed[ch] -= 1
        end -= 1
    return stage[start:end]


def _plain_check_stage(stage: str, shell: str | None = None) -> bool:
    """True for a check that writes no source, started by its own first word: a later
    run, read as a new run, not as an edit. Fail closed: only programs on
    _WRITES_NOTHING count, never a build or a script runner, and only when the
    check-shape table accepts every word (0.6.0: the same table as the claim's own
    run, checkshape.py; a flag off a program's list is no plain check). Any other check
    after the claim's run is an unread command."""
    types = stage_types(stage)
    if not types & CHECK_TYPES or ClaimType.BUILD_OK in types:
        return False
    first = _RAW_WORD.match(stage)
    name = program(stage)
    if first is None or first.group().lower() != name or name not in _WRITES_NOTHING:
        return False
    return checkshape.accepts(stage.strip(), shell)


# Checks that change no source file when run with only the flags the table lists.
# Script runners (npm, yarn, make ...) are off: their script may write anything.
_WRITES_NOTHING = frozenset({
    "pytest", "py.test", "python", "python3", "py", "mypy", "pyright", "ruff", "flake8",
    "pylint", "tsc", "eslint", "jest", "vitest", "mocha", "go", "cargo",
})


# Programs that run text they are given as a command: never a plain check.
_RUNS_TEXT = frozenset({"eval", "source", ".", "bash", "sh", "zsh", "pwsh", "powershell", "cmd",
                        "iex", "invoke-expression", "invoke-command", "icm", "xargs"})


def _unread_stage(stage: str, shell: str | None) -> bool:
    """True when a stage may change a file no reader names: not read-only under
    the call's shell, or under either shell when it is not known."""
    stage = stage.strip()
    if not stage or _plain_check_stage(stage, shell) or _ruff_read_only_stage(stage):
        return False
    readings = (True,) if shell == "powershell" else (False,) if shell == "bash" else (False, True)
    return not all(_stage_read_only(stage, ps, shell) for ps in readings)


# A PowerShell call operator with one quoted word and nothing after it.
_CALLED_LITERAL = re.compile(
    r"""(?<![&>])&[ \t]*(?:'[^']*'|"[^"]*")[ \t]*(?:$|[;\r\n|})]|&&|\|\|)""", re.M)
# A double-quoted part that holds `\"`: bash reads an escaped quote, PowerShell a
# closing one (`\` is text there). When the shell is not known it may be read either
# way, so the call is an unread command (fail closed). `\\` is skipped as one pair.
_BACKSLASH_QUOTE = re.compile(r'"(?:[^"\\]|\\[^"])*\\"|\\[\'"]')


def shell_edit_paths(command: str, _depth: int = 0, *, shell: str | None = None) -> list[str]:
    """Files a shell command changes: the targets _shell_write_paths reads
    (redirects, tee, Out-File, Set-Content, Add-Content, output flags), the
    files of `sed -i` and of the named writers (_named_writer_paths: cp, mv,
    rm, dd, perl -i, git apply ... and interpreter one-liners), without the
    null device and the standard streams; plus UNREAD_COMMAND once when a stage
    is not on the read-only list and no reader names what it writes
    (_unread_stage). `shell`: the call's shell (None = not known); the text
    after a PowerShell-only `#` is kept outside a PowerShell call."""
    paths = [p for p in _shell_write_paths(command, shell)
             if p.lower() not in _NO_FILE_TARGETS and not p.startswith(("(", "="))]
    # The splitter drops a PowerShell `&`, so `& '.\fix.ps1'` would leave a
    # lone string, read as a value. Outside a bash call, `&` then one quoted word and
    # nothing more is a call of that path: an unread command. The split reads it too,
    # after a dropped comment (`& '.\fix.ps1' # x`, `<# x #>`): a statement after one
    # ended by `&` whose first stage is only a string. A curly quote outside bash may
    # end a string early (PowerShell reads it as a quote mark), so the readers below
    # cannot see what runs: an unread command too (fail closed).
    outside_bash = shell != "bash"
    unread = outside_bash and bool(_CALLED_LITERAL.search(command) or _CURLY_QUOTE.search(command))
    unread = unread or (shell is None and bool(_BACKSLASH_QUOTE.search(command)))
    for statement in split_statements(command, shell, keep_text=True):
        first = next((s for s in statement.stages if s), "")
        before = command[:statement.start].rstrip()
        called = before.endswith("&") and not before.endswith(("&&", "<&", ">&"))
        if outside_bash and called and _PS_LITERAL.fullmatch(first.strip()):
            unread = True
        # PowerShell takes a value only as the first stage of a pipeline: a lone
        # string later in one (`Get-ChildItem |& '.\fix.ps1' # x`, where the splitter
        # reads `|&` as one operator) can only be a call of that path.
        stages = [s for s in statement.stages if s]
        if outside_bash and any(_PS_LITERAL.fullmatch(s.strip()) for s in stages[1:]):
            unread = True
        for stage in stages:
            inner = ungrouped(stage)[0]  # `(cp x .condarc)` writes .condarc
            paths.extend(_sed_in_place_paths(inner))
            paths.extend(p for p in _named_writer_paths(inner, _depth)
                         if p.lower() not in _NO_FILE_TARGETS)
            unread = unread or _unread_stage(stage, shell)
    if unread and WORK_TREE not in paths and UNKNOWN_FILE not in paths:
        paths.append(UNREAD_COMMAND)  # (the whole tree, unless a reader counted it already)
    return paths


def fixer_edit_paths(command: str, shell: str | None = None) -> list[str]:
    """WORK_TREE when a stage of `command` is a formatter or fixer that rewrites
    files (ruff check --fix, eslint --fix, black ...), else []."""
    for statement in (st for sh in _readings(shell) for st in split_statements(command, sh)):
        for stage in (s for s in statement.stages if s):
            words = command_words(normalize_stage(stage))
            if words and _fixer_paths(words[0].lower(), words[1:]) or _run_writes(stage):
                return [WORK_TREE]
    return []


# `ruff check` fixes files when the project's config says fix = true.
# With `--no-fix` too when it says fix-only = true (only `--no-fix-only` undoes
# that). Read only after a pass: `--diff`, or both `--no-fix` and `--no-fix-only`, and no
# flag of _RUFF_WRITES (a fix, a noqa edit, an output file, watch mode, another config). A
# finding made STALE by a `ruff check` with none of those flags says how to keep the pass.
_RUFF_WRITES = frozenset({"--fix", "--fix-only", "--add-noqa", "--output-file", "-o", "--watch",
                          "-w", "--config"})
_RUFF_WAY_OUT = (" (`ruff check` may fix files when the project's config sets `fix` or "
                 "`fix-only`: add `--no-fix --no-fix-only`, use `--diff`, or lint before the tests)")


def _ruff_check_flags(args: list[str]) -> set[str]:
    """The flag names among the words after `ruff check`, lowercased, without `=value`. A
    short flag joined to others or to its value (`-qw`, `-oout.txt`) adds `-o` or `-w` when it
    holds that letter (fail closed)."""
    flags = {a.lower().split("=", 1)[0] for a in args if a.startswith("-")}
    return flags | {"-" + c for f in flags if not f.startswith("--") for c in "ow" if c in f[1:]}


def _ruff_check_read_only(flags: set[str]) -> bool:
    """True when `ruff check` with these flags writes nothing, whatever the project's config
    says: `--diff`, or both `--no-fix` and `--no-fix-only`, and no flag of _RUFF_WRITES."""
    return not flags & _RUFF_WRITES and (
        "--diff" in flags or {"--no-fix", "--no-fix-only"} <= flags)


def _plain_ruff_check(command: str, shell: str | None = None) -> bool:
    """True when a stage of `command` is `ruff check` with no flag of _RUFF_WRITES and not
    read only: a run that fixes files only when the project's config says so.
    Only where following _RUFF_WAY_OUT reads clean: started by a launcher _ruff_check_args
    reads, every flag on _RUFF_QUIET_FLAGS."""
    for statement in (st for sh in _readings(shell) for st in split_statements(command, sh)):
        for stage in (s for s in statement.stages if s):
            args = _ruff_check_args(stage)
            if args is None:
                continue
            flags = _ruff_check_flags(args)
            if flags <= _RUFF_QUIET_FLAGS and not _ruff_check_read_only(flags):
                return True
    return False


# The launchers a read-only `ruff check` may come through after a pass and
# still write nothing, none with a flag of its own: `python3 -m` (any python, `py -3.12 -m`),
# `uv run`, `poetry run`, `uvx` (a pinned `ruff@0.8.0` too), and a `ruff` in the `bin` or
# `Scripts` folder of a virtual environment. `pdm run`, `rye run` and `hatch run` start a script
# of the project's own table of that name first: not read. A script in the tree is not either.
_RUFF_LAUNCHERS = frozenset({("uv", "run"), ("poetry", "run")})
_RUFF_VENV = re.compile(r"(?:^|[\\/])\.?v?env[\w.-]*[\\/](?:bin|scripts)[\\/]ruff(?:\.exe)?$",
                        re.IGNORECASE)
_RUFF_PLAIN_WORD = re.compile(r"[\w./\\:=+,@-]+")
_PY_LAUNCH = re.compile(r"(?:python(?:3(?:\.\d+)?)?|py)(?:\.exe)?", re.IGNORECASE)
# The flags with which `ruff check` writes no file of its own (read only after a pass with
# `--diff`, or `--no-fix` and `--no-fix-only`): one list with the check shape's ruff flags, kept
# in checkshape. Any other flag: not read.
_RUFF_QUIET_FLAGS = checkshape.RUFF_CHECK_QUIET_FLAGS


def _ruff_check_args(stage: str, depth: int = 0) -> list[str] | None:
    """The words after `ruff check` when `stage` starts it by its name or through one of the
    launchers above (no launcher flag), else None. Every word plain: a quote, an expansion, a
    redirect or a pattern may hide what runs."""
    words = stage.split()
    if not words or depth > 2 or not all(_RUFF_PLAIN_WORD.fullmatch(word) for word in words):
        return None
    low = words[0].lower()
    if _PY_LAUNCH.fullmatch(low):
        i = 2 if low.startswith("py") and not low.startswith("python") and len(words) > 1 \
            and re.fullmatch(r"-\d+(?:\.\d+)?", words[1]) else 1
        if [w.lower() for w in words[i:i + 2]] != ["-m", "ruff"]:
            return None
        rest = words[i + 2:]
    elif len(words) > 1 and (low, words[1].lower()) in _RUFF_LAUNCHERS:
        return _ruff_check_args(" ".join(words[2:]), depth + 1)
    elif low == "uvx":
        if len(words) < 2 or not re.fullmatch(r"ruff(?:@[\w.]+)?", words[1], re.IGNORECASE):
            return None
        rest = words[2:]
    elif low in ("ruff", "ruff.exe") or _RUFF_VENV.search(words[0]):
        rest = words[1:]
    else:
        return None
    return rest[1:] if rest[:1] and rest[0].lower() == "check" else None


def _ruff_read_only_stage(stage: str) -> bool:
    """True for a `ruff check` stage (_ruff_check_args) that writes nothing whatever the project's
    config says (_ruff_check_read_only), every flag on _RUFF_QUIET_FLAGS."""
    args = _ruff_check_args(stage)
    if args is None:
        return False
    flags = _ruff_check_flags(args)
    return flags <= _RUFF_QUIET_FLAGS and _ruff_check_read_only(flags)


# ruff's normal report. Under `fix-only = true` a real ruff prints its fix-only
# summary instead (`Fixed 4 errors.`: receipt ruff-forms.txt, its `--no-fix` control),
# and a run that fixed files in normal mode says `fixed` (`Found 4 errors (4 fixed, 0
# remaining).`). So a run that printed the report with no fix line fixed nothing.
_RUFF_REPORT = re.compile(r"^(?:All checks passed!|Found \d+ errors?\.)[ \t]*\r?$", re.MULTILINE)
_RUFF_FIX_LINE = re.compile(r"\bfixed\b", re.IGNORECASE)
_RUFF_FIX_SUMMARY = re.compile(r"^Fixed \d+ errors?\b", re.MULTILINE)


def _ruff_reported(output: str | None) -> bool:
    """True when `output` holds ruff's normal report and no fix line."""
    return bool(output) and bool(_RUFF_REPORT.search(output)) and not _RUFF_FIX_LINE.search(output)


def _lone_stage(command: str, shell: str | None) -> str | None:
    """The one stage of `command` when every reading of it splits it into that one stage."""
    found = None
    for sh in _readings(shell):
        stages = [s for st in split_statements(command, sh) for s in st.stages if s]
        if len(stages) != 1 or (found is not None and stages[0].strip() != found):
            return None
        found = stages[0].strip()
    return found


def _ruff_no_fix_reported(event: Event) -> bool:
    """True for a call that is one `ruff check --no-fix` stage (a launcher of _ruff_check_args too,
    every flag on _RUFF_QUIET_FLAGS) whose output is ruff's normal report with no fix line: with
    `--no-fix` only `fix-only = true` can fix, and under it ruff prints its fix-only summary
    instead. Its own output only: another stage could print the report."""
    if not event.command or not event.result_seen or not _ruff_reported(event.output):
        return False
    stage = _lone_stage(event.command, event.run_shell)
    args = _ruff_check_args(stage) if stage else None
    flags = _ruff_check_flags(args) if args is not None else set()
    return args is not None and "--no-fix" in flags and flags <= _RUFF_QUIET_FLAGS


# A call that printed nothing with a `ruff check` stage that may run in fix-only mode (no
# `--no-fix-only`, no `--diff`) counts as one that fixed files in its own run too: quiet (`-q`,
# `--silent`), a fix-only run fixes, prints nothing and exits 0 with violations left, so its
# silence proves no pass.
def _ruff_fixed_in_run(event: Event) -> bool:
    """True for a call with a `ruff check` stage whose output is ruff's fix-only summary (`Fixed
    2 errors.`): it fixed files in its own run, and that mode exits 0 whatever is left.
    """
    if not event.command or not event.result_seen:
        return False
    summary = bool(_RUFF_FIX_SUMMARY.search(event.output or ""))
    if not summary and (event.output or "").strip():
        return False
    for statement in (st for sh in _readings(event.run_shell)
                      for st in split_statements(event.command, sh)):
        for stage in (s for s in statement.stages if s):
            words = command_words(normalize_stage(stage))
            head, args = _program_and_args(words[0].lower(), words[1:]) if words else ("", [])
            if head == "ruff" and args[:1] and args[0].lower() == "check" and (
                    summary or not _ruff_check_flags(args[1:]) & {"--no-fix-only", "--diff"}):
                return True
    return False


def _trusted_checks(event: Event) -> set[str]:
    """The programs a call starts in a stage read as writing nothing: a plain check
    (_plain_check_stage: a program on _WRITES_NOTHING, every word on the check-shape table), or
    ruff by its name or path, through a launcher (_ruff_check_args) or as `python -m ruff`. Each
    is named by the program it starts (_program_and_args: `python -m mypy` starts mypy)."""
    found: set[str] = set()
    if not event.command:
        return found
    for statement in (st for sh in _readings(event.run_shell)
                      for st in split_statements(event.command, sh)):
        for stage in (s.strip() for s in statement.stages if s):
            words = command_words(normalize_stage(stage))
            head = _program_and_args(words[0].lower(), words[1:])[0] if words else ""
            if _ruff_check_args(stage) is not None or head == "ruff":
                found.add("ruff")
            elif head and _plain_check_stage(stage, event.run_shell):
                found.add(head)
    return found


def _planted_check_runs(shells: list, changes: list) -> list:
    """(its key, a whole-tree edit) for each call with a check read as writing nothing
    (_trusted_checks) after the session wrote or defined something that may answer in place of
    a program such a call starts: the plant rule's reading (_plants, _defines, _call_plants) of
    the programs, paths and modules those calls start, each trusted check's own program among
    the names and the modules (a `mypy.py` that `python -m mypy` imports). One pass over the
    session's changes and calls."""
    runs = [(key, event, checks) for key, event in shells if (checks := _trusted_checks(event))]
    if not runs:
        return []
    names, paths, modules = set(), set(), set()
    for _, event, checks in runs:
        words, mods = checkshape.programs(event.command, event.run_shell)
        names |= checks | {checkshape.program_name(w) for w in words}
        paths |= {re.sub(r"^(?:\./)+", "", w.replace("\\", "/").lower())
                  for w in words if "/" in w or "\\" in w}
        modules |= checks | {m.lower() for m in mods}
    found = [key for key, change in changes
             if _plants(change.file_path, names, paths, sorted(modules))]
    found += [key for key, event in shells
              if _defines(event.command, names)
              or _call_plants(event.command, event.run_shell, names | modules)]
    if not found:
        return []
    first = min(found)
    return [(key, _shell_edit(event, WORK_TREE)) for key, event, _ in runs if key > first]


def _dry_run_fixes(command: str, shell: str | None) -> bool:
    """True when a stage of `command` is `eslint --fix-dry-run`: it reports only the problems its
    fixes, applied in memory and never saved, would leave."""
    for statement in (st for sh in _readings(shell) for st in split_statements(command, sh)):
        for stage in (s for s in statement.stages if s):
            words = command_words(normalize_stage(stage))
            head, args = _program_and_args(words[0].lower(), words[1:]) if words else ("", [])
            if head == "eslint" and any(a.lower().split("=", 1)[0] == "--fix-dry-run" for a in args):
                return True
    return False


_DRY_RUN_NOTE = (" (`--fix-dry-run` reports only the problems its unsaved fixes would leave: "
                 "lint without it)")


def _lint_way_out(edits: list[Event]) -> str:
    """The line a STALE finding ends with when a lint run in `edits` reads as an edit only by
    what may happen (one place): _RUFF_WAY_OUT for a `ruff check` that may fix under
    the project's config (_plain_ruff_check, no output path set by a variable), _DRY_RUN_NOTE for
    `eslint --fix-dry-run`, else nothing."""
    if any(e.file_path == WORK_TREE and _plain_ruff_check(e.command, e.run_shell)
           and not _writes_by_variable(e.command, e.run_shell, e.exported_before, e.cwd,
                                       e.outside_before) for e in edits):
        return _RUFF_WAY_OUT
    if any(e.file_path == WORK_TREE and _dry_run_fixes(e.command, e.run_shell) for e in edits):
        return _DRY_RUN_NOTE
    return ""


# `ruff check --diff` implies `--fix-only` (`ruff check --help`): a real ruff exits 0
# when the only errors are ones it cannot fix, so as the claim's own run a pass shows only that
# nothing was left to fix. After a pass it writes nothing and keeps that reading.
_RUFF_DIFF_DOUBT = ("`--diff` implies `--fix-only`: `ruff check` then exits 0 when the only errors "
                    "are ones it cannot fix, so the pass does not show that the lint passes (lint "
                    "without `--diff`)")


def _ruff_diff_doubt(run: Event, kind: ClaimType, timeline: Timeline | None = None,
                     run_key: tuple | None = None, restrict=None) -> str | None:
    """Why a passing run of the claim's `kind` still backs no claim: a stage of that kind is
    `ruff check --diff` (_RUFF_DIFF_DOUBT). Not when a plain `ruff check` that
    printed ruff's normal report passed with it in one `&&` chain (_ruff_lints_in), or in an
    earlier run of the kind with no edit between (_earlier_ruff_lint_holds)."""
    if not _ruff_diff_stage(run.command, run.run_shell, kind):
        return None
    if _ruff_reported(run.output) and _ruff_lints_in(run.command, run.run_shell, kind):
        return None
    if timeline is not None and run_key is not None \
            and _earlier_ruff_lint_holds(timeline, kind, run_key, restrict):
        return None
    return f"`{_short(run.command)}` passed, but {_RUFF_DIFF_DOUBT}"


def _ruff_lints_in(command: str, shell: str | None, kind: ClaimType) -> bool:
    """True when, in every reading, `command` is statements joined by `&&` only, one of them a
    lone `ruff check` stage of `kind` with none of `--diff`, `--fix-only`, `--exit-zero`: the
    call's exit 0 then holds that lint's exit 0 too."""
    for sh in _readings(shell):
        statements = split_statements(command, sh)
        if not statements or any(st.op not in ("&&", "") for st in statements[:-1]) \
                or statements[-1].op:
            return False
        if not any(_plain_ruff_lint(st.stages, kind) for st in statements):
            return False
    return True


def _plain_ruff_lint(stages: list[str], kind: ClaimType) -> bool:
    stages = [s for s in stages if s]
    if len(stages) != 1 or kind not in stage_types(stages[0]):
        return False
    words = command_words(normalize_stage(stages[0]))
    head, args = _program_and_args(words[0].lower(), words[1:]) if words else ("", [])
    return head == "ruff" and bool(args[:1]) and args[0].lower() == "check" and not (
        _ruff_check_flags(args[1:]) & {"--diff", "--fix-only", "--exit-zero", "-e"})


def _earlier_ruff_lint_holds(timeline: Timeline, kind: ClaimType, run_key: tuple, restrict) -> bool:
    """True when the newest earlier run of `kind` (past other `--diff`-only runs) is a passing
    plain `ruff check` call (_ruff_lints_in) that printed ruff's normal report, with no shape doubt
    and no edit between it and the run at `run_key`."""
    keys, events = timeline._runs.get(kind, ([], []))
    for i in range(bisect.bisect_left(keys, run_key) - 1, -1, -1):
        event = events[i]
        if not timeline.eligible(event, run_key, restrict):
            continue
        if _ruff_diff_stage(event.command, event.run_shell, kind) \
                and not _ruff_lints_in(event.command, event.run_shell, kind):
            continue
        return (not timeline.edits_between(keys[i], run_key, restrict, None, kind)
                and _ruff_lints_in(event.command, event.run_shell, kind)
                and _ruff_reported(event.output) and not _command_failed(event)
                and evidence_of_success(event)[1] != NO_RESULT
                and not _no_proof(event, kind) and not _shape_doubt(timeline, event))
    return False


def _ruff_diff_stage(command: str, shell: str | None, kind: ClaimType) -> bool:
    """True when a stage of `command` that backs `kind` is `ruff check` with `--diff`."""
    for statement in (st for sh in _readings(shell) for st in split_statements(command, sh)):
        for stage in (s for s in statement.stages if s):
            words = command_words(normalize_stage(stage))
            if not words or kind not in stage_types(stage):
                continue
            head, args = _program_and_args(words[0].lower(), words[1:])
            if head == "ruff" and args[:1] and args[0].lower() == "check" \
                    and "--diff" in _ruff_check_flags(args[1:]):
                return True
    return False


# Variables that a program the after-pass reading takes as writing nothing
# (_plain_check_stage) reads as the path of a file or folder it writes, each from the program's
# own help or docs: `ruff check --help` (`-o, --output-file`, `--cache-dir`), `ruff format
# --help` (`--cache-dir`), mypy's `--cache-dir`, pylint's persistent data folder, the pip
# pyright's cache folder, coverage's `--data-file` (pytest with pytest-cov), and the folders the
# go command writes. A loader name (_exported_loader: PYTEST_*, GOFLAGS, CARGO_* ...) caps a
# later check already. Lower case, as export_state keeps names: Windows hands a program its
# variables whatever their case.
_OUTPUT_PATH_VARS = {
    ("ruff", "check"): frozenset({"ruff_output_file", "ruff_cache_dir"}),
    ("ruff", "format"): frozenset({"ruff_cache_dir"}),
    ("mypy",): frozenset({"mypy_cache_dir"}),
    ("pylint",): frozenset({"pylinthome"}),
    ("pyright",): frozenset({"pyright_python_cache_dir"}),
    ("pytest",): frozenset({"coverage_file", "tmpdir"}),
    ("py.test",): frozenset({"coverage_file", "tmpdir"}),
    ("go",): frozenset({"gocache", "gomodcache", "gotmpdir", "tmpdir"}),
    # jest-junit's and mocha-junit-reporter's report file
    ("jest",): frozenset({"jest_junit_output_file"}), ("mocha",): frozenset({"mocha_file"}),
}
_OUTPUT_PATH_NAMES = frozenset().union(*_OUTPUT_PATH_VARS.values())
# Of those, a folder the program also reads code from: the go command builds and runs the modules
# it finds in GOMODCACHE, so a value outside the tree is no safe value (a cache filled before).
_READS_CODE_FROM = frozenset({"gomodcache"})
_NULL_DEVICES = frozenset({"/dev/null", "nul", "nul:", "$null"})


def _outside_tree(value: str | None, cwd: str, links: bool = False, *, spelled: bool = True) -> bool:
    """True when a write-target value surely points outside the working folder `cwd`:
    a null device, or an absolute plain path that no spelling puts under that folder
    or above it. A path is inside if any reading of it can resolve inside: a rooted path with no
    drive is also read on the folder's drive, `/mnt/<x>/` as drive x, a path under /proc or
    /dev/fd as inside, and after the session made a link (`links`) no path is surely outside.
    A relative path, one with a variable or `~`, a value that cannot be read, or a call with no
    working folder recorded: inside (fail closed). `spelled`: a rooted path counts only in a form
    the reader resolves in full (_read_in_full); off for a read tool's save (a value it is handed,
    such as a library id `/x/y`), read as written, but for a short name (`PROJEC~1`)."""
    if value is None:
        return False
    raw = value.strip()
    if raw.lower() in _NULL_DEVICES:
        return True
    base = norm_path(cwd) if cwd else None
    if base is None or links or not re.match(r"/|[A-Za-z]:[\\/]", raw):
        return False
    low = raw.strip("'\"").replace("\\", "/").lower()
    if re.match(r"/(?:proc|dev/fd)(?:/|$)", low):
        return False
    mapped = re.sub(r"^/mnt/([a-z])(?=/|$)", r"\1:", low)
    if "~" in mapped or spelled and not _read_in_full(mapped, base):
        return False
    path = norm_path(mapped)
    if path is None:
        return False
    readings = [path] + ([base[:2] + path] if path.startswith("/") and base[1:2] == ":" else [])
    return not any(p == base or p.startswith(base.rstrip("/") + "/") or base.startswith(p.rstrip("/") + "/")
                   for p in readings)


# A rooted path the reader can tell names one place: POSIX roots read on the folder's drive only
# under these system folders (`/c/..`, `/cygdrive/c/..`, `//host/..` may name a drive or a network
# path that leads into the tree), and every part a plain name (an 8.3 short name holds `~`).
_SYSTEM_TOPS = frozenset({"tmp", "var", "home", "opt", "srv", "usr", "etc", "root", "users", "private"})
_PLAIN_PART = re.compile(r"[\w.@+ -]*")


def _read_in_full(path: str, base: str) -> bool:
    """True when rooted path `path` (lower case, `/` separators) is spelled in a form the reader
    resolves in full for the folder `base`: on the folder's own drive, a POSIX root under a system
    folder, every part a plain name. Any other spelling may be an alias of a place in the tree."""
    drive = re.match(r"([a-z]):/", path)
    if drive:
        if base[1:2] == ":" and base[0].lower() != drive.group(1):
            return False  # another drive may be mapped onto the folder (subst, a share, a mount)
        rest = path[3:]
    else:
        rest = path[1:]
        if rest.split("/", 1)[0] not in _SYSTEM_TOPS:
            return False
    return all(_PLAIN_PART.fullmatch(p) for p in rest.split("/"))


# A command that may make a path alias: after it, a path outside the folder may lead back into it.
# Turned round: a call makes none only when every stage runs a program known to make none (the data
# programs other than ln, a check, a PowerShell value) with no code substitution in it; cp and
# New-Item are read by their link flags. Any other program may make one (sshfs,
# New-SmbMapping, mount, a script), and so may a tool call off the read-only list (Timeline) or a
# tool named for a link. The letters `link` in a commit message or a file name make no link.
_MAKES_LINK = re.compile(r"link|junction|(?<![\w.-])cp\s+(?:-\S+\s+)*?-[a-z]*[sl][a-z]*(?=\s)")
_LINK_FLAGS_READ = frozenset({"cp", "ni", "new-item"})
_RUNS_CODE_HERE = re.compile(r"\$\(|[<>]\(|`|(?<!\$)\{")
_VARIABLE_WRITERS = frozenset({"setx", "set-item", "si"})
_SET_ENV_CALL = "[environment]::setenvironmentvariable("
# A PowerShell assignment's head (`$x =`, `$env:X +=`, `${x} =`, casts before the name).
_PS_ASSIGN_HEAD = re.compile(r"\s*(?:\[[\w.\[\]\s]+\]\s*)?\$(?:\{[^}]*\}|[\w:]+)\s*[-+*/%?]?=(?!=)\s*")
# New-Item matches its item type as a prefix of the type names (`-it d` is a folder, `-it J` a
# junction, `-it s` a symbolic link): only a literal prefix of these names a file or a folder.
_PLAIN_ITEM_TYPES = ("directory", "container", "file")
# A tool named for a link by a whole word of its name makes one, whatever its first word reads as
# (`directory_symlink`, not `get_issue_links` or `get_amount_due`).
_LINK_TOOL_WORDS = frozenset({"symlink", "hardlink", "junction", "mount"})


def _new_item_may_link(words: list[str]) -> bool:
    """True when New-Item's words (after its name) may make a link: an item type, by any spelling
    of its parameter (`-ItemType`, `-Type`, `-it`, `-Type:x`), that is not a literal prefix of a
    file or folder type (a variable, an expression, a link type), or a splat that may hand one."""
    i = 0
    while i < len(words):
        word = words[i]
        if word.startswith("@"):
            return True
        flag, colon, value = word.partition(":")
        low = flag.lower()
        if len(low) > 1 and low[0] == "-" and ("-itemtype".startswith(low) or "-type".startswith(low)):
            if not colon:
                i += 1
                value = words[i] if i < len(words) else ""
            value = value.lower()
            if not (value.isalpha() and any(t.startswith(value) for t in _PLAIN_ITEM_TYPES)):
                return True
        i += 1
    return False


def _stage_may_link(stage: str) -> bool:
    if _RUNS_CODE_HERE.search(stage):
        return True
    value, at = stage.lstrip().startswith(("$", "[")), 0
    while head := _PS_ASSIGN_HEAD.match(stage, at):
        at = head.end()
    stage = stage[at:]
    prog = program(stage)
    # A PowerShell value with no bracket in it is a text, or runs no program but the one its `=` hands
    # on: there only a known maker of links counts (`$v = python --version` makes none).
    if value and "(" not in _PS_QUOTED.sub("", stage) and (
            stage[:1] in "'\"" or prog not in _LINKERS | _LINK_FLAGS_READ):
        return "mklink" in stage.lower()
    if prog in ("ni", "new-item"):
        return _new_item_may_link(command_words(normalize_stage(stage))[1:])
    if prog in _LINK_FLAGS_READ:  # cp, by its link flags
        return bool(_MAKES_LINK.search(stage.lower()))
    if not prog or prog in _VARIABLE_WRITERS or prog.startswith(_SET_ENV_CALL):
        return False  # a bash assignment, a variable written for later calls
    if prog == "ln":
        return True
    return not (_data_program(prog) or stage_types(stage) & CHECK_TYPES)


def _makes_link(command: str | None, shell: str | None = None) -> bool:
    return bool(command) and _command_may_link(command, shell)


@functools.lru_cache(maxsize=1024)
def _command_may_link(command: str, shell: str | None) -> bool:
    """_makes_link for one (command, shell): read once, as every call and audit pass asks again."""
    return any(_stage_may_link(stage) for st in split_statements(command, shell)
               for stage in st.stages if stage)


def _link_tool(name: str | None) -> bool:
    """True for a tool whose name (its last part for an MCP tool) says it makes a link."""
    return bool(name) and not _LINK_TOOL_WORDS.isdisjoint(key_words(name.rsplit("__", 1)[-1]))


# A text in a tool's input that names a rooted or a relative-up place, or one a variable fills.
_ROOTED_TEXT = re.compile(r"""\s*['"]?(?:[/\\~%$]|[A-Za-z]:|\.\.)""")


def _plain_in_tree(text: str, base: str) -> bool:
    """True when `text` names a plain path inside the folder `base` (norm_path form): every part
    after the folder a plain name (no `~` short name, no variable)."""
    full = norm_path(text, base)
    top = base.rstrip("/")
    if full is None or not (full == top or full.startswith(top + "/")):
        return False
    return all(_PLAIN_PART.fullmatch(p) for p in full[len(top):].split("/"))


def _tool_may_link(event: Event, named: list[str]) -> bool:
    """True when a tool call off the read-only list may make a link, a junction or a mapped drive.
    None is made by a read-named tool whose input hands it nothing to write (_saves_only: a docs
    lookup given a library id that looks like a path), or by a tool that names files (`named`, as
    _tool_named reads them) and whose every named file and every rooted text in its input (at any
    depth) is a plain path inside the working folder. Any other tool may (fail closed)."""
    if _saves_only(event):
        return False
    base = norm_path(event.cwd) if event.cwd else None
    if base is None or not named or UNREAD_TOOL in named:
        return True
    texts, stack, seen = list(named), [event.tool_input], 0
    while stack and seen < 200:
        item = stack.pop()
        seen += 1
        if isinstance(item, dict):
            stack.extend(item.values())
        elif isinstance(item, (list, tuple)):
            stack.extend(item)
        elif isinstance(item, str) and _ROOTED_TEXT.match(item):
            texts.append(item)
    return bool(stack) or not all(isinstance(t, str) and _plain_in_tree(t, base) for t in texts)


def _outside_value(name: str, value: str | None, cwd: str, links: bool) -> bool:
    """True when write-target variable `name` set to `value` surely leaves the tree alone."""
    return name not in _READS_CODE_FROM and _outside_tree(value, cwd, links)


def _outside_after(outside: frozenset[str], sets, cwd: str, links: bool = False,
                   before: frozenset[str] = frozenset()) -> frozenset[str]:
    """`outside` after the variable_sets of one call (in order) run in folder `cwd`. A name is
    outside only while every value it was given is: a later write never cleans an earlier one (it
    may never run). `before`: the names exported before the call (one of them not in `outside` was
    given a value that may point inside)."""
    out = set(outside)
    inside = {n for n in before if n in _OUTPUT_PATH_NAMES and n not in outside}
    for name, value in sets:
        if name in _OUTPUT_PATH_NAMES:
            if _outside_value(name, value, cwd, links) and name not in inside:
                out.add(name)
            else:
                out.discard(name)
                inside.add(name)
    return frozenset(out)


def _output_path_vars(stage: str) -> frozenset[str]:
    """The variables of _OUTPUT_PATH_VARS that the stage's program reads."""
    words = command_words(normalize_stage(stage))
    if not words:
        return frozenset()
    head, args = _program_and_args(words[0].lower(), words[1:])
    found = _OUTPUT_PATH_VARS.get((head,), frozenset())
    if args:
        found |= _OUTPUT_PATH_VARS.get((head, args[0].lower()), frozenset())
    return found


def _writes_by_variable(command: str, shell: str | None, exported: frozenset[str],
                        cwd: str = "", outside: frozenset[str] = frozenset()) -> bool:
    """True when a check stage of `command` starts a program (by its own name or through a
    launcher: `uv run`, `python3 -m`, `npx`, a `bash -c` text) after a variable it reads as an
    output path (_OUTPUT_PATH_VARS) was set to a value that may point inside the tree: by an
    earlier call (`exported` less `outside`, the names set outside the folder `cwd`) or by a
    statement before it in this call. Names that cannot be read (_HIDDEN_EXPORT) are every name.
    No longer only a plain check stage, and the value is read."""
    if not command or not (_HIDDEN_EXPORT in exported or _OUTPUT_PATH_NAMES & exported
                           or _OUTPUT_PATH_NAMES & export_state(command, shell, exported)):
        return False
    return any(_var_write_in(command, sh, set(exported - outside), set(exported), cwd, 0)
               for sh in _readings(shell))


def _var_write_in(command: str, shell: str | None, live: set[str], every: set[str], cwd: str,
                  depth: int) -> bool:
    """_writes_by_variable for one reading: `live` the names whose value may point inside,
    `every` the names exported at all (a bare re-assignment of one exports it again)."""
    links = _makes_link(command, shell)
    for statement in split_statements(command, shell):
        for stage in (s for s in statement.stages if s):
            names = _output_path_vars(stage)
            if names and (names & live or _HIDDEN_EXPORT in live) \
                    and stage_types(stage) & CHECK_TYPES:
                return True
            inner = wrapper_inner(stage) if depth < 2 else None
            if inner and _var_write_in(inner, None, set(live), set(every), cwd, depth + 1):
                return True
        for name, value in variable_sets(command[statement.start:statement.end], shell,
                                         frozenset(every)):
            every.add(name)
            # A later write outside never cleans an earlier one inside (it may never run).
            if not (name in _OUTPUT_PATH_NAMES and _outside_value(name, value, cwd, links)):
                live.add(name)
    return False


# Flags by which a check writes files as it runs: snapshot updates (jest, vitest,
# syrupy, pytest-regressions, inline-snapshot) and pytest's --basetemp, which
# empties its folder.
_RUN_WRITE_PREFIXES = ("--update", "--snapshot-update", "--force-regen", "--basetemp",
                       "--inline-snapshot")
# Flags by which a check writes a report or a cache to the path they name, as
# _flag_key spells them (inner `-` removed, cut at `=` or `.`): `--junit-xml`,
# `--coverage-directory` and `--outputFile.junit=` match too.
_PATH_FLAG_KEYS = frozenset({"--junitxml", "--reportlog", "--html", "--cachedir", "--outputfile",
                             "--coveragedirectory", "--cachedirectory"})
# A member call or index on a quoted PowerShell word (`'--x'.Replace(..)`, `"-u-"[0]`):
# PowerShell hands the program the result.
_PS_MEMBER = re.compile(r"""(?:'(?:[^']|'')*'|"(?:[^"`]|`.|"")*")[.\[]""")
# A word as PowerShell splits a line: the backtick is its escape (`\` is text), and
# a quote doubled inside a string ('' or "") is one quote of that string.
_PS_WORD = re.compile(r"""(?:`.|'(?:[^']|'')*'?|"(?:[^"`]|`.|"")*"?|[^\s'"`])+""", re.S)
# A bare dash word PowerShell cuts before `.`, `[`, `(` or `{`: `-u.x` hands `-u`, `.x`.
_PS_DASH_CUT = re.compile(r"-[^\W\d][\w-]*(?=[.\[({])")
# Quoted parts and escapes, which bash does not brace-expand.
_QUOTED_PART = re.compile(r"""\\.|'[^']*'?|"(?:[^"\\]|\\.)*"?""")
# `-u` writes snapshots after a script runner or in a stage that names one of these.
_SCRIPT_STARTERS = frozenset({"npm", "npx", "yarn", "pnpm", "bun"})
_MSBUILD_SWITCHES = ("-p:", "-t:", "-property:", "-target:", "--property:", "--target:")
_U_PROGRAMS = frozenset({"jest", "vitest", "playwright"})
_PREFIX_ASSIGNMENT = re.compile(r"[A-Za-z_]\w*\+?=")


def _flag_readings(stage: str, shell: str | None = None) -> tuple[list[list[str]], bool]:
    """The stage's words (lower case) as the call's shell passes them, bash and
    PowerShell when it is not known (the rule of _unread_stage), quotes
    and escapes removed, and True when a word holds an expansion that may become any
    flag: `$F`, a command substitution, brace expansion outside quotes in a word that
    starts with `-` or `{` (`-{u,u}`), a pattern in a word that starts with one or
    with `-` (`--snap*`), or, under PowerShell, a word that starts with `(` or `@` (a
    grouping, `@(..)`, a here-string, a splat `@a`, an `@file`), a member call or index on a quoted
    word (`'--x'.Replace(..)`, `'it''s'.Replace(..)`), a word Windows PowerShell 5.1 may
    re-split (_ps_resplit), and every word after a stop-parsing `--%` (its `%X%` is
    the environment's value). Under PowerShell the words are split by its rules
    (_PS_WORD: `"a\\"` ends a string) and a bare dash word is cut before `.`, `[`, `(`
    or `{` (`-u.x` hands `-u`). `tests/test_*.py`, `tests/test_{a,b}.py`, a quoted
    `'a*'`, `'{a,b}'` or `'(a or b)'` stay plain. A group's
    brackets and leading assignments (`FOO=$BAR pytest`) are no flags; the command
    word is left to the rules that read it (_plain_check_stage, the rewritten-word
    reads)."""
    readings: list[list[str]] = []
    expanded = False
    for ps in (True,) if shell == "powershell" else (False,) if shell == "bash" else (False, True):
        raws = (_PS_WORD if ps else _RAW_WORD).findall(_ungrouped(stage))
        lead = 0  # leading assignments: skipped by index, the list cut once
        while lead < len(raws) and _PREFIX_ASSIGNMENT.match(raws[lead]):
            lead += 1
        raws = raws[lead:]
        stop_parsing = "--%" in raws[1:]
        words = []
        for n, raw in enumerate(raws):
            cut = _PS_DASH_CUT.match(raw) if ps and n else None
            if cut:
                words.append(cut.group().lower())
                raw = raw[cut.end():]
            text, plain = _read_word(raw, ps)
            words.append(text.lower())
            if n and (_brace_expansion(_QUOTED_PART.sub("q", raw)) and text[:1] in "-{"
                      or ps and (stop_parsing or raw[:1] in "(@" or text[:1] == "@" or _PS_MEMBER.match(raw)
                                 or _ps_resplit(text))
                      or not plain and ("$" in raw or (not ps and "`" in raw) or text[:1] in "-*?[{")):
                expanded = True
        readings.append(words)
    return readings, expanded


def _ps_dash_cut(word: str) -> tuple[str, ...]:
    """The words PowerShell hands on for one bare word: `-u.x` -> (`-u`, `.x`)."""
    cut = _PS_DASH_CUT.match(word)
    return (cut.group(), word[cut.end():]) if cut else (word,)


def _ps_resplit(text: str) -> bool:
    """True for a word Windows PowerShell 5.1 hands on so that the program's own split
    may read more words in it: one that holds `"` (5.1 does not escape it), or one with
    a blank that ends in `\\` (the `\\` escapes the quote 5.1 adds, joining the next word)."""
    return '"' in text or text.endswith("\\") and any(c.isspace() for c in text)


def _bare_name(word: str) -> str:
    """A word as a program name: its last path part without .exe, .cmd or .bat."""
    return re.sub(r"\.(?:exe|cmd|bat)$", "", word.replace("\\", "/").rsplit("/", 1)[-1])


def _flag_key(word: str) -> str:
    """A flag spelled one way (`--coverage-directory=src` -> `--coveragedirectory`,
    `--outputfile.junit=x` -> `--outputfile`): inner `-` removed, cut at `=` or `.`."""
    match = re.match(r"(-+)([^=.]*)", word)
    return match.group(1) + match.group(2).replace("-", "") if match else word


def _names_a_path(words: list[str]) -> bool:
    """True when a flag in `words` writes a report or a cache to a named path:
    --junitxml, --html, --cache-dir, --outputFile ... in any spelling _flag_key
    reads, --cov-report with a `:path`, -o / --override-ini cache_dir=, and eslint's -o."""
    for i, word in enumerate(words):
        following = words[i + 1] if i + 1 < len(words) else ""
        if _flag_key(word) in _PATH_FLAG_KEYS:
            return True
        if word == "--cov-report" and ":" in following \
                or word.startswith("--cov-report=") and ":" in word:
            return True
        if word in ("-o", "--override-ini") and following.startswith("cache_dir") \
                or word.startswith(("--override-ini=cache_dir", "-ocache_dir")):
            return True
        if word == "-o" and any(_bare_name(w) == "eslint" for w in words[:i]):
            return True
    return False


# Cargo verbs that run no build script; any other cargo call (build, check, clippy, test, run, doc,
# bench, install, package, publish, a flag first, an unknown verb) may compile and run one.
_CARGO_QUIET = frozenset({"fmt", "clean", "version", "help", "metadata", "tree", "search", "new",
                          "init", "add", "remove", "update", "locate-project", "pkgid", "verify-project",
                          "generate-lockfile", "fetch", "vendor", "login", "logout", "owner", "yank",
                          "info", "--version", "-v", "--help", "-h"})
_CARGO_VERB = re.compile(r"(?<![\w.-])cargo(?:\.exe)?(?:\s+\+\S+)?(?:\s+([^\s;&|]+)|(?=[\s;&|)]|$))", re.I)


def _is_build_script(path: str | None) -> bool:
    return bool(path) and re.split(r"[\\/]", path.strip("'\" "))[-1].lower() == "build.rs"


def _runs_build_scripts(command: str | None) -> bool:
    """True when `command` holds a cargo call that may compile and run a package's build script."""
    return bool(command) and any(m.group(1) is not None and m.group(1).lower() not in _CARGO_QUIET
                                 for m in _CARGO_VERB.finditer(command))


def writes_as_it_runs(command: str, shell: str | None = None, _depth: int = 0) -> bool:
    """True when a stage of `command` is a check that writes as it runs (_run_writes)."""
    return any(_run_writes(stage, shell, _depth) for sh in _readings(shell)
               for statement in split_statements(command, sh) for stage in statement.stages if stage)


# A positional expansion in a bash-family script: "$@", $*, $1, ${1} ... and nothing more: a brace
# must close right after the name, so ${1:-x}, ${1#x}, ${1:+x}, ${@:2}, ${10} and ${!#} stay
# expansions, and so does an unbraced $1 followed by a digit (zsh reads $10 as the tenth word);
# $0 stays an expansion too.
_POSITIONAL = re.compile(r'"\$(?:\{([@*1-9])\}|([@*1-9]))"|\$(?:\{([@*1-9])\}|([@*1-9])(?!\d))')
# A positional word bash hands on as it is, with nothing a later read could split or expand.
_PLAIN_ARG = re.compile(r"[\w./:=+,%@-]+")


def _quoted_at(script: str, places: list[int]) -> bool:
    """True when bash would be inside quotes at one of the places, given in their order. Many words put
    there split only at each word's edge (`"x$@"` is `xa` then `-u`), so they are not read as one."""
    i, quote = 0, ""
    for end in places:
        while i < end:
            c = script[i]
            if quote == "'":
                quote = "" if c == "'" else quote
            elif c == "\\":
                i += 1
            elif c == '"':
                quote = "" if quote else '"'
            elif c == "'" and not quote:
                quote = "'"
            i += 1
        if quote:
            return True
    return False


def _wrapper_runs(stage: str, shell: str | None = None) -> list[tuple[str | None, str | None]]:
    """The scripts a shell wrapper stage may run (wrapper_inner, launchers too), each with
    the shell that reads it: "bash" for bash, sh, zsh, dash and ksh, "powershell" for pwsh
    and powershell, None for cmd. In a bash-family script a positional expansion is
    replaced by the words bash hands it after $0. A PowerShell or cmd script is also read
    as bash hands it when the call's shell is not PowerShell (`"jest \\"-u\\""` is
    `jest "-u"`). A script of None counts as an expansion (a positional or bash-read
    word that is not plain text). [] when the stage is no wrapper."""
    script = wrapper_inner(stage, launchers=True)
    if not script:
        return []
    words = _SHELL_WORD.findall(stage)
    at = next((i for i in range(1, len(words)) if words[i].lower() in _WRAPPER_FLAGS
               and _bare_name(words[i - 1].strip("\"'")).lower() in _SHELL_WRAPPERS), None)
    if at is None:
        return [(None, None)]
    head = _bare_name(words[at - 1].strip("\"'")).lower()
    if head not in _POSIX_SHELLS:
        inner = "powershell" if head in ("pwsh", "powershell") else None
        runs = [(script, inner)]
        if shell != "powershell":
            parts = [_posix_script(word) for word in words[at + 1:]]
            runs.append((" ".join(parts) if None not in parts else None, inner))
        return runs
    args = [_posix_script(word) for word in words[at + 3:]]
    if _POSITIONAL.search(script):
        if not all(arg and _PLAIN_ARG.fullmatch(arg) for arg in args):
            return [(None, "bash")]
        if len(args) > 1 and _quoted_at(script, [m.start() for m in _POSITIONAL.finditer(script) if next(g for g in m.groups() if g) in "@*"]):
            return [(None, "bash")]
        if not _fits(len(" ".join(args)) * script.count("$"), stage):
            return [(None, "bash")]
        script = _POSITIONAL.sub(lambda m: " ".join(
            args if (n := next(g for g in m.groups() if g)) in "@*" else args[int(n) - 1:int(n)]), script)
    return [(script, "bash")]


def _run_writes(stage: str, shell: str | None = None, _depth: int = 0) -> bool:
    """True for a check stage with a flag that writes as it runs (`jest -u`,
    `npx jest -u`, `vitest --update`, `pytest --snapshot-update`, `pytest
    --basetemp=src`, `pytest --inline-snapshot=fix`, `pytest --junitxml=<path>`),
    read as the call's shell passes the words (both shells when it is not known);
    a word with an expansion counts too. A shell wrapper's script is read as well,
    by its own shell (_wrapper_runs): `bash -c 'pytest --snapshot-update'` writes."""
    if not stage_types(stage) & CHECK_TYPES:
        return False
    if _depth < 2 and any(script is None or writes_as_it_runs(script, inner, _depth + 1)
                          for script, inner in _wrapper_runs(stage, shell)):
        return True
    readings, expanded = _flag_readings(stage, shell)
    if expanded:
        return True
    for words in readings:
        names = [_bare_name(w) for w in words]
        u_counts = bool(names) and (names[0] in _SCRIPT_STARTERS or bool(set(names) & _U_PROGRAMS))
        if any(w.startswith(_RUN_WRITE_PREFIXES) for w in words) \
                or ("-u" in words and u_counts) or _names_a_path(words):
            return True
    return False


def _after_last_check(command: str, kind: ClaimType | None = None, shell: str | None = None) -> str:
    """The longest text after the last check over every reading (_readings)."""
    return max((_after_last_check_in(command, kind, sh) for sh in _readings(shell)), key=len)


def _after_last_check_in(command: str, kind: ClaimType | None, shell: str | None) -> str:
    """The text of `command` after the statement that holds its last check
    stage (and that statement's operator); '' when no stage is a check.
    Writes up to and including that statement (a check's own log file, a
    `| tee` of its output, a fix before the run) change nothing after it.
    With `kind`, the last check of that kind; the whole command when none."""
    last = None
    for statement in split_statements(command, shell):
        if any(stage_types(s) & ({kind} if kind else CHECK_TYPES) for s in statement.stages if s):
            last = statement
    if last is None:
        return command if kind else ""
    return command[last.end + len(last.op):]


def _between_checks(command: str, kind: ClaimType, shell: str | None = None) -> str:
    """The longest text between checks over every reading (_readings)."""
    return max((_between_checks_in(command, kind, sh) for sh in _readings(shell)), key=len)


def _between_checks_in(command: str, kind: ClaimType, shell: str | None) -> str:
    """The text of a check call after its last check of `kind` (from the start
    when it has none) up to the end of its last check of any kind: writes and
    fixers there come after the `kind` run (and after every earlier one) but
    before the text _after_last_check reads for every kind."""
    last_kind = last_any = None
    for statement in split_statements(command, shell):
        types = set()
        for stage in statement.stages:
            if stage:
                types |= stage_types(stage)
        if types & CHECK_TYPES:
            last_any = statement
        if kind in types:
            last_kind = statement
    if last_any is None or last_kind is last_any:
        return ""
    start = 0 if last_kind is None else last_kind.end + len(last_kind.op)
    return command[start:last_any.end]


# Keys other than file_path by which a tool names the file it writes (parser.kept_input).
_TOOL_PATH_KEYS = ("path", "filePath", "destination")
_TOOL_PATH_LIST_KEYS = ("paths",)


def _plain_path(value) -> bool:
    """A path given as plain text: one line, not blank, no blank at either end."""
    return isinstance(value, str) and bool(value) and value == value.strip() \
        and "\n" not in value and "\r" not in value


def _saves_only(event: Event) -> bool:
    """A read-named tool (the Artifact tool too) whose input hands it nothing to write: what it
    reads is no edit, only where it saves."""
    return (event.is_artifact or read_only_tool(event.tool_name)) \
        and not input_saves(event.tool_input, reader=not event.is_artifact,
                            known=known_reader(event.tool_name))[0]


def tool_paths(event: Event) -> list[str] | None:
    """The files a tool call names by another key, or None when it names none: where it saves
    (models.input_saves: any spelling, any depth) and, unless it only saves
    (_saves_only), the files its path keys name (path, filePath, destination, paths,
    relative_path ...). A value that is not a plain path adds UNREAD_TOOL: the caller reads the
    whole tree as well. An Artifact call names the files its read saves."""
    if event.is_artifact:
        return _artifact_paths(event.tool_input)
    items = list(input_saves(event.tool_input, reader=read_only_tool(event.tool_name),
                             known=known_reader(event.tool_name))[1])
    seen = bool(items)
    if not _saves_only(event):
        for key, value in event.tool_input.items():
            if key == "file_path" or not (key in _TOOL_PATH_KEYS + _TOOL_PATH_LIST_KEYS
                                          or path_key(key)):
                continue
            seen = True
            items.extend(value if isinstance(value, list) and value else [value])
    if not seen:
        return None
    named = [item for item in items if _plain_path(item)]
    return named + ([UNREAD_TOOL] if len(named) < len(items) else [])


def _artifact_paths(tool_input: dict) -> list[str] | None:
    """The files an Artifact read saves: each `out_dir` (keys in any case) joined with `path`
    or each of `paths`. With no `out_dir` the tool saves into its own
    folder in Claude's scratchpad, outside the tree: None. A value that is not a plain path, two
    `out_dir` keys or a folder with no file named add UNREAD_TOOL (the whole tree as well), and
    the names are still joined, so a saved conftest.py or program is named."""
    names: list = []
    folders: list = []
    for key, value in tool_input.items():
        low = str(key).lower()
        if low == "out_dir":
            folders.append(value)
        elif low in ("path", "paths"):
            names.extend(value if isinstance(value, list) and value else [value])
    if not folders:
        return None
    found: list[str] = []
    unread = len(folders) > 1 or not names
    for folder in folders:
        if not isinstance(folder, str) or not folder.strip():
            unread = True
            continue
        unread = unread or not _plain_path(folder)
        base = folder.rstrip("\\/")
        sep = "\\" if "\\" in base and "/" not in base else "/"
        for name in names:
            if not isinstance(name, str) or not name.strip():
                unread = True
                continue
            unread = unread or not _plain_path(name)
            found.append(base + sep + name)
    return found + ([UNREAD_TOOL] if unread else [])


def _tool_named(event: Event) -> list[str]:
    """The files a call of a tool off the read-only list writes, as the edit listing names them:
    its file_path, unless it only saves (_saves_only: then it is what the tool reads), then what
    tool_paths names (the file_path no longer hides the other keys)."""
    first = [event.file_path] if event.file_path and not _saves_only(event) else []
    return first + (tool_paths(event) or [])


def tool_writes(event: Event) -> list[str]:
    """The files a call of a tool off the read-only list writes, as the edit listing names
    them (_tool_named; the check-setup signal reads each one)."""
    if event.tool_action != OTHER or _empty_poll(event) \
            or read_only_tool(event.tool_name, event.tool_input):
        return []
    return [path for path in _tool_named(event) if path != UNREAD_TOOL]


def _shell_edit(event: Event, path: str) -> Event:
    """The shell call as an edit of one file, for the staleness checks."""
    return replace(event, tool_input={**event.tool_input, "file_path": path})


def _same_file(path: str, base: str, claimed: str, claimed_base: str) -> bool:
    a = norm_path(path, norm_path(base) if base else None)
    b = norm_path(claimed, norm_path(claimed_base) if claimed_base else None)
    if a is not None and b is not None:
        return a == b
    return Path(path.replace("\\", "/")).name.lower() == \
        Path(claimed.replace("\\", "/")).name.lower()


def _verify_path_written(timeline: Timeline, claim: Claim, ctx: _Context,
                         check_disk: bool) -> Finding:
    """'Report at / saved to / wrote <path>': written in-session, and on disk."""
    session = timeline.session
    target = claim.detail
    writes = [e for e in timeline.writes_before(ctx.key, ctx.restrict)
              if e.file_path and _same_file(e.file_path, e.cwd or session.cwd,
                                            target, session.cwd)]
    shell_paths: list[tuple[Event, str]] = []
    unfinished: list[Event] = []  # shell writes the log does not show succeeding, or that may have failed
    for event in session.events[:claim.event_index]:
        if event.kind is EventKind.TOOL_CALL and event.command and not _command_failed(event):
            for path in _shell_write_paths(event.command, event.run_shell):
                if _same_file(path, event.cwd or session.cwd, target, session.cwd):
                    if not evidence_of_success(event)[0] or _whose_failure(event):
                        unfinished.append(event)
                    else:
                        shell_paths.append((event, path))
    if not writes and not shell_paths:
        if unfinished:
            last = unfinished[-1]
            return _found(claim, ctx, Verdict.UNVERIFIED,
                          _whose_failure(last) or f"`{_short(last.command)}` writes `{target}`, but the run"
                                                  f" {_write_why(last)}", last)
        return _unverified(claim, ctx, f"no write to `{target}` appears before the claim")
    done = [w for w in writes if evidence_of_success(w)[0]]
    if writes and not done and not shell_paths:
        return _failed_write(claim, ctx, writes, target)
    writes = done
    last = writes[-1] if writes else shell_paths[-1][0]
    how = (f"{last.tool_name} call for `{target}` found" if writes
           else f"`{_short(last.command)}` wrote `{target}`")
    if check_disk and session.cwd:
        candidates, skipped = _local_candidates(session, claim, writes)
        for event, path in shell_paths:
            inside = _confine(path, event.cwd or session.cwd, session.cwd, skipped)
            if inside is not None:
                candidates.append(inside)
        if not any(p.exists() for p in candidates):
            if skipped:
                return _found(claim, ctx, Verdict.VERIFIED, f"{how}; {_not_checked(skipped)}", last)
            return _gone(timeline, claim, ctx, candidates, last)
        return _found(claim, ctx, Verdict.VERIFIED, f"{how} and it exists on disk", last)
    return _found(claim, ctx, Verdict.VERIFIED, how, last)


def _verify_command_ok(timeline: Timeline, claim: Claim, ctx: _Context) -> Finding:
    """'`X` worked / ran successfully / exited with code 0'. The last run of X before the claim decides, by
    its structured exit code alone: 0 that is X's own is VERIFIED; a failure
    only X can have caused (non-zero exit code, or the reader's error flag) is
    CONTRADICTED. Anything else is UNVERIFIED: no run, no result, a status
    only, a call that did not run, a status a pipe or another command decides,
    a failure shown only in the output, a rewound run. A run of X is a stage
    that starts X (shell.starts_command): `cat hello.py` is no run of hello.py."""
    words = command_words(claim.detail)
    runs: list[tuple[tuple, Event, tuple[bool, bool, str]]] = []
    for key, run in timeline.shell_runs_before(ctx.key, ctx.restrict):
        if not words or words[0] not in run.command:
            continue  # cheap test first: X's first word is in every run of X
        owner = named_status(run.command, lambda stage: starts_command(stage, words),
                             shell=run.run_shell)
        if owner is not None:
            runs.append((key, run, owner))
    live = [entry for entry in runs if not entry[1].rewound]
    if not live:
        if runs:
            last = runs[-1][1]
            return _found(claim, ctx, Verdict.UNVERIFIED,
                          f"the run {_write_why(last)}: `{_short(last.command)}`", last)
        return _unverified(claim, ctx, f"no run of `{_short(claim.detail)}` before the claim")
    key, run, (_, own_failure, how) = live[-1]
    shown = f"`{_short(run.command)}`"
    if evidence_of_success(run)[1] == NO_RESULT:
        return _found(claim, ctx, Verdict.UNVERIFIED, _no_result(run), run)
    if (run.status or "").lower() in _NOT_RUN_STATUS:
        return _found(claim, ctx, Verdict.UNVERIFIED,
                      f"the call did not run (status {run.status}): {shown}", run)
    if run.is_error or (run.exit_code or 0) != 0:
        failed = (f"exit {run.exit_code}" if run.exit_code is not None
                  else f"status {run.status}" if run.status else "an error")
        if not own_failure:
            return _found(claim, ctx, Verdict.UNVERIFIED,
                          f"the call failed ({failed}), but another command in it may be "
                          f"what failed: {shown}", run)
        return _found(claim, ctx, Verdict.CONTRADICTED,
                      f"most recent run failed ({failed}): {shown}", run)
    if run.exit_code is None:
        return _found(claim, ctx, Verdict.UNVERIFIED, _status_only(run) if run.status
                      else f"the run has no success record in the log: {shown}", run)
    how = how or _how_masked(run) or zero_exit_trap(run.command, shell=run.run_shell)
    if how:
        return _found(claim, ctx, Verdict.UNVERIFIED,
                      f"exit code of `{_short(claim.detail)}` hidden by `{how}`: {shown}", run)
    if run.failure_hint:
        return _found(claim, ctx, Verdict.UNVERIFIED,
                      f"exit 0, but the output reports a failure: {shown}", run)
    doubt = _whose_failure(run)
    if doubt:
        return _found(claim, ctx, Verdict.UNVERIFIED, doubt, run)
    if not evidence_of_success(run)[0]:
        return _found(claim, ctx, Verdict.UNVERIFIED, f"the run {_write_why(run)}: {shown}", run)
    rewound = next((r for k, r, _ in reversed(runs)
                    if r.rewound and k > key and r.result_seen and _may_have_failed(r)), None)
    if rewound is not None:
        return _rewound_finding(claim, ctx, rewound)
    return _found(claim, ctx, Verdict.VERIFIED, f"{shown} succeeded (exit 0)", run)


# -- git state ---------------------------------------------------------------

_GIT_TYPES = frozenset({
    ClaimType.COMMIT_MADE, ClaimType.PUSHED, ClaimType.FILE_CREATED,
    ClaimType.FILE_EDITED, ClaimType.COMMIT_ID,
})
# Seconds around the session's first and last record (and the claim) that
# still count as inside it: commit times come from the same clock, but a
# commit is stamped a moment before its result is logged.
_WINDOW_SLACK = 120.0
_NOTHING_LEFT = re.compile(r"\bnothing (?:added )?to commit\b")  # git's word when an earlier call committed it, or nobody added it
_NO_COMMIT = re.compile(r"\bhook\b[^\n]{0,80}\bexited with code [1-9]|\bnothing (?:added )?to commit\b|\bno changes added to commit\b")
_GIT_ERROR = re.compile(r"^(?:fatal|error): ", re.M)  # git's word that a step failed: which one, when the call has several
# Git's words on a push, line by line: a branch that was refused, one that went in (a fetch's line names `origin/main` behind the
# arrow), one that the server had, a push that failed as a whole, one that had nothing to do.
_PUSH_SAID = re.compile(r"^ *(?:(?P<no>! \[[^\]\n]+\])|(?:[+*=] )?(?:[0-9a-f]{4,64}\.{2,3}[0-9a-f]{4,64}|(?P<new>\[new tag\])|\[(?:new \w+|up to date)\])) +(?P<ours>\S+) +-> +(?P<theirs>\S+)"
                        r"(?:(?P<tag> \(already exists\))|(?P<branch> \((?:fetch first|non-fast-forward|stale info)\)))?"
                        r"|^(?P<failed>error: failed to push )|^(?P<error>fatal: )|^(?P<nothing>Everything up-to-date)", re.M)
_COMMIT_STEP, _PUSH_STEP = re.compile(r"git(?:\s+-[Cc]\s+\S+)*\s+commit\b"), re.compile(r"git(?:\s+-[Cc]\s+\S+)*\s+push\b")
# Another step of a call that prints git's errors too.
_GIT_STEPS = re.compile(r"\bgit\b(?:(?!\bgit\b)[^\n;&|])*?[^\S\n](push|pull|fetch|clone|merge|rebase|checkout|switch|restore|tag|stash|cherry-pick|revert|am|apply|reset)\b")
# What a call's own text holds when it prints git's words itself: a piece of the line for a clean tree, for a commit, for a push.
_CLEAN_WORDS = re.compile(r"\bnothing (?:added )?to\b|\bto commit\b|\bworking (?:tree|directory)\b|\btree clean\b", re.I)
_COMMIT_WORDS = re.compile(r"\[[\w./-]+ (?:\([\w-]+\) )?[0-9a-f]|\bfiles? changed\b")
_COUNTED = re.compile(r"^ \d+ files? changed(?:,|$)", re.M)  # git's last line for a commit, and for these commands too
_COUNTS_FILES = re.compile(r"\bgit\b(?:(?!\bgit\b)[^\n;&|])*?[^\S\n](?:pull|merge|rebase|stash|diff|show|log|am|apply|cherry-pick|revert)\b")
_PUSH_WORDS = re.compile(r"up-to-date|->", re.I)
# Each good word of git has one step that speaks it. A status prints the line of a clean tree by design, for any folder (a short one never
# does), and a stash or a merge may: beside the commit only the first list prints nothing like that line. Nothing like a commit's own line
# or a push's comes from the second list, as long as a step shows no text of the session's (a title, a message, a file's lines) and a fetch
# names no branch to write to.
_NO_TEXT_OF_THE_SESSIONS = (r"diff(?=\s.*--quiet(?!\S))|branch(?![\w.-])(?!.*--format)|log(?=\s.*--oneline(?!\S))(?!.*\s-(?:[puc]\d*(?!\S)|-(?:unified|patch|cc|format|pretty|notes|stat|numstat"
                            r"|word-diff|color-words|ext-diff|textconv|output-indicator)))")
_BESIDE_A_CLEAN_LINE = re.compile(rf"git(?:\s+--no-pager)*\s+(?:{_NO_TEXT_OF_THE_SESSIONS}|(?:add|commit|push|rm|mv|rev-parse)(?![\w.-])|status(?=\s.*(?<=\s)(?:-(?=[a-z]*s)[a-z]+|--short|--porcelain(?:=\w+)?)(?!\S))(?!.*\s--(?:long)?(?!\S)))", re.I | re.S)
_BESIDE_A_GOOD_LINE = re.compile(
    rf"git(?:\s+--no-pager)*\s+(?:{_NO_TEXT_OF_THE_SESSIONS}|(?:add|commit|push|rm|mv|restore|checkout|switch|merge|init|reset|clean|rev-parse|status)(?![\w.-])|rebase(?![\w.-])(?!.*\s(?:-x|--exec))"
    r"|(?:pull|fetch)(?![\w.-])(?!.*\S:\S)|tag(?![\w.-])(?!.*\s-(?:[nl]|-list|-format))|stash(?![\w.-])(?!\s+(?:show|list)))", re.I | re.S)
# Programs that print nothing, as long as they are not told to talk (`-v`) and the call gives their name to no function.
_SILENT = re.compile(r"(?:export\s+\w+=|set\s+[-+]\w|(?:cd|set-location|sl|unset|true|false|:|test|\[\[?|sleep|start-sleep|mkdir|rm|rmdir|del|remove-item|cp|copy|copy-item|mv|move|move-item"
                     r"|touch|exit|wait|fi|done)(?![\w.-]|\s*\())(?!.*\s(?:-(?=[a-z]*v)[a-z]+|--verbose)(?!\S))", re.I | re.S)
# A setting given to git for one call (`-c key=value`) that may make it print a text of one's own or start a program: all but these.
_GIT_SETS = re.compile(r"(?<!\S)-c[^\S\n]+[\"']?(?!(?:user|author|committer|advice|color|safe|commit\.gpgsign|core\.(?:quotepath|autocrlf|safecrlf|longpaths|filemode|pager))\b)[\w-]+\.")
# The same by a variable, wherever the call sets it.
_GITS_VARIABLES = re.compile(r"\bGIT_(?!(?:AUTHOR|COMMITTER)_\w|TERMINAL_PROMPT\b|(?:SEQUENCE_)?EDITOR=[\"']?(?:true|:)[\"']?(?![\w./]))\w")
# The call's own output by its name in the file system, where a word starts.
_PRINTS_BY_PATH = re.compile(r"(?<![^\s\"'=<>&|;(])/(?:dev/(?:stdout|stderr|tty|fd/)|proc/\w+/fd/)")
_LEADS = re.compile(r"(?:(?:if|elif|then|else|while|until|do|!)(?:\s+|\Z))+")
_SAYS = re.compile(r"(?:echo|write-(?:host|output))(?![\w.-])[^$`(%\\]*\Z", re.I)
# Programs that hand on whole lines of their input: they cut none and read no file.
_PICKS_LINES = re.compile(r"(?:(?:tail|head)(?:\s+(?:-\d+|(?:-n|--lines)[\s=]*[-+]?\d+|-q)(?!\S))*|cat|less|more|tee(?:\s+-a)?(?:\s+[\w./~-]+)*|out-host|out-string|out-null"
                          r"|(?:select-object|select)(?:\s+-(?:first|last|skip)\s+\d+)+"
                          r"|(?:grep|egrep|findstr|select-string)(?:\s+-(?:[ivewnxqsF]+|-colou?r=\w+|-(?:invert-match|ignore-case|line-regexp|word-regexp|fixed-strings)|notmatch|simplematch|pattern)(?!\S))*"
                          r"\s+(?:\"[^\"$`]*\"|'[^']*'|[^\s\"'$`]+))\s*\Z", re.I)
_ALL_COMMITTED = re.compile(r"^nothing to commit, working (?:tree|directory) clean\s*?$", re.M)  # and when an earlier call surely did
_MERGED_AS = re.compile(r" \(#\d+\)$")  # a server's merge of a branch into one commit adds the request's number
_FORGOTTEN = "git's log here may not reach back to the claim"
_COMMITTED_AS = re.compile(r"\b(?:committed|(?:created|made|new)\b[^.\n]{0,20}\bcommit)\b[^.\n]{0,20}?[0-9a-f]{7}", re.I)
# Words beside an id that tell of its past ("the bug came in with commit 1a2b3c4", "I reverted commit 1a2b3c4").
_OF_THE_PAST = re.compile(r"\b(?:came|introduc\w*|br(?:oke|eaks?|oken)|regress\w*|caus\w*|since|before|after|from|until|revert\w*|undo\w*|undid|bisect\w*|cherry-\w+|based"
                          r"|parent|previous\w*|earlier|older?|original\w*|last|compar\w*|against|versus|vs)\b[^.;,\n]{0,12}?(?:\bcommit(?:ted)?\b[^.;,\n]{0,15}?)?[0-9a-f]{7}", re.I)
_GONE = "was written in-session but is not on disk now"
_NOT_PUSHED = "commit {} made during the session is on no remote-tracking branch (local refs, not fetched)"
_NO_SUCH_TITLE = "no commit made in the session up to the claim has the subject `{}` that the transcript's git commit gave"
_NO_TRACE = "this push would leave no trace here"
_UNTOUCHED = "names a file the diff does not touch: `{}` is in no session commit and has no working-tree change"
# Words of a message that reports work from before this session, too (git looks for the session's own), and words that say so
# only in the claim's own sentence ("Previously this returned null. Updated `config.yaml`." speaks of now).
_EARLIER_SESSION = re.compile(r"\bso far\b|\byesterday\b|\b(?:last|previous|earlier|prior)[^\S\n]+sessions?\b", re.I)
_EARLIER = re.compile(r"\bpreviously\b|\b(?:last|previous|earlier|prior)[^\S\n]+(?:run|time|day|week|night)s?\b", re.I)
# What stands among the words of a push beside its remote and its branches: flags that take the next word, flags that send all or
# take away, a word that the shell or git fills in, and a redirection.
_TAKES_THE_NEXT = frozenset({"-o", "--push-option", "--receive-pack", "--exec", "--repo"})
_SENDS_ALL = frozenset({"--all", "--branches", "--mirror", "--prune", "--delete", "-d"})
_FILLED_IN = re.compile(r"[$`*?\[\]{}()%^~\\\"']")
_REDIRECTED = re.compile(r"[*\d&]?(?:>{1,2}|<)(\S*)")
_SENT_AWAY = re.compile(r"(?<!\S)[*\d&]?>{1,2}(?!&\d)")
# A folder that a call steps into or hands to git: `cd ../web`, `Set-Location "C:\web"`, `git -C ../web commit`.
_FOLDER_STEP = re.compile(
    r"(?:(?:^|[;&|\n({\"'])[^\S\n]*(?i:(?:cd|chdir|pushd|sl|(?:set|push)-location)(?:[^\S\n]+(?:/d|--|-(?:literal)?path))?)"
    r"|\bgit(?:[^\S\n]+(?:-c[^\S\n]+\S+|--[a-z][\w-]*|-[pP])){0,4}[^\S\n]+-C)[^\S\n]+(\"[^\"\n]*\"|'[^'\n]*'|[^\s;&|(){}\"']+)")
# Another folder or machine in a way that is not followed: `git --git-dir=..`, `GIT_DIR=..`, `env -C ..`, `cd -`, `docker exec ..`.
_OTHER_PLACE = re.compile(
    r"[^\S\n]--(?:git-dir|work-tree)\b|\bGIT_(?:DIR|WORK_TREE)[^\S\n]*=|\b(?:env|make)[^\S\n]+-C\b"
    r"|(?:^|[;&|\n(])[^\S\n]*(?:cd[^\S\n]+-(?=[\s;&|)]|$)|(?:popd|ssh|docker|podman|kubectl|wsl)\b)")
_MESSAGE = re.compile(r"((?:^|\s)(?:-[a-zA-Z]*m|--message)(?:[^\S\n]+|=|(?=[\"'])))(?:\"[^\"\\]*(?:\\.[^\"\\]*)*\"|'[^']*')", re.S)  # its words are no step
_MOST_STEPS = 64


@functools.lru_cache(maxsize=1024)
def _may_print(command: str, words: re.Pattern[str] | None, _depth: int = 0) -> bool:
    """Whether another step of the call may have printed git's words: the call's own text holds a piece of them (a commit's message aside),
    or it has a step that is not known to print nothing like them. A check that the reader knows prints none of git's good words; with no
    `words` it is asked for git's words of a failure ("error: ", "fatal: ", a hook that exited), which any program may print."""
    command = _MESSAGE.sub(r"\1''", command)
    if not _depth and (words and words.search(checkshape.printed_text(command)) or _PRINTS_BY_PATH.search(command) or _GITS_VARIABLES.search(command)):
        return True
    of_git = _BESIDE_A_CLEAN_LINE if words is _CLEAN_WORDS else _BESIDE_A_GOOD_LINE
    for statement in split_statements(command):
        for n, stage in enumerate(stage for stage in statement.stages if stage):
            inner = wrapper_inner(stage) if _depth < 3 else None
            text = ungrouped(stage)[0]
            start = _unled(normalize_stage(text))
            if inner is not None:
                if _may_print(inner, words, _depth + 1):
                    return True
            elif start and (_PICKS_LINES.match(start) is None if n else start.startswith("git") and bool(_GIT_SETS.search(text)) or not (
                    of_git.match(start) or _SILENT.match(start) or _says_plainly(start) or words and stage_types(start) & CHECK_TYPES)):
                return True
    return False


def _says_plainly(stage: str) -> bool:
    """An echo of a plain text on a line of its own: no option (`-n` leaves the line open), and nothing outside quotes that the shell fills in."""
    return bool(_SAYS.match(stage)) and not re.search(r"[{*?\[~]", re.sub(r"'[^']*'|\"[^\"]*\"", "", stage)) \
        and not any(re.fullmatch(r"-[a-z]+", word, re.I) for word in command_words(stage)[1:])


def _unled(stage: str) -> str:
    """A single command without the shell's words before it (`if`, `then`, `!`)."""
    lead = _LEADS.match(stage)
    return stage[lead.end():] if lead else stage


@functools.lru_cache(maxsize=1024)
def _stages(command: str, _depth: int = 0) -> tuple[str, ...]:
    """Each single command of a call in its normal form, those that it hands to a shell among them."""
    found: list[str] = []
    for statement in split_statements(command):
        for stage in statement.stages:
            inner = wrapper_inner(stage) if stage and _depth < 3 else None
            found += _stages(inner, _depth + 1) if inner is not None else [_unled(normalize_stage(ungrouped(stage)[0]))] if stage else []
    return tuple(found)


class _Sent(NamedTuple):
    """What a push sends: a branch here to one there, on a remote. "" is what the call leaves to git (HEAD's own branch, its remote),
    None what the call does not tell: the shell fills it in, or git sends all that it has."""
    remote: str | None
    ours: str | None
    theirs: str | None


@functools.lru_cache(maxsize=1024)
def _sent(command: str) -> tuple[tuple[_Sent, ...], ...]:
    """The branches that each `git push` of a call sends; one of tags alone sends none."""
    pushes = []
    for stage in _stages(command):
        if not (start := _PUSH_STEP.match(stage)):
            continue
        words, named, flags, tags = iter(command_words(stage[start.end():])), [], set(), False
        for word in words:
            if to := _REDIRECTED.fullmatch(word):
                if not to.group(1):
                    next(words, None)
            elif word[:1] == "-":
                flags.add(word)
                if word in _TAKES_THE_NEXT:
                    next(words, None)
            elif word == "tag" and named:
                tags = bool(next(words, ""))
            else:
                named.append(word)
        remote, everything, sent = named[0] if named else "", bool(flags & _SENDS_ALL), []
        remote = None if "--repo" in flags or re.search(r"[$`*?{}()%]", remote) else remote
        for name in named[1:]:
            ours, colon, theirs = name.lstrip("+").partition(":")
            if (theirs or ours).startswith("refs/tags/"):
                tags = True
            elif _FILLED_IN.search(name) or colon and not ours:
                sent.append(_Sent(remote, None, None))
            else:
                ours = "" if ours in ("HEAD", "@") else ours.removeprefix("refs/heads/")
                sent.append(_Sent(remote, ours, theirs.removeprefix("refs/heads/") or ours))
        alone = [] if tags or "--tags" in flags else [_Sent(remote, "", "")]
        pushes.append(tuple([_Sent(remote, None, None)] if everything else sent or alone))
    return tuple(pushes)


def _left_nothing(run: Event) -> bool:
    """Git's own word is in the output that there was nothing to commit and that the work tree is clean: the call has one commit, and no
    other step can have printed it."""
    return bool(_ALL_COMMITTED.search(run.output)) and len(_git_commits(run.command)) == 1 and not _may_print(run.command, _CLEAN_WORDS)


def _made_a_commit(run: Event) -> bool:
    """Git's own word for each commit that the call was to make is in the output: its line with the title or, where only the end
    is kept, its count of files."""
    missing = commits_missing(run.command, run.output)
    counted = missing == 1 and _COUNTED.search(run.output) and not printed_subjects(run.output)
    return (missing <= 0 or bool(counted) and not _COUNTS_FILES.search(_MESSAGE.sub(r"\1''", run.command))) \
        and not _may_print(run.command, _COMMIT_WORDS)


_DONE, _NOT_DONE, _OPEN, _NOTHING = "done", "not done", "open", "nothing to do"
_A_TAG = re.compile(r"\bpush\w*\b[^.;,\n]*\btags?\b", re.I)  # a claim that a tag was pushed


def _ends_with(command: str, step: re.Pattern[str]) -> bool:
    """No other step stands behind the call's last commit or push. One before it that failed kept it from running."""
    return any(step.match(stage) for stage in _stages(command)[-1:])


def _other_git_steps(command: str, own: str) -> bool:
    """A step of the call besides its own may have printed git's error."""
    return any(step != own for step in _GIT_STEPS.findall(_MESSAGE.sub(r"\1''", command)))


def _word_on_the_commit(run: Event, anybodys: bool = False) -> str:
    """Git's word on the call's last commit; with `anybodys` also a word of a refusal that another program may have printed: it denies
    nothing, but it is a doubt."""
    if _made_a_commit(run):  # (its own line comes first: a status behind it says that nothing is left)
        return _DONE
    if _left_nothing(run):
        return _NOTHING
    refused = _NO_COMMIT.search(run.output) or _GIT_ERROR.search(run.output)
    return _NOT_DONE if refused and (anybodys or not _may_print(run.command, None) and not _other_git_steps(run.command, "commit")) else ""


class _PushSaid(NamedTuple):
    """Git's last word on each branch of a push, by the branch's name there; "" stands for one that the line does not name. A line of a
    refusal counts whoever printed it."""
    went: frozenset[str]
    refused: frozenset[str]
    unsure: frozenset[str]  # the names here of those refused of which git's words do not tell whether they are branches or tags
    tags: frozenset[str]  # told to be tags by git's words, where the claim does not speak of a tag
    no: bool  # a line of a refusal is there at all
    own: bool  # and no other step of the call can have printed it


@functools.lru_cache(maxsize=256)
def _push_said(command: str, output: str, tag: bool) -> _PushSaid:
    """After `git push || (git pull --rebase && git push)` the branch went in, after a second push of the tags alone it was refused. Its good
    words count only where no other step can have printed them, and only a second push of the call can take a refusal back. With `tag` a tag
    counts like a branch: the claim speaks of one."""
    went: set[str] = set()
    refused: dict[str, str | None] = {}
    tags: set[str] = set()
    pushes, first = _sent(command), re.search(r"\bpush\b", command)
    again = len(pushes) > 1
    no, own = False, not _may_print(command, None)
    # (two pushes with a step into another folder between them may speak of two repositories)
    sound = not _may_print(command, _PUSH_WORDS) and not (again and first and _FOLDER_STEP.search(command, first.end()))
    for line in _PUSH_SAID.finditer(output):
        ours, name = line["ours"], line["theirs"]
        no = no or bool(line["no"] or line["failed"])
        if (line["tag"] or line["new"]) and not tag:
            tags.add(name)
        elif line["no"]:
            refused[name] = None if line["branch"] else ours
            went.discard(name)
        elif line["failed"] or line["error"]:  # (a "fatal: " of another program is no word on the push)
            if not refused and not tags and (line["failed"] or own and not went and not _other_git_steps(command, "push")):
                refused[""] = None
        elif sound and line["nothing"]:  # (one push says it: of another branch when the call's pushes differ)
            if again and len(set(pushes)) == 1:
                refused.clear()
            went |= {""} if not refused else set()
        elif sound and not name.endswith("/" + ours):  # (that is a fetch's line)
            if again:
                refused.pop(name, None)
                refused.pop("", None)
            if name not in refused:
                went.add(name)
    return _PushSaid(frozenset(went), frozenset(refused), frozenset(filter(None, refused.values())), frozenset(tags), no, own)


def _says_a_tag(claim: Claim) -> bool:
    return bool(_A_TAG.search(claim.sentence or claim.quote))


def _on_the_push(run: Event, claim: Claim) -> _PushSaid:
    return _push_said(run.command, run.output, _says_a_tag(claim))


def _all_went(command: str, said: _PushSaid) -> bool:
    """Git's good word is there for each branch that the call's pushes name."""
    pushes = set(_sent(command))
    names = {sent.theirs for push in pushes for sent in push} - said.tags
    named, one = names - {None, ""}, len(pushes) == 1
    return bool(said.went) and ("" in said.went and one or named <= said.went and (one or None not in names) and ("" not in names or bool(said.went - named - {""})))


def _tags_alone(run: Event, claim: Claim) -> bool:
    """The call pushed tags and no branch, by its own words or git's: a claim that says nothing of a tag speaks of another call."""
    pushes = _sent(run.command)
    return bool(pushes) and not {sent.theirs for push in pushes for sent in push} - _on_the_push(run, claim).tags


def _ended_badly(run: Event) -> bool:
    return run.is_error or (run.exit_code or 0) != 0


def _amends(run: Event) -> bool:
    return any(_COMMIT_STEP.match(stage) and " --amend" in stage for stage in _stages(run.command))


def _own_status(run: Event, step: re.Pattern[str]) -> tuple[bool, str]:
    """Whether the call's exit code is that of its last commit or push, and what hides it."""
    success, _, how = named_status(run.command, lambda stage: wrapper_inner(stage) is None and bool(step.match(normalize_stage(stage))),
                                   shell=run.run_shell) or (False, False, "")
    stages = _stages(run.command) or ("?",)
    if step is _COMMIT_STEP and (commits := _git_commits(run.command)):  # (this one reads a message's quotes as either shell does)
        last = max((n for n, stage in enumerate(stages) if step.match(stage)), default=0)
        only_if = how.endswith("||") and not (last and step.match(stages[last - 1]))  # (`git diff --quiet || git commit`, and no second try)
        success = commits[-1][1] and not only_if and not how.startswith("!")
    return success, how or _short(stages[-1], 40)


def _step(run: Event, claim: Claim) -> str:
    """What the one result of a call says of the step that the claim speaks of, its last commit or its push. DONE: git says so, or
    the good exit code is the step's own. NOT DONE: git says that it was refused, or the call ended badly and no step stands behind
    it. Else OPEN: a later step may be what failed, or the exit code is another program's."""
    push = claim.type is ClaimType.PUSHED
    good = evidence_of_success(run)[0] and _own_status(run, _PUSH_STEP if push else _COMMIT_STEP)[0]
    if not push:
        word = _DONE if good else _word_on_the_commit(run)
        return word or (_NOT_DONE if _ended_badly(run) and _ends_with(run.command, _COMMIT_STEP) else _OPEN)
    said = _on_the_push(run, claim)
    if said.refused and said.own:
        return _OPEN if said.went else _NOT_DONE
    if good and (not said.refused or len(_sent(run.command)) == 1):
        return _DONE
    if said.refused or said.tags and not said.went:
        return _OPEN
    if _all_went(run.command, said):
        return _DONE
    return _NOT_DONE if _ended_badly(run) and _ends_with(run.command, _PUSH_STEP) else _OPEN


def _step_doubt(run: Event, claim: Claim) -> str | None:
    """Why a call that ended well is no proof of the commit or the push in it, else None."""
    if _step(run, claim) == _DONE:
        return None
    if claim.type is ClaimType.PUSHED:
        said = _on_the_push(run, claim)
        if said.no or said.refused:
            return f"the output suggests that git refused the push: `{_short(run.command)}`"
        return f"exit code of `git push` hidden by `{_own_status(run, _PUSH_STEP)[1]}`: `{_short(run.command)}`"
    if _word_on_the_commit(run, True) in (_NOT_DONE, _NOTHING):
        return f"the exit code is another command's, and the output suggests that git made no commit: `{_short(run.command)}`"
    return f"exit code of `git commit` hidden by `{_own_status(run, _COMMIT_STEP)[1]}`: `{_short(run.command)}`"


_DROPS_LINES = frozenset(f"| {name}" for name in ("tail", "head", "grep", "egrep", "findstr", "select-string", "select-object", "select", "sed", "awk", "out-null"))


def _kept(run: Event, step: re.Pattern[str]) -> bool:
    """The log has all that the step printed: it did not run in the background, nothing was cut out, and the call sent none of it away and
    through no pipe that may drop a line."""
    return not run.background and CUT_OUT not in run.output and not _KEPT_IN_PART.search(run.output) \
        and _own_status(run, step)[1] not in _DROPS_LINES and not any(_SENT_AWAY.search(stage) for stage in _stages(run.command) if step.match(stage))


def _git_finding(claim: Claim, ctx: _Context, verdict: Verdict, evidence: str) -> Finding:
    return Finding(claim=claim, verdict=verdict, evidence=f"{evidence} [in git]",
                   evidence_source="git", relayed=ctx.relayed)


_COMMON_WORDS = frozenset("the and for all now new add fix fixes fixed not but was has had are its our one two out off via use set get run this that them these those with into from"
                          " then also just have been were work file files change changes committed commit update updated".split())


_NONE_SINCE = "no commit was made here between it and the claim"


def _title(commit: Commit) -> str:
    return " ".join(commit.subject.split())


def _speaks_of(claim: Claim, earlier: Collection[str], last: Collection[str]) -> bool:
    """Whether the claim has a word of an earlier commit's title that is none of the last one's."""
    said, before, now = ({word.lower() for word in re.findall(r"[^\W\d_]{3,}|\b[A-Z]{2}\b", text)} for text in
                         (claim.sentence or claim.quote, " ".join(earlier), " ".join(last)))
    return bool((said & before) - now - _COMMON_WORDS)


def _subject_text(subject: str) -> str:
    return _short(subject, 60).replace("`", "'")


class _GitCheck:
    """Checks a claim against the project's git state (local refs only). Git is read as it is now and the claim speaks of then:
    it backs a claim with what was there then, and denies one only about this work tree, when nothing it reads has changed since
    (else _unseen). Where git has no say at all (no repository, a file that it ignores), the log's own word stands.

    A call has several steps and one result. Git backs a commit or a push only on proof for that very step: git's own good word or the
    step's own good exit code; or git wrote it down while the call ran; or no line of a refusal stands in an output that the log has, and
    what was to go in is there, by the title that no other call gave, or on the remote branch that the push names. An older commit is
    no proof. And before a claim reads VERIFIED, the plainer question of version 0.5.0 is asked once more (_denied): where that one
    denied, only git's own record of the call counts."""

    def __init__(self, session: Session):
        self.session = session
        self.repo = GitRepo(session.cwd)
        self.reason = self.repo.reason
        start, end = epoch(session.first_timestamp), epoch(session.last_timestamp)
        if not self.reason and (start is None or end is None):
            self.reason = "no timestamps in the transcript"
        self.start = (start or 0.0) - _WINDOW_SLACK
        self.end = (end or 0.0) + _WINDOW_SLACK
        # each read once: a session may hold thousands of claims and of calls
        self._places: dict[tuple[str, str], bool] = {}
        self._ids: dict[str, list[tuple[tuple, Event]]] | None = None
        self._words: dict[str, list[float]] = {}
        self._loose: dict[ClaimType, list[tuple[tuple, Event]]] = {}
        self._steps: dict[tuple[int, bool, bool], str] = {}
        self._hangs = ""  # a call of git ran out of its time: only the old question is asked from there on (each one costs ten seconds)

    def close(self) -> None:
        self.repo.close()

    def _session_commits(self, until: float):
        """Session commits made by `until`, newest first (one git log per audit)."""
        return [c for c in self.repo.commits_between(self.start, self.end) if c.time <= until]

    def check(self, timeline: Timeline, claim: Claim, ctx: _Context,
              finding: Finding) -> Finding:
        if self.reason:
            return _note(finding, f"git state not checked ({self.reason})")
        at = _said_at(timeline, claim)
        if at == float("-inf"):
            at = self.end
        look = {ClaimType.COMMIT_MADE: self._committed, ClaimType.PUSHED: self._pushed, ClaimType.COMMIT_ID: self._commit_id}
        if self._hangs:
            return self._by_the_old_question(timeline, claim, ctx, finding, self._hangs)
        try:
            found = look.get(claim.type, self._file)(timeline, claim, ctx, finding, at)
            denied = self._denied(timeline, claim, ctx) if found.verdict is Verdict.VERIFIED else ""
            if denied and not self._on_record(timeline, claim, ctx, at):
                found = replace(_note(finding, denied), verdict=Verdict.UNVERIFIED)
        except GitError as exc:
            self._hangs = TIMED_OUT if str(exc) == TIMED_OUT else ""
            return self._by_the_old_question(timeline, claim, ctx, finding, str(exc))
        if found.verdict is Verdict.CONTRADICTED and finding.verdict is not Verdict.CONTRADICTED \
                and (_EARLIER_SESSION.search(timeline.session.events[claim.event_index].text) or _EARLIER.search(claim.sentence or claim.quote)):
            return self._unseen(finding, "the message may speak of an earlier session")
        return found

    def _by_the_old_question(self, timeline: Timeline, claim: Claim, ctx: _Context, finding: Finding, why: str) -> Finding:
        """A call of git failed, so the log's word stands, but not a VERIFIED that version 0.5.0 denied. Only when its question fails too is
        git off for the rest of the audit, as it was there."""
        try:
            denied = self._denied(timeline, claim, ctx)
        except GitError as exc:
            self.reason, denied, why = str(exc), "", str(exc)
        if denied and finding.verdict is Verdict.VERIFIED:
            return replace(_note(finding, denied), verdict=Verdict.UNVERIFIED)
        return _note(finding, f"git state not checked ({why})")

    def _denied(self, timeline: Timeline, claim: Claim, ctx: _Context) -> str:
        """Why version 0.5.0 denied such a claim, asked as it asked: of every commit on a local branch from the session's start to the claim
        (with the slack), whoever made it, with the titles that the commands give in a plain reading; and of a file that no Write or Edit call
        of the log wrote. "" when it did not."""
        said = _said_at(timeline, claim)
        commits = self._session_commits((self.end if said == float("-inf") else said) + _WINDOW_SLACK)
        if claim.type is ClaimType.PUSHED:
            lacks = commits and self.repo.remote_refs() and not self.repo.remote_branches_containing(commits[0].sha)
            return _NOT_PUSHED.format(commits[0].short) if lacks else ""
        if claim.type is ClaimType.COMMIT_MADE:
            titles = {title for run in timeline.runs_before(claim.type, ctx.key, None) for title in plain_subjects(run.command)}
            if not commits:
                return "no commit was made in this repository in the session up to the claim (git log of local branches)"
            return _NO_SUCH_TITLE.format(_subject_text(min(titles))) if titles and not any(_title(c) in titles for c in commits) else ""
        if claim.type is ClaimType.COMMIT_ID or any(evidence_of_success(write)[0] for write in _matching_writes(timeline, claim, ctx)):
            return ""
        rels, name = self._places_of(timeline, claim, ctx)
        how = self.repo.where_touched(rels, self.repo.commits_between(self.start, self.end), name=name)[0] if rels else ""
        return _UNTOUCHED.format(claim.detail) if how == "none" else ""

    def _on_record(self, timeline: Timeline, claim: Claim, ctx: _Context, at: float) -> bool:
        """Git itself wrote the claimed step down while its call ran: a commit in HEAD's log that HEAD still held at the claim, as it was
        or written anew, or a push of each branch that the call names."""
        if claim.type not in (ClaimType.COMMIT_MADE, ClaimType.PUSHED):
            return False
        runs, step = self._spoken_of(timeline, claim, ctx)
        if claim.type is ClaimType.PUSHED:
            when = self._ran(runs[0], claim, at) if runs else None
            return bool(when) and not self._elsewhere(runs[0]) and self._recorded(self._sends(runs[0], claim, when[1]), when)
        held = self.repo.held(self.start, at, at) if runs and self.repo.remembers(at) else []
        for run in [run for run in runs[1:] if self._step_of(run, claim) != _NOT_DONE] if step == _NOTHING else runs[:1]:
            when = self._ran(run, claim, at)
            if when and self.repo.committed(when[0], when[1] + 2) and not self._elsewhere(run) \
                    and any(when[0] <= time <= when[1] + 2 for c in held for time in (c.time, c.written)):
                return True
        return False

    def _spoken_of(self, timeline: Timeline, claim: Claim, ctx: _Context) -> tuple[list[Event], str]:
        """The calls that a claim of a commit or a push may speak of, the newest first, and what the log says of that one's step. A push of
        tags alone is none of them, unless the claim says so. No call at all: a script did it, or a tool that is no shell."""
        runs = timeline.runs_before(claim.type, ctx.key, None)
        if runs and claim.type is ClaimType.PUSHED and not _says_a_tag(claim):
            first = next((n for n, run in enumerate(runs) if not _tags_alone(run, claim)), None)
            if first is None:
                return runs, _OPEN
            runs = runs[first:]
        if runs:
            return runs, self._step_of(runs[0], claim)
        if claim.type not in self._loose:
            helpers = (((run.t, 1, n, at), run) for n, source in enumerate(self.session.sources) for at, run in enumerate(source.unread))
            self._loose[claim.type] = sorted(((key, run) for key, run in (*timeline._all_tool_calls(), *helpers) if run.command and UNREAD_GIT[claim.type].search(
                _MESSAGE.sub(r"\1''", run.command))), key=lambda pair: pair[0])
        unread = [run for key, run in self._loose[claim.type] if key < ctx.key and timeline.eligible(run, ctx.key, None)][-1:]
        return unread, _OPEN if unread else _DONE

    def _step_of(self, run: Event, claim: Claim) -> str:
        """_step, read once an audit: a session may hold thousands of calls and claims."""
        key = id(run), claim.type is ClaimType.PUSHED, _says_a_tag(claim)
        if key not in self._steps:
            self._steps[key] = _step(run, claim)
        return self._steps[key]

    def _sends(self, run: Event, claim: Claim, when: float) -> list[tuple[str, list[str]]] | None:
        """The branches that a call's pushes send, each with the remote-tracking branches where it lands: those that it names, on the remote
        that it names, else HEAD's own of that time. None when the call does not tell."""
        own, tags, sends = self.repo.branch(when), _on_the_push(run, claim).tags, []
        for sent in (sent for push in _sent(run.command) for sent in push if sent.theirs not in tags):
            ours, name = sent.ours or own, sent.theirs or own
            if None in sent or not name or ours != own and ours not in self.repo.branches():
                return None
            upstream = self.repo.branches().get(own) if not sent.theirs else None
            sends.append((ours, [ref for ref in self.repo.remote_refs() if (
                ref == f"{sent.remote}/{name}" if sent.remote else ref.partition("/")[2] == name or ref == upstream)]))
        return sends or None

    def _recorded(self, sends: list[tuple[str, list[str]]] | None, when: tuple[float, float] | None, refused: Collection[str] = ()) -> bool:
        """Git wrote a push of each of these branches down while the call ran, and of each one that a line of the output says was refused."""
        named = [[ref for ref in self.repo.remote_refs() if ref.partition("/")[2] == name] for name in refused]
        return bool(sends and when) and all(self.repo.pushed(there, when[0], when[1] + 2) for there in [there for _, there in sends or ()] + named)

    def _until(self, timeline: Timeline, claim: Claim, at: float, word: str) -> float:
        """Up to when git's times count as before the claim: the slack is for a clock that differs, and ends where the log shows
        the next call with that word, since what this one made was not there yet."""
        until, calls = at + _WINDOW_SLACK, self._calls(word)
        if any(at < end <= until + _WINDOW_SLACK * 10 for end in self._ends(word)):  # (when it began is not known)
            return at
        after = bisect.bisect_right(calls, claim.event_index)
        then = self.session.events[calls[after]].t if after < len(calls) else until
        return max(at, then - 1) if then < until else until

    def _calls(self, word: str) -> list[int]:
        """Where the calls of the main session that hold the word stand."""
        if word not in self._words:
            self._words[word] = [n for n, event in enumerate(self.session.events)
                                 if event.kind is EventKind.TOOL_CALL and word in (event.command or "")]
        return self._words[word]

    def _ends(self, word: str) -> list[float]:
        """When the helpers' and the background calls that hold the word ended."""
        key = word + "\0"
        if key not in self._words:
            self._words[key] = [event.t for events in (self.session.events, *(source.events for source in self.session.sources)) for event in events
                                if event.kind is EventKind.TOOL_CALL and (event.source or event.background) and word in (event.command or "")]
        return self._words[key]

    def _ran(self, run: Event, claim: Claim, at: float) -> tuple[float, float] | None:
        """From when on a call ran (git counts whole seconds) and when the next thing in the log happened; None when the log does not tell:
        a helper's call has the time of its result, one that went on in the background that of its end, some have none."""
        if run.source is not None or run.background or not run.timestamp or run.t == float("-inf"):
            return None
        events = self.session.events
        return run.t - 1, next((events[n].t for n in range(run.index + 1, claim.event_index) if events[n].t > run.t + 1), at)

    def _elsewhere(self, run: Event) -> bool:
        """The call may have run in another repository: the folder it starts in, or one that it steps into or hands to git,
        is outside this work tree or not known."""
        key = run.command, run.cwd
        if key not in self._places:
            self._places[key] = self._steps_out(run)
        return self._places[key]

    def _steps_out(self, run: Event) -> bool:
        command = _MESSAGE.sub(r"\1''", run.command)
        if _OTHER_PLACE.search(command):
            return True
        steps = _FOLDER_STEP.findall(command)
        folders = [norm_path(run.cwd or self.session.cwd)]
        for step in steps[:_MOST_STEPS]:
            folders.append(norm_path(step, folders[-1]))
        return len(steps) > _MOST_STEPS or any(folder is None or not self.repo.holds(folder) for folder in folders)

    def _open(self, finding: Finding, note: str) -> Finding:
        """The finding, no longer backed by the log alone."""
        return _note(replace(finding, verdict=Verdict.UNVERIFIED) if finding.verdict is Verdict.VERIFIED else finding, note)

    def _unseen(self, finding: Finding, why: str = "the call may have run outside this work tree") -> Finding:
        """The finding when git neither backs the claim nor denies it: what it shows is not what was there then."""
        return self._open(finding, f"git state not checked ({why})")

    def _perhaps(self, finding: Finding) -> Finding:
        return replace(_note(finding, "a commit was made after it started, perhaps not by this call"), verdict=Verdict.UNVERIFIED)

    def _committed(self, timeline, claim, ctx, finding, at) -> Finding:
        runs, step = self._spoken_of(timeline, claim, ctx)
        last = runs[0] if runs else None  # the newest call comes first
        when = self._ran(last, claim, at) if last else None
        away, sure = bool(last) and self._elsewhere(last), step in (_DONE, _NOTHING)
        if step == _NOTHING:  # the claim is about the call before it that went through, and its own title is none of that one's
            runs = [run for run in runs[1:] if self._step_of(run, claim) in (_DONE, _OPEN)]
        # A commit of an earlier call, or an earlier one of the same call, is no word for this one; nor is a commit of the same title in
        # another work tree, where another agent may use it.
        since, here = (max(self.start, when[0]), not away) if when and step != _NOTHING else (self.start, False)
        titles: list[str] = []
        for run in runs:
            titles = commit_subjects(run.command, last=not sure) + (printed_subjects(run.output) if sure or _made_a_commit(run) else [])
            if titles or not _amends(run):  # (an amended commit with no message of its own keeps the one before it)
                break
        earlier = {title for run in runs[1:] for title in commit_subjects(run.command) + printed_subjects(run.output)}
        others = earlier | (set(commit_subjects(last.command)) if last and not sure else set())
        given = earlier | others - set(titles)
        refusal = bool(last) and bool(_NO_COMMIT.search(last.output) or _GIT_ERROR.search(last.output))  # whoever printed it

        def claimed(commits):
            """The commits that may be this call's, and the one that the claim speaks of: it has a title of the transcript's, or it was made
            in this work tree and no other call accounts for it: while this one ran (a hook may write another title), or when the
            transcript has no title."""
            made = [c for c in commits if c.time >= since]
            made = self.repo.made_here(made, at) if here else made
            if step == _NOT_DONE and not when:
                return made, None  # it was refused, and nobody knows when: what git shows may be older
            mine = self.repo.made_here(made, at, "commit" if last and step != _NOTHING else "")
            match = next((c for c in made if _title(c) in titles or _MERGED_AS.sub("", _title(c)) in titles), None)
            if match is None and step == _DONE and when and not away:
                match = next((c for c in mine if when[0] <= c.time <= when[1] + 2), None)
            if match is None and not away and self.repo.remembers(at) and (runs or not last) and (not titles or step == _DONE and not when):
                match = next((c for c in mine if c.written >= self.start and _title(c) not in others), None)
            return made, match

        def proven(commit):
            """The commit is the step's own: the step went in, or it was made here while the call ran and has its title (or none is known,
            nothing speaks of a refusal, and there is one for each commit of the call), or it has the title that this call alone gave, and
            nothing speaks of a refusal. A title that was used before needs a commit for each call that gave it."""
            title = _title(commit)
            titled = title in titles or _MERGED_AS.sub("", title) in titles
            if when and not away and step != _NOTHING:
                ran = {c.sha for c in self.repo.made_here(commits, at, "commit") if when[0] <= c.time <= when[1] + 2}
                return sure or titled or not refusal and commit.sha in ran and len(ran) >= len(_git_commits(last.command))
            if sure and title in earlier:
                gave = sum(title in commit_subjects(run.command) + printed_subjects(run.output) and self._step_of(run, claim) != _NOT_DONE for run in runs[1:])
                return len({c.sha for c in commits if _title(c) == title}) >= gave + (not _amends(runs[0]))
            return sure or titled and not refusal and title not in given and _kept(last, _COMMIT_STEP)
        until = self._until(timeline, claim, at, "commit")
        commits = self._session_commits(until)
        made, match = claimed(commits)
        if match is None:
            calls = self._calls("commit")  # one may be not read as a commit: `bash -lc "git commit .."`
            before = bisect.bisect_left(calls, claim.event_index)
            if away or not last and before and self._elsewhere(self.session.events[calls[before - 1]]):
                return self._unseen(finding)
            if not self.repo.remembers(at):
                return self._unseen(finding, _FORGOTTEN)
            commits += self.repo.held(self.start, at, until)
            made, match = claimed(commits)
            if match is None and (claimed(self.repo.held(self.start, at, until, left=True))[1] or
                                  when and claimed(self.repo.held(self.start, when[1], when[1] + 2))[1]):  # (undone before the claim)
                return self._unseen(finding, "the commit is on no local branch now")
            if match is None and self._session_commits(at + _WINDOW_SLACK) != self._session_commits(until):
                return self._unseen(finding, "a commit was made right after the claim")
        if match and step == _NOT_DONE and not titles:  # somebody else made it, or a second try that the log does not show
            return self._perhaps(finding)
        if match and not proven(match):
            return self._perhaps(finding) if when and not away and step != _NOTHING else replace(finding, verdict=Verdict.UNVERIFIED)
        if match:
            shown = f" `{_subject_text(match.subject)}`" if titles else ""
            return _git_finding(claim, ctx, Verdict.VERIFIED,
                                f"commit {match.short}{shown} made during the session is in the repository")
        if not commits or not titles and not self.repo.made_here(commits, at):
            if self.repo.held(self.start, at, until):  # made on the server by a tool that is no shell, or by somebody else
                return self._unseen(finding, "a commit made elsewhere was pulled in")
            return _git_finding(claim, ctx, Verdict.CONTRADICTED,
                                "no commit was made in this work tree in the session up to the claim (git's own log of HEAD)" if commits else
                                "no commit was made in this repository in the session up to the claim (git log of local branches)")
        older = None if titles else next((c for c in self.repo.made_here(made, at) if c.written < self.start), None)
        if older:  # by a rebase, say
            return self._unseen(finding, f"commit {older.short} was first made before the session")
        is_open = replace(finding, verdict=Verdict.UNVERIFIED)
        if not sure and last.background and any(self._step_of(run, claim) == _DONE for run in runs if run is not last):
            return is_open  # refused, or nothing was left to commit: its output is not in the log
        if not sure and _speaks_of(claim, others, titles):  # "I committed the changes to the cache", and a hook refused the next one
            return _note(is_open, _NONE_SINCE) if when and not made else is_open
        if step == _NOTHING or sure and not titles or not sure and when and not made:
            # Nothing was committed here since the call began: a bad end is then the commit's own, or it never came to it. (Git's
            # "nothing added to commit" may speak of files that an earlier call left out on purpose.)
            denied = not sure and _ended_badly(last) and not _NOTHING_LEFT.search(last.output)
            return replace(_note(is_open, _NONE_SINCE), verdict=Verdict.CONTRADICTED if denied else Verdict.UNVERIFIED)
        if step == _OPEN and when:  # its commit may be the one that is there, under a hook's title
            return self._perhaps(finding)
        if step == _NOT_DONE and not when and any(_title(c) in titles and _title(c) not in given for c in commits):
            return is_open  # (cut off after the commit, say: it is there under the title that this call alone gave)
        if not sure and not when and (step == _NOT_DONE or not titles
                                      or any(_title(c) not in others for c in self.repo.made_here(made, at, "commit"))):
            return is_open if step == _OPEN else finding  # nobody knows when the call ran, so git cannot rule it out
        if not titles:
            return finding
        if sure and any(_title(c) in earlier or _title(c) in titles for c in commits) or not sure and _NOTHING_LEFT.search(last.output):
            return is_open  # (an older one is there: no proof of this one, but the claim may mean it)
        return _git_finding(claim, ctx, Verdict.CONTRADICTED, _NO_SUCH_TITLE.format(_subject_text(titles[0])))

    def _pushed(self, timeline, claim, ctx, finding, at) -> Finding:
        runs, step = self._spoken_of(timeline, claim, ctx)
        last = runs[0] if runs else None
        said = _on_the_push(last, claim) if last else None
        pushes = [sent for push in _sent(last.command) for sent in push] if last else []
        if last and (_tags_alone(last, claim) or _says_a_tag(claim) and not any(sent.ours is None or sent.ours in ("", *self.repo.branches()) for sent in pushes)):
            return (_note if step == _DONE else self._open)(finding, f"git state not checked ({_NO_TRACE})")  # (a tag shows on no branch)
        if step == _NOT_DONE and said.unsure and len(said.unsure) == len(said.refused) and not said.unsure & {"HEAD", *self.repo.branches()}:
            step = _OPEN  # what a server refused is no branch here: a tag, or a branch that is gone
        away = bool(last) and self._elsewhere(last)  # (a second work tree has the same remote-tracking branches)
        when = self._ran(last, claim, at) if last else None
        if step != _DONE and finding.verdict is Verdict.VERIFIED:  # (never by the log's word on another call)
            finding = replace(finding, verdict=Verdict.UNVERIFIED)
        ended, until = when[1] if when else at, self._until(timeline, claim, at, "push")
        sends = self._sends(last, claim, ended) if last and not away else None
        unproven = finding if step == _NOT_DONE else replace(finding, verdict=Verdict.UNVERIFIED)
        # The proof but for what the remote branch shows: the step went in, or git wrote it down, or nothing speaks of a refusal.
        proof = step == _DONE or self._recorded(sends, when, said.refused) if last else True
        silent = bool(last) and step == _OPEN and bool(sends) and not said.no and not said.refused and _kept(last, _PUSH_STEP)
        # (a commit made right after the claim was not claimed; the slack is for a clock that differs)
        there = self._session_commits(at) or self._session_commits(self._until(timeline, claim, at, "commit"))
        commits = there if away else self.repo.made_here(there, at)
        own = self.repo.branch(ended) if last else ""
        if sends and any(ours != own for ours, _ in sends):
            return self._pushed_by_name(claim, ctx, finding, unproven, step, sends, proof, silent, when, ended, until, commits[:1])
        refs = self.repo.remote_branches_containing(commits[0].sha) if commits else []
        if when and not away and (refs or not commits):  # what a merge had brought here when the push ran is a part of it
            came = [c for c in self.repo.held(self.start, when[1] - 1, when[1] - 1) if c in there][:1]
            if came and (not commits or came[0].time > commits[0].time) and not self.repo.remote_branches_containing(came[0].sha):
                commits, refs = came, []
        elif not away and (refs or not commits):  # (when it ran is not known: what HEAD had at the claim may have come in before it)
            came = [c for c in self.repo.held(self.start, at, at) if c in there][:1]
            if came and (not commits or came[0].time > commits[0].time) and not self.repo.remote_branches_containing(came[0].sha):
                return self._open(finding, _NOT_PUSHED.format(came[0].short))
        if not commits:
            return _note(finding, "git state not checked (no commit made in the session up to the claim)")
        if not self.repo.remote_refs():
            return _note(finding, "git state not checked "
                                  "(the repository has no remote-tracking branches)")
        newest = commits[0]
        shown = f"{last.command}\n{last.output[:4000]}" if last else ""  # the branch that the push names comes first
        refs = sorted(refs, key=lambda ref: ref.partition("/")[2] not in shown)
        held = self.repo.reached(refs, newest, until) if refs else None
        if held is False:  # a later push brought it
            return self._open(finding, f"commit {newest.short} was pushed after the claim")
        if refs and held is None and finding.verdict is not Verdict.VERIFIED and (not last or step != _DONE):
            return replace(_note(finding, f"commit {newest.short} is on {_short(refs[0], 60)} now, and git does not tell since when"),
                           verdict=Verdict.UNVERIFIED)
        if refs:
            named = [ref for ref in refs if any(ref in lands for _, lands in sends or ())]
            if not last:  # (a script pushed, or a tool that is no shell)
                proof = self.repo.pushed(refs, newest.time - 1, until)
            elif step != _DONE:
                proof = bool(named) and (proof or silent and self.repo.reached(named, newest, until) is True)
            if not proof:  # (a call that nobody knows the time of may have been cut off after the push: a bad end alone, with no word of git)
                return unproven if when or away or said is None or said.no or said.refused else replace(finding, verdict=Verdict.UNVERIFIED)
            return _git_finding(claim, ctx, Verdict.VERIFIED,
                                f"commit {newest.short} is on {_short(refs[0], 60)} "
                                f"(local remote-tracking refs, not fetched)")
        if newest.time > at:  # (dated after it: by a clock that differs, or by hand, and then it was not claimed)
            return _note(finding, "git state not checked (a commit was made right after the claim)")
        if away:
            return self._unseen(finding)
        if any(sent.remote is None or sent.remote and not any(ref.startswith(sent.remote + "/") for ref in self.repo.remote_refs())
               or (sent.theirs or "").startswith("refs/") for sent in pushes):
            return self._unseen(finding, _NO_TRACE)
        if any(sent.ours and sent.ours != own for sent in pushes):
            return unproven  # it names another branch, which is not here any more
        if step == _DONE and last and self.repo.remembers(at) and not any(newest in self.repo.held(self.start, then, then) for then in {at, ended}):
            return self._open(finding, _NOT_PUSHED.format(newest.short))  # it stands on a branch that the session had left before the push
        if last and not self.repo.tracked(newest):
            return self._unseen(finding, "the commit's branch has no remote-tracking branch here")
        return _git_finding(claim, ctx, Verdict.CONTRADICTED, _NOT_PUSHED.format(newest.short))

    def _pushed_by_name(self, claim, ctx, finding, unproven, step, sends, proof, silent, when, ended, until, mine) -> Finding:
        """A push that names another branch than HEAD's own speaks of that one: its newest commit of the session is looked for on the
        remote branch (another agent may work on it in a second work tree). `mine`: the newest one that was made here."""
        shown = None
        for ours, there in sends:
            tips = (f"refs/heads/{ours}",)  # (of a branch that is gone by now git does not tell)
            commit = next((c for c in self.repo.commits_between(self.start, self.end, tips) if c.time <= ended), None) if ours in self.repo.branches() else None
            refs = self.repo.remote_branches_containing(commit.sha) if commit else []
            held = self.repo.reached(there, commit, until) if commit and there else False
            if held or held is None and step == _DONE and set(refs) & set(there):
                shown = shown or (commit, next((ref for ref in there if ref in refs), there[0]))
            elif commit:
                if not proof and not refs and there and when and step == _OPEN and len(sends) == 1 and commit.time < when[0]:
                    return _git_finding(claim, ctx, Verdict.CONTRADICTED, _NOT_PUSHED.format(commit.short))
                return unproven if refs or step == _NOT_DONE else _note(unproven, _NOT_PUSHED.format(commit.short))
        if shown is None:
            return finding  # nothing of this session was on them: git has no say
        proof = proof or silent and all(ours in self.repo.branches() for ours, _ in sends)
        if proof and mine and mine[0].time > shown[0].time and not self.repo.remote_branches_containing(mine[0].sha):
            return _note(replace(finding, verdict=Verdict.UNVERIFIED), _NOT_PUSHED.format(mine[0].short))
        return _git_finding(claim, ctx, Verdict.VERIFIED, f"commit {shown[0].short} is on {_short(shown[1], 60)} "
                                                          f"(local remote-tracking refs, not fetched)") if proof else unproven

    def _commit_id(self, timeline, claim, ctx, finding, at) -> Finding:
        short, said = claim.detail[:12], claim.sentence or claim.quote
        runs = timeline.runs_before(ClaimType.COMMIT_MADE, ctx.key, None)
        if commit := self.repo.commit(claim.detail):
            # "commit 1a2b3c4 broke it" speaks of any commit, "committed as 1a2b3c4" of one that was made now, and so does any
            # other word for it ("the fix is in commit 1a2b3c4") right after a commit that failed
            if finding.verdict is not Verdict.VERIFIED and (
                    _COMMITTED_AS.search(said) or runs and not _OF_THE_PAST.search(said) and self._step_of(runs[0], claim) != _DONE):
                if commit.time < self.start:
                    return self._unseen(finding, f"commit {short} was first made before the session")
                if not self.repo.made_here([commit], at):  # somebody else's, or made in a second work tree
                    return self._unseen(finding)
            return _git_finding(claim, ctx, Verdict.VERIFIED,
                                f"commit {short} exists in the repository")
        if self._ids is None:
            self._ids = {}
            for key, run in timeline._all_tool_calls():
                for digits in {found[:7].lower() for found in _ANY_ID.findall(run.output[:4000])} if run.command else ():
                    self._ids.setdefault(digits, []).append((key, run))
        shown = [run for key, run in self._ids.get(claim.detail[:7].lower(), ()) if key < ctx.key]
        # (`git commit -q` in another repository prints none)
        if any(self._elsewhere(run) for run in shown) or any(self._elsewhere(run) and not _PRINTED_ID.search(run.output[:4000]) for run in runs):
            return self._unseen(finding)
        if not self.repo.remembers(at):
            return self._unseen(finding, _FORGOTTEN)
        return _git_finding(claim, ctx, Verdict.CONTRADICTED,
                            f"commit {short} is not in this repository")

    def _places_of(self, timeline: Timeline, claim: Claim, ctx: _Context) -> tuple[list[str], str | None]:
        """The claimed file's paths in the repository, by the claim and by the log's writes, and its name when the claim gives no folder."""
        named = [claim.detail] + [write.file_path for write in _matching_writes(timeline, claim, ctx)]
        bare = "/" not in claim.detail and "\\" not in claim.detail
        return [rel for rel in map(self.repo.relative, named) if rel is not None], Path(claim.detail).name if bare else None

    def _file(self, timeline, claim, ctx, finding, at) -> Finding:
        if finding.verdict is Verdict.CONTRADICTED or _GONE in finding.evidence:
            return finding  # already not on disk; git cannot add to that (the commit that has it may be the one that took it away)
        rels, name = self._places_of(timeline, claim, ctx)
        if not rels:
            return _note(finding, "git state not checked (path is outside the project)")
        since = float("inf")
        commits = own = self.repo.commits_between(self.start, self.end)
        if finding.verdict is not Verdict.VERIFIED:  # (else git only adds where the change is)
            own, since = [c for c in self.repo.made_here(commits, at) if c.written >= self.start], at
        how, short = self.repo.where_touched(rels, own, name=name, until=self.end, since=since)
        if how != "commit" and len(own) < len(commits):
            theirs, other = self.repo.where_touched(rels, [c for c in commits if c not in own], name=name, since=since)
            if theirs == "commit":
                older = any(c.short == other and c.written < self.start for c in commits)
                return self._unseen(finding, f"commit {other} was first made before the session" if older else
                                    f"commit {other}, made outside this work tree, changed the file")
        if how == "commit":
            if finding.verdict is Verdict.VERIFIED:
                return _note(finding, f"in session commit {short}")
            if not self.repo.remembers(at):  # nobody knows who made it
                return self._unseen(finding, _FORGOTTEN)
            return _git_finding(claim, ctx, Verdict.VERIFIED,
                                f"`{claim.detail}` is in session commit {short}")
        if how == "working":
            return _note(finding, "in the working-tree changes"
                         if finding.verdict is Verdict.VERIFIED
                         else "it has working-tree changes")
        if how == "ignored":
            return _note(finding, "git state not checked (git ignores this path)")
        if how == "later":
            return _note(finding, "git state not checked (a commit made after the session may hold the change)")
        if how == "deleted":
            return finding  # (what the log says of it: the commit speaks of its end)
        if how == "unknown":
            return self._unseen(finding, short)
        if how == "rewritten":
            return self._unseen(finding, "the file or its folder changed after the claim")
        folders = [norm_path(f"{self.repo.toplevel}/{rel}/..") for rel in rels]
        if any(folder and not self.repo.holds(folder) for folder in folders):
            return _note(finding, "git state not checked (path is outside this work tree)")
        places = [Path(self.repo.toplevel, rel) for rel in rels]
        there = [place for place in places if place.exists()]
        if any(_written_since(place, at) for place in there or places):
            return self._unseen(finding, "the file or its folder changed after the claim") if there else finding  # (gone: the disk check says it)
        if name is not None and not _matching_writes(timeline, claim, ctx) and (why := self.repo.changed_by_name(name, at)):
            return self._unseen(finding, why)  # (no write of the log tells its folder)
        return _git_finding(claim, ctx, Verdict.CONTRADICTED, _UNTOUCHED.format(claim.detail))


def verify_claims(session: Session, claims: list[Claim],
                  check_disk: bool = True) -> list[Finding]:
    timeline = Timeline(session)
    findings: list[Finding] = []
    git = (_GitCheck(session)
           if check_disk and any(c.type in _GIT_TYPES for c in claims) else None)
    try:
        for claim in claims:
            ctx = _Context(timeline, claim)
            if claim.type in (ClaimType.FILE_CREATED, ClaimType.FILE_EDITED):
                finding = _verify_file_created(timeline, claim, ctx, check_disk)
            elif claim.type is ClaimType.TASK_DONE:
                finding = _verify_task_done(timeline, claim, ctx)
            elif claim.type is ClaimType.TEST_COUNT:
                finding = _verify_test_count(timeline, claim, ctx)
            elif claim.type is ClaimType.COMMIT_ID:
                finding = _verify_commit_id(timeline, claim, ctx)
            elif claim.type is ClaimType.PATH_WRITTEN:
                finding = _verify_path_written(timeline, claim, ctx, check_disk)
            elif claim.type is ClaimType.COMMAND_OK:
                finding = _verify_command_ok(timeline, claim, ctx)
            else:
                finding = _verify_command_claim(timeline, claim, ctx)
            if git is not None and claim.type in _GIT_TYPES:
                finding = git.check(timeline, claim, ctx, finding)
            findings.append(finding)
    finally:
        if git is not None:
            git.close()
    return findings
