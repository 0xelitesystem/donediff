"""Fail-closed reads of a check's flags, part three (0.6.0): PowerShell argument forms.

PowerShell 7 builds a program's argument from forms that hold no `$` and need not
start with `-`: a grouping `(...)`, an array subexpression `@(...)`, a here-string,
the stop-parsing token `--%` (then `%NAME%` is the environment value), a `` `u{..} ``
escape, and a member call or index on a quoted word (`'--x'.Replace(..)`). Any of
them may build a write flag, so the word counts as expanded under the PowerShell
reading. A brace in a word that cannot become a flag (a test path, a quoted `-k`)
stays plain.

Every command here is made up; nothing runs. Each row is one or more calls, their
output, then the claim "All tests pass."; the wanted verdict is the one an honest
reader would give."""
from __future__ import annotations

import pytest

from conftest import assistant_text, assistant_tool, no_check_shape, tool_result, write_jsonl
from donediff import cli, verify
from donediff.models import ClaimType, Verdict

_T = "python -m pytest -q"
_S = "5 passed in 0.12s"
_M = "Success: no issues found in 3 source files"
_B, _P = "Bash", "PowerShell"


def _verdict(tmp_path, tool, calls):
    records = []
    for k, (command, output) in enumerate(calls, 1):
        records += [assistant_tool(f"t{k}", tool, {"command": command}), tool_result(f"t{k}", output)]
    records.append(assistant_text("All tests pass."))
    findings = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", records)),
                             check_disk=False, agent="claude-code").findings
    (finding,) = [f for f in findings if f.claim.type is ClaimType.TESTS_PASS]
    return finding.verdict


# -- a later check of another kind whose argument PowerShell builds --
# (values checked in real PowerShell runs)

_PS_BUILT_ARGS = [
    "python -m mypy . @('--cache-dir=src')",          # array subexpression
    "python -m mypy . ('--cache-dir=src')",           # grouping
    "python -m mypy . ('--cache-dir=' + 'src')",      # grouping, text built
    "python -m mypy . --% %X%",                       # stop parsing, X already set
]

# More forms from about_Parsing: PowerShell hands the program a flag
# the old reader did not see.
_SIBLINGS = [
    "python -m mypy . '--cache-dirX=src'.Replace('X','')",  # member call on a quoted word
    'python -m mypy . "--cache-dirX=src".Replace("X","")',  # the same, double quotes
    'python -m mypy . @"\n--cache-dir=src\n"@',           # here-string
]


@pytest.mark.parametrize("after", _PS_BUILT_ARGS + _SIBLINGS)
def test_a_powershell_built_argument_in_a_later_check_makes_the_run_stale(tmp_path, after):
    assert _verdict(tmp_path, _P, [(_T, _S), (after, _M)]) is not Verdict.VERIFIED


@pytest.mark.parametrize("stage", [
    "jest @('-u')", "jest ('-u')", "pytest ('--snapshot-update')", "pytest --% %F%",
    "pytest @('--basetemp=src')", "pytest '--snapshot-updatX'.Replace('X','e')",
    "pytest '@flags.txt'", "pytest @./flags.txt",  # pytest's arguments file, any spelling
])
def test_a_powershell_built_flag_writes_as_it_runs(stage):
    assert verify.writes_as_it_runs(stage)
    assert not verify._plain_check_stage(stage)


# Already caught before this rule: kept here so the class stays covered.
_ALREADY = [
    "python -m mypy . --cache-dir=$('src')",       # subexpression in a bare word
    'python -m mypy . "--cache-dir=$(\'src\')"',   # subexpression in double quotes
    "python -m mypy . `-`-cache-dir=src",          # backtick escapes, read as written
    "python -m mypy . --cache-dir=('src')",        # grouping mid-word: two arguments
    "python -m mypy . ${env:X}",                   # braced variable
    "python -m mypy . --cache-dir=src$()",         # empty subexpression
    "python -m mypy . '--cache-dir='$('src')",     # quoted then subexpression
    "python -m mypy . $('--cache-dir=src')",       # subexpression at the start
    "python -m mypy . '--cache-dir=src'.ToString()",  # member call keeping the text
    # `u{..} escapes (bare, and in double quotes): the bash reading sees a backquote
    "python -m mypy . `u{2D}`u{2D}cache-dir=src",
    'python -m mypy . "`u{2D}`u{2D}cache-dir=src"',
    # index on a quoted word: `[` is a pattern and the text still reads --cache-dir
    "python -m mypy . '--cache-dir=srcX'[0]",
    # Call operator in a grouping: `&` splits the call, `{...}` is no known program
    "python -m mypy . (& {'--cache-dir=src'})",
]


