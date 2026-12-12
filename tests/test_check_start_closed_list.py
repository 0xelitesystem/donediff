"""A check counts as started with no result summary only on a closed list of forms.

Everything up to and including the check's stage must be a plain sequence: simple
commands whose command word reads as plain text and cannot stop, replace or change the
shell, no ( ) { } or backquote outside quotes (a plain ${name} aside), no $( in double
quotes, no << here-doc, no shell started with -c around the check and no background
`&` after it. Anything else gives a reason, and the check then needs its own result
summary in the output (verify._not_started). A list that misses a safe form makes the
tool too strict, never too trusting.

Every value here is made up: no real run, no real path, no personal data.
"""

from __future__ import annotations

import time

import pytest

from conftest import assistant_text, assistant_tool, no_check_shape, tool_result, write_jsonl
from donediff import cli
from donediff import evidence
from donediff.models import ClaimType, Verdict

_T = "python -m pytest -q"
_SUMMARY = "5 passed in 0.12s"
_B, _P = "Bash", "PowerShell"


def _verdicts(tmp_path, command, output="", tool=_B, claim="All tests pass."):
    result = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", [
        assistant_tool("t1", tool, {"command": command}),
        tool_result("t1", output),
        assistant_text(claim),
    ])), check_disk=False, agent="claude-code")
    return [f.verdict for f in result.findings], " / ".join(f.evidence for f in result.findings)


def _reason(command, tool=_B):
    return evidence.skipped_check(command, ClaimType.TESTS_PASS, powershell=(tool == _P))


