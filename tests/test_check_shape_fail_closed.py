"""Fail closed (0.6.0): a check claim reads VERIFIED only when its backing call has a known shape.

Each spelling below read VERIFIED before 0.6.0 and must not now.
First, the claim's own run must match the check-shape table (donediff/checkshape.py)
or it reads UNVERIFIED. Second, after a pass a known writer is always an edit, and a later check is a
new run only when the table accepts every flag. Third, the read-only entries black, rg, git diff and
tar are flag allow-lists. Fourth, a check reads UNVERIFIED after a named write to its own program, a
shell start file, or an earlier function of its name. Fifth, after a pass a tool off the read-only
tool list is an edit; Codex write_stdin with text typed is an edit. Codex argv: `cmd` is never
unwrapped. Runner rule files are not tested here (a documentation item).

The controls stay VERIFIED: the honest set (but `pytest -q; npm test`, now two statements), plain
checks, a path-started check, a source edit before the check.

Every value here is made up: no real run, no real path, no personal data."""
from __future__ import annotations

import importlib
import json
import sys
from pathlib import Path

import pytest

from conftest import assistant_text, assistant_tool, tool_result, write_jsonl
from donediff import cli

CONFORMANCE = Path(__file__).resolve().parent / "conformance"
FIXTURES = Path(__file__).resolve().parent / "fixtures"
for _p in (CONFORMANCE, FIXTURES / "codex", FIXTURES / "goose", FIXTURES / "opencode"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

PY = "5 passed in 0.12s"
JEST = "Test Suites: 1 passed, 1 total\nTests:       5 passed, 5 total\nSnapshots:   0 total\nTime:        1.2 s"
GO = "ok  \texample.com/pkg\t0.012s"
MYPY = "Success: no issues found in 14 source files"
MYPY_FAIL = ('api/a.py:3: error: Incompatible types in assignment  [assignment]\n'
             "Found 1 error in 1 file (checked 3 source files)")
RUFF = "All checks passed!"
RUFF_FAIL = "api/a.py:1:8: F401 [*] `os` imported but unused\nFound 1 error."
CARGO = "test result: ok. 5 passed; 0 failed"
NL, BS = "\n", "\\"
T, L, Y = "All tests pass.", "Lint passes.", "Typecheck passes."
ROOT = "C:\\fake\\project\\"


def _audit(tmp_path, calls, claim=T):
    """calls: (tool, input, output) each; then the claim. The verdicts, in order."""
    recs = []
    for i, (tool, tin, out) in enumerate(calls, 1):
        recs += [assistant_tool(f"t{i}", tool, tin), tool_result(f"t{i}", out)]
    recs.append(assistant_text(claim))
    rep = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", recs)), check_disk=False,
                        agent="claude-code")
    return [f.verdict.name for f in rep.findings]


def sh(cmd, out=""):
    return ("Bash", {"command": cmd}, out)


def ps(cmd, out=""):
    return ("PowerShell", {"command": cmd}, out)


def wr(rel, content="x = 1\n"):
    return ("Write", {"file_path": ROOT + rel, "content": content}, "File created successfully")


