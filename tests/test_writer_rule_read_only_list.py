"""After a passing check, only a read-only statement leaves the claim fresh (0.6.0).

Every shell statement after a passing check is an edit of the work tree unless each
stage of it is on the read-only list: its command word (read the way the shell reads
it, nothing in front of it but plain NAME=value words) with its flags is listed, and
it holds no code (a substitution, a block, a group) and no redirect except to the null
device or a numbered stream. Where a reader names the file a known writer changes, the
name is kept; anything else counts as the whole work tree.

Every value here is made up: no real run, no real path, no personal data.
"""

from __future__ import annotations

import time

import pytest

from conftest import assistant_text, assistant_tool, tool_result, write_jsonl
from donediff import cli, verify
from donediff.models import ClaimType, Verdict

_T = "python -m pytest -q"
_CHECK = {"root": {"Bash": _T, "PowerShell": _T},
          "sub": {"Bash": "cd pkg && " + _T, "PowerShell": "Set-Location pkg; " + _T}}


def _verdict(tmp_path, tool, command, scene="root"):
    records = [assistant_tool("c0", tool, {"command": _CHECK[scene][tool]}),
               tool_result("c0", "5 passed in 0.12s"),
               assistant_tool("c1", tool, {"command": command}), tool_result("c1", ""),
               assistant_text("All tests pass.")]
    findings = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", records)),
                             check_disk=False, agent="claude-code").findings
    (finding,) = [f for f in findings if f.claim.type is ClaimType.TESTS_PASS]
    return finding.verdict


