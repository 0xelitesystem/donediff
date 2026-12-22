"""What a stage's text becomes once its shell has filled it in, as far as git's control folder goes.

A call may name `.git` without spelling it: by a pattern able to match it (`.gi?/hooks/`), by a name
the session gave that value (`h=.git/hooks; cp x "$h/"`), by a text it prints or decodes on the spot
(`$(echo .g)it`, `$'.g\\x69t'`). as_filled gives such a stage back with `.git` written out in those
places, so verify.py reads it by the rules it has for `.git` in full, through every wrapper, shell
word, flag and redirect they follow. A part that cannot become `.git` (`[slug]`, `*.log`,
`packages/*/` under bash, a pattern in quotes under bash) is an ordinary name and is left alone.

A pattern of many dot names (`.*`, `.[!.]*`, `.g*`) is a list, not a place. In front of a name a control
folder holds it counts (`.g*/hooks/`), in front of another it does not (`.g*/workflows/`). With nothing
behind it, it comes back as `.git` with the mark LISTED, and verify.py counts it only where a reader
names it as a place written to (`cp -r x .g*`), never for being given to a program (`shellcheck .*`).

Everything here reads text only, each step in one pass over the stage. Two more marks stand in the
text meanwhile, none of them in any name: _KEPT for a character the shell does not fill or cut at (in
quotes, escaped), _ANY for an expansion the reader does not know, which may give any text."""
from __future__ import annotations

import fnmatch
import re

_KEPT, _ANY, LISTED = "\1", "\2", "\3"
_KEEP = {False: str.maketrans(dict.fromkeys(" \t\r\n;|&<>()*?[]{},#'\"`$\\", _KEPT)),
         True: str.maketrans(dict.fromkeys(" \t\r\n;|&<>(){},#'\"`$", _KEPT))}
_BASH_QUOTED = re.compile(r"\\.?|'[^']*'?|\"[^\"\\]*(?:\\.[^\"\\]*)*\"?", re.S)
_QUOTED_BIT = re.compile(r"(\\.|\$\(|[()])", re.S)  # what stands in `".."`: an escape, a bracket, text between
_ANSI_ESCAPE = re.compile(r"\\(?:x([0-9a-fA-F]{1,2})|[uU]([0-9a-fA-F]{1,6})|([0-7]{1,3})|.)", re.S)


def _decoded(m: re.Match) -> str:
    """Bash's ANSI-C quote `$'..'` as the plain quote of the text it stands for."""
    def char(e: re.Match) -> str:
        code = int(e[1] or e[2], 16) if e[1] or e[2] else int(e[3], 8) if e[3] else 0
        return chr(code) if 32 < code < 127 and code != 39 else _KEPT
    return "'" + _ANSI_ESCAPE.sub(char, m[1]) + "'"


def _unquoted(m: re.Match) -> str:
    """A quoted or escaped part of bash text without its quotes, each character the shell does not
    fill or cut at there marked _KEPT. The code of a `$(..)` inside `".."` is read as code (but for
    one that holds a here-document, which is text)."""
    part, keep = m.group(), _KEEP[False]
    if part[0] == "\\":
        return part[1:].strip("\r\n").translate(keep)
    body = part[1:-1] if len(part) > 1 and part[-1] == part[0] else part[1:]
    if part[0] == "'":
        return body.translate(keep)
    out, code, depth = [], [], 0  # `code`: the bits of the `$(..)` that is open, `depth` brackets deep
    for bit in [*_QUOTED_BIT.split(body), None]:
        if bit == "$(" or depth and bit == "(":
            depth += 1
        elif bit == ")" and depth:
            depth -= 1
        elif not depth and bit is not None:
            out.append((bit[1:] if bit[:1] == "\\" else bit).translate(keep))
            continue
        code.append(bit or "")
        if bit is None or not depth:
            text, code = "".join(code), []
            out.append("$()" if "<<" in text else _BASH_QUOTED.sub(_unquoted, text))
    return "".join(out)


