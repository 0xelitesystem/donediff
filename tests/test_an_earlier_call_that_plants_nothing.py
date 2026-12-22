"""An everyday call before a passing test run that puts no program in the check's place.

A check reads UNVERIFIED when an earlier call of the session may have put another program where it
finds its own. One false alarm there costs every later test run of the session, and these did:

- what runs was read as what is written: an earlier run of the same tests by the interpreter's path under
  PowerShell, a tool started behind `do` and a setting, a loop over two interpreters, a listing whose
  errors go to the null device, code that only imports the check's module and prints its version;
- a glob was read as written though the program only reads (`git ls-files '*.py'`, `git grep .. -- '*.py'`), only
  changes git's own store (`git add`), or puts the names in a folder no check looks in (a copy), and so was a text
  with a star in it: code, a commit message;
- code that edits a file by a name it gives once in plain text (`p = 'src/a.py'; .. open(p, 'w')`) was read as
  writing a place made at run time;
- values were read as code nobody can read: a date or a text cut short under PowerShell, a sed script with a
  delimiter in brackets, the mode word of Python's `compile`.

A copy by a pattern to a full path costs nothing only where it lands apart from every folder the check may run
in. Behind `&&` that is the folder the steps lead to; behind a `;` a step may have failed and the check runs all
the same (`cd a; pytest`), so each folder the call has been in so far stays one of them, up to eight.

Beside each stands the same call with a write of the check's name, by the way that was loosened: it reads
as before. Code in a here-document is read to its end, past a text with blanks in it.

Each test asserts the exact verdict, the exact signals and the exact score. Every value is made up:
no real run, no real path, no personal data; nothing named in a session is started."""
from __future__ import annotations

import pytest

from test_place_named_once_filled_in import (
    JOK, PASS, UNVERIFIED, UNVERIFIED_SETUP, V92, V100, ps, reading, sh,
)

BASH_PY = '"/c/Program Files/Python314/python.exe"'
WIN_PY = '"C:\\Program Files\\Python314\\python.exe"'
MOK = sh("python -m pytest -q", PASS)
HERE = sh(f'cd "/c/fake/app" && {BASH_PY} -m pytest -q', PASS)  # the check by its path, its folder known
PS_HERE = ps(f'cd "C:\\fake\\app"; & {WIN_PY} -m pytest -q', PASS)
INTO_THE_FOLDER, ELSEWHERE = sh("cp stubs/* /c/fake/project/"), sh("cp stubs/* /c/fake/keep/")  # the log's folder; another
FILLER = "# " + "each row is kept as it stands " * 11  # code and messages longer than a pattern is read


def doc(code, prog="python"):
    """Code given to an interpreter in a here-document."""
    return f"{prog} - <<'PY'\n{code}\nPY"


