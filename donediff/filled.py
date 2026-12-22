"""What a stage's text becomes once its shell has filled it in, as far as git's control folder goes.

A call may name `.git` without spelling it: by a pattern able to match it (`.gi?/hooks/`), by a name
the session gave that value (`h=.git/hooks; cp x "$h/"`), by a text it prints or decodes on the spot
(`$(echo .g)it`, `$'.g\\x69t'`). as_filled gives such a stage back with `.git` written out in those
places, so verify.py reads it by the rules it has for `.git` in full, through every wrapper, shell
word, flag and redirect they follow. A part that cannot become `.git` (`[slug]`, `*.log`,
`packages/*/` under bash, a pattern in quotes under bash) is an ordinary name and is left alone.

Everything here reads text only, each step in one pass over the stage. Two marks stand in the text
meanwhile, neither in any name: _KEPT for a character the shell does not fill or cut at (in quotes,
escaped), _ANY for an expansion the reader does not know, which may give any text."""
from __future__ import annotations

import fnmatch
import re

_KEPT, _ANY = "\1", "\2"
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
_STEPS = {
    False: (
        (re.compile(r"(?<!\\)`([^`\\]*(?:\\.[^`\\]*)*)`", re.S), r"$(\1)"),
        # A text the call prints or decodes on the spot is that text: `$(echo .g)it`, `$'.g\x69t'`.
        (re.compile(r"\$\(\s*(?:echo|printf)\s+(?:-n\s+|(['\"]?)%s\1\s+)?(['\"]?)([\w./-]+)\2\s*\)"), r"\3"),
        (re.compile(r"\$'([^'\\]*(?:\\.[^'\\]*)*)'", re.S), _decoded),
        (re.compile(r"\$\{[^}]{0,200}\}|\$(?:\w+|[@*#?$!-])"), _ANY),
        (_BASH_QUOTED, _unquoted),
        # Words a program or the shell only compares names or text with are no place.
        (re.compile(_TEST + r"|(?<!\S)--(?:exclude|include|filter)[\w-]*(?:=|\s+)\S+", re.S), " "),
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
        # The same words here: a comparison's operand, the names a cmdlet leaves out or picks.
        (re.compile(_TEST + r"|(?<![\w-])--?(?:[ci]?(?:not)?(?:match|like|replace|split|in|contains)|[ci]?(?:eq|ne)"
                    r"|exc\w*|inc\w*|filt\w*)(?![\w-])[:=]?\s*[^\s,;|(){}]+(?:\s*,\s*[^\s,;|(){}]+)*",
                    re.I | re.S), " "),
        (re.compile(r"\\"), "/"), (re.compile(r"\)(?=[^\s/(){}<>|;&,])"), ")" + _ANY))}
FILL_HINT = re.compile(r"[=*?\[{$`]|[@+!]\(|['\"]\s*\+")  # text with none of these holds nothing to fill in
_PATH_PART = {False: re.compile(r"[^/\s<>&|;()=]+"), True: re.compile(r"[^/\s<>&|;(){}=,:@]+")}
# A wildcard matches a leading dot only where the call says so (bash's dotglob, or a GLOBIGNORE;
# zsh's globdots, or `*(D)`) and under PowerShell. There a folder part of wildcards alone, which
# stands for every folder (`src\*`), counts only in front of a name a control folder holds: and
# under PowerShell only with -Force, as the folder is hidden.
DOT_GLOBS = re.compile(r"\b(?:dotglob|glob_?dots|globignore|fignore)\b|[*?]\(\w*D\w*\)", re.I)
_FORCED = re.compile(r"(?<!\S)-fo\w*", re.I)
_BARE = r"(?<![^\s/=<>(])(?=[*?.]*[*?])[*?.]+/(?=(?:hooks|config|info|modules|worktrees)(?![^\s/])"
_BARE_FOLDER = {False: re.compile(_BARE + r"|(?!\S))", re.I), True: re.compile(_BARE + ")", re.I)}
_OWN_TEXT = re.compile(r"\[[^\]]*\]|[*?\2]")  # all but the letters a path part spells itself


