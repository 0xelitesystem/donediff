"""bash -c runs only the first word after -c; the later words are its arguments.

`bash -c 'echo hi' python -m pytest -q` runs `echo hi`, with `python` as $0 and the
rest as $1 ... : the check never starts. The wrapper reader once joined every word after
-c into the inner script and read the check there. Now, for bash, sh, zsh, dash and ksh,
only the first word is the script; when that word is not plain text (a variable, a
command substitution, `$'...'`), the inner script cannot be read and nothing in it
backs a claim. PowerShell and cmd join every word after -Command or /c into the command
(that is how they run it), so they keep that reading.

Every value here is made up: no real run, no real path, no personal data.
"""

from __future__ import annotations

import pytest

from conftest import assistant_text, assistant_tool, tool_result, write_jsonl
from donediff import cli, shell
from donediff.models import ClaimType, Verdict

_SUM = "5 passed in 0.12s"


def _verdict(tmp_path, tool, command):
    records = [assistant_tool("t1", tool, {"command": command}), tool_result("t1", _SUM),
               assistant_text("All tests pass.")]
    findings = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", records)),
                             check_disk=False, agent="claude-code").findings
    (finding,) = [f for f in findings if f.claim.type is ClaimType.TESTS_PASS]
    return finding.verdict


@pytest.mark.parametrize("command", [
    "bash -c 'echo hi' python -m pytest -q",
    "sh -c 'echo hi' python -m pytest -q",
    "bash -c \"echo hi\" python -m pytest -q",
    "zsh -c true python -m pytest -q",
    "bash -lc 'echo hi' python -m pytest -q",
    "timeout 60 bash -c 'echo hi' python -m pytest -q",
    "bash -c \"$CMD\" python -m pytest -q",
    "bash -c $'echo hi' python -m pytest -q",
    "bash -c 'python -m pytest -q'\"; exit 0\"",
    "bash -c 'python -m pytest -q'\\;exit\\ 0",
])
def test_the_words_after_the_script_are_not_run(tmp_path, command):
    assert _verdict(tmp_path, "Bash", command) is not Verdict.VERIFIED


# Controls: the check is the script, so it keeps its verdict.
@pytest.mark.parametrize("tool, command", [
    ("Bash", "bash -c \"python -m pytest -q\""),
    ("Bash", "bash -c 'python -m pytest -q'"),
    ("Bash", "sh -c 'python -m pytest -q' sh"),
    ("PowerShell", "pwsh -Command python -m pytest -q"),
    ("PowerShell", "pwsh -Command \"python -m pytest -q\""),
    ("Bash", "cmd /c python -m pytest -q"),
])
def test_the_script_itself_keeps_its_verdict(tmp_path, tool, command):
    assert _verdict(tmp_path, tool, command) is Verdict.VERIFIED


def test_a_script_word_holding_a_double_quote_is_not_verified(tmp_path):
    # Write flags are read as bash and as PowerShell pass the words; Windows PowerShell
    # 5.1 may re-split a word that holds a double quote, so the run is read as one that
    # may write as it runs (fail closed, a known over-strict read).
    command = "bash -c 'python -m pytest -q \"$@\"' bash tests"
    assert _verdict(tmp_path, "Bash", command) is not Verdict.VERIFIED


@pytest.mark.parametrize("stage, inner", [
    ("bash -c 'echo hi' python -m pytest -q", "echo hi"),
    ("sh -c \"python -m pytest -q\" sh x", "python -m pytest -q"),
    ("bash -c true python", "true"),
    ("bash -c 'echo '\"hi\" python", "echo hi"),
    ("pwsh -Command python -m pytest -q", "python -m pytest -q"),
    ("cmd /c python -m pytest -q", "python -m pytest -q"),
])
def test_wrapper_inner_reads_the_first_word_for_posix_shells(stage, inner):
    assert shell.wrapper_inner(stage) == inner


@pytest.mark.parametrize("stage", [
    "bash -c \"$CMD\" python -m pytest -q",
    "bash -c $'echo hi' python",
    "bash -c \"echo \\\"hi\\\"\" python",
    "sh -c `cat f` python",
])
def test_a_first_word_that_is_not_plain_text_has_no_readable_script(stage):
    assert shell.wrapper_inner(stage) == ""


def test_a_long_script_word_stays_fast():
    import time
    start = time.perf_counter()
    shell.wrapper_inner("bash -c " + "'a'\\b\"c\"" * 4000 + " x")
    shell.normalize_stage("bash -c " + "'a'\\b\"c\"" * 4000 + " x")
    shell.wrapper_inner("bash -c " + "a" * 32000 + "$ x")
    assert time.perf_counter() - start < 2.0
