"""Which programs start no other program with the words they are given, and which words of a call
leave text from outside the project behind.

verify.py asks this module in its two readings of handed text: the plant rule's (may an earlier
call run code the reader cannot read) and the after-a-fetch rule's (may a program the reader cannot
follow run text that a download, a clone or an unpacked archive left behind). Both name what is
known in full and leave the rest out: a flag, a subcommand, a script command or a place this module
does not know is never taken for a harmless one. Everything here reads words and text only, each in
one pass."""
from __future__ import annotations

import re


def _known_words(longs: str, letters: str, valued: str):
    """A checker of a program's words: each word that starts with a dash is one of `longs` (its
    value after `=`) or a bundle of the short `letters`, the last of which may be a letter of
    `valued` with its value joined. A dash word it does not know, an abbreviation too, fails the
    check; a value in the next word is read as any word is; words after `--` are operands."""
    known = frozenset(longs.split())
    bundle = re.compile(rf"-[{letters}]+|-[{letters}]*[{valued}].*", re.S)

    def check(args: list[str]) -> bool:
        for word in args:
            if word == "--":
                return True
            if len(word) > 1 and word[0] == "-" and word.partition("=")[0] not in known \
                    and (word.startswith("--") or not bundle.fullmatch(word)):
                return False
        return True
    return check


_SORT = _known_words(
    "--unique --reverse --numeric-sort --general-numeric-sort --human-numeric-sort --version-sort "
    "--month-sort --random-sort --dictionary-order --ignore-case --ignore-leading-blanks "
    "--ignore-nonprinting --stable --zero-terminated --merge --check --debug --key "
    "--field-separator --output --buffer-size --temporary-directory --parallel --batch-size "
    "--files0-from --sort --random-source", "bcCdfghiMmnrRsuVz", "kotST")
_RG = _known_words(
    "--after-context --auto-hybrid-regex --before-context --binary --block-buffered --byte-offset "
    "--case-sensitive --color --colors --column --context --context-separator --count "
    "--count-matches --crlf --debug --dfa-size-limit --encoding --engine --field-context-separator "
    "--field-match-separator --file --files --files-with-matches --files-without-match "
    "--fixed-strings --follow --generate --glob --glob-case-insensitive --heading --help --hidden "
    "--hyperlink-format --iglob --ignore-case --ignore-file --include-zero --invert-match --json "
    "--line-buffered --line-number --line-regexp --max-columns --max-columns-preview --max-count "
    "--max-depth --max-filesize --mmap --multiline --multiline-dotall --no-column --no-config "
    "--no-filename --no-follow --no-heading --no-hidden --no-ignore --no-ignore-dot "
    "--no-ignore-exclude --no-ignore-files --no-ignore-global --no-ignore-messages "
    "--no-ignore-parent --no-ignore-vcs --no-line-number --no-messages --no-mmap --no-require-git "
    "--no-unicode --null --null-data --one-file-system --only-matching --passthru --path-separator "
    "--pcre2 --pretty --quiet --regex-size-limit --regexp --replace --smart-case --sort --sortr "
    "--stats --stop-on-nonmatch --text --threads --trace --trim --type --type-add --type-clear "
    "--type-list --type-not --unrestricted --version --vimgrep --with-filename --word-regexp",
    "0abcFHhiIlLnNopPqsSuUvVwx.", "ABCdeEfgjmMrtT")
_AG = _known_words(
    "--hidden --nocolor --color --nogroup --group --noheading --heading --literal --count --column "
    "--files-with-matches --files-without-matches --ignore-case --smart-case --case-sensitive "
    "--word-regexp --ignore --ignore-dir --all-types --unrestricted --nonumbers --depth "
    "--max-count --before --after --context --vimgrep --stats --silent --follow",
    "01acDfFHhiLlnoqQRrsStuUvVwxz", "ABCgGmp")
_ZIP = _known_words(
    "-T -FS -sf --test --recurse-paths --quiet --junk-paths --update --freshen --move --delete "
    "--exclude --include --symlinks --verbose --no-extra --no-dir-entries --password --out "
    "--output-file --filesync --latest-time --names-stdin", "0-9@ADdeFfgjJlmoqruSvXyz", "bnPstxiO")