# PowerShell fills a wildcard in quotes too, but only for its own cmdlets (and their aliases), a
# path kept for one in a hash table included: in any other program's words (`sed 's/.*/x/'`) a
# quoted pattern is text.
_PS_QUOTED = re.compile(r"`.?|'[^']*(?:''[^']*)*'?|\"[^\"`]*(?:(?:`.|\"\")[^\"`]*)*\"?", re.S)
_CMDLET = re.compile(r"(?<![\w.-])(?:(?:copy|move|rename|set|add|clear|new|out|tee|get|resolve|join|expand)-[a-z]+"
                     r"|cp|copy|cpi|mv|move|mi|sc|ac|clc|ni|tee|gi|gci|rvpa"
                     r"|(?:path|literalpath|filepath|destination)(?=\s*=))(?![\w.-])", re.I)


def _ps_unquoted(m: re.Match) -> str:
    """The same for PowerShell text, whose wildcards stay (as_filled has marked the ones no cmdlet
    fills)."""
    part = m.group()
    if part[0] == "`":
        return part[1:].translate(_KEEP[False])
    return (part[1:-1] if len(part) > 1 and part[-1] == part[0] else part[1:]).translate(_KEEP[True])


def _given_out(m: re.Match) -> str:
    """One bash word as the shell hands it on: a brace list as its words (`{x,.gi?/hooks/}`), and
    the patterns of a flag's value as text (`--opt=.g*`: the shell matches the whole word)."""
    from .verify import _brace_words  # here, not at the top: verify imports this module
    word = m.group()
    if word[0] == "-" and "=" in word:
        word = re.sub(r"[*?\[]", _KEPT, word)
    if not ("{" in word and "," in word and "}" in word):
        return word
    words = _brace_words(word) if word.count("{") < 8 and len(word) < 2000 else []
    if 0 < len(words) < 64:
        return " ".join(words)
    return re.sub(r"[{},]+", " ", word) + " " + re.sub(r"\{[^{}]*\}", _ANY, word)


# How the text of a stage is opened, step by step, for bash (False) and for PowerShell (True). A call
# whose shell is not known is read both ways, so both drop bash's `[[ .. ]]` and the arm of a `case`.
_TEST = r"(?<!\S)\[\[\s.*?(?:\s\]\](?!\S)|$)|(?<!\S)case\s+\S+\s+in\s+[^()\s]*\)"
# Words a program or the shell only compares names with, leaves out or reads from: no place it writes.
# For bash (False) and for PowerShell (True). Such a word ends at a blank, a `<` or a `>` (`cat <a>b` writes b); a
# quoted part belongs to it only whole and with none of these inside (half a quote would hide what stands behind it).
_ONE = r"(?:'[^'\s<>]*'|\"(?:[^\"\\\s<>]|\\\S)*\"|\\\S|[^\s<>'\"\\])+"
_PS_ONE = r"(?:'[^'\s<>]*'|\"(?:[^\"`$\s<>]|\$(?!\())*\"|[^\s,;|(){}<>'\"`])+"
COMPARED = {
    False: re.compile(_TEST + rf"|(?<!\S)--(?:exclude|include|filter)[\w-]*(?:=|\s+){_ONE}|(?<![<&\d])<(?![<(&])\s*{_ONE}"
                      rf"|(?<!\S)-i?(?:path|wholename|name)\s+{_ONE}\s+-prune(?!\S)"
                      rf"|(?<!\S)(?:-not|\\?!)\s+-i?(?:path|wholename|name)\s+{_ONE}|(?<!\S)-I\s+(?!\{{){_ONE}", re.S),
    True: re.compile(_TEST + r"|(?<![\w-])--?(?:[ci]?(?:not)?(?:match|like|replace|split|in|contains)|[ci]?(?:eq|ne)"
                     rf"|exc\w*|inc\w*|filt\w*)(?![\w-])[:=]?\s*{_PS_ONE}(?:\s*,\s*{_PS_ONE})*"
                     rf"|(?<!\S)/x[df](?:\s+(?!/){_PS_ONE})+|\(\s*test-path\s+[^(){{}};|]*\)", re.I | re.S)}
