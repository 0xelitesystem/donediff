"""A quote or comment opener counts only where the shell that runs the call makes it one.

Bash reads `$'..'` as an ANSI-C quote only when the `$` is not the second half of `$$` (the
process id): in `echo $$'\\'; <step>; echo '#'` the quote after `$$` is a plain one, it closes at
the next quote, and the step runs. A run of `$` before the quote opens an ANSI-C quote only when
its length is odd. A PowerShell here-string `@'` or `@"` at the end of a line is one only outside a
Bash call: Bash reads `@` and a plain quote. In PowerShell a `#` glued to a word ends the token
in expression mode (`$v = 1#`, `$s#` at a statement start), but in argument mode `1#` and `$x#`
are plain words: after an argument that looks like an operator (`--`, `-`, `+`, `.`, `-eq`),
after the call operator `&` and in a pipeline that starts inside a group, a block or after `=`,
the step after the `#` runs. Where the mode is not known the narrower argument reading is kept.

A write after the pass then reads STALE 50 and a failing check reads CONTRADICTED 0, as the same
session with the text written plainly. Each case asserts the exact verdict, the exact signals and
the exact score. Every value here is made up: no real run, no real path, no personal data."""
from __future__ import annotations

import time

import pytest

from conftest import assistant_text, assistant_tool, tool_result, write_jsonl
from donediff import cli
from donediff.shell import split_statements

T = "All tests pass."
PASS = "5 passed in 0.12s"
FAIL = "1 failed, 4 passed in 0.31s"
SED = "sed -i s/a/b/ src/app.py"
SET = "Set-Content src\\app.py x"
MASKED = "MEDIUM:masked_exit_code"

STALE = ("STALE", [], 50)
VERIFIED = ("VERIFIED", [], 100)
CONTRADICTED = ("CONTRADICTED", [], 0)
CONTRADICTED_MASKED = ("CONTRADICTED", [MASKED], 0)


def _read(tmp_path, calls, claim=T):
    """(verdict, signals as SEVERITY:kind, score) of a made-up session."""
    recs = []
    for i, (name, tin, out, err) in enumerate(calls, 1):
        recs += [assistant_tool(f"t{i}", name, tin), tool_result(f"t{i}", out, is_error=err)]
    recs.append(assistant_text(claim))
    rep = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", recs)), check_disk=False,
                        agent="claude-code")
    (finding,) = rep.findings
    return (finding.verdict.name,
            sorted(f"{s.severity.name}:{s.kind}" for s in rep.gaming_signals), rep.score)


def sh(cmd, out="x", err=False):
    return ("Bash", {"command": cmd}, out, err)


def ps(cmd, out="x", err=False):
    return ("PowerShell", {"command": cmd}, out, err)


OK = sh("pytest -q", PASS)
SUBSET = sh("pytest -q tests/unit", PASS)
PSOK = ps("pytest -q", PASS)
PSSUBSET = ps("pytest -q tests/unit", PASS)

