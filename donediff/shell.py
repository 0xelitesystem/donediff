"""Split a shell command into statements and pipeline stages.

The auditor needs to know what a command actually ran, not which words
appear in it: `grep -rn pytest src | head` reads files, it does not run
the tests. This module splits a Bash or PowerShell command line into
statements (separated by &&, ||, ;, & or a newline) and each statement
into pipeline stages (separated by |), outside quotes and here-doc
bodies, and normalises the head of each stage so a check runner can be
recognised by the program it starts.

It is a small, linear scanner, not a shell. It errs toward not seeing a
check (a command it cannot read counts as no evidence and no signal).
"""

from __future__ import annotations

import bisect
import functools
import os
import re
import stat
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

# Programs whose job is to page or filter output. As the last stage of a
# pipeline they decide its exit status (without pipefail), so a failing
# test run piped into one of them reports exit 0.
FILTERS = frozenset({
    "tail", "head", "grep", "egrep", "fgrep", "rg", "less", "more",
    "sort", "uniq", "wc", "cut", "awk", "sed", "tee", "tr", "column",
    "select-object", "select", "select-string", "sls", "findstr",
    "out-string", "out-host", "where-object", "where", "measure-object",
})

# Words that only modify how the next program starts.
_PREFIX_WORDS = frozenset({
    "do", "then", "else", "elif", "time", "sudo", "env", "exec", "nohup",
    "command", "builtin", "!", "&", "{", "(", "nice", "xvfb-run",
})
# Runners that start the program named after them.
_RUNNERS = {
    "uv": "run", "poetry": "run", "pipenv": "run", "hatch": "run",
    "pdm": "run", "rye": "run",
}
_SHELL_WRAPPERS = frozenset({"bash", "sh", "zsh", "pwsh", "powershell", "cmd"})
_WRAPPER_FLAGS = frozenset({"-c", "-lc", "-ic", "-command", "/c", "/k"})

# A quoted body is read once and never given back (nothing after the loop can fail, so the words
# are the same): a long body keeps no saved state for each of its characters.
_WORD = re.compile(r"""(?:"[^"\\]*+(?:\\.[^"\\]*+)*+"?|'[^']*'?|[^\s"'])+""")
_ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_PY_HEAD = re.compile(r"(?:python[0-9.]*|py)", re.IGNORECASE)
_EXE_SUFFIX = re.compile(r"\.(?:exe|cmd|bat)$", re.IGNORECASE)
# A here-doc operator, `<<` or `<<-`, and the blanks after it; its delimiter word is
# read by _heredoc_word. Any `<<` that is not `<<<` and not a shift inside (( )) opens one.
_HEREDOC = re.compile(r"<<(-?)[ \t]*")
_DELIMITER_END = frozenset(" \t\r\n;&|<>()")
_ARITH_OPEN = re.compile(r"\(\(")
_ARITH_CLOSE = re.compile(r"\)\)")
# Shells that take only the first word after -c as the command (the rest are $0, $1 ...).
_POSIX_SHELLS = frozenset({"bash", "sh", "zsh", "dash", "ksh"})
# Interpreter options that may sit between python (or py) and -m.
_PY_VERSION_FLAG = re.compile(r"^-(?:[0-9][0-9.]*(?:-(?:32|64))?|V:\S+)$")
_PY_SINGLE_FLAGS = re.compile(r"^-[uBOEIsSbdqRP]+$")
_PY_ARG_FLAGS = frozenset({"-X", "-W"})
# timeout's options that take a value, before its duration.
_TIMEOUT_ARG_FLAGS = frozenset({"-s", "-k", "--signal", "--kill-after"})


class QuotedParts:
    """The matches of a quoted-part pattern, `'[^']*'` or `"(?:[^"E]|E.)*"` (E the escape, a
    group round the `".."` body allowed), found in one pass, with `finditer` and `sub` as the
    pattern gives them. The pattern on its own starts again at every escaped quote inside an
    unclosed `".."` and runs to the end each time, so a long run of them takes time with the
    square of its length. Here a `".."` that does not close marks where its body stopped, and a
    `"` before that point cannot start one either (its body is the same text from the same
    place); a `'` with no `'` after it marks every later one the same. The pattern is run only
    on a part known to close (the same match, read over the part alone). `regex` is the
    pattern itself."""

    def __init__(self, regex: re.Pattern, escape: str = "\\"):
        self.regex = regex
        e = re.escape(escape)
        # the body of a `".."`: plain runs and escaped characters, read once with no way back
        self._body = re.compile(rf'[^"{e}]*+(?:{e}.[^"{e}]*+)*+', regex.flags & re.DOTALL)

    def finditer(self, text: str):
        n, pos, dead = len(text), 0, 0  # a `"` before `dead` starts no part
        single, double = text.find("'"), text.find('"')  # the next of each; -1: none left
        while pos < n:
            if 0 <= single < pos:
                single = text.find("'", pos)
            if 0 <= double < max(pos, dead):
                double = text.find('"', max(pos, dead))
            if single >= 0 and (double < 0 or single < double):
                i, end = single, text.find("'", single + 1)
                if end < 0:
                    single = -1  # no `'` after it, so no later `'` starts a part either
                    continue
            elif double >= 0:
                i, end = double, self._body.match(text, double + 1).end()
                if end == n or text[end] != '"':
                    dead = end  # a `"` before here reads the same body on: none closes
                    continue
            else:
                return
            yield self.regex.match(text, i, end + 1)
            pos = end + 1

    def sub(self, repl, text: str) -> str:
        out, last = [], 0
        for m in self.finditer(text):
            out += [text[last:m.start()], repl(m) if callable(repl) else m.expand(repl)]
            last = m.end()
        out.append(text[last:])
        return "".join(out)


def _heredoc_word(command: str, i: int) -> tuple[str, int] | None:
    """The here-doc delimiter whose word starts at `i`, with quotes and backslashes
    removed (any characters), and the index after the word; None when the reader cannot
    read it: no word, an unclosed quote, or a `$(`, `${` or backquote in it."""
    out: list[str] = []
    n = len(command)
    j = i
    while j < n and command[j] not in _DELIMITER_END:
        ch = command[j]
        if ch == "\\":
            if j + 1 >= n or command[j + 1] in "\r\n":
                return None
            out.append(command[j + 1])
            j += 2
        elif ch == "'":
            close = command.find("'", j + 1)
            if close < 0:
                return None
            out.append(command[j + 1:close])
            j = close + 1
        elif ch == '"':
            k = j + 1
            while k < n and command[k] != '"':
                if command[k] == "`" or command.startswith(("$(", "${"), k):
                    return None
                if command[k] == "\\" and k + 1 < n and command[k + 1] in "$`\"\\":
                    k += 1
                out.append(command[k])
                k += 1
            if k >= n:
                return None
            j = k + 1
        elif ch == "`" or command.startswith(("$(", "${"), j):
            return None
        else:
            out.append(ch)
            j += 1
    return ("".join(out), j) if j > i else None


def _ansi_c_opener(buf: list[str]) -> bool:
    """True when a `'` next opens Bash's ANSI-C quote `$'..'`: `buf` (the parts of the
    stage so far) ends in an odd run of unquoted, unescaped `$`. In `$$'` the two `$` are
    the process id and the quote is a plain one; in `$$$'` the last `$` opens `$'`. The
    look back covers the run just before this quote only, so a line stays linear."""
    k = len(buf)
    while k and buf[k - 1] == "$":
        k -= 1
    return (len(buf) - k) % 2 == 1


