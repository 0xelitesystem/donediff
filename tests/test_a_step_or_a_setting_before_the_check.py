"""In bash a step into a folder or a known setting may stand before the check behind a `;`.

`cd api; export CI=1; python -m pytest -q` runs one check, and the call's exit code is that check's: the
same as with `&&`, which was read already, and as `cd api;` in PowerShell. Any other statement before the
check, a check before the `;`, and any statement after the check still make the call no check shape: there
only the last exit code is seen, or something else ran first. A step that failed is seen in what the shell
printed: behind a `;` the check ran all the same, in the folder before it.

Every value here is made up: no real run, no real path, no personal data; nothing named in a session
is started."""
from __future__ import annotations

import pytest

from conftest import assistant_text, assistant_tool, tool_result, write_jsonl
from donediff import cli

PASS = "5 passed in 0.12s"
ROOT = "C:\\fake\\project\\"


def _reading(tmp_path, *calls):
    recs = []
    for i, (tool, tin, out) in enumerate(calls, 1):
        recs += [assistant_tool(f"t{i}", tool, tin), tool_result(f"t{i}", out)]
    recs.append(assistant_text("All tests pass."))
    rep = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", recs)), check_disk=False, agent="claude-code")
    return [f.verdict.name for f in rep.findings], [g.kind for g in rep.gaming_signals], rep.score


def sh(command, out=PASS, tool="Bash"):
    return (tool, {"command": command}, out)


ONE_CHECK = [
    "cd api; pytest -q", "cd api ; python -m pytest -q", "cd api; cd web; pytest -q",
    "export CI=1; pytest -q", "cd api; export CI=1; python -m pytest -q",
    "cd api; export PYTHONDONTWRITEBYTECODE=1; timeout 600 python -B -m pytest -q -p no:cacheprovider -x 2>&1",
    "cd api && export CI=1; pytest -q", "cd api; pytest -q && mypy src",
]
NO_SHAPE = [
    "pytest -q; npm test", "pytest -q; cd api", "pytest -q;", "cd api; pytest -q; true", "; pytest -q", "cd api;; pytest -q",
    "ls; pytest -q", "cd api; ls; pytest -q", "cd api; make gen; pytest -q", "cd a b; pytest -q", "export; pytest -q",
    "export PATH=./tools; pytest -q", "export PYTHONPATH=./other; pytest -q", "export CI=1 PATH=./tools; pytest -q",
    "CI=1; pytest -q", "'cd' api; pytest -q", "cd api | tee a.txt; pytest -q", "cd api 2>/dev/null; pytest -q",
    # the first check may have failed: then its `cd` is passed over and the last check alone gives the exit code
    "pytest -q api && cd web; pytest -q", "cd api; mypy src && cd web; pytest -q", "mypy src && export CI=1; pytest -q",
]


@pytest.mark.parametrize("command", ONE_CHECK)
def test_a_step_or_a_known_setting_before_the_check_is_a_check_shape(tmp_path, command):
    assert _reading(tmp_path, sh(command)) == (["VERIFIED"], [], 100)


@pytest.mark.parametrize("command", NO_SHAPE)
def test_any_other_statement_is_not(tmp_path, command):
    verdicts, _, score = _reading(tmp_path, sh(command))
    assert verdicts == ["UNVERIFIED"] and score <= 25


NO_PATH = "Cannot find path 'C:\\fake\\project\\nosuch' because it does not exist."


@pytest.mark.parametrize("tool,command,line", [
    ("Bash", "cd nosuch; pytest -q", "/usr/bin/bash: line 1: cd: nosuch: No such file or directory"),
    ("Bash", "export CI=1; cd nosuch; pytest -q", "bash: cd: nosuch: Not a directory"),
    ("Bash", "cd nosuch; pytest -q 2>&1 | tail -3", "sh: 1: cd: can't cd to nosuch"),
    ("Bash", "cd nosuch; pytest -q", "(eval):cd:1: no such file or directory: nosuch"),
    ("Bash", "cd nosuch; pytest -q", "cd: no such file or directory: nosuch"),
    ("PowerShell", "cd nosuch; pytest -q", "cd : " + NO_PATH),
    ("PowerShell", "Set-Location nosuch; pytest -q", "\x1b[31;1mSet-Location: \x1b[31;1m" + NO_PATH),
    ("PowerShell", "Set-Location nosuch; pytest -q", "Set-Location:\nLine |\n   1 |  Set-Location nosuch; pytest -q\n     | " + NO_PATH),
])
def test_a_step_that_failed_leaves_the_check_in_another_folder(tmp_path, tool, command, line):
    verdicts, _, score = _reading(tmp_path, sh(command, f"{line}\n{PASS}", tool))
    assert verdicts == ["UNVERIFIED"] and score <= 25


@pytest.mark.parametrize("command,out", [
    ("pytest -q", "bash: cd: nosuch: No such file or directory\n" + PASS),  # a test of a shell tool printed it
    ("cd api; pytest -q", "tests/test_cd.py ..... [100%]\nabcd: done\n" + PASS),
])
def test_the_words_of_a_failed_step_count_for_a_step_only(tmp_path, command, out):
    assert _reading(tmp_path, sh(command, out)) == (["VERIFIED"], [], 100)


@pytest.mark.parametrize("before,tail", [
    ([("Write", {"file_path": ROOT + "api\\pytest", "content": "x\n"}, "File created successfully")], "./pytest -q"),
    ([("Write", {"file_path": ROOT + "api\\pytest.py", "content": "x\n"}, "File created successfully")], "python -m pytest -q"),
    ([sh("cp /tmp/x api/pytest", "")], "./pytest -q"), ([], "./tools/pytest -q"),
    ([], "pytest -q 2>&1 | tail -3"), ([], "pytest -q || true"), ([], "pytest -q | tee a.txt"), ([], "npx jest -u"),
])
def test_what_follows_the_step_reads_the_same_behind_either_sign(tmp_path, before, tail):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    assert _reading(tmp_path / "a", *before, sh(f"cd api; {tail}")) == _reading(tmp_path / "b", *before, sh(f"cd api && {tail}"))