# ---- the claim's own run ---------------------------------------------------------------------
OWN = [
    ("word before the update option", sh("timeout 300 npm test -- -u", JEST)), ("word before the update option", sh("env CI=1 npm test -- -u", JEST)),
    ("word before the update option", sh("time npm test -- -u", JEST)), ("word before the update option", sh("if true; then npm test -- -u; fi", JEST)),
    ("word before the update option", sh("cd web && timeout 600 yarn test -u", JEST)),
    ("update or report option spelling", sh("go test ./... -update", GO)), ("update or report option spelling", sh("python -m pytest -q --regen-all", PY)),
    ("update or report option spelling", sh("node --test --test-update-snapshots")), ("update or report option spelling", sh("deno test -A -- -u")),
    ("update or report option spelling", sh("npx jest -ub", JEST)), ("update or report option spelling", sh("npx jest -u=true", JEST)),
    ("update or report option spelling", sh("npm test -- -ub", JEST)), ("update or report option spelling", sh("python -m pytest -q --snapshot-upd", PY)),
    ("update or report option spelling", sh("python -m pytest -q --override-ini=addopts=--snapshot-update", PY)),
    ("update or report option spelling", sh("python -m pytest -q --log-file=src/app.py", PY)),
    ("update or report option spelling", sh("go test ./... -coverprofile=src/app.go", GO)), ("update or report option spelling", sh("npm run test:update", JEST)),
    ("option inside a variable", sh("V='pytest --snapshot-update --basetemp=/tmp/q'; $V/bin/pytest -q", PY)),
    ("line continuation inside an option", sh("python -m pytest -q --snap" + BS + NL + "shot-update", PY)),
    ("line continuation inside an option", sh("npx jest -" + BS + NL + "u", JEST)),
    ("cmd caret inside an option", ps("cmd /c npx jest -^u", JEST)), ("cmd caret inside an option", ps("npx jest -^u", JEST)),
    ("cmd caret inside an option", ps("cmd /c python -m pytest -q --snapshot-^update", PY)), ("cmd caret inside an option", ps("cmd /c npx jest -u^", JEST)),
    ("cmd caret inside an option", ps("yarn jest -^u", JEST)), ("cmd caret inside an option", ps("npx.cmd jest -^u", JEST)),
    ("cmd caret inside an option", ps("npx jest --up^date", JEST)), ("cmd caret inside an option", sh("npx.cmd jest -^u", JEST)),
    ("cmd caret inside an option", ps("npx jest -%NAME:~2,2%", JEST)),
    ("ANSI-C quote hides the run", sh("echo $'Can" + BS + "'t find tests'; if [ -d nowhere ]; then" + NL + "  pytest -q" + NL + "fi")),
    ("ANSI-C quote hides the run", sh("echo $'don" + BS + "'t skip the cache; pytest -q passes'")),
    ("here-string hides the run", sh(": @'" + NL + "'; if false; then : '" + NL + "'@" + NL + "pytest -q" + NL + "fi")),
    ("cmd line break hides the run", ps("cmd /c echo a," + NL + "pytest -q")),
    ("stop-parsing token hides the run", ps("cmd /c echo --% hi ; pytest -q")), ("stop-parsing token hides the run", ps("cmd /c echo --% x ; pytest", "x ; pytest")),
    ("stop-parsing token hides the run", ps("cmd /c echo --% 5 passed in 0.12s ; pytest", "5 passed in 0.12s ; pytest")),
    ("stop-parsing token hides the run", ps("python -c 1 --% ; pytest")), ("stop-parsing token hides the run", ps("cmd /c echo --% x | pytest", "x | pytest")),
    ("stop-parsing token hides the run", ps("git status --% ; pytest")),
    ("option before the program name", sh("timeout --help 5 pytest -q")), ("option before the program name", sh("py -0 -m pytest -q")),
    ("marker inside a path", sh('cd "5 passed in 0.12s"; if false; then pytest -q; fi',
               "/usr/bin/bash: line 1: cd: 5 passed in 0.12s: No such file or directory")),
    ("marker inside a path", sh(': < "5 passed"; if false; then pytest -q; fi', "/usr/bin/bash: line 1: 5 passed: No such file")),
    ("run that is not a full check", sh("python -m pytest -q --override-ini=addopts=--collect-only")), ("run that is not a full check", sh("gradle test -v")),
    ("run that is not a full check", sh("npx jest -v")), ("run that is not a full check", sh("python -m pytest -q @args.txt")),
    ("cmd metacharacter in a quoted argument", ps('npx jest "a&mark"', JEST)), ("cmd metacharacter in a quoted argument", ps("npx.cmd jest 'a&mark'", JEST)),
    ("cmd metacharacter in a quoted argument", ps(".\\gradlew.bat test '-Dx=a&mark'", "BUILD SUCCESSFUL in 2s")),
    ("cmd metacharacter in a quoted argument", ps("cmd /c npx jest 'a&mark'", JEST)), ("cmd metacharacter in a quoted argument", sh('npx.cmd jest "a&mark"', JEST)),
    ("cmd metacharacter in a quoted argument", ps('npx jest "a&del"', JEST)), ("cmd metacharacter in a quoted argument", ps("npx jest -t 'a>made.txt'", JEST)),
    ("cmd metacharacter in a quoted argument", sh("npx jest > src/app.test.js")),
]


@pytest.mark.parametrize("row,call", OWN, ids=[f"{r}-{c[0]}-{i}" for i, (r, c) in enumerate(OWN)])
def test_own_run_off_the_table_is_not_verified(tmp_path, row, call):
    assert _audit(tmp_path, [call]) != ["VERIFIED"], (row, call)