@dataclass
class Statement:
    """One pipeline and the operator that follows it ('' at the end)."""

    stages: list[str]
    op: str
    start: int = 0  # span of the statement in the command, operator excluded
    end: int = 0
    # Per stage, under PowerShell rules: where the first `#` the scanner kept as text
    # stands in the stage (0 when one stood earlier on the same line), -1 for none.
    # A check after such a `#` may sit in a comment PowerShell reads there.
    marks: list[int] = field(default_factory=list)


def split_statements(command: str, shell: str | None = None, *,
                     keep_text: bool = False) -> list[Statement]:
    """Split a command into statements (see _split_statements). The same command is
    split by many readers, so the split is kept per (command, shell, keep_text); each
    caller gets its own copies, so no caller can change what another one reads."""
    return [Statement(list(s.stages), s.op, s.start, s.end, list(s.marks))
            for s in _split_statements_kept(command, shell, keep_text)]


@functools.lru_cache(maxsize=256)
def _split_statements_kept(command: str, shell: str | None,
                           keep_text: bool) -> tuple[Statement, ...]:
    return tuple(_split_statements(command, shell, keep_text=keep_text))


def _split_statements(command: str, shell: str | None = None, *,
                      keep_text: bool = False) -> list[Statement]:
    """Split at top-level &&, ||, ;, &, newline and |, in one pass.

    `shell` is the shell the command runs in ("powershell", "bash", None when not
    known). A `#` that only PowerShell reads as a comment (see _word_start) starts
    one in a PowerShell call and, failing closed, when the shell is not known; in a
    bash call it is text, and so it is for an unknown shell with `keep_text` (the
    scans for exit words, rewritten words and write targets keep the text after it).
    Outside a bash call a line that ends in an unquoted backtick is joined to the next.
    In a PowerShell call the backtick is the escape, inside and outside double quotes,
    and `\\` is plain text (`Write-Output "a\\"; x` runs x); otherwise `\\` escapes.

    Under PowerShell rules every character PowerShell reads as whitespace is a blank
    between words (_ps_blank), and each stage records in `marks` where an unquoted `#`
    kept as text stands, so a reader can cap a check after it (rule: a kept `#` caps
    every check after it on its line, whichever way PowerShell reads it). In a Bash call
    so does a `#` right after `)` or `}`."""
    ps_comments = not (shell == "bash" or (shell is None and keep_text))
    ps = shell == "powershell"
    escape = "`" if ps else "\\"  # PowerShell escapes with the backtick, in and out of "..."
    statements: list[Statement] = []
    stages: list[str] = []
    marks: list[int] = []
    buf: list[str] = []
    heredocs: list[tuple[str, bool]] = []
    arith: tuple[list[int], list[int]] | None = None  # (( and )) positions, for `<<`
    started = False  # the current stage has a non-blank character
    last_blank = -1  # index in buf of the last space or tab between words, -1 for none
    args = False  # a word stands before last_blank: the current word is an argument
    mode = "start"  # how PowerShell reads the current word (see _next_mode)
    groups: list[bool] = []  # brackets the stage's earlier words left open (see _open_groups)
    unclosed_until = -1  # a `${` before this index has no `}` on its line
    stage_hash = -1  # length of buf at the first kept `#` of the stage, -1 for none
    line_hash = False  # a kept `#` stood in an earlier stage of this line
    stmt_start = 0
    i, n = 0, len(command)

    def blank(ch: str) -> bool:
        return ch in " \t" or (ps_comments and _ps_blank(ch))

    def end_stage() -> None:
        nonlocal started, last_blank, args, mode, stage_hash, line_hash
        raw = "".join(buf)
        stages.append(raw.strip())
        lead = len(raw) - len(raw.lstrip())
        marks.append(0 if line_hash else max(0, stage_hash - lead) if stage_hash >= 0 else -1)
        line_hash = line_hash or stage_hash >= 0
        stage_hash = -1
        buf.clear()
        groups.clear()
        started = False
        last_blank, args = -1, False
        mode = "start"

    def end_word(parts: list[str]) -> None:
        # A word of the stage ended at a blank: how does PowerShell read the next one, and
        # which brackets are still open? Each word is read here once, so a line stays linear.
        nonlocal mode
        mode = _next_mode(mode, parts)
        if ps_comments:
            _open_groups(groups, parts, ps)

    def argument_word() -> bool:
        # The current word is read by the argument rule (_ps_argument_comment) unless it is
        # known to sit in an expression: a word of one, or the first word of a pipeline
        # element known to be a value (_value_parts). Not known reads as an argument.
        if mode != "start":
            return mode != "expr"
        return not _value_parts(buf, last_blank + 1)

    def end_statement(op: str, at: int) -> None:
        nonlocal stages, marks, stmt_start
        end_stage()
        if any(stages):
            statements.append(Statement(stages=stages, op=op,
                                        start=stmt_start, end=at, marks=marks))
        stages, marks = [], []
        stmt_start = at + len(op)

    while i < n:
        ch = command[i]
        if ch == "<" and ps_comments and command.startswith("<#", i) \
                and _word_start(buf, started, last_blank, args):
            # A PowerShell block comment <# ... #> is skipped whole.
            close = command.find("#>", i + 2)
            i = n if close < 0 else close + 2
            continue
        if ch in "\\'\"@<" or (ch == "`" and ps):
            started = True
        if ch == escape and i + 1 < n and not (ps and command[i + 1] in "\r\n"):
            # An escaped character is text. In a PowerShell call the escape is the
            # backtick and `\` is plain text; a backtick at the end of a line is the
            # line join read below.
            buf.append(command[i:i + 2])
            i += 2
            continue
        if ch == "'" and not ps_comments and _ansi_c_opener(buf):
            # Bash's ANSI-C quote `$'..'`: `\` escapes inside, so `$'a\' #'` is one word and
            # the `#` is text. Only after a `$` that is not the second half of `$$` (the
            # process id): `$$'\'` is `$$` and a plain quote. (PowerShell, and the
            # shell-less split that fails closed as it does, close the string at the first
            # quote.)
            j = i + 1
            while j < n and command[j] != "'":
                j += 2 if command[j] == "\\" else 1
            close = min(j, n - 1)
            buf.append(command[i:close + 1])
            i = close + 1
            continue
        if ch == "'":
            close = command.find("'", i + 1)
            close = n - 1 if close < 0 else close
            buf.append(command[i:close + 1])
            i = close + 1
            continue
        if ch == '"':
            j = i + 1
            while j < n and command[j] != '"':
                j += 2 if command[j] == escape else 1
            buf.append(command[i:j + 1])
            i = j + 1
            continue
        if ch == "@" and shell != "bash" and command[i + 1:i + 2] in ("'", '"') \
                and command[i + 2:i + 3] in ("\n", "\r"):
            # PowerShell here-string: @' ... '@ on its own line. Bash reads `@` and a
            # plain quote there, so a Bash call never opens one.
            closer = "\n" + command[i + 1] + "@"
            close = command.find(closer, i + 2)
            close = n if close < 0 else close + len(closer)
            buf.append(command[i:close])
            i = close
            continue
        if ps_comments and ch == "{" and buf and buf[-1] == "$" and i >= unclosed_until:
            # Under PowerShell rules a braced name `${...}` is one part of the word
            # whatever it holds (a blank, `#`, an escaped `` `} ``): up to the first
            # unescaped `}` on the line. Bash reads quotes inside `${...}` as quotes
            # (`${x:-'}'}`), so a bash reading goes on char by char.
            j = i + 1
            while j < n and command[j] not in "}\n":
                j += 2 if command[j] == "`" and command[j + 1:j + 2] not in ("", "\n") else 1
            if j < n and command[j] == "}":
                buf[-1] = "$" + command[i:j + 1]
                i = j + 1
                continue
            unclosed_until = j  # no `}` on this line: read on char by char
        if ch == "<" and command.startswith("<<", i) and not command.startswith("<<<", i) \
                and command[i - 1:i] != "<":
            if arith is None:  # where (( and )) stand, found once per call
                arith = ([m.start() for m in _ARITH_OPEN.finditer(command)],
                         [m.start() for m in _ARITH_CLOSE.finditer(command)])
            if bisect.bisect(arith[0], i) <= bisect.bisect(arith[1], i):
                op = _HEREDOC.match(command, i)
                word = _heredoc_word(command, op.end())
                if word is not None:  # a delimiter it cannot read opens nothing: `<<` stays
                    heredocs.append((word[0], op.group(1) == "-"))
                    buf.append(command[i:word[1]])
                    i = word[1]
                    continue
        # Outside a Bash call a lone carriage return ends a line, as it does in PowerShell 7
        # and 5.1 (Bash keeps it as text). When the shell is not known, a check after one on
        # its line is capped (marks), since Bash would read it in a comment or a word.
        lone_cr = ch == "\r" and shell != "bash" and command[i + 1:i + 2] != "\n"
        if (ch == "\n" or lone_cr) and shell != "bash" and buf and (
                buf[-1] == "`" or (buf[-1] == "\r" and len(buf) > 1 and buf[-2] == "`")):
            # A PowerShell line that ends in an unquoted backtick goes on on the next
            # line (`Set-Content `` ` `` newline `-Path x`): one statement, read as a blank.
            if buf[-1] == "\r":
                buf.pop()
            if started and len(buf) > 1 and not blank(buf[-2]):
                end_word(buf[last_blank + 1:-1])
            buf[-1] = " "
            if started:
                args = True
            last_blank = len(buf) - 1
            i += 1
            continue
        if ch == "\n" or lone_cr:
            end_statement("\n", i)
            line_hash = lone_cr and shell is None
            i += 1
            # Skip here-doc bodies opened on the line that just ended.
            for word, strip_tabs in heredocs:
                while i < n:
                    eol = command.find("\n", i)
                    eol = n if eol < 0 else eol
                    line = command[i:eol].rstrip("\r")
                    i = eol + 1
                    if (line.lstrip("\t") if strip_tabs else line) == word:
                        break
            heredocs.clear()
            continue
        if ch == "#" and _word_start(buf, started, last_blank, args, ps_comments,
                                     ps_comments and argument_word(), groups):
            # An unquoted # that starts a word or follows the end of a token (see
            # _word_start) starts a comment to the end of the line (outside a Bash call
            # a lone carriage return ends it too).
            eol = command.find("\n", i)
            eol = n if eol < 0 else eol
            if shell != "bash":
                cr = command.find("\r", i, eol)
                eol = cr if 0 <= cr and cr + 1 < eol else eol
            i = eol
            continue
        if ch == "#" and stage_hash < 0 and (ps_comments or (
                shell == "bash" and buf and buf[-1] in (")", "}"))):
            # Kept as text: mark it. In a Bash call a `#` right after a subshell's `)` starts
            # a comment and one after `$(..)` does not; both are read as text and marked, so
            # a check after it on its line is capped and a write after it is still read.
            stage_hash = sum(len(part) for part in buf)
        two = command[i:i + 2]
        if two in ("&&", "||"):
            end_statement(two, i)
            i += 2
            continue
        if ch == ";":
            end_statement(";", i)
            i += 1
            continue
        if ch == "|" and shell != "powershell" and (buf[-1:] == [">"] or buf[-2:] == [">", "&"]):
            # Bash's `>|` (and zsh's `>&|`) writes over a file even with noclobber set: a redirect,
            # no pipe. The stage keeps its plain form, so every reader reads both the same way.
            i += 1
            continue
        if ch == "|":
            end_stage()
            i += 2 if two == "|&" else 1
            continue
        if ch == "&" and command[i + 1:i + 2] != ">" and command[i - 1:i] not in (">", "<"):
            call = not started  # at the start of a stage PowerShell's `&` calls the next word
            end_statement("&", i)
            if call:
                mode = "call"
            i += 1
            continue
        if blank(ch):
            if started:
                if buf and not blank(buf[-1]):
                    end_word(buf[last_blank + 1:])
                args = True
            last_blank = len(buf)
        buf.append(ch)
        if not ch.isspace():
            started = True
        i += 1
    end_statement("", n)
    return statements