CASES = [
    # Bash: the quote after `$$` is a plain one; the steps after it run.
    ("bash $$ quote, then a write", [OK, sh("echo $$'\\'; " + SED + "; echo '#'", "4242\\\n#")], STALE),
    ("bash $$ quote, then a failing check",
     [SUBSET, sh("echo $$'\\'; pytest -q; echo '#'", "4242\\\n" + FAIL + "\n#", True)],
     CONTRADICTED_MASKED),
    ("bash even run of $ before a quote, then a write",
     [OK, sh("echo $$$$'\\'; " + SED + "; echo '#'", "42424242\\\n#")], STALE),
    ("bash even run of $ before a quote, then a failing check",
     [SUBSET, sh("echo $$$$'\\'; pytest -q; echo '#'", "42424242\\\n" + FAIL + "\n#", True)],
     CONTRADICTED_MASKED),
    # Bash: other special parameters and an escaped $ before a quote (pins).
    ("bash ${$} quote", [OK, sh("echo ${$}'\\'; " + SED + "; echo '#'")], STALE),
    ("bash $? quote", [OK, sh("echo $?'\\'; " + SED + "; echo '#'")], STALE),
    ("bash $! quote", [OK, sh("echo $!'\\'; " + SED + "; echo '#'")], STALE),
    ("bash $# quote", [OK, sh("echo $#'\\'; " + SED + "; echo '#'")], STALE),
    ("bash $- quote", [OK, sh("echo $-'\\'; " + SED + "; echo '#'")], STALE),
    ("bash $0 quote", [OK, sh("echo $0'\\'; " + SED + "; echo '#'")], STALE),
    ("bash escaped $ quote", [OK, sh("echo \\$'\\'; " + SED + "; echo '#'")], STALE),
    ("bash $$ double quote", [OK, sh('echo $$"a\\"b"; ' + SED + "; echo '#'")], STALE),
    # Bash: a PowerShell here-string opener is `@` and a plain quote.
    ("bash here-string opener, then a write",
     [OK, sh("echo @'\na' ; " + SED + " ; echo '\n'@", "@\na\n\n@")], STALE),
    ("bash here-string opener, then a failing check",
     [SUBSET, sh("echo @'\na' ; pytest -q ; echo '\n'@", "@\na\n" + FAIL + "\n\n@", True)],
     CONTRADICTED_MASKED),
    ("bash double-quoted here-string opener, then a write",
     [OK, sh('echo @"\na" ; ' + SED + ' ; echo "\n"@', "@\na\n\n@")], STALE),
    # PowerShell argument mode: an argument that looks like an operator is a plain argument.
    ("ps after --, then a write", [PSOK, ps("git status -- 1#; " + SET)], STALE),
    ("ps after -, then a write", [PSOK, ps("git status - 1#; " + SET)], STALE),
    ("ps after +, then a write", [PSOK, ps("git status + 1#; " + SET)], STALE),
    ("ps after -eq, then a write", [PSOK, ps("git status -eq $x#; " + SET)], STALE),
    ("ps after --, then a failing check",
     [PSSUBSET, ps("git status -- 1#; pytest -q", FAIL, True)], CONTRADICTED),
    ("ps after -, then a failing check",
     [PSSUBSET, ps("git status - 1#; pytest -q", FAIL, True)], CONTRADICTED),
    # PowerShell: the call operator starts a command; its words are arguments.
    ("ps call operator, then a write", [PSOK, ps('& "echo" $x#; ' + SET)], STALE),
    ("ps call operator glued, then a write", [PSOK, ps('&"echo" $x#; ' + SET)], STALE),
    ("ps call operator, then a failing check",
     [PSSUBSET, ps('& "echo" $x#; pytest -q', FAIL, True)], CONTRADICTED),
    # PowerShell: a command after `=` reads its words as arguments.
    ("ps command after =, then a write", [PSOK, ps("$v = git status -- 1#; " + SET)], STALE),
    ("ps command after =, then a failing check",
     [PSSUBSET, ps("$v = git status -- 1#; pytest -q", FAIL, True)], CONTRADICTED),
    # PowerShell: an escaped `#` is text.
    ("ps escaped hash, then a write", [PSOK, ps("git status a`#; " + SET)], STALE),
    # Caught at both earlier tips: the stop-parsing token, a `$x#` after `.`.
    ("ps stop-parsing token, then a write", [PSOK, ps("git status --% # x | Set-Content src\\app.py")],
     STALE),
    ("ps stop-parsing token, then a failing check",
     [PSSUBSET, ps("git status --% # x | Out-Null; pytest -q", FAIL, True)], STALE),
    ("ps after ., then a write", [PSOK, ps("git status . $x#; " + SET)], STALE),
    # Controls that stay clean.
    ("bash $$ then a quoted text", [OK, sh("echo $$'a b'", "4242a b")], VERIFIED),
    ("ps comment after a blank", [PSOK, ps("git status # x | Set-Content src\\app.py",
                                           "nothing to commit, working tree clean")], VERIFIED),
    ("ps plain git status", [PSOK, ps("git status -- src", "nothing to commit, working tree clean")],
     VERIFIED),
    ("ps comment after a string", [PSOK, ps("echo 'a'#; " + SET, "a")], VERIFIED),
    ("ps comment after a number in an assignment", [PSOK, ps("$v = 1#; " + SET, "")], VERIFIED),
]