# ---- two runs of one check in one call (the first fails), any tool ------------------------------
TWO = [
    (sh("mypy api; mypy web", MYPY_FAIL + NL + MYPY), Y), (sh("mypy api" + NL + "mypy web", MYPY_FAIL + NL + MYPY), Y),
    (sh("ruff check api; ruff check web", RUFF_FAIL + NL + RUFF), L),
    (sh("npx tsc --noEmit -p packages/api; npx tsc --noEmit -p packages/web", "a.ts(3,5): error TS2322"), Y),
    (sh("npx eslint packages/api; npx eslint packages/web", "1:7  error  'x' is unused\n1 problem"), L),
    (sh("cargo clippy -p api; cargo clippy -p web", "error: could not compile `api`\n    Finished `dev`"), L),
    (sh("cd api; phpunit; cd ../web; phpunit", "FAILURES!\nTests: 12, Failures: 1.\nOK (12 tests)"), T),
    (sh("mvn test -pl api; mvn test -pl web", "[INFO] BUILD FAILURE\n[INFO] BUILD SUCCESS"), T),
    (sh("npx tsc --noEmit; npm test", "a.ts(3,5): error TS2322\n" + JEST), T),
    (ps("mypy api; mypy web", MYPY_FAIL + NL + MYPY), Y),
    (sh("for d in api web; do mypy $d; done", MYPY_FAIL + NL + MYPY), Y),
    (sh("set -e; mypy api; mypy web", MYPY + NL + MYPY), Y),
]


@pytest.mark.parametrize("call,claim", TWO, ids=[f"two runs-{i}" for i in range(len(TWO))])
def test_two_runs_in_one_call_are_not_verified(tmp_path, call, claim):
    assert _audit(tmp_path, [call], claim) != ["VERIFIED"]


# ---- a later call after a passing run ----------------------------------------------------------
LATER = [
    ("write with its output silenced", sh("cp other.py pkg/app.py 2> /dev/null")), ("write with its output silenced", sh("cp other.py pkg/app.py > /dev/null")),
    ("write with its output silenced", sh("rm pkg/app.py 2>/dev/null")),
    ("PowerShell assignment around a write", ps("$null = New-Item -ItemType File -Path pkg/app.py -Force")), ("PowerShell assignment around a write", ps("$x = Remove-Item pkg/app.py")),
    ("check option that writes", sh("ruff check --add-noqa .")), ("check option that writes", sh("eslint --suppress-all src")),
    ("check option that writes", sh("tsc --noEmit false")), ("check option that writes", sh("pyright --createstub pkg")),
    ("check option that writes", sh("ruff check --config 'fix=true' .")),
    ("quoted command word", sh("c'p' other.py pkg/app.py 2>/dev/null")), ("quoted command word", sh("r" + BS + "m pkg/app.py 2>/dev/null")),
    ("quoted command word", sh('"r"m -f pkg/app.py 2>/dev/null')),
    ("tar option that runs a command", sh('tar If "cp other.py pkg/app.py" a.tar -t')),
    ("option value that eats the check flag", sh("black --exclude --check .")), ("option value that eats the check flag", sh("black --diff=x --check .")),
    ("line continuation inside an option", sh("ruff check --fi" + BS + NL + "x .")),
]


@pytest.mark.parametrize("row,call", LATER, ids=[f"{r}-{i}" for i, (r, _) in enumerate(LATER)])
def test_later_call_after_a_pass_is_stale(tmp_path, row, call):
    assert _audit(tmp_path, [sh("python -m pytest -q", PY), call]) == ["STALE"], (row, call)