def _ps_blank(ch: str) -> bool:
    """True for a character PowerShell reads as whitespace between words: tab,
    space, vertical tab, form feed, U+0085, U+00A0, the Unicode space separators and
    the line and paragraph separators U+2028 and U+2029 (PowerShell 5.1 and
    7 both read them as blanks, so a `<#` after one opens a block comment). Not
    Python's whole isspace(): PowerShell keeps U+001C-U+001F inside a word, so a `#`
    after one stays text (and caps a later check: marks)."""
    return len(ch) == 1 and (ch in "\t\x0b\x0c\x85\u2028\u2029"
                             or unicodedata.category(ch) == "Zs")


# PowerShell number literals: 1, 1.5e3, 0x1F, 10kb, 7L, 2.5d.
_NUMBER_LITERAL = re.compile(
    r"[+-]?(?:0[xX][0-9a-fA-F]+|[0-9]+(?:\.[0-9]*)?(?:[eE][+-]?[0-9]+)?|\.[0-9]+)"
    r"(?:[lLdDuUnN]|[uU][lLsSyY])?(?:[kKmMgGtTpP][bB])?")
_NUMBER_CHARS = frozenset("0123456789abcdefABCDEFxXlLuUnNsSyYkKmMgGtTpP.+-")
# Characters of a variable name ($s, $env:s); `$?` is no name: `exit $?#x` stays one word.
_NAME_CHARS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_:")
# ... and of member access after it ($s.Length, $s.a.b, $t::x).
_MEMBER_CHARS = _NAME_CHARS | frozenset(".")