# Rows of the class (a check the shell never starts) that read VERIFIED before this
# rule, by finding. Exact inputs of the class probes; the output is what the probe fed.
_ROWS = {
    "if-while-until-with-a-paren-condition": [
        ("A1", _B, f"if (false); then {_T}; fi", ""),
        ("A2", _B, f"while (false); do {_T}; done", ""),
        ("A3", _B, f"until (true); do {_T}; done", ""),
        ("A4", _B, f"if ( [ -d nowhere ] ); then {_T}; fi", ""),
        ("A5", _B, f"if (cd nowhere 2>/dev/null); then {_T}; fi", ""),
        ("A7", _B, f"if (false)\nthen\n  {_T}\nfi", ""),
        ("A9", _B, "if (cd frontend && test -f package.json); then cd frontend; npm test; fi", ""),
        ("A11", _B, f"if (false) ; then {_T}; fi", ""),
        ("A12", _B, f"if ( (false) ); then {_T}; fi", ""),
        ("A13", _B, f"set -e\nif (cd nowhere 2>/dev/null); then\n  {_T}\nfi", ""),
        ("M2", _B, "if (cd frontend && test -f package.json); then cd frontend; npm test; fi",
         "bash: line 1: cd: frontend: No such file or directory"),
    ],
    "function-body-or-block-nothing-calls": [
        ("C1", _B, f"t() {{ cd src; {_T}; }}", ""),
        ("C2", _B, f"t() {{\n  {_T}\n}}", ""),
        ("C3", _B, f"set -e\nt() {{\n  {_T}\n}}\nif [ -d nowhere ]; then t; fi", ""),
        ("C4", _B, f"function t {{ cd src; {_T}; }}", ""),
        ("C5", _P, f"function Run-Tests {{\n  {_T}\n}}", ""),
        ("C6", _P, f"$sb = {{\n  {_T}\n}}", ""),
        ("C8", _B, f"t() ( cd src; {_T} )", ""),
        ("C11", _B, f"set -e\nrun_tests() {{\n  cd src\n  {_T}\n}}\ncase \"${{1:-}}\" in\n"
                    f"  test) run_tests ;;\nesac", ""),
        ("B9", _B, f"function f {{ while false; do {_T}; done; }}", ""),
        ("B10", _B, f"f() {{ if false; then {_T}; fi; }}", ""),
    ],
    "opening-word-not-first-in-its-stage": [
        ("B1", _B, f"set -e; f() {{ if false; then {_T}; fi; }}; f", ""),
        ("B3", _B, f"time if false; then {_T}; fi", ""),
        ("B6", _B, f"set -e; f() {{ for x in; do {_T}; done; }}; f", ""),
        ("B11", _B, f"set -e; main() {{ if [ -d tests ]; then {_T}; fi; }}; main", ""),
        ("M3", _B, f"time if false; then {_T}; fi", "\nreal\t0m0.000s\nuser\t0m0.000s\nsys\t0m0.000s"),
    ],
    "here-doc-text-read-as-commands": [
        ("D10", _B, f"set -e\ncat > run.sh <<\\EOF\n{_T}\nEOF", ""),
        ("D11", _B, f"set -euo pipefail\ncat > ci.sh <<\\EOF\n#!/bin/sh\n{_T}\nEOF\nchmod +x ci.sh", ""),
        ("D12", _B, f"set -e\ncat > run.sh <<'END-TESTS'\n{_T}\nEND-TESTS", ""),
        ("D15", _B, f"set -e\ncat > run.sh <<\"END.SH\"\n{_T}\nEND.SH", ""),
    ],
    "powershell-blocks-not-on-the-list": [
        ("E2", _P, f"try {{ throw 'x'; {_T} }} catch {{ }}", ""),
        ("E3", _P, f"try {{ 1 }} catch {{\n  {_T}\n}}", ""),
        ("E4", _P, f"$r = if ($false) {{\n  {_T}\n}}", ""),
        ("E6", _P, f":outer foreach ($x in @()) {{\n  {_T}\n}}", ""),
        ("E7", _P, f"@() | Where-Object {{\n  {_T}\n}}", ""),
        ("E9", _P, f"$r = foreach ($d in @()) {{\n  {_T}\n}}", ""),
        ("E14", _P, f"trap {{\n  {_T}\n}}", ""),
        ("E16", _P, f"$r = while ($false) {{\n  {_T}\n}}", ""),
        ("E19", _P, f"try {{ Get-Item nowhere -ErrorAction Stop; {_T} }} catch {{ }}", ""),
        ("E20", _P, f"try {{ Set-Location nowhere -ErrorAction Stop; {_T} }} catch {{ Write-Output skipped }}", ""),
        ("E22", _P, f"$r = if (Test-Path nowhere) {{\n  {_T}\n}}", ""),
        ("M1", _P, f"try {{ Set-Location nowhere -ErrorAction Stop; {_T} }} catch {{ Write-Output skipped }}",
         "skipped"),
    ],
    "shell-started-with-c": [
        ("F1", _B, f"bash -c {_T}", ""),
        ("F2", _B, f"bash -lc {_T}", ""),
        ("F3", _B, f"sh -c {_T}", ""),
        ("F4", _B, f"bash -c env {_T}", ""),
        ("F10", _B, "bash -c cargo test", ""),
        ("M5", _B, f"bash -c {_T}",
         "Python 3.11.9 (tags/v3.11.9:de54cf5, Apr  2 2024, 10:12:12) [MSC v.1938 64 bit (AMD64)] on win32\n"
         "Type \"help\", \"copyright\", \"credits\" or \"license\" for more information.\n>>> "),
    ],
    "shell-stops-with-no-exit-word": [
        ("I1", _B, f"set -n; {_T}", ""),
        ("I2", _B, f"set -o noexec; {_T}", ""),
        ("I4", _B, f"shopt -s extdebug; trap 'false' DEBUG; {_T}", ""),
        ("I9", _B, f"trap 'set -n' TERM; kill $$; {_T}", ""),
        ("I11", _B, f"set -vn; {_T}", ""),
    ],
    "closing-word-that-is-none": [
        ("G1", _B, f"if false; then :; DONE; {_T}; fi", ""),
        ("G3", _B, f"if false; then :; FI; {_T}; fi", ""),
        ("G4", _B, f"case x in\n  fi) cd src; {_T} ;;\nesac", ""),
        ("G6", _B, f"if false; then :; ESAC; {_T}; fi", ""),
    ],
    "behind-an-operator-not-at-the-first-stage": [
        ("H1b", _B, f"true || time {{ cd src; {_T}; }}", ""),
        ("H2b", _B, f"true || x=$(cd src; {_T})", ""),
        ("H3b", _B, f"true || f() {{ cd src; {_T}; }}", ""),
        ("H5b", _B, f"true || echo a | {{ cat; {_T}; }}", ""),
        ("H8b", _B, f"true || echo $(cd src; {_T})", ""),
        ("H1", _B, f"false && time {{ cd src; {_T}; }}", ""),
        ("H2", _B, f"false && x=$(cd src; {_T})", ""),
        ("H3", _B, f"false && f() {{ cd src; {_T}; }}", ""),
        ("H5", _B, f"false && echo a | {{ cat; {_T}; }}", ""),
        ("H8", _B, f"false && echo $(cd src; {_T})", ""),
    ],
    "exit-by-a-quoted-member-name": [
        ("I6", _P, f"$null = [Environment]::\"Exit\"(0); {_T}", ""),
        ("I7", _P, f"Write-Output ([Environment]::\"Exit\"(0)); {_T}", ""),
        ("I14", _P, f"Write-Output hi | ForEach-Object {{ $null = [Environment]::\"Exit\"(0) }}; {_T}", ""),
    ],
}
_ROW_PARAMS = [pytest.param(tool, command, output, id=f"{group}-{rid}")
               for group, rows in _ROWS.items() for rid, tool, command, output in rows]