_PAGER = _known_words("--", "NSRFXiIMmnqQrseEgGJwWKu", "j")
_WGET = _known_words(
    "-nv -nc -np -nH -nd --quiet --no-verbose --verbose --continue --timestamping "
    "--server-response --spider --recursive --no-parent --no-host-directories --no-directories "
    "--no-clobber --no-check-certificate --show-progress --progress --no-cache --no-cookies "
    "--content-disposition --content-on-error --trust-server-names --retry-connrefused --mirror "
    "--output-document --output-file --append-output --directory-prefix --timeout "
    "--connect-timeout --read-timeout --tries --wait --waitretry --random-wait --header "
    "--user-agent --referer --user --password --post-data --method --body-data --input-file "
    "--accept --reject --domains --level --limit-rate --cut-dirs --max-redirect --no-proxy "
    "--page-requisites --convert-links --adjust-extension --inet4-only --inet6-only --no-hsts "
    "--secure-protocol --ca-certificate --http-user --http-password --auth-no-challenge "
    "--compression --dns-timeout --span-hosts --force-directories --restrict-file-names "
    "--accept-regex --reject-regex --delete-after --save-headers --quota",
    "46bcEFHkKLmNpqrSxv", "aABDiIlOoPRtTUw")
_ARIA2C = _known_words(
    "--quiet --dir --out --continue --split --max-connection-per-server --min-split-size "
    "--max-concurrent-downloads --check-certificate --allow-overwrite --auto-file-renaming "
    "--input-file --summary-interval --console-log-level --max-tries --timeout", "cqV",
    "dijkmostx")
_TAR = _known_words(
    "--extract --get --list --create --append --update --concatenate --file --directory --gzip "
    "--gunzip --bzip2 --xz --zstd --lzma --auto-compress --verbose --strip-components --exclude "
    "--exclude-from --exclude-vcs --wildcards --overwrite --keep-old-files --skip-old-files "
    "--no-same-owner --no-same-permissions --preserve-permissions --same-owner --touch "
    "--to-stdout --owner --group --mode --mtime --sort --format --numeric-owner "
    "--one-file-system --dereference --totals --version", "acdhjJklmoOpPrStuUvwxzZ", "bCfX")


def _less_words(args: list[str]) -> bool:
    """less's and more's words: a `+` word is a command of theirs (`+!sh x` starts one)."""
    return _PAGER(args) and not any(a.startswith("+") for a in args)


def _tar_words(args: list[str]) -> bool:
    """tar's words: its first may be a bundle with no dash; a `host:file` archive runs a remote
    shell (a drive letter is no host), and a list of names (`-T`) may hold options of its own."""
    if any(re.match(r"(?:--[\w-]+=|-\w*f)?(?![A-Za-z]:[\\/])[\w.@-]+:", a) for a in args):
        return False
    old = args[:1] if args and not args[0].startswith("-") else []
    return _TAR([f"-{w}" for w in old] + args[len(old):])


# gh commands that read from or post to the site and start nothing of the project's.
_GH_TALKS = {
    "pr": "create comment edit view list status review close reopen merge ready diff checks lock",
    "issue": "create comment edit view list status close reopen delete lock pin transfer",
    "release": "create edit view list delete upload", "label": "create edit list delete",
    "run": "view list watch rerun cancel", "workflow": "view list run enable disable",
    "auth": "status", "repo": "view list", "gist": "view list create edit delete"}


def gh_talks(args: list[str]) -> bool:
    """True for a gh command that only reads from or posts to the site."""
    return len(args) > 1 and (args[0] == "api" or args[1] in _GH_TALKS.get(args[0], "").split())


# Programs that hand on what a host sends, with no address of a scheme to read. Told only to look
# whether a port answers (`nc -zv host 5432`) they bring nothing in and start nothing.
RAW_FETCHERS = frozenset(
    "nc ncat netcat socat telnet ftp tftp lftp http https xh curlie lynx w3m links elinks degit tiged giget "
    "rclone ipfs".split())
_PORT_WORDS = _known_words("--", "46nuvz", "w")


def _port_check(args: list[str]) -> bool:
    return _PORT_WORDS(args) and any(re.match(r"-[46nuv]*z", a) for a in args)


# Programs of verify's data set that can start a program by an option: data only with known words.
WORD_CHECKS = {"rg": _RG, "ag": _AG, "ack": _AG, "sort": _SORT, "zip": _ZIP, "less": _less_words,
               "more": _less_words, "wget": _WGET}