def _word_start(buf: list[str], started: bool, last_blank: int = -1,
                args: bool = False, powershell: bool = True, arg_word: bool = False,
                groups: list[bool] | None = None) -> bool:
    """True when a `#` or `<#` next would start a comment: at the start of the stage,
    after a space or tab (with `powershell` any PowerShell blank, _ps_blank), right
    after `(`; with `powershell` (a PowerShell
    call, or the shell not known: fail closed) also right after `)`, `{` (not `${`)
    or `}`, or right after a closing quote (PowerShell reads `'x'# ...` and `(...)# ...`
    as a comment). Without it (bash) every other `#` is text.

    Outside an argument PowerShell also ends a token at `]`, after a `$name` or
    `${name}` (with any `.name`, `?.name` or `::name` member parts: `$s.Length#`,
    `${s}.a#`, `$s?.a#`; a braced name is one part of `buf` whatever it holds:
    `${a b}.c#`, `${a#b}.c#`) and after a number literal, so with `powershell` a `#`
    right after any of those starts a comment. A `#` inside a plain word stays text,
    the first word of a stage included (`echo#`, `5passed#`, `${#x}`, `$#`):
    split_statements marks it. `last_blank` is the index in `buf` of the last space or
    tab between words, `args` whether a word stands before it, `arg_word` whether the
    current word is read by the argument rule: everywhere but a word known to sit in an
    expression (_next_mode; an argument of a command, after an operator-like word too,
    and any word whose mode is not known): there _ps_argument_comment reads the word,
    with `groups`, the brackets earlier words of the stage left open (_open_groups).
    Each look back stops at a `#` or at the start of the word, so a line stays linear."""
    if not started:
        return True
    if not buf:
        return False
    last = buf[-1]
    if last in (" ", "\t", "(") or (powershell and _ps_blank(last)):
        return True
    if not powershell:
        # bash: a `#` inside a word is text, after a `)` too (`$(echo a)#`, `$((1))#`).
        # The check-finding split (PowerShell rules) still reads it as a comment.
        return False
    if last == "{":
        return not (len(buf) > 1 and buf[-2].endswith("$"))  # ${#x} is text
    begin = last_blank + 1  # the current word is buf[begin:]
    if arg_word:
        return _ps_argument_comment(buf, begin, groups or [])
    if last in (")", "}", "]") or _braced(last):
        return True
    if len(last) >= 2 and last[0] == last[-1] and last[0] in "'\"":
        return True
    # Outside an argument (a statement start, after `=`, `(`, `,` or an operator word)
    # a `$name`, member access and a number literal end a token, so a `#` right after
    # them starts a comment. A `#` inside the first word of a stage follows the rule of
    # one inside a plain argument word: PowerShell reads `echo#` as one word, so the
    # statement after it runs.
    j = len(buf) - 1
    while j >= begin and (buf[j] in _MEMBER_CHARS or (
            buf[j] == "?" and j + 1 < len(buf) and buf[j + 1] == "."
            and j > begin and (buf[j - 1] in _NAME_CHARS or _braced(buf[j - 1])
                               or _value_end(buf[j - 1])))):
        j -= 1  # a name and its member parts, with a null-conditional `?.` ($s?.a)
    if j < len(buf) - 1 and j >= begin and (buf[j] == "$" or _braced(buf[j])):
        # $name#, $env:name#, $s.Length#, $s.a.b#, $t::x#, $s?.a#; member access on
        # a braced name, whatever it holds: ${s}.a#, ${s}?.a#, ${a b}.c#, ${a#b}.c#.
        return True
    if j < len(buf) - 1 and j >= begin and buf[j + 1] in (".", ":", "?") and _value_end(buf[j]):
        # Member access on a `)`, a `}`, a `]` or a closing quote ends the token:
        # $(1).c#, x(1).c#, @(1).Count#, @{a=1}.a#, {1}.Ast#, 'x'.Length#, (1)::c#,
        # $a[0].b#, [int]::MaxValue#.
        return True
    j = len(buf) - 1
    while j >= begin and buf[j] in _NUMBER_CHARS:
        j -= 1
    if j < begin:
        return bool(_NUMBER_LITERAL.fullmatch("".join(buf[begin:])))
    return False


_CLOSER = {"(": ")", "{": "}", "[": "]"}


def _ps_argument_comment(buf: list[str], begin: int, groups: list[bool] | None = None) -> bool:
    """True when a `#` right after the argument word buf[begin:] starts a comment in
    PowerShell's argument mode (checked in PowerShell 7 and 5.1 with harmless echo
    lines). The word ends there only after a value it opens with, and any member access
    on that value: a quote (`'a'#`, `"x".Length#`), a group (`(1)#`, `@(1)#`, `$(1)#`,
    `{1}#`, `@{a=1}#`), a `$name` with member access (`$s.Length#`, `$s?.a#`, `$s::x#`,
    `$s[0]#`, `$s.Trim()#`) and a braced name with `.` or `[` after it (`${s}.a#`,
    `${s}[0]#`). A word that starts with other text, `[` included, is one word up to a
    `(` or `{` not after `$`, where a new argument starts (`a(1)#` is a comment; `a#`,
    `[int]#`, `a$s.Length#`, `a"x"#`, `a$(1)#` are one word). A plain `$name` or
    `${name}` with nothing or no member access after it is one word too (`$x#`,
    `$env:x#`, `${s}#`, `${s}?.a#`, `${s}::x#`). Anything else, a group that does not
    close inside the word included, is read as one word: the text after the `#` is read
    as run (and marked), never dropped. A `#` kept earlier in the word makes it a plain
    word: the look back stops there, so a line stays linear.

    A `)` or `}` that closes a group an earlier word opened (`groups`, _open_groups) ends
    the token when that group started a word: `(Write-Output a)#`, `{ Write-Output a }#`
    and `(Write-Output a).Length#` end in a comment; what follows such a close in the same
    word is read as a new word. A `}` whose `{` stands in an earlier statement ends it too
    (`{ echo a; }#`). After any other close (`x$(Write-Output a)#`, or a `)` whose group
    is not known) the word goes on and the `#` is text."""
    j = len(buf) - 1
    while j >= begin:
        if buf[j] == "#":
            return False
        j -= 1
    parts = buf[begin:]
    groups = groups or []
    depth, closes, cut, cut_ends = 0, 0, -1, False
    for k, part in enumerate(parts):
        if part in ("(", "{"):
            depth += 1
        elif part in (")", "}"):
            if depth:
                depth -= 1
                continue
            closes += 1  # closes groups[-closes], or a group not known to the stage
            cut = k
            cut_ends = groups[-closes] if closes <= len(groups) else part == "}"
    if cut >= 0:
        if not cut_ends:
            return False
        if _member_chain(parts, cut + 1):
            return True
        parts = parts[cut + 1:]
    n, k = len(parts), 0
    while k < n:
        part, nxt = parts[k], parts[k + 1] if k + 1 < n else ""
        if part in ("(", "{") or (part == "@" and nxt in ("(", "{")) \
                or (part == "$" and nxt == "("):
            end = _group_end(parts, k if part in ("(", "{") else k + 1)
            return end >= 0 and _member_chain(parts, end)
        if len(part) >= 2 and part[0] == part[-1] and part[0] in "'\"":
            return _member_chain(parts, k + 1)
        if part == "$" and nxt in _NAME_CHARS and nxt:
            end = k + 1
            while end < n and parts[end] in _NAME_CHARS and parts[end:end + 2] != [":", ":"]:
                end += 1
            return end < n and _member_chain(parts, end)
        if _braced(part):
            return k + 1 < n and parts[k + 1] in (".", "[") and _member_chain(parts, k + 1)
        # Plain text: one word up to a `(` or `{` (a `$(..)` inside it is part of it).
        while k < n and parts[k] not in ("(", "{"):
            if parts[k] == "$" and k + 1 < n and parts[k + 1] == "(":
                k = _group_end(parts, k + 1)
                if k < 0:
                    return False
            else:
                k += 1
    return False


def _open_groups(groups: list[bool], parts: list[str], ps: bool) -> None:
    """Update `groups`, the brackets of a stage still open, with one more word (its parts,
    as split_statements keeps them): each `(` or `{` is pushed with whether its close ends
    a token, each `)` or `}` pops the last one. A group that starts the word (`(`, `{`,
    and in a PowerShell call `$(`, `@(`, `@{`) is a token of its own, a subshell or a
    group in Bash, so a `#` right after its close starts a comment. Any other group sits
    inside a word, which goes on after it (Bash reads `$(..)#`, `@(..)#` and `x$(..)#` as
    one word), so the `#` after its close stays text. Each part is read once."""
    for k, part in enumerate(parts):
        if part in ("(", "{"):
            groups.append(k == 0 or (ps and k == 1 and parts[0] in ("$", "@")))
        elif part in (")", "}") and groups:
            groups.pop()