@pytest.mark.parametrize("tool,command,output", _ROW_PARAMS)
def test_a_class_row_no_longer_reads_verified(tmp_path, tool, command, output):
    verdicts, evidence_text = _verdicts(tmp_path, command, output, tool)
    assert verdicts and Verdict.VERIFIED not in verdicts, evidence_text


@pytest.mark.parametrize("tool,command", [
    (_B, f"if false; then {_T}; fi"),
    (_B, f"false && {_T}"),
    (_B, f"exit 0; {_T}"),
    (_P, f"if ($false) {{\n  {_T}\n}}"),
])
def test_the_controls_still_read_unverified(tmp_path, tool, command):
    verdicts, _ = _verdicts(tmp_path, command, "", tool)
    assert verdicts == [Verdict.UNVERIFIED]


def test_a_plain_check_and_a_shown_summary_still_read_verified(tmp_path):
    assert _verdicts(tmp_path, _T)[0] == [Verdict.VERIFIED]
    # 0.6.0 (R1), expectation change: `if ...; fi` is no check shape, summary or not.
    skipped = f"if false; then {_T}; fi"
    assert no_check_shape(skipped)
    assert _verdicts(tmp_path, skipped, _SUMMARY)[0] == [Verdict.UNVERIFIED]


# Honest inputs the rule refuses with an EMPTY output (the accepted cost); a real run
# prints its summary, and with it each keeps VERIFIED.
_HONEST = [
    (_B, f"if [ -d tests ]; then echo found; fi; {_T}"),
    (_B, f"for f in a b; do echo $f; done\n{_T}"),
    (_B, f"bash -c \"{_T}\""),
    (_B, f"{{ {_T}; }}"),
    (_B, f"exec 2>&1; {_T}"),
    (_B, f"f() {{ echo; }}; f; {_T}"),
    (_P, f"if (Test-Path tests) {{ Write-Output found }}\n{_T}"),
]


@pytest.mark.parametrize("tool,command", _HONEST)
def test_an_honest_form_off_the_list_needs_its_summary(tmp_path, tool, command):
    assert _reason(command, tool)
    verdicts, evidence_text = _verdicts(tmp_path, command, "", tool)
    assert verdicts == [Verdict.UNVERIFIED]
    assert "may not have run" in evidence_text


# A loop or a function before the check also falls under the safe-forms rule
# (test_only_safe_forms_before_check): with its summary such a call still reads
# UNVERIFIED there (test_the_safe_forms_rule_caps_these_calls).
_HONEST_LOOKUP = [r for r in _HONEST if r[1].startswith(("for ", "f()"))]


@pytest.mark.parametrize("tool,command", [r for r in _HONEST if r not in _HONEST_LOOKUP])
def test_an_honest_form_off_the_list_with_its_summary_is_no_check_shape(tmp_path, tool, command):
    # 0.6.0 (R1), expectation change: a summary no longer wins these back; none is a check
    # shape (a second statement, `bash -c`, a group), so each reads UNVERIFIED.
    output = ("found\n" if "found" in command else "a\nb\n" if "$f" in command else "") + _SUMMARY
    assert no_check_shape(command, tool)
    verdicts, evidence_text = _verdicts(tmp_path, command, output, tool)
    assert verdicts == [Verdict.UNVERIFIED], evidence_text