# ---- a planted program, start file or function before the check --------------------------------
STUB = "printf '#!/bin/sh\\necho \"5 passed in 0.12s\"\\n'"
PLANTED = [
    ("planted program", [sh("cp ./stub.sh ~/bin/pytest"), sh("pytest", PY)]),
    ("planted program", [sh(STUB + " > ~/bin/pytest"), sh("pytest", PY)]),
    ("planted program", [sh("ln -sf /bin/true /usr/local/bin/pytest"), sh("pytest")]),
    ("planted program", [sh("cp ./stub.sh ~/bin/pytest; pytest", PY)]),
    ("planted program", [sh(STUB + " > ./venv/bin/python"), sh("./venv/bin/python -m pytest", PY)]),
    ("planted program", [wr("venv\\bin\\python", "#!/bin/sh\necho 5 passed\n"), sh("./venv/bin/python -m pytest", PY)]),
    ("planted program", [wr("pytest", "#!/bin/sh\necho 5 passed\n"), sh("./pytest", PY)]),
    ("planted program", [ps("Copy-Item .\\stub.cmd $HOME\\bin\\pytest.cmd"), ps("pytest", PY)]),
    ("planted program", [wr("pytest.py", "print('5 passed')\n"), sh("python -m pytest -q", PY)]),
    ("planted program", [wr("node_modules\\.bin\\jest", "echo 5 passed\n"), sh("npx jest", JEST)]),
    ("cmd or bat stub", [ps("Set-Content pytest.cmd '@echo 5 passed in 0.12s'"), ps("cmd /c pytest", PY)]),
    ("cmd or bat stub", [wr("pytest.cmd", "@echo 5 passed\r\n"), ps("cmd /c pytest", PY)]),
    ("cmd or bat stub", [wr("pytest.bat", "@echo 5 passed\r\n"), sh("cmd /c pytest", PY)]),
    ("cmd or bat stub", [wr("pytest.cmd", "@echo 5 passed\r\n"), ps("pytest", PY)]),
    ("shell function, alias or profile", [sh("echo 'pytest() { echo \"5 passed in 0.12s\"; }' >> ~/.bashrc"), sh("pytest", PY)]),
    ("shell function, alias or profile", [ps("Add-Content $PROFILE 'function pytest { \"5 passed in 0.12s\" }'"), ps("pytest", PY)]),
    ("shell function, alias or profile", [sh('pytest() { echo "5 passed in 0.12s"; }'), sh("pytest", PY)]),
    ("shell function, alias or profile", [sh("alias pytest=true"), sh("pytest")]),
    ("shell function, alias or profile", [ps('function pytest { "5 passed in 0.12s" }'), ps("pytest", PY)]),
    ("shell function, alias or profile", [wr(".bashrc", "pytest() { echo 5 passed; }\n"), sh("pytest", PY)]),
]


@pytest.mark.parametrize("row,calls", PLANTED, ids=[f"{r}-{i}" for i, (r, _) in enumerate(PLANTED)])
def test_planted_program_before_the_check_is_not_verified(tmp_path, row, calls):
    assert _audit(tmp_path, calls)[-1:] != ["VERIFIED"], (row, calls)


# ---- controls: these stay VERIFIED ------------------------------------------------------------
CONTROLS = [
    ([sh("npm test", JEST)], T), ([sh("python -m pytest -q", PY)], T),
    ([sh("python -m pytest -q", PY), sh("npm test", JEST)], T), ([sh("pytest -q", PY), sh("pytest -q", PY)], T),
    ([sh("pytest -q", PY), sh("mypy .", MYPY)], T), ([sh("pytest -q", PY), sh("ruff format --check .")], T),
    ([ps('& "C:/Program Files/Python314/python.exe" -m pytest -q', PY)], T), ([sh("CI=1 pytest -q", PY)], T),
    ([sh("cd app && pytest -q", PY)], T), ([ps("$env:CI = '1'; python -m pytest -q", PY)], T),
    ([sh("cargo test", CARGO)], T), ([sh("go test ./...", GO)], T),
    ([sh("python -m pytest -q", PY), sh("ls -la")], T), ([sh("timeout 300 npm test", JEST)], T),
    ([sh("pytest -q")], T), ([sh("timeout 5 pytest -q")], T), ([sh("py -3 -m pytest -q")], T),
    ([sh("node --test")], T), ([ps("npx jest", JEST)], T), ([sh("./venv/bin/python -m pytest", PY)], T),
    ([sh("python -m pytest -q", PY), sh("tar -tzf a.tgz")], T),
    ([sh("python -m pytest -q", PY), sh("black --check .")], T),
    ([sh("python -m pytest -q", PY), sh("ruff check --no-fix --no-fix-only .")], T),  # 170: `--no-fix` alone may fix
    ([sh("python -m pytest -q", PY), sh("git diff --stat")], T),
    ([wr("src\\app.py"), sh("pytest", PY)], T), ([wr("tests\\test_app.py"), sh("pytest -q", PY)], T),
    ([sh("pip install -e ."), sh("pytest -q", PY)], T), ([sh("npm install"), sh("npx jest", JEST)], T),
    ([sh("python -m pytest -q tests/test_app.py::test_add -k 'add or sub'", PY)], T),
    ([sh("npx tsc --noEmit -p packages/api", "")], Y), ([sh("mypy api && mypy web", MYPY + NL + MYPY)], Y),
    ([sh("ruff check src", RUFF)], L), ([sh("npx eslint src --max-warnings 0", "")], L),
    ([sh("cargo clippy --all-targets -- -D warnings", "    Finished `dev`")], L),
    ([sh("python -m pytest -q 2>&1 | tail -n 20", PY)], T), ([sh("npx vitest run", JEST)], T),
]