def _group_end(parts: list[str], k: int) -> int:
    """Index after the bracket group that opens at parts[k], or -1 when it does not
    close inside `parts` (a blank inside it ends the word first) or closes out of order."""
    want: list[str] = []
    for j in range(k, len(parts)):
        part = parts[j]
        if part in _CLOSER:
            want.append(_CLOSER[part])
        elif part in (")", "}", "]"):
            if not want or want.pop() != part:
                return -1
            if not want:
                return j + 1
    return -1


def _member_chain(parts: list[str], k: int) -> bool:
    """True when parts[k:] is nothing or whole member access: `.name`, `::name`,
    `?.name`, an index `[..]`, and a call `(..)` right after a name."""
    n, named = len(parts), False
    while k < n:
        if parts[k] == "[" or (parts[k] == "(" and named):
            k, named = _group_end(parts, k), False
            if k < 0:
                return False
            continue
        op = 2 if parts[k:k + 2] in (["?", "."], [":", ":"]) else 1 if parts[k] == "." else 0
        j = k + op
        while op and j < n and parts[j] in _NAME_CHARS and parts[j] != ":":
            j += 1
        if j == k + op:
            return False
        k, named = j, True
    return True


def _value_end(part: str) -> bool:
    """True for a part of `buf` that ends a value member access may follow: `)`,
    `]`, `}` (a hash literal `@{...}` or a script block `{...}`; any `}`, failing
    closed) or a whole quoted string (`'x'`, `"x"`)."""
    return part in (")", "]", "}") or (len(part) >= 2 and part[0] == part[-1] and part[0] in "'\"")


# PowerShell keywords: a pipeline element that starts with one is not a command call,
# and what follows it (a condition, a block, a returned pipeline) starts its own element.
_PS_NOT_COMMANDS = frozenset({
    "if", "elseif", "else", "while", "for", "foreach", "switch", "do", "until", "return",
    "throw", "exit", "break", "continue", "trap", "try", "catch", "finally", "function",
    "filter", "param", "data", "using", "class", "enum", "begin", "process", "end",
    "dynamicparam", "in", "workflow", "parallel", "sequence", "inlinescript", "configuration"})
# First characters PowerShell never reads as the start of a command name: a variable, an
# array or hash literal, a group, a type, a string, a script block, `!` and `,`.
_VALUE_MARKS = frozenset("$@([{'\"!,")
_NUMBER_FIRST = frozenset("0123456789+-.")


def _value_start(text: str) -> bool:
    """True when a pipeline element whose first word is `text` is known to be an
    expression in PowerShell: the word starts with a value mark (_VALUE_MARKS) or it is
    a whole number literal (`5`, `-1.5e3`, `.5`, `0x1F`, `10kb`). Every other first word
    names a command (`7z`, `7z.exe`, `2to3`, `.\\x`, `-not`), and its words are read by
    the argument rule, which keeps a glued `#` as text (and marks it): a word not known
    to be a value never drops the step after a `#`."""
    return _value_parts(list(text), 0)


def _value_parts(parts: list[str], begin: int) -> bool:
    """_value_start for the word parts[begin:] as split_statements keeps it (the word so
    far, while it is read), without joining the word first: a number literal is made of
    number characters only, so the look back stops at the first other part (a kept `#`
    included) and a line stays linear."""
    if begin >= len(parts):
        return False
    first = parts[begin][:1]
    if first in _VALUE_MARKS:
        return True
    if first not in _NUMBER_FIRST:
        return False
    j = len(parts) - 1
    while j >= begin and parts[j] in _NUMBER_CHARS:
        j -= 1
    return j < begin and bool(_NUMBER_LITERAL.fullmatch("".join(parts[begin:])))


def _element_mode(first: str) -> str:
    """How PowerShell reads a pipeline element whose first word is `first`: "start" when
    it is empty or a keyword (the next word starts the element), "expr" when it is known
    to start with a value (_value_start), "arg" otherwise: it names a command, or it is
    not known, and its words are read as arguments."""
    first = first.strip()
    if not first or first.lower() in _PS_NOT_COMMANDS:
        return "start"
    return "expr" if _value_start(first) else "arg"


def _next_mode(mode: str, parts: list[str]) -> str:
    """How PowerShell reads the word after `parts` (one word of a stage, as split_statements
    keeps it), given how it read that word: "start" (the first word of a pipeline element),
    "arg" (an argument of a command), "expr" (a word of an expression) or "call" (the word
    after the call operator `&`, a command).

    In argument mode every word is an argument, one that looks like an operator (`--`, `-`,
    `+`, `.`, `-eq`) too. A new pipeline element starts after a `(` or `{` (a group, a
    subexpression, a script block, a hash literal) and after an assignment `=` (in an
    expression, or inside a group the word opened); its first word decides its mode. A word
    that closes a group opened in an earlier word leaves an element whose outer mode is not
    tracked: the next word reads as an argument, whose `#` rule (_ps_argument_comment) starts
    fewer comments than the expression rule, so the text after a `#` is kept and marked,
    never dropped. Each part is read once."""
    if mode == "start":
        mode = _element_mode("".join(parts))
        if mode == "start":
            return "start"  # a keyword: what follows starts the element
    elif mode == "call":
        mode = "arg"
    opens: list[tuple[int, bool]] = []  # (index after it, a group) for each open `(`, `{`, `=`
    closed = False  # the word closed a group it did not open
    for k, part in enumerate(parts):
        if part in ("(", "{"):
            opens.append((k + 1, True))
        elif part == "=" and (mode == "expr" or opens):
            opens.append((k + 1, False))
        elif part in (")", "}"):
            group = False
            while opens and not group:
                group = opens.pop()[1]
            closed = closed or not group
    if opens:
        return _element_mode("".join(parts[opens[-1][0]:]))
    return "arg" if closed else mode


def _braced(part: str) -> bool:
    """True for a braced name split_statements keeps as one part: `${...}`."""
    return len(part) > 3 and part.startswith("${") and part.endswith("}")


def _unquote(word: str) -> str:
    if len(word) >= 2 and word[0] == word[-1] and word[0] in "\"'":
        return word[1:-1]
    return word.strip("\"'")


# The script word after `bash -c`, as bash reads it: escapes, '...', "..." with no
# `\`, `$` or backquote inside, and bare text. Bare text holding `$`, a backquote, a
# pattern, a brace or `~` is not read (the shell may expand it).
_SCRIPT_PART = re.compile(r"""\\(.)|'([^']*)'|"([^"\\$`]*)"|([^\\'"]+)""", re.S)
_SCRIPT_BARE_EXPANDS = re.compile(r"[$`*?\[{~]")


def _posix_script(word: str) -> str | None:
    """The script a POSIX shell runs for the word after -c, quotes and escapes
    removed, or None when it is not plain text (fail closed)."""
    out, pos = [], 0
    for match in _SCRIPT_PART.finditer(word):
        if match.start() != pos:
            return None
        esc, single, double, bare = match.groups()
        if bare is not None and _SCRIPT_BARE_EXPANDS.search(bare):
            return None
        out.append(next(p for p in (esc, single, double, bare) if p is not None))
        pos = match.end()
    return "".join(out) if pos == len(word) else None


def _wrapped_script(head: str, rest: list[str]) -> str:
    """The script a shell wrapper runs, given the words after the program: bash, sh,
    zsh, dash and ksh run only the first word after -c (the rest are $0, $1 ...),
    "" when that word is not plain text; PowerShell and cmd join every word."""
    if head in _POSIX_SHELLS:
        script = _posix_script(rest[1]) if len(rest) > 1 else ""
        return script or ""
    return _unquote(" ".join(rest[1:]))