# Programs off that set that start nothing and write no file, whatever words and input they are given.
QUIET = frozenset(
    "seq expr bc nproc printenv ps kill pkill killall taskkill lsof netstat ss ping dig nslookup uptime "
    "free getconf ulimit clear stop-process spps wait-process stop-job remove-job clear-host".split())


def quiet(prog: str, args: list[str]) -> bool:
    """True for a program of QUIET, and for gh when it only reads from or posts to its site: both
    readings of handed text take their words and input as data."""
    return prog in QUIET or prog == "gh" and gh_talks(args)


# Programs off that set the after-a-fetch rule follows to their end: with known words, or always.
_WEB_CLIENT = re.compile(r"(?:-typename)?(?:system\.)?net\.webclient", re.I)
FOLLOWED_CHECKS = {
    "tar": _tar_words, "gtar": _tar_words, "bsdtar": _tar_words, "aria2c": _ARIA2C, "gh": gh_talks,
    "nc": _port_check, "ncat": _port_check, "netcat": _port_check,
    "wget2": _WGET, "jobs": lambda args: not any(re.match(r"-\w*x", a) for a in args),  # `jobs -x CMD` runs CMD
    "new-object": lambda args: bool(_WEB_CLIENT.fullmatch("".join(args)))}
FOLLOWED = QUIET | frozenset(
    "7z 7za 7zr unrar bzip2 bunzip2 bzcat xz unxz xzcat zstd unzstd zstdcat hostname tree shasum iconv "
    "dos2unix unix2dos sysctl black isort ruff gofmt rustfmt shfmt shellcheck esac done fi } { try "
    "catch finally param throw break continue http https xh curlie degit tiged giget ipfs hf "
    "huggingface-cli unsquashfs".split())


def followed(prog: str, args: list[str]) -> bool:
    """True for a program off verify's data set that starts nothing with the words it is given."""
    check = FOLLOWED_CHECKS.get(prog)
    return check(args) if check else prog in FOLLOWED


# --- programs given a script of their own: awk and sed --------------------------------------------

AWKS = frozenset({"awk", "gawk", "mawk", "nawk"})
SEDS = frozenset({"sed", "gsed"})
_AWK_WORD = re.compile(r"[A-Za-z_]\w*|[\d.]+")
_SED_PIECE = re.compile(r"-[bnErsuz]*e(.*)", re.S)
_SED_FLAG = re.compile(r"-[bnErsuz]+|-[bnErsuz]*i.*|-l\d*|--(?:quiet|silent|regexp-extended|separate"
                       r"|null-data|zero-terminated|unbuffered|posix|debug|sandbox|follow-symlinks"
                       r"|binary|in-place(?:=.*)?|line-length=\d+)", re.S)  # `-l N`: _sed_script


def _part_end(text: str, i: int, end: str, regex: bool) -> int:
    """The index after the delimiter `end` that closes the part starting at `i`; -1 when none does,
    or when it stands inside brackets, which one program reads as text and another as the end."""
    bracket = False
    while i < len(text):
        ch = text[i]
        if ch == "\\":
            i += 2
            continue
        if ch == "\n":
            return -1
        if ch == end:
            return -1 if bracket else i + 1
        if bracket and text.startswith("[:", i):  # a class: `[[:space:]/]`
            i = text.find(":]", i + 2) + 2
            if i < 2:
                return -1
            continue
        if regex and ch == "[" and not bracket:
            bracket = True
            i += 1 + text.startswith("^", i + 1)
            i += text.startswith("]", i)  # a `]` right after the bracket is text
            continue
        bracket = bracket and ch != "]"
        i += 1
    return -1


def _awk_program(args: list[str]) -> str | None:
    """The program text of an awk call; None behind a flag not known (`-f`, `-i`, `-l`)."""
    i = 0
    while i < len(args) and args[i].startswith("-") and len(args[i]) > 1:
        if args[i] == "--":
            i += 1
            break
        if args[i][:2] not in ("-F", "-v"):
            return None
        i += 2 if len(args[i]) == 2 else 1
    return args[i] if i < len(args) else None