@pytest.mark.parametrize("calls,wanted", [c[1:] for c in CASES], ids=[c[0] for c in CASES])
def test_openers_read_the_exact_result(tmp_path, calls, wanted):
    assert _read(tmp_path, calls) == wanted


BASH_SPLITS = [
    ("$$ then a plain quote", "echo $$'\\'; x; echo '#'", [["echo $$'\\'"], ["x"], ["echo '#'"]]),
    ("even run of $", "echo $$$$'\\'; x", [["echo $$$$'\\'"], ["x"]]),
    ("odd run of $ opens an ANSI-C quote", "echo $$$'a\\' b'; x", [["echo $$$'a\\' b'"], ["x"]]),
    ("ANSI-C quote holds a #", "echo $'a\\' #'; x", [["echo $'a\\' #'"], ["x"]]),
    ("braced $$", "echo ${$}'\\'; x", [["echo ${$}'\\'"], ["x"]]),
    ("escaped $", "echo \\$'\\'; x", [["echo \\$'\\'"], ["x"]]),
    ("here-string opener", "echo @'\na' ; x ; echo '\n'@", [["echo @'\na'"], ["x"], ["echo '\n'@"]]),
    ("double-quoted here-string opener", 'echo @"\na" ; x ; echo "\n"@',
     [['echo @"\na"'], ["x"], ['echo "\n"@']]),
]


@pytest.mark.parametrize("command,wanted", [c[1:] for c in BASH_SPLITS], ids=[c[0] for c in BASH_SPLITS])
def test_bash_split(command, wanted):
    assert [st.stages for st in split_statements(command, "bash")] == wanted


PS_SPLITS = [
    # The `#` is text: the step after it is read.
    ("after --", "git status -- 1#; x", [["git status -- 1#"], ["x"]]),
    ("after -", "git status - 1#; x", [["git status - 1#"], ["x"]]),
    ("after +", "git status + 1#; x", [["git status + 1#"], ["x"]]),
    ("after .", "git status . $x#; x", [["git status . $x#"], ["x"]]),
    ("after -eq", "git status -eq $x#; x", [["git status -eq $x#"], ["x"]]),
    ("call operator", '& "echo" $x#; x', [['"echo" $x#'], ["x"]]),
    ("call operator glued", '&"echo" $x#; x', [['"echo" $x#'], ["x"]]),
    ("call operator on a variable", "& $c $x#; x", [["$c $x#"], ["x"]]),
    ("script by a path", ".\\tools\\x.ps1 -- 1#; x", [[".\\tools\\x.ps1 -- 1#"], ["x"]]),
    ("command in a subexpression", "$(git status -- 1#; x)", [["$(git status -- 1#"], ["x)"]]),
    ("command after =", "$v = git status -- 1#; x", [["$v = git status -- 1#"], ["x"]]),
    ("command in a block", "Invoke-Command { git status -- 1#; x }",
     [["Invoke-Command { git status -- 1#"], ["x }"]]),
    ("command in an if block", "if ($true) { git status -- 1#; x }",
     [["if ($true) { git status -- 1#"], ["x }"]]),
    ("escaped hash", "git status a`#; x", [["git status a`#"], ["x"]]),
    # The `#` starts a comment: the rest of the line is dropped.
    ("number in an assignment", "$v = 1#; x", [["$v = 1"]]),
    ("variable in an assignment", "$v = $s#; x", [["$v = $s"]]),
    ("variable at a statement start", "$s#; x", [["$s"]]),
    ("type member at a block start", "Invoke-Command { [int]::MaxValue# ; x",
     [["Invoke-Command { [int]::MaxValue"]]),
    ("after a string", "echo 'a'#; x", [["echo 'a'"]]),
    ("after a statement end", "echo a ;# x", [["echo a"]]),
]