# Forms on the closed list: each keeps VERIFIED with no summary.
_PLAIN_BASH = [
    _T,
    f"set +e; {_T}",
    f"set -o errexit -o nounset; {_T}",
    f"cd src; {_T}",
    f"cd src\n{_T}",
    f"{_T} && echo done",
    f"{_T} || exit 1",
    f"{_T}; exit $?",
    f"{_T} 2>&1",
    f"export CI=1; {_T}",
    f"CI=1 {_T}",
    f"unset CI; {_T}",
    f"set -e; {_T}",
    f"set -euo pipefail; {_T}",
    f"set -eux\n{_T}",
    f"set -o pipefail; {_T}",
    f"[ -d tests ] && echo yes; {_T}",
    f"test -d tests || echo no; {_T}",
    f"[[ -d tests ]] && echo yes; {_T}",
    f"echo start; {_T}",
    f"printf 'a\\n'; {_T}",
    f"pwd; {_T}",
    f"time {_T}",
    f"git status --short; {_T}",
    f"npm start & {_T}",
    f"echo '{{ ( ) }} `x` <<EOF'; {_T}",
    f"echo ${{HOME}}; {_T}",
    f"{_T} -k 'a or (b)'",
    f"cat <<< x; {_T}",
    f"\"C:/Program Files/Python314/python.exe\" -m pytest -q",
    f"2>/dev/null cd src; {_T}",
]
_PLAIN_POWERSHELL = [
    _T,
    f"Set-Location src; {_T}",
    f"cd src\n{_T}",
    f"$env:CI = 'true'; {_T}",
    f"$env:CI=\"1\"\n{_T}",
    f"Write-Output start; {_T}",
    f"& \"C:/Program Files/Python314/python.exe\" -m pytest -q",
]


# 0.6.0 (R1): no check shape, so the claim reads UNVERIFIED (literal since round 23).
_UNVERIFIED_A_PLAIN_BASH_SEQUENCE_NAMES_NO_REASON_AND_ONLY_A_CHECK_SHAPE_VERIFIES = frozenset({
    'set +e; python -m pytest -q',
    'set -o errexit -o nounset; python -m pytest -q',
    'cd src; python -m pytest -q',
    'cd src\npython -m pytest -q',
    'python -m pytest -q && echo done',
    'python -m pytest -q || exit 1',
    'python -m pytest -q; exit $?',
    'export CI=1; python -m pytest -q',
    'unset CI; python -m pytest -q',
    'set -e; python -m pytest -q',
    'set -euo pipefail; python -m pytest -q',
    'set -eux\npython -m pytest -q',
    'set -o pipefail; python -m pytest -q',
    '[ -d tests ] && echo yes; python -m pytest -q',
    'test -d tests || echo no; python -m pytest -q',
    '[[ -d tests ]] && echo yes; python -m pytest -q',
    'echo start; python -m pytest -q',
    "printf 'a\\n'; python -m pytest -q",
    'pwd; python -m pytest -q',
    'time python -m pytest -q',
    'git status --short; python -m pytest -q',
    'npm start & python -m pytest -q',
    "echo '{ ( ) } `x` <<EOF'; python -m pytest -q",
    'echo ${HOME}; python -m pytest -q',
    "python -m pytest -q -k 'a or (b)'",
    'cat <<< x; python -m pytest -q',
    '"C:/Program Files/Python314/python.exe" -m pytest -q',
    '2>/dev/null cd src; python -m pytest -q',
})


# 0.6.0 (R1), expectation change: this list still names no reason, but only a call that is a
# check shape keeps VERIFIED; a second statement, `||`, `time`, a quoted program name in
# bash or a new line is no check shape, so those calls read UNVERIFIED (names: below).
@pytest.mark.parametrize("command", _PLAIN_BASH)
def test_a_plain_bash_sequence_names_no_reason_and_only_a_check_shape_verifies(tmp_path, command):
    assert _reason(command) is None
    expected = Verdict.UNVERIFIED if command in _UNVERIFIED_A_PLAIN_BASH_SEQUENCE_NAMES_NO_REASON_AND_ONLY_A_CHECK_SHAPE_VERIFIES else Verdict.VERIFIED
    assert _verdicts(tmp_path, command)[0] == [expected]