def _awk_runs_nothing(code: str, writes: bool) -> bool:
    """True when an awk program starts no command: awk does so by `system(..)`, by a pipe (`print |
    "cmd"`, `"cmd" | getline`, `|&`) and, in gawk, through `@`. Strings, regular expressions and
    comments are read past. A `/` after a word or a closed bracket divides, as awk reads it; where
    that is not sure the text is read as code. With `writes` False a `>` fails it too."""
    code = re.sub(r"\\\r?\n", " ", code)  # a line carried on: what follows still divides
    i, operand = 0, False
    while i < len(code):
        ch = code[i]
        if ch in " \t\r\\":
            i += 1
        elif ch == '"' or ch == "/" and not operand:
            i, operand = _part_end(code, i + 1, ch, ch == "/"), True
            if i < 0:
                return False
        elif ch == "#":
            i = code.find("\n", i)
            if i < 0:
                return True
        elif ch == "@" or ch == ">" and not writes or ch == "|" and code[i + 1:i + 2] != "|":
            return False
        elif ch == "|":
            i, operand = i + 2, False
        else:
            word = _AWK_WORD.match(code, i)
            if word and word.group() == "system":
                return False
            operand = bool(word) or ch in ")]" or ch in "+-" and code[i - 1:i] == ch
            i = word.end() if word else i + 1
    return True


def _sed_script(args: list[str]) -> str | None:
    """The script of a sed call, its `-e` pieces joined as sed joins them; None behind a flag not
    known or for a script file (`-f`). An empty word first is BSD sed's suffix after `-i`."""
    pieces, operands, i = [], [], 0
    while i < len(args):
        word = args[i]
        i += 1
        if word == "--":
            operands += args[i:]
            break
        piece = _SED_PIECE.fullmatch(word)
        if piece and piece.group(1):
            pieces.append(piece.group(1))
        elif piece or word == "--expression":
            pieces += args[i:i + 1]
            i += 1
        elif word.startswith("--expression="):
            pieces.append(word.partition("=")[2])
        elif word == "-l":
            i += 1  # its number is the next word
        elif len(word) > 1 and word[0] == "-":
            if not _SED_FLAG.fullmatch(word):
                return None
        else:
            operands.append(word)
    pieces = pieces or operands[:1 + (operands[:1] == [""])]
    return "\n".join(pieces) if pieces else None


def _sed_runs_nothing(script: str, writes: bool) -> bool:
    """True when every command of a sed script is known and none starts a program: GNU sed does so by
    its `e` command and by the `e` flag of `s`. A letter not known, a part left open or a delimiter
    inside brackets fails it; with `writes` False, so does a command that writes a file. A script with
    no `e`, no `w` and no shell variable does neither, however its parts are cut."""
    if not re.search(r"[ewW`]|\$[\w{(]", script):
        return True
    i, n = 0, len(script)
    while i < n:
        ch = script[i]
        i += 1
        if ch in " \t\r\n;{}!,+~$0123456789=dDgGhHnNpPxzFlLqQ":
            continue
        if ch in "/\\":
            if ch == "\\":
                ch, i = script[i:i + 1], i + 1  # `\cREGEXc`
            i = _part_end(script, i, ch, True) if ch else -1
            if i < 0:
                return False
            while script[i:i + 1] in ("I", "M"):
                i += 1
        elif ch in "sy":
            end, i = script[i:i + 1], i + 1
            for regex in (ch == "s", False):
                i = _part_end(script, i, end, regex) if end and end not in "\\\n" else -1
                if i < 0:
                    return False
            while ch == "s" and i < n and script[i] in "gpiImM0123456789":
                i += 1
            if ch == "s" and writes and script.startswith("w", i):
                i = script.find("\n", i) % (n + 1)
            elif script[i:i + 1] not in ("", " ", "\t", "\r", "\n", ";", "}", "#"):
                return False
        elif ch in "bTt:":
            i = re.compile(r"[ \t]*[^\s;}]*").match(script, i).end()
        elif ch == "#" or ch in "aicrR" or writes and ch in "wW":
            while i < n and script[i] != "\n":  # to the line's end, past a backslash before it
                i += 2 if script[i] == "\\" and ch != "#" else 1
        else:
            return False
    return True


def reads_as_data(prog: str, args: list[str], writes: bool = True) -> bool:
    """True for an awk or sed whose own script the reader knows in full and which starts nothing:
    its input and its files are data (`writes` False: it writes no file either)."""
    if prog in AWKS:
        code = _awk_program(args)
        return code is not None and _awk_runs_nothing(code, writes)
    if prog not in SEDS or not writes and any(re.match(r"-[a-zE]*i|--in-place", a) for a in args):
        return False
    script = _sed_script(args)
    return script is not None and _sed_runs_nothing(script, writes)