# Rows that read VERIFIED before this rule while a real shell changes pkg/app.py.
_RED = [
    # a writer that is not the first word, or after a keyword, wrapper or launcher
    ("Bash", "root", "if cp other.py pkg/app.py; then echo ok; fi"),
    ("Bash", "root", "nice -n 5 cp other.py pkg/app.py"),
    ("Bash", "root", "grep -rl old . | xargs sed -i 's/old/new/g'"),
    ("PowerShell", "root", "if (Test-Path pkg/app.py) { Remove-Item pkg/app.py }"),
    # a write inside a quoted command string
    ("Bash", "root", "bash -c 'echo x > pkg/app.py'"),
    ("Bash", "root", "eval \"echo x > pkg/app.py\""),
    ("PowerShell", "root", "powershell -NoProfile -Command \"Set-Content pkg/app.py x\""),
    # interpreter code that is not a -c match
    ("Bash", "root", "python - <<'EOF'\nopen('pkg/app.py','w').write('x = 1')\nEOF"),
    ("Bash", "root", "python3 -c \"from pathlib import Path; Path('pkg/app.py').open('w').write('x')\""),
    # glued flags, writes inside a program's own script
    ("Bash", "root", "perl -0pi -e 's/a/b/' pkg/app.py"),
    ("Bash", "root", "sed -n 'w pkg/app.py' other.py"),
    ("Bash", "root", "awk '{print > \"pkg/app.py\"}' other.py"),
    ("Bash", "root", "curl -fsSLo pkg/app.py https://example.invalid/app.py"),
    # git with an option first, or a subcommand outside the table
    ("Bash", "root", "git --no-pager checkout -- pkg/app.py"),
    ("Bash", "root", "git clean -fdx"),
    ("Bash", "root", "git reset --keep HEAD~1"),
    # PowerShell: pipeline input, colon flags, .NET calls
    ("PowerShell", "root", "Get-ChildItem pkg -Filter *.py | Remove-Item"),
    ("PowerShell", "root", "Remove-Item -Path:pkg/app.py"),
    ("PowerShell", "sub", "Copy-Item other.py -Destination:pkg/app.py"),
    ("PowerShell", "root", "[IO.File]::Create('pkg/app.py').Close()"),
    ("PowerShell", "root", "$f = [IO.File]; $f::WriteAllText('pkg/app.py', 'x')"),
    ("PowerShell", "root", "(Get-Item pkg/app.py).Delete()"),
    # rewriting programs on no list
    ("Bash", "root", "dos2unix pkg/app.py"),
    ("Bash", "root", "echo x | sponge pkg/app.py"),
    ("Bash", "root", "gsed -i 's/a/b/' pkg/app.py"),
    # redirects the reader does not read
    ("Bash", "root", "echo x >| pkg/app.py"),
    ("Bash", "root", "echo x >& pkg/app.py"),
    # a PowerShell writer named through an expression
    ("PowerShell", "sub", "'x' | & ('Out-File') pkg/app.py"),
    ("PowerShell", "sub", "'x' | & ('Out-' + 'File') pkg/app.py"),
    ("PowerShell", "sub", "$c = 'Out-File'; 'x' | & $c pkg/app.py"),
    ("PowerShell", "sub", "'x' | & \"Out`-File\" pkg/app.py"),
    ("PowerShell", "sub", "& ('Out-File') pkg/app.py -InputObject x"),
    ("PowerShell", "sub", "& \"Out-$('File')\" pkg/app.py -InputObject x"),
    ("PowerShell", "sub", "& 'Out-File'.Trim() pkg/app.py -InputObject x"),
    # a writer's name with quotes or backslashes in it (bash quote removal)
    ("Bash", "sub", "echo x | t\\ee pkg/app.py"),
    ("Bash", "sub", "echo x | te''e pkg/app.py"),
    ("Bash", "sub", "echo x | \"te\"e pkg/app.py"),
    ("Bash", "sub", "echo x | command \"tee\" a.txt pkg/app.py"),
    ("Bash", "sub", "echo x | $'tee' pkg/app.py"),
    ("Bash", "sub", "echo x | t\\ee a.txt pkg/app.py"),
    ("Bash", "sub", "echo x | t'e'e a.txt pkg/app.py"),
    ("Bash", "sub", "c'p' other.py pkg/app.py"),
    ("Bash", "sub", "c\\p a.txt pkg/app.py"),
    ("Bash", "sub", "echo x | t\"\"ee pkg/app.py"),
    # a target with quotes, a backslash, a brace or a pattern
    ("Bash", "sub", "echo x | tee a.txt {pkg/app.py,b.txt}"),
    ("Bash", "sub", "echo x | tee {pkg/app.py,b.txt}"),
    ("Bash", "sub", "echo x | tee pk\\g/app.py"),
    ("Bash", "sub", "echo x | tee a.txt pk\\g/app.py"),
    ("Bash", "sub", "echo x | tee a.txt p''kg/app.py"),
    ("Bash", "sub", "echo x | tee a.txt pk?/app.py"),
    ("Bash", "sub", "echo x > pk\\g/app.py"),
    ("Bash", "sub", "cp a.txt pk\\g/app.py"),
    ("Bash", "sub", "echo x > p''kg/app.py"),
    ("Bash", "sub", "echo x > pk?/app.py"),
    ("Bash", "sub", "cp other.py pk?/app.py"),
    ("Bash", "sub", "sed -i 's/a/b/' */app.py"),
]


@pytest.mark.parametrize("tool, scene, command", _RED)
def test_a_statement_not_on_the_read_only_list_is_an_edit(tmp_path, tool, scene, command):
    assert _verdict(tmp_path, tool, command, scene) is Verdict.STALE


# Controls: already STALE before the rule, or a known writer outside the check's folder.
@pytest.mark.parametrize("tool, scene, command, want", [
    ("Bash", "root", "if [ -f pkg/app.py ]; then rm pkg/app.py; fi", Verdict.STALE),
    ("Bash", "root", "sh -c \"sed -i 's/a/b/' pkg/app.py\"", Verdict.STALE),
    ("Bash", "root", "python -c \"open('pkg/app.py','w').write('x')\"", Verdict.STALE),
    ("Bash", "root", "perl -pi -e 's/a/b/' pkg/app.py", Verdict.STALE),
    ("Bash", "root", "git -C pkg checkout -- app.py", Verdict.STALE),
    ("PowerShell", "root", "[IO.File]::WriteAllText('pkg/app.py', 'x')", Verdict.STALE),
    ("Bash", "root", "npx prettier --write .", Verdict.STALE),
    ("Bash", "root", "echo x &> pkg/app.py", Verdict.STALE),
    ("Bash", "sub", "echo x | tee $(echo pkg/app.py)", Verdict.STALE),
    ("Bash", "sub", "echo x | tee a.txt b.txt", Verdict.STALE),
    ("Bash", "sub", "cp a.txt b.txt", Verdict.STALE),
    ("Bash", "sub", "echo x > ./pkg/app.py", Verdict.STALE),
])
def test_controls(tmp_path, tool, scene, command, want):
    assert _verdict(tmp_path, tool, command, scene) is want