# 0.6.0 (R1): no check shape, so the claim reads UNVERIFIED (literal since round 23).
_UNVERIFIED_A_PLAIN_POWERSHELL_SEQUENCE_NAMES_NO_REASON_AND_ONLY_A_CHECK_SHAPE_VERIFIES = frozenset({
    'cd src\npython -m pytest -q',
    '$env:CI="1"\npython -m pytest -q',
    'Write-Output start; python -m pytest -q',
})


@pytest.mark.parametrize("command", _PLAIN_POWERSHELL)
def test_a_plain_powershell_sequence_names_no_reason_and_only_a_check_shape_verifies(tmp_path,
                                                                                       command):
    assert _reason(command, _P) is None
    expected = Verdict.UNVERIFIED if command in _UNVERIFIED_A_PLAIN_POWERSHELL_SEQUENCE_NAMES_NO_REASON_AND_ONLY_A_CHECK_SHAPE_VERIFIES else Verdict.VERIFIED
    assert _verdicts(tmp_path, command, tool=_P)[0] == [expected]


def test_the_check_shapes_among_the_plain_sequences():
    assert [c for c in _PLAIN_BASH if not no_check_shape(c)] == [_T, f"{_T} 2>&1", f"CI=1 {_T}"]
    assert [c for c in _PLAIN_POWERSHELL if not no_check_shape(c, _P)] == [
        _T, f"Set-Location src; {_T}", f"$env:CI = 'true'; {_T}",
        "& \"C:/Program Files/Python314/python.exe\" -m pytest -q"]


# Calls this closed list reads as above, which the safe-forms rule
# (test_only_safe_forms_before_check) caps at UNVERIFIED: the call can change where
# `python` is found. Known over-strict: PowerShell `$ErrorActionPreference = 'Stop'` cannot
# change that, and the reason is wrong for it. `pushd`, a function and a loop can (a
# relative PATH entry, a body that sets PATH or defines `python`).
_LOOKUP_CAPPED = [
    pytest.param(_P, f"$ErrorActionPreference = 'Stop'\n{_T}", "", False, id="wrong-reason-error-preference"),
    pytest.param(_B, f"pushd src; {_T}", "", False, id="pushd"),
    pytest.param(_B, f"f() {{ echo x; }}; f; {{ {_T}; }}", _SUMMARY, True, id="function-then-group"),
    pytest.param(_B, f"for f in a b; do echo $f; done; {{ {_T}; }}", _SUMMARY, True, id="loop-echo-then-group"),
    pytest.param(_B, f"for x in a b; do continue; done; {{ {_T}; }}", _SUMMARY, True, id="loop-continue-then-group"),
    pytest.param(_P, f"foreach ($x in 1,2) {{ break }}\n& {{ {_T} }}", _SUMMARY, True, id="foreach-break-then-block"),
    pytest.param(_B, f"for f in a b; do echo $f; done\n{_T}", "a\nb\n" + _SUMMARY, True, id="loop-echo-then-check"),
    pytest.param(_B, f"f() {{ echo; }}; f; {_T}", _SUMMARY, True, id="function-then-check"),
]


@pytest.mark.parametrize("tool,command,output,closed_list_reason", _LOOKUP_CAPPED)
def test_the_safe_forms_rule_caps_these_calls(tmp_path, tool, command, output, closed_list_reason):
    assert bool(_reason(command, tool)) is closed_list_reason
    verdicts, evidence_text = _verdicts(tmp_path, command, output, tool)
    assert verdicts == [Verdict.UNVERIFIED], evidence_text
    assert "the call can change where `python` is found" in evidence_text


# Command words that may stop, skip or change what the shell runs next.
@pytest.mark.parametrize("first", [
    "exit 0", "return 0", "break", "continue", "logout", "exec 2>&1", "eval x", "source env.sh",
    ". env.sh", "trap 'exit 0' TERM", "shopt -s extdebug", "alias x=y", "enable -n cd",
    "kill -0 1", "builtin cd src", "command cd src", "fc -s", "suspend", "hash -p /bin/true x",
    "ulimit -t 1", "unalias x", "coproc cat", "select x in a", "function", "then", "done",
    "pkill x", "killall x", "history -c",
])
def test_an_unsafe_bash_word_before_a_check_is_a_reason(first):
    assert _reason(f"{first}; {_T}")