# --- interpreters that read code and run none of it, and scripts run by name ----------------------

# Flags that change only how python starts: never -i (it reads code from the input afterwards), -c,
# -X or a -W that names a class (it imports the class's module).
_PY_FLAG = re.compile(r"-(?:[bBdEIOPqsSuv]+|W[a-z]+|\d[\d.]*(?:-\d+)?)")
_READING_MODULES = frozenset({"py_compile", "compileall", "tabnanny", "json.tool"})
_CHECK_FLAGS = {"node": ("--check", "-c"), "php": ("-l",), "ruby": ("-c",)}
_SCRIPT_FLAG = {
    "python": _PY_FLAG, "py": _PY_FLAG,
    "node": re.compile(r"--(?:no-warnings|no-deprecation|trace-warnings|trace-deprecation"
                       r"|enable-source-maps|experimental-strip-types|max-old-space-size=\d+)"),
    **dict.fromkeys(("sh", "bash", "zsh", "dash", "ksh"),
                    re.compile(r"-[BCeEfhkpTuvx]+|--(?:norc|noprofile|posix)")),
    **dict.fromkeys(("perl", "ruby", "php"), re.compile(r"-w"))}
# A script word that is no plain path below the working folder: it may stand for the input itself
# (`-`, /dev/stdin) or name an interpreter's own module that runs it.
_INPUT_PATH = re.compile(r"[$`*?<>()|;&\n]|^-|^[\\/~]|^[A-Za-z]:|(?:^|[\\/])\.\.(?:[\\/]|$)"
                         r"|(?:^|[\\/])(?:dev|proc)[\\/]+(?:stdin|fd|self)")


def only_reads(prog: str, args: list[str]) -> bool:
    """True for an interpreter told to read code or data and run none of it: `python -m py_compile`,
    compileall, tabnanny and json.tool, `node --check`, `php -l`, `ruby -c`, with no flag beside it
    that could run something."""
    if prog in ("python", "py"):
        i = next((k for k, a in enumerate(args) if not _PY_FLAG.fullmatch(a)), len(args))
        return args[i:i + 1] == ["-m"] and args[i + 1:i + 2] != [] and args[i + 1] in _READING_MODULES
    return prog in _CHECK_FLAGS and args[:1] != [] and args[0] in _CHECK_FLAGS[prog] \
        and not any(a.startswith("-") for a in args[1:])


def script_by_name(prog: str, args: list[str]) -> bool:
    """True when a shell or an interpreter is given its script by a plain path, behind flags that
    leave its input to the script (or awk or sed by `-f`): it reads its input as data, as the script
    reads a file it is named."""
    if prog in AWKS or prog in SEDS:
        at = next((k for k, a in enumerate(args) if not re.fullmatch(r"-[nEr]|-F.+", a)), len(args))
        return args[at:at + 1] == ["-f"] and args[at + 1:at + 2] != [] \
            and not _INPUT_PATH.search(args[at + 1])
    flag = _SCRIPT_FLAG.get(prog)
    i = next((k for k, a in enumerate(args) if not (flag and flag.fullmatch(a))), len(args))
    return flag is not None and i < len(args) and not args[i].startswith("-") \
        and not _INPUT_PATH.search(args[i])


# --- fetches ---------------------------------------------------------------------------------------

WEB_CMDLETS = frozenset({"iwr", "irm", "invoke-webrequest", "invoke-restmethod"})
FETCHERS = WEB_CMDLETS | {"curl", "wget", "wget2", "aria2c", "axel", "start-bitstransfer", "bitsadmin"}
NOTHING, PRINTED, KEPT = "nothing", "printed", "kept"
_CURL_LETTERS = "sSfLiIvkgGN460123#nq"
_CURL_VALUED = "XHdAeumbFTxr"
_CURL_FLAGS = frozenset(
    "--silent --show-error --fail --fail-with-body --location --include --head --verbose --insecure "
    "--globoff --get --no-buffer --ipv4 --ipv6 --http1.0 --http1.1 --http2 --http3 --tlsv1.2 "
    "--tlsv1.3 --compressed --progress-bar --no-progress-meter --raw --retry-connrefused "
    "--retry-all-errors --netrc --disable --no-keepalive --tcp-nodelay".split())