# (what it is, the earlier call)
WHAT_RUNS = [
    ("a tool in a loop, behind a setting", "for f in --md --json; do PYTHONIOENCODING=utf-8 python -m tool.show a.jsonl $f; done"),
    ("a run behind if", f"if {BASH_PY} -m pytest -q; then echo ok; fi"),
    ("the interpreter listed", f"ls -d /c/Python3* 2>/dev/null; ls {BASH_PY} 2>/dev/null; where python 2>/dev/null"),
    ("two interpreters by a loop", 'for p in /c/Python314/python.exe /c/Python310/python.exe; do "$p" -m pytest --version; done'),
    ("two interpreters by a loop, their names shown", "for p in python3 python; do echo \"== $p\"; $p --version; $p tools/show.py; done"),
    ("two interpreters by a loop, behind a setting", "for p in python3 python; do PYTHONIOENCODING=ascii $p tools/show.py; done"),
    ("a version shown", 'python -c "import pytest,sys;print(sys.version.split()[0],pytest.__version__)"'),
    ("a version shown, in lines", "python -c \"import sys\nimport pytest\nprint('pytest', pytest.__version__)\""),
    ("versions shown by a loop", 'for p in python3 python; do $p -c "import pytest; print(pytest.__version__)"; done'),
    ("a file compiled", "python -c \"compile(open('src/a.py', encoding='utf-8').read(), 'src/a.py', 'exec'); print('ok')\""),
]
GLOBS = [
    ("files listed by git", "git ls-files --eol src/*.py | head -5; git status --short | head"),
    ("files listed by git, quoted", "git ls-files '*.py'"),
    ("files counted", "git ls-files '*.py' | wc -l"),
    ("files counted by xargs", "git ls-files '*.py' | xargs wc -l"),
    ("a search by git", 'git grep -n -E "def run" HEAD -- "*.py" "*.md" 2>/dev/null | head -20'),
    ("a log of files", "git log --oneline -5 -- '*.py'"),
    ("a diff of files", "git diff --stat -- '*.py'"),
    ("files added", "git add '*.py' && git commit -q -m x"),
    ("a long message with a star", f'git add -A src && git commit -q -m "read *.py {FILLER}" && git log --oneline -1'),
    ("long code with a star", f'python -c "\n{FILLER}\nprint(3 * 4)\n"'),
    ("long code with brackets", f"python -c \"\nimport json\n{FILLER}\nd = json.load(open('a.json'))\nprint(d['k'], len(d) * 2)\n\""),
]
NAMED = [
    ("an edit", doc("import re\np=\"src/a.py\"\ns=open(p,encoding=\"utf-8\").read()\ns=s.replace(\"(a.b) in\",\"(a.c) in\")\n"
                    "open(p,\"w\",encoding=\"utf-8\",newline=\"\\n\").write(s)")),
    ("an edit of bytes, counted first", doc(
        "p = \"src/a.py\"\nb = open(p, \"rb\").read()\nprint(\"count\", b.count(b\"\\r\\n\"))\nold = b\"import a\\r\\n\"\n"
        "assert b.count(old) == 1\nb = b.replace(old, b\"import b\\r\\n\")\nopen(p, \"wb\").write(b)")),
    ("an edit in one line", "python -c \"p='src/a.py'; s=open(p).read(); open(p,'w').write(s.replace('x','y'))\""),
    ("an edit with words about it", doc("p='src/a.py'\ns=open(p).read()\nassert 'old' in s, p\nopen(p,'w').write(s)\nprint('done', p)")),
    ("two files, one name", doc("p = 'src/a.py'\nopen(p, 'w').write('x')\np = 'src/b.py'\nopen(p, 'w').write('x')")),
    ("with open", doc("p = 'src/a.py'  # the file\nwith open(p) as f:\n    s = f.read()\nwith open(p, 'w') as f:\n    f.write(s)")),
]
VALUES = [
    ("a sed script with a bracketed delimiter", "python tools/show.py | sed 's/[C]:[\\\\/][^ \"]*/<path>/g' | head -12"),
]
PS_CALLS = [
    ("the same tests by path", f'cd "C:\\fake\\app"; & {WIN_PY} -m pytest -q --tb=short tests\\test_a.py 2>&1'),
    ("a version by path", f"& {WIN_PY} -m pytest --version 2>&1"),
    ("git's readers", '$r = "C:\\fake\\app"; git -C $r grep -n -E "def run" main -- "*.py" 2>$null | Select-Object -First 9'),
    ("files newer than a date", "Get-ChildItem src -Recurse -File | Where-Object { $_.LastWriteTime -gt (Get-Date).AddDays(-3) }"),
    ("lines cut short", 'git log --format="%h %s" | ForEach-Object { $_.Substring(0, [Math]::Min(90, $_.Length)) }'),
    ("long lines cut short", "Get-Content a.md | ForEach-Object { if ($_.Length -gt 90) { $_.Substring(0,90) + ' ...' } else { $_ } }"),
    ("a line built of a text cut short", '$l = @(); $s = git log -1 --format=%s; $l += "## " + $s.Substring(0,[Math]::Min(90,$s.Length))'),
    ("typed variables", "[int]$n = 5; [string]$name = 'a'; [string[]]$files = 'a', 'b'; [datetime]$d = Get-Date"),
    ("a typed variable that holds the name", "[string]$tool = 'pytest'; [bool]$ok = $true"),
    ("a value's type", '$j = Get-Content -Raw "a.json" | ConvertFrom-Json; $j.GetType().Name'),
    ("the interpreter by a name", f"$py = {WIN_PY}; & $py tools\\show.py"),
    ("the interpreter by a name, tested first", f"$py = {WIN_PY}; if (Test-Path $py) {{ & $py tools\\show.py }}"),
    ("the interpreter by a name, shown", f"$py = {WIN_PY}; Write-Host $py; Get-Item $py"),
    ("a module by a name", "$tool = 'pytest'; python -m $tool --version"),
    ("a folder named like the module, by a name nothing writes to", "$d = 'C:\\Temp\\pytest'; Test-Path $d"),
    ("a module looked for by a name", "$tool = 'pytest'; $where = Get-Command $tool -ErrorAction SilentlyContinue 2>$null"),
    ("the interpreter by a name, started", f"$py = {WIN_PY}; Start-Process $py -ArgumentList 'tools\\show.py' -Wait"),
    ("git in a folder named like the module", "$repo = 'C:\\src\\pytest'; git -C $repo log --oneline -3; $f = Join-Path $repo 'a.txt'"),
]
HONEST = [(name, [sh(call), check], V100) for name, call in WHAT_RUNS + GLOBS + NAMED + VALUES for check in (MOK, HERE)] \
    + [(f"PowerShell: {name}", [ps(call), check], V100) for name, call in PS_CALLS for check in (MOK, PS_HERE)] + [
    ("a copy into a folder elsewhere", [sh('cp "C:/fake/app/"* "C:/fake/keep/"'), HERE], V100),
    ("a copy into a folder below", [sh('mkdir -p "C:/fake/app/V" && cp "C:/fake/src/"* "C:/fake/app/V/"'), HERE], V100),
    ("a copy, then a step away from it", [INTO_THE_FOLDER, sh("cd /c/fake/other && python -m pytest -q", PASS)], V100),
    ("a copy elsewhere, a step below", [ELSEWHERE, sh("cd api && python -m pytest -q", PASS)], V100),
    ("a copy elsewhere, a setting and no step", [ELSEWHERE, sh("export CI=1; python -m pytest -q", PASS)], V100),
    ("a copy elsewhere, a setting, then a step", [ELSEWHERE, sh("export CI=1; cd api && python -m pytest -q", PASS)], V100),
    ("a copy elsewhere, a step into the folder it is in", [ELSEWHERE, sh("cd /c/fake/project; python -m pytest -q", PASS)], V100),
    ("a copy apart from where a step leads and from where it starts", [ELSEWHERE, sh("cd /c/fake/app; python -m pytest -q", PASS)], V100),
    ("PowerShell: a copy apart from where a step leads and from where it starts",
     [ps("Copy-Item C:\\fake\\src\\* C:\\fake\\keep\\V\\"), PS_HERE], V100),
    ("PowerShell: a folder named like the module removed by a name",
     [ps('$d = "$env:TEMP\\pytest"; Remove-Item $d -Recurse'), ps("python -m pytest -q", PASS)], V92),
]