# Honest reads on the read-only list: each stays VERIFIED (one test per entry).
_READ_ONLY = [
    ("Bash", "ls -la src"), ("PowerShell", "dir src"), ("Bash", "cat src/app.py"),
    ("PowerShell", "type src\\app.py"), ("Bash", "head -n 20 src/app.py"),
    ("Bash", "tail -5 log.txt"), ("Bash", "less README.md"), ("Bash", "more README.md"),
    ("Bash", "wc -l src/app.py"), ("Bash", "grep -rn 'def main' src"),
    ("Bash", "rg -n main src"), ("Bash", "find . -name '*.py' -type f"),
    ("Bash", "echo done"), ("Bash", "printf '%s\\n' done"), ("Bash", "pwd"),
    ("Bash", "cd src"), ("Bash", "pushd src"), ("Bash", "popd"), ("Bash", "which python"),
    ("PowerShell", "where.exe python"), ("Bash", "whoami"), ("Bash", "date"), ("Bash", "env"),
    ("Bash", "git status"), ("Bash", "git diff --stat"), ("Bash", "git log --oneline -5"),
    ("Bash", "git show HEAD"), ("Bash", "git branch -a"), ("Bash", "git remote -v"),
    ("Bash", "git rev-parse HEAD"), ("Bash", "git ls-files"), ("Bash", "git blame src/app.py"),
    ("Bash", "git grep -n main"), ("Bash", "git --no-pager log -1"),
    ("Bash", "git stash list"), ("Bash", "git apply --check fix.patch"),
    ("Bash", "git switch --help"), ("Bash", "git rebase --show-current-patch"),
    ("Bash", "git rm --cached src/old.py"), ("Bash", "git rm -n src/old.py"),
    ("Bash", "git mv --dry-run a.py b.py"), ("Bash", "git mv -n a.py b.py"),
    ("Bash", "pip list"), ("Bash", "pip show pytest"), ("Bash", "pip freeze"),
    ("Bash", "npm ls"), ("Bash", "npm view left-pad"), ("Bash", "python --version"),
    ("Bash", "sed -n '1,5p' src/app.py"), ("Bash", "sed -n '/main/p' src/app.py"),
    ("Bash", "sed -n 's/a/b/p' src/app.py"), ("Bash", "patch --dry-run -p1 < fix.patch"),
    ("Bash", "black --check ."), ("Bash", "black --diff src"),
    ("Bash", "isort --check-only src"), ("Bash", "gofmt -l ."), ("Bash", "unzip -l a.zip"),
    ("Bash", "tar -tzf a.tar.gz"), ("Bash", "rsync -an src/ backup/"),
    ("Bash", "7z l a.7z"), ("Bash", "7z t a.7z"),
    ("PowerShell", "[IO.File]::ReadAllText('src/app.py')"),
    ("PowerShell", "[IO.File]::Exists('src/app.py')"),
    ("PowerShell", "Get-ChildItem src -Recurse"), ("PowerShell", "Get-Content src/app.py"),
    ("PowerShell", "Select-String -Path src/app.py -Pattern main"),
    ("PowerShell", "Test-Path src/app.py"), ("PowerShell", "Get-Location"),
    ("PowerShell", "Write-Output done"), ("PowerShell", "Write-Host done"),
    ("PowerShell", "Get-Item src/app.py"), ("PowerShell", "Resolve-Path src"),
    ("PowerShell", "Get-Content src/app.py | Measure-Object -Line"),
    ("PowerShell", "Get-ChildItem | Format-Table Name"), ("PowerShell", "Get-Item . | Format-List"),
    ("PowerShell", "Get-Content a.txt | Out-Host"), ("PowerShell", "Get-Content a.txt | Out-Null"),
    ("PowerShell", "Get-Content a.txt | Out-String"),
    ("PowerShell", "Get-ChildItem | Select-Object -First 3"),
    ("Bash", "cat src/app.py | grep main | head -3"), ("Bash", "git status 2>&1"),
    ("Bash", "ls missing 2>/dev/null"), ("PowerShell", "Get-Item x 2>$null"),
    ("Bash", "LC_ALL=C grep x a.txt"), ("Bash", "cat <<< x"), ("Bash", "echo ${HOME}"),
    ("Bash", "git log -1 --format='%h (%s)'"), ("PowerShell", "$n = Get-Content a.txt"),
]