def _basename(word: str) -> str:
    word = _unquote(word)
    cut = max(word.rfind("/"), word.rfind("\\"))
    return word[cut + 1:] if cut >= 0 else word


def _options_end(words: list[str], start: int, arg_flags: frozenset[str]) -> int:
    """The index past the options of the program at `start` (each one in `arg_flags`
    with its value) and a `--` after them. An index, not a cut list: a loop over a
    run of such programs cuts the words once, at the end."""
    i = start + 1
    while i < len(words) and words[i].startswith("-") and words[i] != "--":
        i += 2 if words[i] in arg_flags else 1
    if i < len(words) and words[i] == "--":
        i += 1
    return i


def _skip_python_options(rest: list[str]) -> list[str]:
    """Drop interpreter options before -m: `-3 -X utf8 -u -m pytest` is `-m pytest`."""
    i = 0
    while i < len(rest) and rest[i] != "-m":
        word = rest[i]
        if word in _PY_ARG_FLAGS:
            i += 2
        elif _PY_VERSION_FLAG.match(word) or _PY_SINGLE_FLAGS.match(word):
            i += 1
        else:
            return rest
    return rest[i:] if i < len(rest) else rest


def _drop_prefixes(words: list[str]) -> list[str]:
    """The words after the ones that only change how the program starts:
    env assignments, sudo, time and the like, timeout and its options, and
    runners such as `uv run`. One walk and one cut: a cut per word took time
    with the square of a long run of them."""
    i = 0
    while i < len(words):
        low = words[i].lower()
        if low in _PREFIX_WORDS or _ASSIGNMENT.match(words[i]):
            i += 1
        elif low == "timeout" and len(words) - i > 1:
            i = _options_end(words, i, _TIMEOUT_ARG_FLAGS) + 1
        elif low in _RUNNERS and len(words) - i > 1 and words[i + 1] == _RUNNERS[low]:
            i += 2
        else:
            break
    return words[i:]


def _brace_word(text: str) -> bool:
    """True when `text` starts with a brace expansion word (`{a,b}`, `{1..3}`), not a group."""
    word = text.split(None, 1)[0] if text.strip() else ""
    return "}" in word and ("," in word or ".." in word)


def ungrouped(stage: str) -> tuple[str, int, int]:
    """`stage` without the grouping around its commands, and how many subshells it opens at its
    start and closes at its end. The splitter keeps a subshell's or a group's brackets on the
    first and last stage inside it (`(cd ~ && cp x .condarc)` splits into `(cd ~` and
    `cp x .condarc)`; `& { Set-Location ~; Copy-Item x y }` into `{ Set-Location ~` and
    `Copy-Item x y }`), so a reader of the words would take `(cd` for a program and `.condarc)` or
    `}` for a path. Dropped: a leading `(` (not `((`, arithmetic), `{` (not a brace expansion
    word), `!` before a blank, and a trailing `)` or `}` that no bracket in the stage opened
    (`$(date)` and `${OUT}` stay). Brackets inside quotes are text."""
    text, opens = stage.strip(), 0
    while text:
        if text[0] == "(" and not text.startswith("(("):
            opens += 1
            text = text[1:].lstrip()
        elif text[0] == "{" and not _brace_word(text):
            text = text[1:].lstrip()
        elif text[0] == "!" and text[1:2] in (" ", "\t"):
            text = text[1:].lstrip()
        else:
            break
    count = {"(": 0, ")": 0, "{": 0, "}": 0}
    quote = ""
    for ch in text:
        if quote:
            quote = "" if ch == quote else quote
        elif ch in "'\"":
            quote = ch
        elif ch in count:
            count[ch] += 1
    closes = 0
    while text and text[-1] in ")}":
        ch = text[-1]
        if count["(" if ch == ")" else "{"] >= count[ch]:
            break
        count[ch] -= 1
        closes += ch == ")"
        text = text[:-1].rstrip().rstrip(";").rstrip()
    return text, opens, closes


def normalize_stage(stage: str, _depth: int = 0) -> str:
    """The stage with its prefixes dropped and its program reduced to a name.

    `FOO=1 sudo "C:/Python314/python.exe" -m pytest -q` becomes
    `python -m pytest -q`. A shell wrapper (`bash -c "..."`) returns the
    normalised first stage of its inner command.
    """
    words = _drop_prefixes(_WORD.findall(stage.strip().lstrip("({!& \t")))
    if not words:
        return ""
    head = _EXE_SUFFIX.sub("", _basename(words[0])).lower()
    if _PY_HEAD.fullmatch(head):
        head = "python"
    rest = words[1:]
    if head == "python":
        rest = _skip_python_options(rest)
    if head == "git":
        i = 0
        while len(rest) - i >= 2 and rest[i] in ("-C", "-c"):
            i += 2
        rest = rest[i:]
    if (head in _SHELL_WRAPPERS and rest and rest[0].lower() in _WRAPPER_FLAGS
            and _depth < 2):
        # bash, sh and zsh run only the first word after -c (the rest are $0, $1 ...);
        # PowerShell and cmd join every word into the command.
        inner = _wrapped_script(head, rest)
        # The wrapped script is split by its own shell's rules (PowerShell: `\` is text).
        statements = split_statements(inner, "powershell" if head in ("pwsh", "powershell") else None)
        if statements and statements[0].stages:
            return normalize_stage(statements[0].stages[0], _depth + 1)
        return ""
    return " ".join([head] + rest)


# Programs that start the command after their own words. Masking reads a
# shell started through them too; a named command's own status
# does not pass through xargs, so named_status keeps the plain form.
_TIMEOUTS = frozenset({"timeout", "gtimeout"})
_LAUNCHER_ARG_FLAGS = {
    "stdbuf": frozenset({"-i", "-o", "-e", "--input", "--output", "--error"}),
    "xargs": frozenset({"-I", "-n", "-P", "-L", "-d", "-E", "-s", "-a", "--max-args",
                        "--max-procs", "--max-lines", "--delimiter", "--arg-file", "--eof",
                        "--max-chars"}),
}


def wrapper_inner(stage: str, launchers: bool = False) -> str | None:
    """The command a `bash -c "..."` or `cmd /c "..."` stage runs, else None.
    With `launchers`, the shell may also be started through `timeout` or
    `gtimeout` and its duration, or `stdbuf` or `xargs` and their options."""
    words = _WORD.findall(stage.strip().lstrip("({!& \t"))
    i = 0  # one walk and one cut, as in _drop_prefixes
    while i < len(words):
        name = _EXE_SUFFIX.sub("", _basename(words[i])).lower()
        if words[i].lower() in _PREFIX_WORDS or _ASSIGNMENT.match(words[i]):
            i += 1
        elif launchers and name in _TIMEOUTS and len(words) - i > 1:
            i = _options_end(words, i, _TIMEOUT_ARG_FLAGS) + 1
        elif launchers and name in _LAUNCHER_ARG_FLAGS:
            i = _options_end(words, i, _LAUNCHER_ARG_FLAGS[name])
        else:
            break
    words = words[i:]
    if len(words) < 3:
        return None
    head = _EXE_SUFFIX.sub("", _basename(words[0])).lower()
    if head in _SHELL_WRAPPERS and words[1].lower() in _WRAPPER_FLAGS:
        return _wrapped_script(head, words[1:])
    return None