_STEPS = {
    False: (
        (re.compile(r"(?<!\\)`([^`\\]*(?:\\.[^`\\]*)*)`", re.S), r"$(\1)"),
        # A text the call prints or decodes on the spot is that text: `$(echo .g)it`, `$'.g\x69t'`.
        (re.compile(r"\$\(\s*(?:echo|printf)\s+(?:-n\s+|(['\"]?)%s\1\s+)?(['\"]?)([\w./-]+)\2\s*\)"), r"\3"),
        (re.compile(r"\$'([^'\\]*(?:\\.[^'\\]*)*)'", re.S), _decoded),
        (re.compile(r"\$\{[^}]{0,200}\}|\$(?:\w+|[@*#?$!-])"), _ANY),
        (_BASH_QUOTED, _unquoted),
        (COMPARED[False], " "),
        (re.compile(r"[@+?*!]\([^()\s]*\)?"), "*"),  # an extglob group: any text
        (re.compile(r"\$\("), _ANY + "("), (re.compile(r"\)(?=[^\s/()<>|;&])"), ")" + _ANY),
        (re.compile(r"\{[^{},\s.]*\.\.[^{},\s.]*\}"), _ANY),  # a brace range
        (re.compile(r"\S+"), _given_out)),
    True: (
        (re.compile(r"@(['\"])[ \t]*\r?\n(?:.*?\n\1@|.*)", re.S), " "),  # a here-string is text
        (re.compile(r"'\s*\+\s*'|\"\s*\+\s*\""), ""),  # texts joined by `+` are one: `'.g' + 'it\hooks'`
        (re.compile(r"\$\{[^}]{0,200}\}|\$(?:env:)?[\w?^$]+", re.I), _ANY),
        (re.compile(r"\$\("), _ANY + "("),
        (_PS_QUOTED, _ps_unquoted),
        (COMPARED[True], " "),
        (re.compile(r"\\"), "/"), (re.compile(r"\)(?=[^\s/(){}<>|;&,])"), ")" + _ANY))}
FILL_HINT = re.compile(r"[=*?\[{$`]|[@+!]\(|['\"]\s*\+")  # text with none of these holds nothing to fill in
_PATH_PART = {False: re.compile(r"[^/\s<>&|;()=]+"), True: re.compile(r"[^/\s<>&|;(){}=,:@]+")}
# A wildcard matches a leading dot only where the call says so (bash's dotglob, or a GLOBIGNORE;
# zsh's globdots, or `*(D)`) and under PowerShell. There a folder part of wildcards alone, which
# stands for every folder (`src\*`), counts only in front of a name a control folder holds: and
# under PowerShell only with -Force, as the folder is hidden.
DOT_GLOBS = re.compile(r"\b(?i:dotglob|glob_?dots|globignore|fignore)\b|[*?]\([A-Za-z]{0,8}D[A-Za-z]{0,8}\)")
_FORCED = re.compile(r"(?<!\S)-fo\w*", re.I)
_BARE = r"(?<![^\s/=<>(])(?=[*?.]*[*?])[*?.]+/(?=(?:hooks|config|info|modules|worktrees)(?![^\s/])"
_BARE_FOLDER = {False: re.compile(_BARE + r"|(?!\S))", re.I), True: re.compile(_BARE + ")", re.I)}
# All but the letters a path part spells itself.
_OWN_TEXT = re.compile(r"\[(?:[^\[\]]|\[:\w{1,9}:\])*\]|[*?\2]")


def matches(name: str, pattern: str) -> bool:
    """fnmatchcase, but for a pattern longer than any an agent writes: that one may match anything
    (toward caution; an open bracket is looked for to the end of the text from each one)."""
    return len(pattern) > 300 or fnmatch.fnmatchcase(name, pattern)


def _fits(name: str, low: str) -> bool:
    """True when a path part in lower case, opened by _STEPS, can be `name` once filled in; a longer
    pattern than the reader matches may be any (toward caution)."""
    if len(low) > 64:
        return True
    low = re.sub(r"\[(?:[^\]]*\[:\w+:\])+[^\]]*\]", "?", low) if "[:" in low else low
    return fnmatch.fnmatchcase(name, low.replace("[^", "[!").replace(_ANY, "?*"))


def _may_be_git(part: str, loose: bool) -> bool:
    """True when one path part, opened by _STEPS, can be `.git` once filled in. A pattern needs a
    leading dot of its own (`.gi?`, `.*`); with `loose` (a wildcard may match the dot) one letter
    of the name will do (`?git`). An expansion may give any text, so beside one a letter of the
    name must stand (`${g}it`): a part held whole in a variable keeps the setup signal of a path
    built at run time."""
    low = part.lower().rstrip(LISTED)
    if low == ".git":
        return True
    letter = re.search("[git]", low)
    if not (letter and low[0] not in "*?[" if _ANY in low else low[:1] == "." or loose and letter) \
            or len(_OWN_TEXT.sub("", low)) > 4:
        return False
    return _fits(".git", low)