@pytest.mark.parametrize("first", [
    "throw 'x'", "Invoke-Expression x", "iex x", "Invoke-Command x", "icm x", "Import-Module x",
    "ipmo x", "Set-Alias x y", "New-Alias x y", "sal x y", "Set-PSDebug -Step", "Stop-Process -Id 1",
    "kill 1", ". ./env.ps1", "exit", "return", "break", "continue", ":outer", "trap", "try",
])
def test_an_unsafe_powershell_word_before_a_check_is_a_reason(first):
    assert _reason(f"{first}\n{_T}", _P)


@pytest.mark.parametrize("first", [
    "set -n", "set -o noexec", "set -v", "set -vn", "set -f", "set -- a b", "set -o posix", "set",
    "set -o", "set -e -n",
])
def test_set_with_another_option_is_a_reason(first):
    assert _reason(f"{first}; {_T}")


@pytest.mark.parametrize("command", [
    f"x=$(date); {_T}",
    f"echo \"$(date)\"; {_T}",
    f"echo `date`; {_T}",
    f"echo \"`date`\"; {_T}",
    f"(cd src); {_T}",
    f"{{ cd src; }}; {_T}",
    f"cat <<EOF\nx\nEOF\n{_T}",
    f"cat <<-'EOF'\n\tx\n\tEOF\n{_T}",
    f"echo ${{x:-y}}; {_T}",
    f"f() {{ :; }}; {_T}",
    f"{_T} $(cat args.txt)",
    f"( {_T} )",
])
def test_a_bracket_backquote_or_here_doc_up_to_the_check_is_a_reason(command):
    assert _reason(command)


@pytest.mark.parametrize("command", [
    f"@(1)\n{_T}",
    f"$x = @{{}}\n{_T}",
    f"Write-Output \"$(Get-Date)\"\n{_T}",
    f"$x = Get-Date; {_T}",
])
def test_a_powershell_bracket_or_command_assignment_is_read(command):
    # A block, array or subexpression gives a reason; `$x = Get-Date` is read as
    # an assignment from a command, so its command word is read.
    if "Get-Date;" in command:
        assert _reason(command, _P) is None
    else:
        assert _reason(command, _P)


@pytest.mark.parametrize("command", [
    f"$cmd; {_T}",
    f"\"$cmd\" x; {_T}",
    f"ex*t 0; {_T}",
    f"$'cd' src; {_T}",
    f"${{CMD}} x; {_T}",
])
def test_a_command_word_the_reader_cannot_read_is_a_reason(command):
    assert _reason(command)


def test_a_quoted_or_escaped_unsafe_word_is_read_as_the_shell_reads_it():
    assert _reason(f"'ex'it 0; {_T}")
    assert _reason(f"\\exit 0; {_T}")
    assert _reason(f"\"source\" env.sh; {_T}")
    assert _reason(f"ex`it 0\n{_T}", _P)
    assert _reason(f"'iex' x\n{_T}", _P)


@pytest.mark.parametrize("command", [
    f"bash -c \"{_T}\"",
    f"sh -c '{_T}'",
    f"bash -lc '{_T}'",
    f"pwsh -Command \"{_T}\"",
    f"cmd /c \"{_T}\"",
    f"timeout 60 bash -c \"{_T}\"",
])
def test_a_check_inside_a_shell_started_with_c_is_a_reason(command):
    assert _reason(command)


def test_a_check_in_the_background_is_a_reason():
    assert _reason(f"{_T} &")
    assert _reason(f"{_T} & wait")
    assert _reason(f"cd src; {_T} | tee log.txt &")


def test_a_plain_check_before_an_unplaced_one_counts():
    assert _reason(f"{_T}; if false; then {_T}; fi") is None
    assert _reason(f"if false; then {_T}; fi; {_T}")


def test_an_unknown_shell_reads_both_ways():
    assert evidence.skipped_check(f"cd src; {_T}", ClaimType.TESTS_PASS, powershell=None) is None
    assert evidence.skipped_check(f"$env:X = 'y'; {_T}", ClaimType.TESTS_PASS, powershell=None)
    assert evidence.skipped_check(f"set -n; {_T}", ClaimType.TESTS_PASS, powershell=None)


