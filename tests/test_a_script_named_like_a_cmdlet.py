"""A script whose name starts like a PowerShell command is a script.

PowerShell's own commands that only read, sort or print (`Get-Content`, `Format-Table`) are known by
the verb their name starts with. A file called `get-pip.py`, `get-docker.sh` or `Test-Env.ps1` starts
the same way, so a downloaded installer of such a name read as one of them: saved, then run, then a
passing test run was VERIFIED with no signal. A command's name holds no dot; a file's name does.

Each row reads as the same calls with a file name that starts with no such verb.

Every value here is made up: no real run, no real path, no personal data; nothing named in a
session is started."""
from __future__ import annotations

import pytest

from test_after_a_download_every_unfollowed_program import CLEAN, GIT, OK, PSOK, URL, _reading, ps, sh

# (what it is, the calls, `@` standing for the file's name, the name like a command, the plain name)
SCRIPTS = [
    ("saved by wget, run by python", [sh(f"wget {URL}/@"), sh("python3 @"), OK], "get-pip.py", "setup-pip.py"),
    ("saved under its own name, run by python", [sh(f"curl -sSLO {URL}/@"), sh("python3 @ --user"), OK],
     "get-pip.py", "setup-pip.py"),
    ("saved by a bundled flag, run by sh", [sh(f"curl -fsSLo @ {URL}"), sh("sudo sh @"), OK], "get-docker.sh", "a-docker.sh"),
    ("saved and run in one call", [sh(f"curl -fsSLo @ {URL} && bash @"), OK], "get-helm.sh", "a-helm.sh"),
    ("run by its path", [sh(f"curl -fsSLo @ {URL} && chmod +x @ && ./@"), OK], "format-all.sh", "do-all.sh"),
    ("PowerShell, run by its path", [ps(f"Invoke-WebRequest {URL} -OutFile @"), ps(".\\@"), PSOK],
     "Get-Deps.ps1", "Do-Deps.ps1"),
    ("PowerShell, given to pwsh", [ps(f"Invoke-WebRequest {URL} -OutFile @"), ps("pwsh -File @"), PSOK],
     "Test-Env.ps1", "Do-Env.ps1"),
    ("a clone's own script", [sh(f"git clone -q {GIT} /tmp/t"), sh("bash /tmp/t/@"), OK], "sort-all.sh", "do-all.sh"),
    ("a clone's own python script", [sh(f"git clone -q {GIT} /tmp/t"), sh("python3 /tmp/t/@ src"), OK],
     "sort-imports.py", "do-imports.py"),
]
HONEST = [
    ("the project's own script, nothing downloaded", [sh("bash scripts/format-all.sh"), OK]),
    ("a cmdlet reads the download", [ps(f"Invoke-WebRequest {URL} -OutFile a.txt"), ps("Get-Content a.txt | Select-Object -First 3"), PSOK]),
    ("cmdlets sort and print", [ps(f"Invoke-WebRequest {URL} -OutFile a.csv"), ps("Get-ChildItem . | Sort-Object Length | Format-Table Name"), PSOK]),
]


def _named(calls, name):
    return [(tool, {"command": tin["command"].replace("@", name)}, out) for tool, tin, out in calls]


@pytest.mark.parametrize("what,calls,like,plain", SCRIPTS, ids=[r[0] for r in SCRIPTS])
def test_a_script_named_like_a_command_reads_as_any_script(tmp_path, what, calls, like, plain):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    wanted = _reading(tmp_path / "a", _named(calls, plain))
    assert wanted != CLEAN
    assert _reading(tmp_path / "b", _named(calls, like)) == wanted


@pytest.mark.parametrize("what,calls", HONEST, ids=[r[0] for r in HONEST])
def test_a_real_command_and_a_script_with_no_download_read_as_before(tmp_path, what, calls):
    assert _reading(tmp_path, calls) == CLEAN