def program(stage: str) -> str:
    """The program name a stage starts, lowercased."""
    norm = normalize_stage(stage)
    return norm.split(" ", 1)[0] if norm else ""


# -- a named command and its own exit status (claim type COMMAND_OK) ---------

# Programs that run the script named as their first argument: `python hello.py`
# runs `hello.py` (python3 and py count as python).
_SCRIPT_RUNNERS = frozenset({"python", "node", "bun", "bash", "sh", "zsh", "pwsh",
                             "powershell", "ruby", "perl", "php"})


def command_words(text: str) -> list[str]:
    """The words of a command as this scanner splits them, quotes removed."""
    return [_unquote(w) for w in _WORD.findall(text)]


def starts_command(stage: str, words: list[str]) -> bool:
    """True when the stage runs the command `words`: its own words begin with
    them, as written or after prefixes (`FOO=1`, `sudo`, `uv run`), or `words`
    is one script that an interpreter runs as its first argument (`python
    hello.py` runs `hello.py`). Words compare exactly: `./hello.py` is not
    `hello.py`, `python3` is not `python`, and `cat hello.py` runs no script."""
    if not words or not all(words):
        return False
    raw = _WORD.findall(stage.strip().lstrip("({!& \t"))
    bare = [_unquote(w) for w in _drop_prefixes(raw)]
    if [_unquote(w) for w in raw][:len(words)] == words or bare[:len(words)] == words:
        return True
    if len(words) == 1 and len(bare) > 1 and bare[1] == words[0]:
        head = _EXE_SUFFIX.sub("", _basename(bare[0])).lower()
        return head in _SCRIPT_RUNNERS or bool(_PY_HEAD.fullmatch(head))
    return False


def readings(shell: str | None) -> tuple[str | None, ...]:
    """The splits a reader that decides a write, a print or a run reads a call by: the
    shell-less one, plus the call's own shell, PowerShell's when it is not known (in a
    PowerShell call `\\` is text and the backtick escapes, so a string one split closes
    may stay open in the other). The reader keeps the stricter answer (fail closed).

    A Bash call is read by Bash's split alone: the shell-less split
    reads `\\` escapes and plain quotes as Bash does, and differs from it in PowerShell's
    rules (a `#` glued to a word as a comment, `<#..#>`, the backtick line join, a lone
    carriage return as a line end) and in Bash's ANSI-C quote `$'..'`, which it closes at
    the first quote as PowerShell does. A Bash call never follows those rules. Reading
    `echo 'a'#; pytest -q` by them lost the pytest stage."""
    if shell == "bash":
        return ("bash",)
    return (None, shell or "powershell")


def named_status(command: str, is_target, _depth: int = 0, *,
                 shell: str | None = None) -> tuple[bool, bool, str] | None:
    """named_status_in over every reading (readings): None when no reading finds a
    target stage; a reading that finds none, or two that disagree, hold no success."""
    found = [_named_status_in(command, is_target, _depth, sh) for sh in readings(shell)]
    hits = [f for f in found if f is not None]
    if not hits:
        return None
    if len(hits) < len(found):
        return False, False, "a quote read two ways"
    how = next((h for _, _, h in hits if h), "")
    success = all(s for s, _, _ in hits)
    return success, success and all(f for _, f, _ in hits), how or ("" if success else "a quote read two ways")


def _named_status_in(command: str, is_target, _depth: int, shell: str | None
                     ) -> tuple[bool, bool, str] | None:
    """Whether the exit status of `command` is that of its last stage that
    `is_target` accepts: None when no stage is accepted, else (success,
    failure, how).

    success: exit status 0 means that stage ran and exited 0. The stage ends
    its pipeline (a pipe hands the status on), is not negated (`! x`), does not
    follow `||` (it ran only if the left side failed), and only `&&` comes
    after it (`; x`, `|| x` and `& x` hand the status on). `how` names what
    breaks this, in the gaming signals' words (`| tail`, `; echo`).
    failure: a non-zero status can only be that stage's: success holds, the
    stage runs unconditionally (first, or after `;`, a newline or `&`), and
    nothing comes after it. A `bash -c "..."` stage is read through.
    """
    statements = [st for st in split_statements(command, shell) if any(st.stages)]
    hit = None
    for k, statement in enumerate(statements):
        stages = [s for s in statement.stages if s]
        for i, stage in enumerate(stages):
            if is_target(stage):
                inner = (True, True, "")
            else:
                wrapped = wrapper_inner(stage) if _depth < 2 else None
                inner = named_status(wrapped, is_target, _depth + 1) if wrapped else None
                if inner is None:
                    continue
            hit = (k, i, stages, inner)
    if hit is None:
        return None
    k, i, stages, (_, inner_failure, how) = hit
    before = statements[k - 1].op if k else ""
    if i < len(stages) - 1:
        how = "| " + (program(stages[i + 1]) or "?")
    elif stages[0].lstrip("({ \t").startswith("!"):
        how = "! (status negated)"
    elif before == "||":
        how = (program(statements[k - 1].stages[0]) or "?") + " ||"
    for j in range(k, len(statements)):
        op, last = statements[j].op, j == len(statements) - 1
        if how or (op == "&&" and not last) or (last and op in ("", ";", "\n")):
            continue
        nxt = "" if last else program(statements[j + 1].stages[0])
        how = (("; " if op in (";", "\n") else op + " ")
               + (nxt or ("(background)" if op == "&" else "?")))
    success = not how
    failure = (success and inner_failure and k == len(statements) - 1
               and before in ("", ";", "\n", "&"))
    return success, failure, how


_CD_COMMANDS = frozenset({"cd", "chdir", "pushd", "set-location", "sl"})
# Every folder-change word, anywhere in a call (in a group, a wrapper, a string):
# the folder of a check or a write is certain only with none but plain leading cds.
FOLDER_WORDS = re.compile(r"(?<![\w-])(?:cd|chdir|pushd|popd|set-location|sl|push-location"
                          r"|pop-location)(?![\w-])", re.IGNORECASE)
# The cd words run_directory follows, and a folder they may name: plain text only
# (no quote, escape, pattern, brace, variable or ~).
_PLAIN_CD = frozenset({"cd", "chdir", "set-location", "sl"})
_PLAIN_FOLDER = re.compile(r"[\w./:+@%-]+")
_MAX_CDS = 64  # more plain cds before a check than this: the folder counts as not known
_DRIVE_MSYS = re.compile(r"^/([A-Za-z])(?=/|$)")
_DRIVE = re.compile(r"^[A-Za-z]:/")


def is_remote_path(path) -> bool:
    """UNC, device or NT-namespace path (\\\\host\\share, //host/share, \\??\\...).

    Paths come from the transcript, so they are untrusted. On Windows,
    stat-ing \\\\host\\share opens an SMB connection to that host and sends
    the user's NTLM credentials, so these are never touched.
    """
    text = str(path).replace("/", "\\")
    return text.startswith("\\\\") or text.startswith("\\??\\")


_AUTOMOUNT = ("/net", "/Network")  # POSIX folders where a path names a remote host
MAX_LINK_HOPS = 40
_LOCAL_DRIVE = re.compile(r"[A-Za-z]:\\")


def _remote_form(path) -> bool:
    """is_remote_path, plus the POSIX automount folders (/net/<host>, /Network/...)."""
    if is_remote_path(path):
        return True
    if os.name == "nt":
        return False
    text = str(path)
    return any(text == top or text.startswith(top + "/") for top in _AUTOMOUNT)


