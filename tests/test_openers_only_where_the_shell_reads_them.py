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