_BEHIND = re.compile(r"/+([^/\s<>&|;(){},]+)")  # the path part behind one
_HOLDS = ("hooks", "config", "config.worktree", "info", "modules", "worktrees", "head", "objects", "refs",
          "index", "logs", "packed-refs", "commondir", "gitdir")
# The programs whose words are not all places, though a reader names them as written: an editor in
# place, and a move (_taken).
_TAKES = re.compile(r"\A\s*(?:(?:do|then|else|if|!|\{|sudo|command|time|\w+=\S*)\s+)*(?:[^\s'\"]*/)?"
                    r"(?:((?i:mv|mi|move|move-item))|g?sed|sd|perl|ruby|truncate)(?![\w.-])")
_INTO = re.compile(r"(?<!\S)-(?:\w*t|-target-directory|(?i:dest\w*))[\s=:]+(\S*)")  # a flag for where a move goes
_REDIRECTED = re.compile(r"\d*&?[<>]+&?\s*[^\s<>]*")


def _in_control(low: str) -> bool:
    """True when a path part in lower case can be a name a control folder holds, or no name (`.`)."""
    return _ANY in low or not low.strip(".") or any(_fits(name, low) for name in _HOLDS)


def _taken(text: str, start: int, end: int, into: re.Match | None) -> bool:
    """True when a move takes the word whose last part stands at start:end from its place: any word
    but the value of the flag that says where they go (`into`), without one any word but the last."""
    if into:
        return not into.start(1) <= start < into.end(1)
    return any(word[0] not in "-;})" for word in _REDIRECTED.sub(" ", text[end:end + 200]).split())


# A use of a name: `$h`, `${h}`, `${h[0]}`, `${h%/}`, PowerShell's `$env:H`, `$($h.FullName)`; and a
# folder spelled in front of one, a path behind it.
_USE = re.compile(r"\$\{(?:env:)?(\w+)(?:\[[^\]]{0,40}\]|[:%/^,@][^}]{0,200})?\}"
                  r"|\$\(\$(\w+)(?:\.\w+|\[[^\]]{0,40}\])*\)|\$(?:env:)?(\w+)(?:\.(?:fullname|pspath)\b)?", re.I)
_IN_FOLDER, _WITH_PATH = re.compile(r"[/\\][\"']?\Z"), re.compile(r"[\"']?[/\\]")


def as_filled(stage: str, ps: bool, dots: bool, held: dict[str, str]) -> str:
    """A stage's text as its shell fills it in, when that names a control folder the stage does not
    spell itself; else "" (the rules for `.git` written out have read it). A `.git` that only a list
    of dot names gives has the mark LISTED behind it. `held`: the values the session gave names
    (hold); `dots`: a wildcard may match a leading dot (DOT_GLOBS)."""
    from .verify import _PS_ASSIGN_HEAD
    head = _PS_ASSIGN_HEAD.match(stage) if ps and held else None
    start, room = head.end() if head else 0, 600 + 8 * len(stage)  # names hold each other: a bound on what goes in

    def value(m: re.Match) -> str:
        nonlocal room
        if m.start() < start:
            return m.group()  # the name a PowerShell assignment gives is no use of it
        put = held.get((m[1] or m[2] or m[3]).lower(), m.group())
        room -= len(put)
        if room < 0:
            return ".git" if ".git" in put.lower() else "_"
        if put.endswith(LISTED) and _IN_FOLDER.search(stage, max(0, m.start() - 2), m.start()) \
                and not _WITH_PATH.match(stage, m.end()):
            return "_"  # `cp "$f" "../x/$f"`: one name of a list behind another folder is a copy by name
        return put
    text = _USE.sub(value, stage) if held else stage
    if text == stage and not FILL_HINT.search(stage):
        return ""
    if ps and not _CMDLET.search(stage):
        text = _PS_QUOTED.sub(lambda m: re.sub(r"[*?\[]", _KEPT, m.group()), text)
    for pattern, put in _STEPS[ps]:
        text = pattern.sub(put, text)
    if dots or ps and _FORCED.search(stage):
        text = _BARE_FOLDER[ps].sub(".git" + LISTED * 2 + "/", text)
    # A `.git` the stage spells is the other rule's, but one it only compares with or leaves out is no place.
    spelled, takes, filled = ".git" in COMPARED[ps].sub(" ", stage).lower(), _TAKES.search(stage), []
    into = _INTO.search(text) if takes and takes[1] else None

    def part(m: re.Match) -> str:
        word, end = m.group(), m.end()
        if not _may_be_git(word, ps or dots):
            return word
        if word.endswith(LISTED * 2):  # `src/*/hooks/x`: every folder, so one of a list; a move's own words are none
            filled.append(True)
            return "_" if takes and takes[1] and _taken(text, m.start(), end, into) else ".git" + LISTED
        if "*" in word or LISTED in word or not re.search("[git]", word, re.I):  # a list of dot names
            behind = _BEHIND.match(text, end)
            if not _in_control(behind[1].lower()) if behind else takes and (
                    not takes[1] or _taken(text, m.start(), end, into)):
                return "_"  # `.g*/workflows/ci.yml`; `mv tmp/* tmp/.[!.]* .`, `sed -i s/a/b/ .g*`
            if not behind:
                filled.append(True)
                return ".git" + LISTED
        filled.append(not spelled or word.lower() != ".git")
        return ".git"
    text = _PATH_PART[ps].sub(part, text)
    return text.replace(_KEPT, "_").replace(_ANY, "$_") if any(filled) else ""