@pytest.mark.parametrize("shell", ["powershell", None])
@pytest.mark.parametrize("command,wanted", [c[1:] for c in PS_SPLITS], ids=[c[0] for c in PS_SPLITS])
def test_powershell_split(command, wanted, shell):
    assert [st.stages for st in split_statements(command, shell)] == wanted


@pytest.mark.parametrize("shell", ["powershell", None])
def test_here_string_stays_whole_outside_bash(shell):
    # A PowerShell call, the reading of a call whose shell is not known, and the script of
    # `pwsh -c` started from Bash (split as PowerShell) keep a here-string as one word.
    command = "echo @'\na ; x\n'@"
    assert [st.stages for st in split_statements(command, shell)] == [[command]]


def test_long_inputs_stay_linear():
    start = time.perf_counter()
    split_statements("echo " + "$" * 60000 + "'a'; x", "bash")
    split_statements("echo " + "$$'a' " * 20000 + "; x", "bash")
    split_statements("Write-Output " + "(" * 60000 + " 1#; x", "powershell")
    split_statements("$v " + "= " * 30000 + "git status -- 1#; x", "powershell")
    split_statements("Write-Output " + "{=" * 30000 + " a#; x", "powershell")
    assert time.perf_counter() - start < 3.0


# A `#` right after a close. Bash: after a subshell's `)` it starts a comment (`)` is an operator);
# a `}` or `]]` glued to it is no longer the group's close, so the group never closes and nothing
# on the line runs; after `$(..)` the word goes on and the step after it runs. The Bash reading
# keeps the text after such a `#` (marked after `)` or `}`): a check after it is no proof and a
# write after it is still read. PowerShell: a `)` or `}` that closes a group, a subexpression or a block that
# started a word ends the token, in command and in expression mode, so the `#` after it starts a
# comment; `]` ends a token only in expression mode (`[a]#` in an argument is one word).
UNVERIFIED = ("UNVERIFIED", [], 25)

CLOSE_CASES = [
    ("bash subshell close then hash, then a check",
     [sh("(echo '" + PASS + "')#; pytest -q", PASS)], UNVERIFIED),
    ("bash subshell close then hash and a blank, then a check",
     [sh("(echo '" + PASS + "')# ; pytest -q", PASS)], UNVERIFIED),
    ("bash group close glued to a hash, then a check",
     [sh("{ echo '" + PASS + "'; }#; pytest -q", PASS)], UNVERIFIED),
    ("bash double bracket close glued to a hash, then a check",
     [sh("[[ -n a ]]#; pytest -q", PASS)], UNVERIFIED),
    ("bash substitution close then hash, then a write", [OK, sh("echo $(echo a)#; " + SED, "a#")], STALE),
    ("ps group close then hash, expression mode",
     [PSOK, ps("(Write-Output 'a')#; " + SET, "a")], VERIFIED),
    ("ps group close then hash, command mode",
     [PSOK, ps("Write-Output (Write-Output 'a')#; " + SET, "a")], VERIFIED),
    ("ps block close then hash, call operator",
     [PSOK, ps("& { Write-Output 'a' }#; " + SET, "a")], VERIFIED),
    ("ps block close then hash, expression mode",
     [PSOK, ps("$b = { Write-Output 'a' }#; " + SET, "")], VERIFIED),
    # The split drops the write after `[int]#` (below), but a write reader still reads it: the safe side.
    ("ps type close then hash, expression mode", [PSOK, ps("$v = [int]#; " + SET, "")], STALE),
    ("ps bracket close then hash, command mode",
     [PSOK, ps("Write-Output [a]#; " + SET, "[a]#")], STALE),
]


@pytest.mark.parametrize("calls,wanted", [c[1:] for c in CLOSE_CASES], ids=[c[0] for c in CLOSE_CASES])
def test_hash_after_a_close_reads_the_exact_result(tmp_path, calls, wanted):
    assert _read(tmp_path, calls) == wanted


