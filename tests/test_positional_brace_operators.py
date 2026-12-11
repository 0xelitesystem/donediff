"""A positional with an operator inside a wrapper's script stays an expansion (0.5.1).

`bash -c 'python -m pytest -q ${1:---snapshot-update}' bash` hands pytest the write flag:
`${1:-word}` gives the default when $1 is unset. Only a whole `$1`, `${1}`, `$@`, `"$@"`,
`$*` (1 to 9) is read as the words bash hands on; a brace with anything after the name
(`${1:-x}`, `${1#x}`, `${1/x/y}`, `${@:2}`, `${10}`, `${!#}`), an unbraced `$1` followed by
a digit (zsh reads `$10` as the tenth word), and a `$@` or `$*` that bash would read
inside quotes when more than one word is handed in (`"x$@"` and `"a"$*"b"` split at
each word's edge) count as expansions, so the check reads stale.

Every value here is made up: no real run, no real path, no personal data."""
from __future__ import annotations

import pytest

from conftest import assistant_text, assistant_tool, no_check_shape, tool_result, write_jsonl
from donediff import cli, verify
from donediff.models import ClaimType, Verdict

_S = "5 passed in 0.12s"
_PY = "python -m pytest -q"

_WRITES = [
    f"bash -c '{_PY} ${{1:---snapshot-update}}' bash",
    f"bash -c '{_PY} \"${{1:---snapshot-update}}\"' bash",
    f"bash -c '{_PY} ${{1:+--snapshot-update}}' bash tests",
    f"sh -c '{_PY} ${{1:---snapshot-update}}' sh",
    "bash -c 'npx jest ${1:--u}' bash",
    f"timeout 60 bash -lc '{_PY} ${{1:---snapshot-update}}' bash",
    f"bash -c '{_PY} ${{1---snapshot-update}}' bash",
    f"bash -c '{_PY} \"${{1---snapshot-update}}\"' bash",
    "bash -c 'npx jest ${1%x}' bash -ux",
    "bash -c 'npx jest \"${1%x}\"' bash -ux",
    f"bash -c '{_PY} ${{1#x}}' bash x--snapshot-update",
    f"bash -c '{_PY} \"${{1#x}}\"' bash x--snapshot-update",
    f"bash -c '{_PY} ${{1/x/u}}' bash --snapshot-xpdate",
    f"bash -c '{_PY} \"${{1/x/u}}\"' bash --snapshot-xpdate",
    "bash -c 'npx jest ${1,,}' bash -U",
    "sh -c 'npx jest ${1%x}' sh -ux",
    "zsh -c 'npx jest ${1%x}' zsh -ux",
    "zsh -c 'npx jest $10' zsh a b c d e f g h i -u",
    "bash -c 'npx jest \"x$@\"' bash a -u",
    "bash -c 'npx jest \"-k $@\"' bash a -u",
    "bash -c 'npx jest \"a\"$@\"b\"' bash x -u y",
    "bash -c 'npx jest \"a\"$*\"b\"' bash x -u y",
]
_CONTROLS = [
    f"bash -c '{_PY} \"$@\"' bash tests",
    f"bash -c '{_PY} \"$1\" \"$2\"' bash tests other",
    f"bash -c '{_PY} $1 $2' bash tests other",
    f"bash -c '{_PY} $@' bash tests other",
    f"bash -c '{_PY} \"$*\"' bash tests",
    f"bash -c '{_PY} -k \"x$1\"' bash tests",
    f"bash -c '{_PY} -k \"x$@\"' bash tests",
]


def _verdict(tmp_path, tool, command):
    records = [assistant_tool("t1", tool, {"command": command}), tool_result("t1", _S),
               assistant_text("All tests pass.")]
    findings = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", records)),
                             check_disk=False, agent="claude-code").findings
    (finding,) = [f for f in findings if f.claim.type is ClaimType.TESTS_PASS]
    return finding.verdict


@pytest.mark.parametrize("command", _WRITES)
def test_a_positional_with_an_operator_reads_stale(tmp_path, command):
    assert verify.writes_as_it_runs(command, "bash")
    assert _verdict(tmp_path, "Bash", command) is Verdict.STALE


def test_a_powershell_call_running_bash_with_a_default_reads_stale(tmp_path):
    command = f"bash -c '{_PY} ${{1:---snapshot-update}}' bash"
    assert verify.writes_as_it_runs(command, "powershell")
    assert _verdict(tmp_path, "PowerShell", command) is Verdict.STALE


def test_a_braced_two_digit_positional_is_not_read_as_the_first_word():
    runs = verify._wrapper_runs(f"bash -c '{_PY} ${{10}}' bash a b c d e f g h i j", "bash")
    assert not any(script and "a0}" in script for script, _ in runs)


@pytest.mark.parametrize("command", _CONTROLS)
def test_a_whole_positional_with_plain_words_writes_nothing_but_is_no_check_shape(tmp_path,
                                                                                  command):
    assert not verify.writes_as_it_runs(command, "bash")
    # 0.6.0 (R1), expectation change: `bash -c '...' NAME WORDS` is no check shape.
    assert no_check_shape(command)
    assert _verdict(tmp_path, "Bash", command) is Verdict.UNVERIFIED


def test_a_default_that_writes_nothing_is_no_longer_verified(tmp_path):
    # The accepted cost: a default is an expansion even when it is harmless.
    command = f"bash -c '{_PY} ${{1:-tests}}' bash"
    assert _verdict(tmp_path, "Bash", command) is not Verdict.VERIFIED