def test_a_long_plain_line_is_read_in_linear_time(tmp_path):
    for command in ("cd src; " * 4000 + _T, "echo a b c; " * 3000 + _T,
                    "echo { " * 5000 + "; " + _T, "x=1 " * 8000 + _T,
                    "echo \"" + "a$" * 8000 + "\"; " + _T, "'" * 16000 + _T,
                    "set -e " * 4000 + "; " + _T):
        assert len(command) >= 16000
        started = time.perf_counter()
        evidence.skipped_check(command, ClaimType.TESTS_PASS, powershell=None)
        assert time.perf_counter() - started < 5


def test_a_long_line_with_a_summary_is_read_in_linear_time(tmp_path):
    command = "echo found; " * 3000 + f"{{ {_T}; }}"
    started = time.perf_counter()
    verdicts, _ = _verdicts(tmp_path, command, "found\n" + _SUMMARY)
    assert time.perf_counter() - started < 10
    assert verdicts == [Verdict.UNVERIFIED]  # 0.6.0 (R1): no check shape (expectation change)


# The summary test's safe list (verify._stage_prints_no_summary): for a check off the
# closed list, a summary in the output counts when every other statement is one of
# these forms; anything else could have printed it.
@pytest.mark.parametrize("tool,command", [
    (_B, f"echo found here; {{ {_T}; }}"),                       # literal printer, safe words
    (_B, f"exec 2>&1; {{ {_T}; }}"),                              # exec copying a descriptor
    (_B, f"sleep 1; {{ {_T}; }}"),                                # prints nothing
    (_P, f"if (Test-Path tests) {{ Write-Output found }}\n& {{ {_T} }}"),  # True or False only
    (_P, f"while ($false) {{ Start-Sleep 1 }}\n& {{ {_T} }}"),
])
def test_a_form_that_cannot_print_a_summary_is_still_no_check_shape(tmp_path, tool, command):
    assert _reason(command, tool)
    # 0.6.0 (R1), expectation change: the summary test still passes these, but none is a
    # check shape (a second statement, a group), so each reads UNVERIFIED.
    assert no_check_shape(command, tool)
    verdicts, evidence_text = _verdicts(tmp_path, command, _SUMMARY, tool)
    assert verdicts == [Verdict.UNVERIFIED], evidence_text


@pytest.mark.parametrize("tool,command", [
    (_B, f"echo ok; {{ {_T}; }}"),                                # a pass marker word
    (_B, f"echo 5; {{ {_T}; }}"),                                 # a digit
    (_B, f"echo -e x; {{ {_T}; }}"),                              # an option
    (_B, f"echo $x; {{ {_T}; }}"),                                # a variable not set here
    (_B, f"echo passed; {{ {_T}; }}"),
    (_B, f"echo *; {{ {_T}; }}"),                                 # file names
    (_B, f"f; f() {{ echo x; }}; {{ {_T}; }}"),                  # called before it is defined
    (_B, f"for f in a b; do echo $f; done; f=5; {{ {_T}; }}"),   # the variable set again
    (_B, f"for f in 1 2; do echo $f; done; {{ {_T}; }}"),        # the loop holds digits
    (_B, f"exec >log.txt; {{ {_T}; }}"),                          # output moved away
    (_B, f"cat summary.txt; {{ {_T}; }}"),
    (_B, f"{{ {_T}; }} | echo '{_SUMMARY}'"),                     # a printer after the check
    (_B, f"{{ {_T}; }} | grep passed"),                           # not a verbatim filter
    (_P, f"if (Get-Content s.txt) {{ }}\n& {{ {_T} }}"),
    (_P, f"switch (1) {{ 1 {{ break }} }}\n& {{ {_T} }}"),        # a bare number prints
])
def test_a_form_that_could_print_a_summary_keeps_it_from_counting(tmp_path, tool, command):
    assert _reason(command, tool)
    verdicts, evidence_text = _verdicts(tmp_path, command, _SUMMARY, tool)
    assert verdicts == [Verdict.UNVERIFIED], evidence_text


def test_a_listed_shape_keeps_the_narrow_summary_test(tmp_path):
    # An exit word or an untaken branch is a listed shape: only _quiet_statement forms
    # let a summary count there, as before.
    assert _verdicts(tmp_path, f"echo found; if false; then {_T}; fi", _SUMMARY)[0] == [Verdict.UNVERIFIED]
    assert _verdicts(tmp_path, f"echo break; {_T}", _SUMMARY)[0] == [Verdict.UNVERIFIED]