_CURL_VALUES = frozenset(
    "--request --header --data --data-raw --data-binary --data-urlencode --data-ascii --json --form "
    "--form-string --user-agent --referer --user --oauth2-bearer --max-time --connect-timeout "
    "--retry --retry-delay --retry-max-time --max-redirs --cookie --proxy --noproxy --resolve "
    "--connect-to --range --url-query --upload-file --cacert --capath --cert --key --interface "
    "--limit-rate --max-filesize --unix-socket --keepalive-time".split())
# The parts of a `-w` format that print a number of curl's own, never a word the server sent.
_CURL_NUMBER = re.compile(r"%\{(?:http_code|response_code|http_connect|http_version|exitcode"
                          r"|num_\w+|size_\w+|speed_\w+|time_\w+|local_port|remote_port)\}")
_WEB_CMDLET_WORDS = frozenset(
    "-uri -method -headers -body -contenttype -usebasicparsing -timeoutsec -useragent "
    "-skipcertificatecheck -skiphttperrorcheck -erroraction -ea -maximumredirection -credential "
    "-authentication -token -proxy -disablekeepalive -form -verbose".split())
_WGET_PRINTS = _known_words(
    "-nv --quiet --no-verbose --spider --server-response --no-check-certificate --no-cache "
    "--content-on-error --timeout --connect-timeout --read-timeout --tries --waitretry "
    "--retry-connrefused --header --user-agent --referer --method --body-data --post-data "
    "--max-redirect --no-proxy --output-document", "46qS", "OTtUw")


def _null(word: str, ps: bool) -> bool:
    return word == "/dev/null" or ps and word.lower() in ("nul", "$null")


def _curl_output(args: list[str], ps: bool) -> str:
    """What a curl call leaves (fetch_output): each flag on the lists above, its value read past."""
    i, urls, dropped, told = 0, 0, False, False
    while i < len(args):
        word = args[i]
        i += 1
        if word[:1] != "-" or word == "-":
            urls += 1
            continue
        letters = "" if word.startswith("--") else word[1:].lstrip(_CURL_LETTERS)
        flag = word if word.startswith("--") else f"-{letters[:1]}"
        if not word.startswith("--"):
            told = told or bool(set(word[:len(word) - len(letters)]) & set("iIv"))
        if flag == "-":
            continue
        if flag in _CURL_FLAGS:
            told = told or flag in ("--include", "--head", "--verbose")
            continue
        if not letters[1:]:
            i += 1
        value = letters[1:] or args[i - 1] if i <= len(args) else ""
        if flag in ("-o", "--output"):
            if not _null(value, ps) and value != "-":
                return KEPT
            dropped = value != "-"
        elif flag in ("-w", "--write-out"):
            rest = _CURL_NUMBER.sub("", value)
            if value.startswith("@") or re.search(r"%\w*output|[$`]", rest):
                return KEPT
            told = told or bool(re.search(r"%\w*\{", rest))
        elif flag == "--url":
            urls += 1
        elif flag not in _CURL_VALUES and flag[1:] not in tuple(_CURL_VALUED):
            return KEPT
    return NOTHING if dropped and not told and urls < 2 else PRINTED


def _wget_output(args: list[str], ps: bool) -> str:
    """What a wget call leaves: a file, unless every `-O` names the terminal or the null device, or
    `--spider` asks only whether the page is there."""
    if not _WGET_PRINTS(args):
        return KEPT
    named = [re.sub(r"--output-document=?|-[46qS]*O", "", a, count=1) or "".join(args[i + 1:i + 2])
             for i, a in enumerate(args) if re.match(r"--output-document|-[46qS]*O", a)]
    if not named:
        return PRINTED if "--spider" in args else KEPT
    if not all(v == "-" or _null(v, ps) for v in named):
        return KEPT
    quiet = any(re.match(r"-[46]*q|--quiet", a) for a in args) \
        and not any(re.match(r"-[46q]*S|--server-response", a) for a in args)
    return NOTHING if quiet and "-" not in named else PRINTED