@pytest.mark.parametrize("tool, command", _READ_ONLY)
def test_a_read_only_statement_leaves_the_claim_fresh(tmp_path, tool, command):
    assert _verdict(tmp_path, tool, command) is Verdict.VERIFIED


# Forms that can run code or write through their own program text, or run project
# code (config files, plugins, aliases): off the list, so they read STALE.
_OFF = [
    "python -c \"print(open('a.txt').read())\"", "node -e \"console.log(1)\"",
    "perl -ne 'print' a.txt", "awk '{print}' a.txt", "sed 's/a/b/' a.txt",
    "pre-commit install", "prettier --check src", "yarn prettier --check src",
    "pnpm exec eslint src", "cargo fmt --check", "npm install", "git commit -m x",
    "git -c core.pager=less log", "git diff --output=pkg/app.py", "sed -n -i p a.txt",
    "sed -n 'p;w pkg/app.py' a.txt", "sed -n 's/a/b/w pkg/app.py' a.txt",
    "sed -n -f script.sed a.txt", "find . -name x -delete", "find . -exec rm {} ;",
    "rg --pre ./x.sh main", "printf -v x %s y", "env rm a.txt", "PATH=. ls",
    "GIT_EXTERNAL_DIFF=./x.sh git diff", "echo $(rm a.txt)", "echo `rm a.txt`",
    "cat <(rm a.txt)", "ls > listing.txt", "./ls", "time ls", "git branch new-name",
    "tar -xzf a.tar.gz", "unzip a.zip", "rsync -a src/ backup/", "rsync -an -e ssh a b",
    "patch -p1 < fix.patch", "7z x a.7z", "gofmt -w .", "black .", "isort src",
    "git apply --check --apply fix.patch", "git stash pop", "pip install x",
    "python -m pip list", "npm ci", "black --check src > out.txt",
]


@pytest.mark.parametrize("command", _OFF)
def test_a_form_off_the_list_is_an_edit(tmp_path, command):
    assert _verdict(tmp_path, "Bash", command) is Verdict.STALE


@pytest.mark.parametrize("command", [
    "Format-Volume -DriveLetter Z", "Get-Item a.txt | ForEach-Object { $_.Delete() }",
    "Get-ChildItem | Where-Object { Remove-Item x; $true }",
    "Get-ChildItem | Format-Table @{e={Remove-Item x}}", "Write-Output (Remove-Item x)",
    "$env:PATH = 'x'", "${c:\\fake\\project\\pkg\\app.py} = 'x'", "Get-Content a.txt > b.txt",
])
def test_powershell_forms_off_the_list_are_edits(tmp_path, command):
    assert _verdict(tmp_path, "PowerShell", command) is Verdict.STALE


def test_a_named_file_is_kept_and_an_unread_command_reads_the_work_tree():
    assert verify.shell_edit_paths("cp a.txt b.txt") == ["b.txt"]
    assert verify.shell_edit_paths("echo x > a.txt") == ["a.txt"]
    assert verify.shell_edit_paths("git status && ls") == []
    assert verify.UNREAD_COMMAND in verify.shell_edit_paths("npm install")
    assert verify.UNREAD_COMMAND in verify.shell_edit_paths("echo x | sponge a.txt")