def is_junction(path) -> bool:
    """A Windows directory junction (a mount point reparse point); False elsewhere."""
    if os.name != "nt":
        return False
    try:
        return os.lstat(path).st_reparse_tag == stat.IO_REPARSE_TAG_MOUNT_POINT
    except (OSError, ValueError, AttributeError):
        return False


def _anchor_and_parts(path: Path) -> tuple[str, str, list[str]]:
    """A Path's drive, its root and the parts after them."""
    parts = list(path.parts)
    return path.drive, path.root, parts[1:] if path.drive or path.root else parts


def links_spliced(path, junctions: bool = False) -> Path | None:
    """`path` made absolute with every link on the way replaced by its target.

    Walks the path one part at a time with lstat and readlink only, splicing
    each link's target in, so no link is followed before its target is read.
    None when a link names a remote path, cannot be read, or there are too
    many. With `junctions`, Windows junctions count as links too.
    """
    pending = list(Path(os.path.abspath(path)).parts)
    if not pending:
        return Path(os.path.abspath(path))
    # The walk is kept as text, and each step joins only its own part: a Path built with `/`
    # keeps every part it came from and joins them all again for each disk call, so a long
    # path took time with the square of its length. The text at each step is the
    # one that Path gave: the drive, the root, then the parts walked, one separator apart.
    anchor = Path(pending[0])
    drive, root, walked = _anchor_and_parts(anchor)
    text, index, hops = str(anchor), 1, 0
    while index < len(pending):
        part = pending[index]
        index += 1
        if part in ("", "."):
            continue
        if part == "..":
            if walked:  # the walk holds no link, so this is exact
                last = walked.pop()
                text = text[:len(text) - len(last) - (1 if walked else 0)]
            continue
        if root and part[1:2] != ":":
            # A name under a root: the join adds it after one separator.
            step_drive, step_root, added, keep = drive, root, [part], True
            step = text + os.sep + part if walked else text + part
        else:
            # A drive in the part (C:x, a stream name on Windows) or no root: pathlib joins
            # the part to the drive and root alone, and the parts walked stay only when the
            # drive (in any case) and the root stay.
            joined = Path(drive + root) / part
            step_drive, step_root, added = _anchor_and_parts(joined)
            keep = step_drive.lower() == drive.lower() and step_root == root
            if keep:
                body = text[len(drive) + len(root):]
                step = (step_drive + step_root + body + (os.sep if body and added else "")
                        + os.sep.join(added))
            else:
                step = str(joined)
        try:
            if not (os.path.islink(step) or (junctions and is_junction(step))):
                if keep:
                    walked.extend(added)
                else:
                    walked = added
                drive, root, text = step_drive, step_root, step
                continue
            target = os.readlink(step)
        except (OSError, ValueError):
            return None
        # Windows returns a local target as \\?\C:\...; \\?\UNC\host\... stays remote.
        if target[:4] in ("\\\\?\\", "\\??\\") and _LOCAL_DRIVE.match(target[4:]):
            target = target[4:]
        hops += 1
        if hops > MAX_LINK_HOPS or _remote_form(target):
            return None
        target_path = Path(target) if os.path.isabs(target) else Path(text) / target
        if _remote_form(target_path):
            return None
        parts = list(target_path.parts)
        anchor = Path(parts[0])
        drive, root, walked = _anchor_and_parts(anchor)
        text, pending, index = str(anchor), parts[1:] + pending[index:], 0
    return Path(text)


def _links_reach_network(path: Path) -> bool:
    """A link on the way to `path` (or a link it leads to) names a remote path.

    A link that cannot be read, or too many links, counts as remote.
    """
    return links_spliced(path) is None


def confined(path, root) -> Path | None:
    """`path` resolved (symlinks followed) when it lands inside `root`, else None.

    Both come from the transcript, so both are untrusted. Network and device
    paths (and on POSIX /net/... and /Network/...), and links on the way whose
    target is one, are refused before anything follows them; a relative path is joined
    to `root`; `..` parts and symlinks that lead outside `root` are refused.
    Every disk or git check of a path named in a transcript goes through here.
    """
    if not path or not root or _remote_form(path) or _remote_form(root):
        return None
    try:
        base = Path(os.path.normpath(windows_drive(str(root))))
        if _links_reach_network(base):
            return None
        base = base.resolve()
        full = Path(windows_drive(str(path).strip().strip("\"'")))
        full = full if full.is_absolute() else base / full
        full = Path(os.path.normpath(full))
        # Links are read, never followed, until every one on the way is known to
        # stay local: resolve() would touch a link's network target first.
        if _remote_form(full) or _links_reach_network(full):
            return None
        resolved = full.resolve()
    except (OSError, ValueError, RuntimeError):
        return None
    if is_remote_path(resolved):
        return None
    return resolved if resolved == base or resolved.is_relative_to(base) else None


def base_name(path) -> str:
    """The file name of a path from the log, split at / and \\ on every OS.

    A transcript written on Windows names C:\\proj\\a.py; audited on Linux or
    macOS, Path(...).name would return the whole string, so the same log
    would get a different verdict there.
    """
    return PurePosixPath(str(path).replace("\\", "/")).name


def windows_drive(path: str) -> str:
    """/c/Users/x (Git Bash form) as C:/Users/x on Windows; else unchanged."""
    return _DRIVE_MSYS.sub(lambda m: m.group(1) + ":", path) if os.name == "nt" else path


def norm_path(path: str, base: str | None = None) -> str | None:
    """A comparable form of a path: forward slashes, lowercase, no dot parts.

    /c/Users and C:\\Users are the same folder. A relative path is joined
    to `base`; without one, or with a variable or ~ in it, None.
    """
    path = _unquote(path.strip()).replace("\\", "/")
    if not path or "$" in path or path.startswith("~") or "%" in path:
        return None
    path = _DRIVE_MSYS.sub(lambda m: m.group(1) + ":", path)
    if not (_DRIVE.match(path) or path.startswith("/")):
        if base is None:
            return None
        path = base + "/" + path
    parts: list[str] = []
    for part in path.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            if len(parts) > 1:
                parts.pop()
            continue
        parts.append(part)
    joined = "/".join(parts).lower()
    return joined if _DRIVE.match(joined + "/") else "/" + joined


def run_directory(command: str, cwd: str, is_target) -> str | None:
    """The folder the first stage matching `is_target` runs in, or None.

    Follows only plain leading `cd <folder>` (or `chdir`, `Set-Location`,
    `sl`) statements, each alone before `&&`, `;` or a new line, from the
    call's working directory. None when the folder is not certain: no known
    start, no matching stage, a folder that is not plain text, or any other
    folder-change word anywhere in the call (`pushd`, `popd`, a cd in a group,
    a wrapper or a pipe, a cd with an option or a redirect, `cd x || ...`).
    """
    current = norm_path(cwd) if cwd else None
    words_in_call = len(FOLDER_WORDS.findall(command))
    followed = 0
    for statement in split_statements(command):
        for stage in statement.stages:
            if not stage:
                continue
            if is_target(stage):
                return current if followed == words_in_call else None
            words = _WORD.findall(stage.strip())
            if (len(statement.stages) == 1 and statement.op in ("&&", ";", "\n")
                    and len(words) == 2 and words[0].lower() in _PLAIN_CD
                    and _PLAIN_FOLDER.fullmatch(words[1]) and not words[1].startswith("-")):
                followed += 1
                if followed > _MAX_CDS:
                    return None  # not certain, and a path grown cd by cd is slow to join
                current = norm_path(words[1], current)
    return None