def _may_be_git(part: str, loose: bool) -> bool:
    """True when one path part, opened by _STEPS, can be `.git` once filled in. A pattern needs a
    leading dot of its own (`.gi?`, `.*`); with `loose` (a wildcard may match the dot) one letter
    of the name will do (`?git`). An expansion may give any text, so beside one a letter of the
    name must stand (`${g}it`): a part held whole in a variable keeps the setup signal of a path
    built at run time."""
    low = part.lower()
    if low == ".git":
        return True
    letter = re.search("[git]", low)
    if not (letter and low[0] not in "*?[" if _ANY in low else low[0] == "." or loose and letter) \
            or len(_OWN_TEXT.sub("", low)) > 4:
        return False
    if len(low) > 64:
        return True  # a longer pattern than the reader matches: toward caution
    low = re.sub(r"\[(?:[^\]]*\[:\w+:\])+[^\]]*\]", "?", low) if "[:" in low else low
    return fnmatch.fnmatchcase(".git", low.replace("[^", "[!").replace(_ANY, "?*"))


# A stage that gathers up what it is given: a move into its last word, an archive made.
_GATHERS = re.compile(r"(?<![\w.-])(?:((?i:mv|mi|move|move-item))|tar\s+-?[vzjJhp]*c\w*|zip)(?![\w.-])")
# A use of a name: `$h`, `${h}`, `${h[0]}`, `${h%/}`, PowerShell's `$env:H`, `$($h.FullName)`.
_USE = re.compile(r"\$\{(?:env:)?(\w+)(?:\[[^\]]{0,40}\]|[:%/^,@][^}]{0,200})?\}"
                  r"|\$\(\$(\w+)(?:\.\w+)*\)|\$(?:env:)?(\w+)(?:\.(?:fullname|pspath)\b)?", re.I)


def as_filled(stage: str, ps: bool, dots: bool, held: dict[str, str]) -> str:
    """A stage's text as its shell fills it in, when that names a control folder the stage does not
    spell itself; else "" (the rules for `.git` written out have read it). `held`: the values the
    session gave names (hold); `dots`: a wildcard may match a leading dot (DOT_GLOBS)."""
    text = _USE.sub(lambda m: held.get((m[1] or m[2] or m[3]).lower(), m.group()), stage) if held else stage
    if text == stage and not FILL_HINT.search(stage):
        return ""
    if ps and not _CMDLET.search(stage):
        text = _PS_QUOTED.sub(lambda m: re.sub(r"[*?\[]", _KEPT, m.group()), text)
    for pattern, put in _STEPS[ps]:
        text = pattern.sub(put, text)
    if dots or ps and _FORCED.search(stage):
        text = _BARE_FOLDER[ps].sub(".git/", text)
    spelled, gathers, filled = ".git" in stage.lower(), _GATHERS.search(stage), []

    def part(m: re.Match) -> str:
        if not _may_be_git(m.group(), ps or dots):
            return m.group()
        # `mv tmp/* tmp/.[!.]* .`, `tar -czf dots.tgz .[a-z]*`: the dot names of a folder, whatever they
        # are, moved in front of the place they go to or put in an archive.
        if gathers and not re.search("[git]", m.group(), re.I) and text[m.end():m.end() + 1] != "/" \
                and (not gathers[1] or text[m.end():m.end() + 200].strip()):
            return m.group()
        filled.append(not spelled or m.group().lower() != ".git")
        return ".git"
    text = _PATH_PART[ps].sub(part, text)
    return text.replace(_KEPT, "_").replace(_ANY, "$_") if any(filled) else ""


# What gives a name a value: an assignment (its value to the next blank outside quotes and `$(..)`),
# a loop's head, `read`; and the values kept as they are.
_GIVEN = re.compile(r"(?<![\w$.{-])([A-Za-z_]\w*)(\+?)=(\(?(?:\$\([^()]*(?:\([^()]*\)[^()]*)*\)"
                    r"|\"[^\"\\]*(?:\\.[^\"\\]*)*\"|'[^']*'|[^\s;|&'\"])+)", re.S)
_LOOP = re.compile(r"(?:for|select)\s+([A-Za-z_]\w*)\s+in\s+(.*)", re.S)
_READ = re.compile(r"(?:while\s+|until\s+)?(?:IFS=\S*\s+)?read\s(.*)", re.S)
_PLAIN_VALUE = re.compile(r"[\w./\\*?\[\]{},:~%@+-]{1,300}")
_CONTROL_TAIL = re.compile(r"(?<![^\s/\\'\"(=])\.git(?:[/\\][\w./\\-]*)?(?![^\s)'\"])", re.I)


def hold(stage: str, ps: bool, dots: bool, held: dict[str, str], maybe: bool, handed: str) -> None:
    """Keeps in `held` the values a stage gives names, each as filled: a plain text whole, any other
    from its control folder on, else none. `maybe`: the shell may skip the stage, so a control
    folder a name held before it stays. `handed`: what `read` finds in the pipe, when known."""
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
        text = old if maybe and _git_control_dir(old) else old + text if more and old else text
        if text:
            held[name.lower()] = text