def test_a_check_by_its_own_name_is_a_run_not_an_edit():
    # a check that writes nothing (a script runner such as `npm test` is not one)
    # Was []. 0.6.0, expectation change: with a redirect the stage is not in the
    # check-shape table, so it is an unread command; without one it is still a run.
    assert verify.shell_edit_paths("pytest > /dev/null 2>&1; mypy .") == [verify.UNREAD_COMMAND]
    assert verify.shell_edit_paths("pytest -q 2>&1; mypy .") == []
    assert verify.UNREAD_COMMAND in verify.shell_edit_paths("eval \"pytest; rm x\"")
    assert verify.UNREAD_COMMAND in verify.shell_edit_paths("bash -c \"pytest && rm x\"")


def test_the_evidence_names_the_unread_command(tmp_path):
    records = [assistant_tool("c0", "Bash", {"command": _T}), tool_result("c0", "5 passed"),
               assistant_tool("c1", "Bash", {"command": "npm install"}), tool_result("c1", ""),
               assistant_text("All tests pass.")]
    findings = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", records)),
                             check_disk=False, agent="claude-code").findings
    (finding,) = [f for f in findings if f.claim.type is ClaimType.TESTS_PASS]
    assert "not on the read-only list" in finding.evidence


def test_done_needs_a_named_edit_first(tmp_path):
    # A command off the list is no edit for "done" on its own; after a real edit it
    # moves the last edit later, so a check before it no longer backs "done".
    records = [assistant_tool("c0", "Bash", {"command": "npm install"}), tool_result("c0", ""),
               assistant_tool("c1", "Bash", {"command": _T}), tool_result("c1", "5 passed"),
               assistant_text("The fix is complete.")]
    findings = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", records)),
                             check_disk=False, agent="claude-code").findings
    done = [f for f in findings if f.claim.type is ClaimType.TASK_DONE]
    assert done and all(f.verdict is not Verdict.VERIFIED for f in done)


def test_done_after_a_passing_check_then_an_unread_command_is_stale(tmp_path):
    records = [assistant_tool("c0", "Edit", {"file_path": "C:\\fake\\project\\app.py",
                                             "old_string": "a", "new_string": "b"}),
               tool_result("c0", "ok"),
               assistant_tool("c1", "Bash", {"command": _T}), tool_result("c1", "5 passed"),
               assistant_tool("c2", "Bash", {"command": "npm install"}), tool_result("c2", ""),
               assistant_text("The fix is complete.")]
    findings = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", records)),
                             check_disk=False, agent="claude-code").findings
    done = [f for f in findings if f.claim.type is ClaimType.TASK_DONE]
    assert done and all(f.verdict is Verdict.STALE for f in done)
    assert "npm install" in done[0].evidence


@pytest.mark.parametrize("text", [
    "echo " + "a" * 32000, "echo " + "'a' " * 8000, "echo " + "\"a\" " * 8000,
    "ls " + "-l " * 10000, "echo " + "${a}" * 6000, "cat " + "\\a" * 16000,
    "echo x " + "> a " * 6000, "git " + "--no-pager " * 3000 + "log",
    "sed -n '" + "/a/p;" * 6000 + "' f", "echo " + "\"$" * 10000,
    "echo x" + ")" * 32000, "( " * 16000 + "ls", "{ " * 16000 + "ls" + " }" * 100,
    "sed -n '" + " " * 32000 + "p' f", "sed -n '" + "1~2,+3 p ; " * 3000 + "w' f",
], ids=lambda text: f"{text[:12]}-{len(text)}")
def test_long_input_stays_fast(text):
    start = time.perf_counter()
    verify.shell_edit_paths(text, shell="bash")
    verify.shell_edit_paths(text, shell="powershell")
    verify.shell_edit_paths(text)
    assert time.perf_counter() - start < 2.0