def fetch_output(prog: str, args: list[str], ps: bool) -> str:
    """What a fetch leaves by its own words: KEPT (a file, or a flag not known), PRINTED (the text
    goes to the terminal or down the pipe) or NOTHING (the text is dropped and at most a number of
    the tool's own is printed)."""
    if prog in WEB_CMDLETS or ps and prog in ("curl", "wget"):
        words = [a.lower().partition(":")[0] for a in args if a[:1] == "-" and a[1:2].isalpha()]
        # PowerShell takes other dashes too, and `@name` hands on flags a variable holds.
        if all(w in _WEB_CMDLET_WORDS for w in words) \
                and not any(a[:1] > "\x7f" or re.match(r"@\w", a) for a in args):
            return PRINTED
    if prog == "curl":
        return _curl_output(args, ps)
    return _wget_output(args, ps) if prog == "wget" else KEPT


# Programs that print what they read and write no file, whatever their words.
_PRINTERS_ONLY = frozenset(
    "cat tac nl head tail grep egrep fgrep zgrep wc jq cut tr column fold rev od hexdump strings "
    "cksum md5sum sha1sum sha256sum sha512sum b2sum shasum true false : select-object select "
    "select-string sls where-object where ? sort-object measure-object measure format-table ft "
    "format-list fl format-wide fw out-string out-host oh out-null convertfrom-json convertto-json "
    "group-object get-member gm".split())


def prints_only(prog: str, args: list[str]) -> bool:
    """True for a program that starts nothing and writes no file with the words it is given: what it
    reads goes on to the terminal or the next stage."""
    if prog == "sort":
        return _SORT(args) and not any(re.match(r"-[a-zA-Z]*o|--output", a) for a in args)
    if prog == "uniq":  # `uniq IN OUT` writes
        return sum(a == "-" or not a.startswith("-") for a in args) < 2
    if prog in ("less", "more"):
        return _less_words(args)
    return prog in _PRINTERS_ONLY or reads_as_data(prog, args, writes=False)


# A place a program may read text from over the network: a scheme but those of a local file, a
# database or a local socket, or bash's own network files.
_PLACE = re.compile(
    r"(?<![\w+.-])(?!(?:file|postgres(?:ql)?|mysql|mariadb|rediss?|mongodb(?:\+srv)?|sqlite3?|amqps?"
    r"|unix|npipe|about|data):)[a-z][a-z0-9+.-]{1,20}://|/dev/(?:tcp|udp)/", re.I)
_THIS_MACHINE = re.compile(r"(?:localhost|127(?:\.\d{1,3}){3}|\[::1\]|0\.0\.0\.0)(?::\d+)?"
                           r"(?=[/?#\s'\"),;&|<>\]}`]|$)", re.I)
_REMOTE_FILE = re.compile(r"[\w.-]+@[\w.-]+:(?!//)\S|[\w.-]{2,}:(?!//)[/~\w]")
# What an interpreter's own code reaches the network by, whether or not it writes the address out:
# the modules, calls and classes of python, node, ruby, perl, php and .NET.
NETWORK_WORD = re.compile(
    r"(?<![\w-])(?:(?:socket|urllib\d?|urlopen|requests|httpx|aiohttp|httplib2?|ftplib|telnetlib|paramiko"
    r"|http\.client|axios|undici|dgram|https?\.(?:get|request)|net\.(?:connect|createconnection|sockets"
    r"|webclient|webrequest|http)|net::\w+|open-uri|tcpsocket|lwp|http::tiny|io::socket|curl_init"
    r"|fsockopen|stream_socket_client|tcpclient|httpclient|webclient)(?![\w-])"
    r"|fetch\s*\(|(?:node:)?(?:https?|net|tls)['\"]\s*\))", re.I)


def places(text: str) -> tuple[bool, bool]:
    """(the text names a place off this machine, it names one on this machine)."""
    here = [bool(m.group().endswith("://") and _THIS_MACHINE.match(text, m.end()))
            for m in _PLACE.finditer(text)]
    return not all(here), any(here)


def looks_at_port(prog: str, args: list[str]) -> bool:
    """True for a tool of RAW_FETCHERS told only to look whether a port answers."""
    return prog in ("nc", "ncat", "netcat") and _port_check(args)


def asks_here(args: list[str]) -> bool:
    """True when the address a tool of RAW_FETCHERS is given names this machine (`:3000/x`)."""
    word = next((a for a in args if a[:1] != "-" and not a.isupper()), "")
    return word.startswith(":") or bool(_THIS_MACHINE.match(word))


def remote_file(word: str) -> bool:
    """True for a `host:path` or `user@host:path` word (git, scp, rsync, sftp)."""
    return bool(_REMOTE_FILE.match(word))