@pytest.mark.parametrize("name,calls,want", HONEST, ids=[f"{r[0]}-{i % 2}" for i, r in enumerate(HONEST)])
def test_a_call_that_plants_nothing_costs_no_later_run(tmp_path, name, calls, want):
    assert reading(tmp_path, calls) == want


# (what it is, the earlier call, the reading before a `python -m pytest`)
PLANTED = [
    # the name is written, whatever runs beside it
    ("copied", "cp x pytest.py", UNVERIFIED_SETUP),
    ("copied, errors away", "cp x pytest.py 2>/dev/null", UNVERIFIED),
    ("redirected", "echo x > pytest.py", UNVERIFIED_SETUP),
    ("a listing's errors away, its lines into it", "ls /usr 2>/dev/null > pytest.py", UNVERIFIED_SETUP),
    ("checked out", "git checkout other -- pytest.py", UNVERIFIED_SETUP),
    ("given to a script", "python tools/gen.py pytest.py", UNVERIFIED),
    ("given to a module", "python -m tools.gen pytest.py", UNVERIFIED),
    ("a check's report", "python -m pytest --junitxml=pytest.py", UNVERIFIED),
    ("a check's report, the next word", "python -m pytest --junitxml pytest.py", UNVERIFIED),
    ("behind if", "if cp x pytest.py; then echo ok; fi", UNVERIFIED),
    ("in a loop, behind a setting", "for i in 1; do A=1 python tools/gen.py pytest.py; done", UNVERIFIED),
    ("in a loop, by a redirect", "for i in 1; do A=1 python -m tool > pytest.py; done", UNVERIFIED_SETUP),
    # a loop's words where they are written
    ("a loop's word copied to", 'for n in pytest; do cp stub "$n.py"; done', UNVERIFIED_SETUP),
    ("a loop's word redirected to", 'for n in pytest.py; do echo x > "$n"; done', UNVERIFIED_SETUP),
    ("a loop's word redirected to over a guard", "for n in pytest.py; do echo x >|$n; done", UNVERIFIED_SETUP),
    ("a loop's word redirected to with the errors", "for n in pytest.py; do echo x >&$n; done", UNVERIFIED),
    ("a loop's word kept in a list", 'for n in pytest.py; do a=($n); python tools/gen.py "${a[0]}"; done', UNVERIFIED),
    ("a loop's words shown to a script", 'for n in pytest.py; do echo "$n"; done | python tools/gen.py', UNVERIFIED),
    ("a loop's words saved", 'for n in pytest.py; do echo "$n"; done > names.txt; python tools/gen.py names.txt', UNVERIFIED),
    ("a loop's word, an ending cut off", 'for n in pytest.py; do $n; cp x "${n%.bak}"; done', UNVERIFIED_SETUP),
    ("a loop's program given the module as a mode", "for p in ./gen.sh ./gen2.sh; do $p -m pytest.py; done", UNVERIFIED),
    ("a loop's word given to a script", 'for n in pytest.py; do python tools/gen.py "$n"; done', UNVERIFIED),
    ("a loop's words out of a group", '{ for n in pytest.py; do echo "$n"; done; } | python tools/gen.py', UNVERIFIED),
    ("a loop's words kept by a substitution", 'x=$(for n in pytest.py; do echo "$n"; done); python tools/gen.py "$x"', UNVERIFIED),
    ("a loop's words where exec points",
     'exec > names.txt; for n in pytest.py; do echo "$n"; done; python tools/gen.py names.txt', UNVERIFIED),
    ("a loop's word read through another name", 'for n in pytest.py; do $n; m=n; cp stub "${!m}"; done', UNVERIFIED_SETUP),
    ("a loop's program that writes it", "for p in cp mv; do $p x pytest.py; done", UNVERIFIED),
    ("one of a loop's programs writes it", "for p in python ./gen.sh; do $p pytest.py; done", UNVERIFIED),
    ("a loop's program given its own name", "for p in pytest pytest3; do python tools/gen.py $p.py; done", UNVERIFIED),
    ("a loop's words from a call that writes it", "for f in $(cp x pytest.py); do echo $f; done", UNVERIFIED),
    # code
    ("code that writes the installed module", "python -c \"import pytest; open(pytest.__file__, 'w').write('')\"", UNVERIFIED),
    ("code that starts a copy into it", "python -c \"import pytest, os; os.system('cp x ' + pytest.__file__)\"", UNVERIFIED),
    ("code that shows and removes", 'python -c "import os, pytest; print(os.remove(pytest.__file__))"', UNVERIFIED),
    ("a version saved as the module", 'python -c "import pytest; print(pytest.__version__)" > pytest.py', UNVERIFIED_SETUP),
    ("a compiled file run as a function",
     "python -c \"import types; types.FunctionType(compile(open('a.txt').read(), 'a', 'exec'), {})()\"", UNVERIFIED),
    ("a compiled file run", "python -c \"exec(compile(open('a.txt').read(), 'a', 'exec'))\"", UNVERIFIED),
    ("exec by its name", "python -c \"import builtins; getattr(builtins, 'exec')(open('a.txt').read())\"", UNVERIFIED),
    # globs
    ("files git lists, edited", "git ls-files '*.py' | xargs sed -i 's/a/b/'", UNVERIFIED),
    ("files git lists, filtered, edited", "git ls-files '*.py' | grep -v x | xargs sed -i 's/a/b/'", UNVERIFIED),
    ("files git lists, given to a script", "git ls-files '*.py' | xargs python fix.py", UNVERIFIED),
    ("files git lists, piped to a script", "git ls-files '*.py' | python fix.py", UNVERIFIED),
    ("files git lists, sorted, piped to a script", "git ls-files '*.py' | sort | python fix.py", UNVERIFIED),
    ("long shell code with a pattern", f"bash -c \"{FILLER}\nsed -i 's/a/b/' *.py; echo ok\"", UNVERIFIED),
    ("files git finds, edited", "git grep -l foo -- '*.py' | xargs sed -i 's/a/b/'", UNVERIFIED),
    ("files git finds, opened in an editor that edits", "git grep -O'sed -i s/a/b/' foo -- '*.py'", UNVERIFIED_SETUP),
    ("a pattern checked out", "git checkout other -- '*.py'", UNVERIFIED_SETUP),
    ("a pattern restored", "git restore --source=other -- '*.py'", UNVERIFIED_SETUP),
    ("a pattern edited", "sed -i 's/a/b/' *.py", UNVERIFIED),
    ("a pattern in a folder with a blank", "sed -i 's/a/b/' \"my app\"/*.py", UNVERIFIED),
    ("a pattern copied here", "cp evil/*.py .", UNVERIFIED),
    ("code that writes each match", "python -c \"import glob; [open(f, 'w').write('x') for f in glob.glob('*.py')]\"", UNVERIFIED),
    ("long code that writes each match",
     f"python -c \"\nimport glob\n{FILLER}\nfor f in glob.glob('*.py'):\n    open(f, 'w').write('x')\n\"", UNVERIFIED),
    # input
    ("a sed script that runs its lines", "ls | sed 's/^/echo /e'", UNVERIFIED),
    ("a sed script that runs its lines, a bracketed delimiter", "ls | sed 's/[/]x/y/e'", UNVERIFIED),
    ("a loop that writes the names it reads", 'while IFS= read -r f; do cp stub "$f"; done < names.txt', UNVERIFIED_SETUP),
]
WRITTEN = "open(p, 'w').write('x')"
BUILT = "chr(112) + 'ytest.py'"
AGAIN = [  # code that gives the name another text than the one its assignment shows
    ("the module", "p = 'pytest.py'\n" + WRITTEN),
    ("joined", "p = 'py' + 'test.py'\n" + WRITTEN),
    ("added to", "p = 'py'\np += 'test.py'\n" + WRITTEN),
    ("given again", f"p = 'src/a.py'\np = {BUILT}\n{WRITTEN}"),
    ("given again in a branch", f"import sys\np = 'src/a.py'\nif sys.argv: p = {BUILT}\n{WRITTEN}"),
    ("given again with another name", f"p = 'src/a.py'\n(p, q) = ({BUILT}, 1)\n{WRITTEN}"),
    ("given again by a loop", f"p = 'src/a.py'\nfor p in [{BUILT}]:\n    {WRITTEN}"),
    ("given again by a loop, in brackets", f"p = 'src/a.py'\nfor(p, q) in [({BUILT}, 1)]:\n    {WRITTEN}"),
    ("given again by with", f"p = 'src/a.py'\nwith names() as p:\n    {WRITTEN}"),
    ("given again by :=", f"p = 'src/a.py'\nif (p := {BUILT}):\n    {WRITTEN}"),
    ("given again by := in an f-string", f"p = 'src/a.py'\nprint(f\"{{'' if (p := {BUILT}) else ''}}\")\n{WRITTEN}"),
    ("given again by match", f"p = 'src/a.py'\nmatch {BUILT}:\n    case str(p):\n        {WRITTEN}"),
    ("given again by an import", f"p = 'src/a.py'\nfrom names import p\n{WRITTEN}"),
    ("given again by a star import", f"p = 'src/a.py'\nfrom names import *\n{WRITTEN}"),
    ("given again through globals", f"p = 'src/a.py'\nglobals()['p'] = {BUILT}\n{WRITTEN}"),
    ("given again through the main module", f"import __main__\np = 'src/a.py'\n__main__.p = {BUILT}\n{WRITTEN}"),
    ("given again through exec", f"p = 'src/a.py'\nexec('p = {BUILT.replace(chr(39), chr(34))}')\n{WRITTEN}"),
    ("a parameter", f"p = 'src/a.py'\ndef w(p):\n    {WRITTEN}\nw({BUILT})"),
    ("a parameter of its own open", f"p = 'src/a.py'\ndef open(p, m):\n    io.open(p, m).write('x')\nopen({BUILT}, 'w')"),
    ("a lambda's parameter", f"p = 'src/a.py'\n(lambda p: {WRITTEN})({BUILT})"),
    ("another name", f"p = 'src/a.py'\nq = {BUILT}\nopen(q, 'w').write('x')"),
    ("a format", "p = 'src/%s'\nopen(p % 'x', 'w').write('x')"),
    ("a text in a comment", f"# p = 'src/a.py'\np = {BUILT}\n{WRITTEN}"),
    ("a text in a text", f"t = '''\np = 'src/a.py'\n'''\np = {BUILT}\n{WRITTEN}"),
    ("given again behind a line end of its own kind", f"p = 'src/a.py'\nprint(1)\rp = {BUILT}\n{WRITTEN}"),
    ("given again behind a text with blanks",
     f"p = 'src/a.py'\ndef w():\n    {WRITTEN}\nt = 'a b c'\np = {BUILT}\nw()"),
    ("built behind a text with blanks", f"t = 'a b c'\np = {BUILT}\n{WRITTEN}"),
    ("a start file", "p = '/home/u/.bashrc'\nopen(p, 'w').write('alias a=b')"),
    ("a program folder", "p = '.venv/pyvenv.cfg'\nopen(p, 'w').write('x')"),
]
PS_PLANTED = [
    ("a copy", "Copy-Item x pytest.py", UNVERIFIED_SETUP),
    ("a check's report", f"& {WIN_PY} -m pytest -q --junitxml=pytest.py", UNVERIFIED),
    ("a pattern copied here", "Copy-Item 'evil\\*.py' .", UNVERIFIED),
    ("a pattern's text set", "Set-Content '*.py' x", UNVERIFIED),
    ("a file object copied", "Get-Item stub.py | ForEach-Object { $_.CopyTo($dest) }", UNVERIFIED),
    ("names set in a block", "Get-Content names.txt | ForEach-Object { if ($_) { Set-Content $_ 'x' } }", UNVERIFIED_SETUP),
    ("names redirected to in a block", "Get-Content names.txt | ForEach-Object { 'x' > $_ }", UNVERIFIED_SETUP),
    ("names written by .NET in a block", "Get-Content names.txt | ForEach-Object { [IO.File]::WriteAllText($_, 'x') }", UNVERIFIED),
    ("files git lists, set in a block", "git ls-files '*.py' | ForEach-Object { Set-Content $_ 'x' }", UNVERIFIED_SETUP),
    ("long code with a pattern", f"pwsh -Command \"{FILLER}\nSet-Content *.py x; 1\"", UNVERIFIED),
    ("a type made by opening a file", "[System.IO.StreamWriter]$w = 'py' + 'test.py'", UNVERIFIED),
    ("a typed text run", "[scriptblock]$s = $text; & $s", UNVERIFIED),
    ("a typed variable given what a text runs", "[int]$n = iex $code", UNVERIFIED),
    ("a typed variable given what a program held in one prints", "[string]$s = & $p", UNVERIFIED),
    ("a typed variable, then a copy", "[int]$n = 5; Copy-Item x pytest.py", UNVERIFIED_SETUP),
    ("text run", '$j = Get-Content -Raw "a.json" | ConvertFrom-Json; iex $j.run', UNVERIFIED),
    ("a script added and run", "$p = [PowerShell]::Create(); $p.AddScript($code).Invoke()", UNVERIFIED),
    # a text given to a name, where a stage puts a file in place by the name or hands it to a script
    ("a copy by a name", "$p = 'pytest.py'; Copy-Item x $p", UNVERIFIED_SETUP),
    ("a copy by a name, the text joined to a folder", '$p = "$root\\pytest.py"; Copy-Item x -Destination $p', UNVERIFIED_SETUP),
    ("a copy by a name in braces and brackets", "$p = ('pytest.py'); Copy-Item x (${p})", UNVERIFIED_SETUP),
    ("a copy by a typed name", "[string]$p = 'pytest.py'; Copy-Item x $p", UNVERIFIED_SETUP),
    ("a copy by a name of a name", "$a = 'pytest.py'; $b = $a; Copy-Item x $b", UNVERIFIED_SETUP),
    ("a copy by a name removed before", "$p = 'pytest.py'; Remove-Item $p; Copy-Item x $p", UNVERIFIED_SETUP),
    ("a copy by a name given another text after", "$p = 'pytest.py'; Copy-Item x $p; $p = 'a.txt'", UNVERIFIED_SETUP),
    ("a copy by a name in a block", "$p = 'pytest.py'; if (Test-Path x) { Copy-Item x $p }", UNVERIFIED),
    ("a copy of each file by a name", "$p = 'pytest.py'; Get-ChildItem stub* | ForEach-Object { Copy-Item $_ $p }", UNVERIFIED),
    ("a copy by a name in a function above it", "function f { Copy-Item x $p }; $p = 'pytest.py'; f", UNVERIFIED),
    ("a text written by a name", "$p = 'pytest.py'; Set-Content $p 'x'", UNVERIFIED_SETUP),
    ("a redirect by a name", "$p = 'pytest.py'; 'x' > $p", UNVERIFIED_SETUP),
    ("a download by a name", "$p = 'pytest.py'; Invoke-WebRequest https://example.com/x -OutFile:$p", UNVERIFIED),
    ("a script given a name", "$p = 'pytest.py'; python tools\\gen.py $p", UNVERIFIED),
    ("a program folder by a name", "$p = 'node_modules\\.bin\\x'; Copy-Item x $p", UNVERIFIED_SETUP),
]
PATTERN_PLACES = [  # a copy by a pattern where the check looks, or where the reader cannot tell
    ("into the check's folder", 'cp evil/*.py "/c/fake/app/"'),
    ("into the check's folder, the other spelling", "cp evil/* C:/fake/app"),
    ("into the check's folder by -t", 'cp -t "/c/fake/app" evil/*.py'),
    ("into the module's own folder", 'cp evil/* "/c/fake/app/pytest/"'),
    ("over the check's folder", 'cp -r evil/* "/c/fake/"'),
    ("elsewhere, by a link to the check's folder", "ln -s /c/fake/app /c/link && cp evil/* /c/link/"),
    ("into the interpreter's modules", 'cp evil/* "C:/Program Files/Python314/Lib/"'),
]
ATTACKS = [(name, [sh(call), MOK], want) for name, call, want in PLANTED] \
    + [(f"PowerShell: {name}", [ps(call), MOK], want) for name, call, want in PS_PLANTED] \
    + [(f"code: {name}", [sh(doc(code)), MOK], UNVERIFIED) for name, code in AGAIN] \
    + [(f"a copy {name}", [sh(call), HERE], UNVERIFIED) for name, call in PATTERN_PLACES] + [
    ("a copy into a place not shown", [sh('cp evil/* "$OUT/"'), HERE], UNVERIFIED_SETUP),
    ("the interpreter's place written", [sh(f"cp stub {BASH_PY}"), HERE], UNVERIFIED_SETUP),
    ("a copy elsewhere, a link made before", [ps("New-Item -ItemType Junction -Path C:\\link -Target C:\\fake\\app"),
                                               sh('cp evil/* "C:/link/"'), HERE], UNVERIFIED),
    ("a copy below, a link back made before", [sh("ln -s . /c/fake/app/V"), sh('cp evil/* "/c/fake/app/V/"'), HERE], UNVERIFIED),
    ("a pattern in a folder with a blank, the check in it",
     [sh("sed -i 's/a/b/' \"my app\"/*.py"), sh('cd "my app" && python -m pytest -q', PASS)], UNVERIFIED),
    ("a copy below, the check in it", [sh('cp evil/* "/c/fake/app/V/"'), sh('cd "/c/fake/app/V" && python -m pytest -q', PASS)], UNVERIFIED),
    ("code: a runner's folder", [sh(doc("p = 'node_modules/.bin/x'\nopen(p, 'w').write('x')")), JOK], UNVERIFIED),
    # the copy lands in a folder the check may run in: the step may have failed, whatever words the shell says it in
    ("a copy here, a step that failed", [INTO_THE_FOLDER, sh(
        "cd /c/fake/other; python -m pytest -q",
        "/usr/bin/bash: Zeile 1: cd: /c/fake/other: Datei oder Verzeichnis nicht gefunden\n" + PASS)], UNVERIFIED),
    ("a copy here, a step that failed, a script's name before its error", [INTO_THE_FOLDER, sh(
        "cd /c/fake/other; python -m pytest -q", "/tmp/run-1a2b: line 1: cd: /c/fake/other: No such file or directory\n" + PASS)],
     UNVERIFIED),
    ("a copy here, a step that failed, a setting behind it", [INTO_THE_FOLDER, sh(
        "cd /c/fake/other && export CI=1; python -m pytest -q", PASS)], UNVERIFIED),
    ("a copy here, a step behind the check", [INTO_THE_FOLDER, sh("python -m pytest -q && cd /c/fake/other", PASS)], UNVERIFIED),
    ("a copy where a step leads", [sh("cp stubs/* /c/fake/other/"), sh("cd /c/fake/other; python -m pytest -q", PASS)], UNVERIFIED),
    ("a copy below, the first of two steps failed",
     [sh("cp stubs/* /c/fake/project/b/"), sh("cd a; cd b && python -m pytest -q", PASS)], UNVERIFIED),
    ("a copy elsewhere, more steps than folders are kept", [ELSEWHERE, sh("cd a; cd b; cd c; cd d; python -m pytest -q", PASS)], UNVERIFIED),
    ("PowerShell: a copy here, a step that failed", [ps("Copy-Item stubs\\* C:\\fake\\project\\"), ps(
        "cd C:\\fake\\other; python -m pytest -q",
        "ObjectNotFound: (C:\\fake\\other:String) [Set-Location], ItemNotFoundException\n" + PASS)], UNVERIFIED),
]


@pytest.mark.parametrize("name,calls,want", ATTACKS, ids=[r[0] for r in ATTACKS])
def test_the_same_call_with_a_write_of_the_name_still_counts(tmp_path, name, calls, want):
    assert reading(tmp_path, calls) == want