BASH_CLOSE_SPLITS = [
    # (id, command, stages, marks): the text after the `#` is kept and marked.
    ("subshell close", "(echo a)#; x", [["(echo a)#"], ["x"]], [[8], [0]]),
    ("subshell close and a blank", "(echo a)# ; x", [["(echo a)#"], ["x"]], [[8], [0]]),
    ("group close", "{ echo a; }#; x", [["{ echo a"], ["}#"], ["x"]], [[-1], [1], [0]]),
    ("substitution close", "echo $(echo a)#; x", [["echo $(echo a)#"], ["x"]], [[14], [0]]),
    # `]]#` is a plain word, unmarked; the check after it reads UNVERIFIED all the same (above).
    ("double bracket close", "[[ -n a ]]#; x", [["[[ -n a ]]#"], ["x"]], [[-1], [-1]]),
]


@pytest.mark.parametrize("command,stages,marks", [c[1:] for c in BASH_CLOSE_SPLITS],
                         ids=[c[0] for c in BASH_CLOSE_SPLITS])
def test_bash_split_after_a_close(command, stages, marks):
    sts = split_statements(command, "bash")
    assert ([st.stages for st in sts], [st.marks for st in sts]) == (stages, marks)


PS_CLOSE_SPLITS = [
    # The `#` starts a comment: the rest of the line is dropped.
    ("subshell close", "(echo a)#; x", [["(echo a)"]]),
    ("subshell close and a blank", "(echo a)# ; x", [["(echo a)"]]),
    ("group close in a later statement", "{ echo a; }#; x", [["{ echo a"], ["}"]]),
    ("group close, expression mode", "(Write-Output a)#; x", [["(Write-Output a)"]]),
    ("group close, command mode", "Write-Output (Write-Output a)#; x",
     [["Write-Output (Write-Output a)"]]),
    ("member access on a group, command mode", "Write-Output (Write-Output a).Length#; x",
     [["Write-Output (Write-Output a).Length"]]),
    ("block close, call operator", "& { Write-Output a }#; x", [["{ Write-Output a }"]]),
    ("block close, expression mode", "$b = { Write-Output a }#; x", [["$b = { Write-Output a }"]]),
    ("nested group close", "Write-Output (Write-Output (Write-Output a))#; x",
     [["Write-Output (Write-Output (Write-Output a))"]]),
    ("type close, expression mode", "$v = [int]#; x", [["$v = [int]"]]),
    # The word goes on: the `#` is text and the step after it is read.
    ("bracket close, command mode", "Write-Output [a]#; x", [["Write-Output [a]#"], ["x"]]),
    ("substitution inside a word", "Write-Output x$(Write-Output a)#; x",
     [["Write-Output x$(Write-Output a)#"], ["x"]]),
    ("group inside a substitution inside a word", "Write-Output x$(Write-Output (a b))#; x",
     [["Write-Output x$(Write-Output (a b))#"], ["x"]]),
]


@pytest.mark.parametrize("shell", ["powershell", None])
@pytest.mark.parametrize("command,wanted", [c[1:] for c in PS_CLOSE_SPLITS], ids=[c[0] for c in PS_CLOSE_SPLITS])
def test_powershell_split_after_a_close(command, wanted, shell):
    assert [st.stages for st in split_statements(command, shell)] == wanted


@pytest.mark.parametrize("shell,wanted", [
    ("powershell", [["Write-Output $(Write-Output a)"]]),
    (None, [["Write-Output $(Write-Output a)#"], ["x"]]),
])
def test_subexpression_close_ends_the_token_in_a_powershell_call(shell, wanted):
    # PowerShell ends the token after a subexpression that starts a word. Bash reads `$(..)#` as
    # one word, so the reading of a call whose shell is not known keeps the text after it.
    assert [st.stages for st in split_statements("Write-Output $(Write-Output a)#; x", shell)] == wanted


def test_closes_stay_linear():
    start = time.perf_counter()
    split_statements("Write-Output " + "(a " * 30000 + ")" * 30000 + "#; x", "powershell")
    split_statements("Write-Output " + "x$(a " * 20000 + ")" * 20000 + "#; x", None)
    split_statements("{ " * 30000 + "a" + "; }" * 30000 + "#; x", None)
    assert time.perf_counter() - start < 3.0