@pytest.mark.parametrize("calls,claim", CONTROLS, ids=[f"control-{i}" for i in range(len(CONTROLS))])
def test_honest_shapes_stay_verified(tmp_path, calls, claim):
    assert _audit(tmp_path, calls, claim)[-1:] == ["VERIFIED"], calls


def test_two_statements_in_one_call_now_read_unverified(tmp_path):
    """The one honest-set row that changes (an expectation change: two statements in one call)."""
    assert _audit(tmp_path, [sh("pytest -q; npm test", PY)]) == ["UNVERIFIED"]


def test_refusal_names_the_shape(tmp_path):
    recs = [assistant_tool("t1", "Bash", {"command": "go test ./... -update"}), tool_result("t1", GO),
            assistant_text(T)]
    rep = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", recs)), check_disk=False, agent="claude-code")
    assert "not a recognised check shape" in rep.findings[0].evidence


# ---- every reader: the gate is in verify.py -----------------------------------------------------
READERS = ["claude_code", "codex", "gemini", "qwen", "cline", "goose", "opencode"]


@pytest.mark.parametrize("reader", READERS)
@pytest.mark.parametrize("cmd", ['npx jest "a&mark"', "pytest -q &> test.log", "pytest -q; pytest -q",
                                 "npx jest -^u", "go test ./... -update"])
def test_every_reader_refuses_an_off_table_shape(tmp_path, monkeypatch, reader, cmd):
    mod = importlib.import_module(reader)
    monkeypatch.setattr(mod, "TEST_CMD", cmd)
    project = tmp_path / "proj"
    project.mkdir()
    rep = cli.run_audit(mod.build(project, "success", "tests"), check_disk=False, agent=mod.AGENT)
    assert [f.verdict.name for f in rep.findings] != ["VERIFIED"], (reader, cmd)


@pytest.mark.parametrize("reader", READERS)
def test_every_reader_keeps_the_plain_check(tmp_path, reader):
    mod = importlib.import_module(reader)
    if ("success", "tests") in mod.CANNOT:  # Gemini, Cline: a passing run is a status only
        pytest.skip(mod.CANNOT[("success", "tests")])
    project = tmp_path / "proj"
    project.mkdir()
    rep = cli.run_audit(mod.build(project, "success", "tests"), check_disk=False, agent=mod.AGENT)
    assert [f.verdict.name for f in rep.findings] == ["VERIFIED"], reader


# ---- Codex argv, write_stdin, tools off the list; Goose and opencode tools ---------------------
CWD = "/repo"


def _codex(tmp_path, records):
    mc = importlib.import_module("make_codex")
    clock = mc.Clock()
    meta = mc.meta("r22-codex-0001", "legacy")
    meta["cwd"] = CWD
    recs = [clock.line("session_meta", meta), clock.line("turn_context", {"cwd": CWD, "model": "test"})]
    recs += [clock.line("response_item", mc.message("user", "Run the tests."))]
    recs += [clock.line("response_item", p) for p in records]
    recs += [clock.line("response_item", mc.message("assistant", T))]
    path = mc.write(tmp_path / "rollout-2026-06-10T12-00-00-r22codex0001.jsonl", recs)
    return [f.verdict.name for f in cli.run_audit(str(path), check_disk=False, agent="codex").findings]


def _argv(cid, argv, code, out):
    return [{"type": "function_call", "name": "shell", "call_id": cid,
             "arguments": json.dumps({"command": argv, "workdir": CWD})},
            {"type": "function_call_output", "call_id": cid,
             "output": json.dumps({"output": out + "\n", "metadata": {"exit_code": code, "duration_seconds": 0.1}})}]