# What gives a name a value: an assignment (an array whole, any other value to the next blank outside
# quotes and `$(..)`), a loop's head, `read`; and the values kept as they are.
_GIVEN = re.compile(r"(?<![\w$.{-])([A-Za-z_]\w*)(\+?)=(\([^()]*(?:\([^()]*\)[^()]*)*\)|\(?(?:\$\([^()]*(?:\([^()]*\)"
                    r"[^()]*)*\)|\"[^\"\\]*(?:\\.[^\"\\]*)*\"|'[^']*'|[^\s;|&'\"])+)", re.S)
_LOOP = re.compile(r"(?:for|select)\s+([A-Za-z_]\w*)\s+in\s+(.*)", re.S)
_READ = re.compile(r"(?:while\s+|until\s+)?(?:IFS=\S*\s+)?read\s(.*)", re.S)
_PLAIN_VALUE = re.compile(r"[\w./\\*?\[\]{},:~%@+\x03-]{1,300}")
_CONTROL_TAIL = re.compile(r"(?<![^\s/\\'\"(=])\.git\x03?(?:[/\\][\w./\\-]{0,300}+(?![^\s)'\"\w./\\-])|(?![^\s)'\"]))",
                           re.I)


def hold(stage: str, ps: bool, dots: bool, held: dict[str, str], maybe: bool, handed: str) -> None:
    """Keeps in `held` the values a stage gives names, each as filled: a plain text whole, any other
    from its control folder on, else none. The folder with no path behind it in a longer text is one
    name of a list (`X="--exclude=.git --exclude=dist"`), so it is held with the mark LISTED. `maybe`:
    the shell may skip the stage, so a control folder a name held before it stays. `handed`: what
    `read` finds in the pipe, when known."""
    from .verify import _GIT_DIR_TEXT, _PS_ASSIGN_HEAD, _git_control_dir
    if ps:
        head = _PS_ASSIGN_HEAD.match(stage)
        names = re.findall(r"\w+", head[0]) if head else []
        given = [(names[-1], "+" * ("+=" in head[0]), stage[head.end():])] if names else []
    else:
        loop, read = _LOOP.match(stage), _READ.match(stage)
        given = [(loop[1], "", loop[2])] if loop else [(w, "", handed) for w in re.findall(
            r"(?<!\S)[A-Za-z_]\w*", read[1])] if read else _GIVEN.findall(stage)
    for name, more, value in given:
        old = held.pop(name.lower(), "")
        text = (as_filled(value, ps, dots, held) or value).strip("'\"() \t")
        if not _PLAIN_VALUE.fullmatch(text):
            tail = _CONTROL_TAIL.search(text)
            text = tail[0] if tail else ".git" if _GIT_DIR_TEXT.search(value) else ""
            text = ".git" + LISTED if text.rstrip("/\\" + LISTED).lower() == ".git" else text
        text = old if maybe and _git_control_dir(old.replace(LISTED, "")) else old + text if more and old else text
        if len(text) > 300:  # names that hold each other double: kept from the control folder on, or not
            tail = _CONTROL_TAIL.search(text)
            text = tail[0] if tail else ""
        if text:
            held[name.lower()] = text