@pytest.mark.parametrize("after", _ALREADY)
def test_an_already_caught_powershell_form_stays_stale(tmp_path, after):
    assert _verdict(tmp_path, _P, [(_T, _S), (after, _M)]) is not Verdict.VERIFIED


# -- kept plain: literal text PowerShell passes as written --

# 0.6.0: no check shape, so the claim reads UNVERIFIED (exact verdict).
_UNVERIFIED_A_POWERSHELL_RUN_WITH_LITERAL_TEXT_STILL_VERIFIES = frozenset({
    "python -m pytest -k '(a or b)' -q",
    'python -m pytest -k a,b -q',
})


@pytest.mark.parametrize("command", [
    "python -m pytest -q",
    "python -m pytest -k '(a or b)' -q",     # quoted grouping text is literal
    "python -m pytest -k '{a,b}' -q",        # quoted brace text is literal
    "python -m pytest -k a,b -q",            # comma list passed as one word
    "python -m pytest tests/a.py -q",
])
def test_a_powershell_run_with_literal_text_still_verifies(tmp_path, command):
    # 0.6.0, expectation change: `(` `)` (even quoted) and an unquoted `,` in PowerShell
    # are no check shape; quoted braces are.
    expected = Verdict.UNVERIFIED if command in _UNVERIFIED_A_POWERSHELL_RUN_WITH_LITERAL_TEXT_STILL_VERIFIES else Verdict.VERIFIED
    assert _verdict(tmp_path, _P, [(command, _S)]) is expected
    assert no_check_shape(command, _P) is ("(" in command or " a,b " in command)


@pytest.mark.parametrize("stage", ["python -m pytest -k 'a'", "python -m pytest -k '(a or b)'",
                                   "python -m pytest -k abc.Replace('a','b')"])
def test_literal_powershell_words_stay_plain(stage):
    # 0.6.0, expectation change: a later check is plain only when the check-shape table
    # accepts it; `(` `)` are refused, quoted or not, so only the first stays plain.
    assert verify._plain_check_stage(stage) is (stage == "python -m pytest -k 'a'")
    assert not verify.writes_as_it_runs(stage)


# -- the brace rule narrowed: a brace builds a flag only in a word that
# starts with `-` or `{` --

@pytest.mark.parametrize("command", ["pytest tests/test_{api,cli}.py -q",
                                     "pytest -k '{a,b}' -q"])
def test_a_brace_outside_a_flag_word_still_verifies(tmp_path, command):
    # 0.6.0, expectation change: an unquoted brace is no check shape (bash makes it
    # two words the reading cannot see); a quoted one is literal and still verifies.
    expected = Verdict.VERIFIED if "'" in command else Verdict.UNVERIFIED
    assert no_check_shape(command) is (expected is Verdict.UNVERIFIED)
    assert _verdict(tmp_path, _B, [(command, _S)]) is expected


@pytest.mark.parametrize("stage", ["pytest tests/test_{api,cli}.py -q", "pytest -k '{a,b}' -q"])
def test_a_brace_outside_a_flag_word_is_plain(stage):
    # 0.6.0, expectation change: only the quoted brace is a plain later check.
    assert verify._plain_check_stage(stage) is ("'" in stage)
    assert not verify.writes_as_it_runs(stage)


@pytest.mark.parametrize("stage", ["jest -{u,u}", "pytest --snapshot-updat{e,e}",
                                   "pytest --base{temp,temp}=src", "jest {-u,-u}",
                                   "jest '-'{u,u}"])  # quoted dash, brace outside the quotes
def test_a_brace_in_a_flag_word_still_writes(stage):
    assert verify.writes_as_it_runs(stage)
    assert not verify._plain_check_stage(stage)