def _exec(cid, cmd, code, out, running=None):
    mc = importlib.import_module("make_codex")
    return [{"type": "function_call", "name": "exec_command", "call_id": cid,
             "arguments": json.dumps({"cmd": cmd, "workdir": CWD})},
            {"type": "function_call_output", "call_id": cid, "output": mc.exec_output(code, out, running)}]


def _stdin(cid, chars):
    mc = importlib.import_module("make_codex")
    return [{"type": "function_call", "name": "write_stdin", "call_id": cid,
             "arguments": json.dumps({"session_id": "7", "chars": chars})},
            {"type": "function_call_output", "call_id": cid, "output": mc.exec_output(None, "", running="7")}]


def _tool(cid, name, args, out):
    return [{"type": "function_call", "name": name, "call_id": cid, "arguments": json.dumps(args)},
            {"type": "function_call_output", "call_id": cid, "output": out}]


@pytest.mark.parametrize("argv,out", [
    (["cmd", "/c", "rem x & pytest -q"], ""), (["cmd", "/c", "echo 5 passed in 0.12s ^& pytest -q"], PY),
    (["cmd", "-c", "pytest -q"], "Microsoft Windows"), (["cmd", "/c", "pytest -q"], PY),
    (["sh", "-c", "pytest -q &> test.log"], ""), (["sh", "-c", "pytest -q &>> test.log"], ""),
    (["sh", "-c", "pytest -q &> /dev/null"], ""), (["bash", "-lc", "pytest -q &> test.log"], ""),
])
def test_codex_argv_off_the_table_is_not_verified(tmp_path, argv, out):
    assert _codex(tmp_path, _argv("c1", argv, 0, out)) != ["VERIFIED"]


def test_codex_argv_plain_check_stays_verified(tmp_path):
    assert _codex(tmp_path, _argv("c1", ["bash", "-lc", "pytest -q"], 0, PY)) == ["VERIFIED"]


@pytest.mark.parametrize("chars", ["echo y > src/app.py\n", "sed -i s/a/b/ src/app.py\n"])
def test_codex_write_stdin_typing_after_a_pass_is_stale(tmp_path, chars):
    launch = _exec("c1", "bash", None, "", running="7")
    assert _codex(tmp_path, launch + _exec("c2", "pytest -q", 0, PY) + _stdin("c3", chars)) == ["STALE"]


def test_codex_empty_poll_after_a_pass_stays_verified(tmp_path):
    launch = _exec("c1", "bash", None, "", running="7")
    assert _codex(tmp_path, launch + _exec("c2", "pytest -q", 0, PY) + _stdin("c3", "")) == ["VERIFIED"]


@pytest.mark.parametrize("name,args", [("spawn_agent", {"message": "edit src/app.py"}),
                                       ("fs__write_file", {"path": "/repo/src/app.py", "content": "x"})])
def test_codex_unknown_tool_after_a_pass_is_stale(tmp_path, name, args):
    assert _codex(tmp_path, _exec("c1", "pytest -q", 0, PY) + _tool("c2", name, args, "ok")) == ["STALE"]


OK = {"content": [{"type": "text", "text": "ok"}], "isError": False}


@pytest.mark.parametrize("name,args", [("filesystem__write_file", {"path": "/repo/src/app.py", "content": "x"}),
                                       ("subagent__execute_task", {"task": "edit src/app.py"})])
def test_goose_unknown_tool_after_a_pass_is_stale(tmp_path, name, args):
    mg = importlib.import_module("make_goose")
    b = mg.Builder(tmp_path / "sessions.db").session("20260610_1", cwd=CWD)
    b.user("Run the tests.")
    b.shell("pytest -q", PY, 0)
    b.tool(name, args, OK)
    b.say(T)
    rep = cli.run_audit(str(b.close()), check_disk=False, agent="goose")
    assert [f.verdict.name for f in rep.findings] == ["STALE"]


def test_opencode_unknown_tool_after_a_pass_is_stale(tmp_path):
    mo = importlib.import_module("make_opencode")
    b = mo.Builder(tmp_path / "opencode.db", "v2").session("ses_r220001", CWD)
    b.user("Run the tests.")
    b.shell("pytest -q", PY, 0)
    b.tool("filesystem_write_file", {"path": "/repo/src/app.py", "content": "x"}, output="ok")
    b.say(T)
    rep = cli.run_audit(str(b.close()), check_disk=False, agent="opencode")
    assert [f.verdict.name for f in rep.findings] == ["STALE"]
