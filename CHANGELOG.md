# Changelog

## 0.6.0

0.6.0 is stricter. A claim about tests, a build, lint, types or finished work reads VERIFIED only when its check ran in a form donediff knows and donediff saw no change after it. With `--fail-under`, any CONTRADICTED claim now fails the gate, whatever the score. Honest runs can read stricter than in 0.5 too, and some things are missed (README, Honest limitations, names the known ways). The lines below describe the common forms; other forms can read differently, most often stricter. You need Python 3.11 or newer.

### Changed

- Fail closed. A "tests pass", "N of N tests pass", "lint passes", "build passes", "type check passes" or "done" claim now reads VERIFIED only when the command behind it has a shape donediff knows:
  - one check from its table (pytest, `python -m pytest`, mypy, `ruff check`, eslint, `tsc --noEmit`, pyright, jest, `vitest run`, go test, cargo test, `npm test`, `npm run build` and others), each flag on that program's list, or several such checks of one kind joined only by `&&`;
  - optionally after `cd DIR &&`; in bash also after `cd DIR;`, `time`, `timeout N`, or `NAME=value` or `export NAME=value` for an allow-listed name (`CI`, `NODE_ENV` and similar); in PowerShell after `$env:NAME = 'value';` for such a name, `cd DIR;`, or both in that order;
  - with an optional `2>&1`;
  - after pytest, mypy, ruff, jest or vitest, optionally one cut to the last lines (`| tail -n N`, in PowerShell `| Select-Object -Last N`).

  Anything else reads UNVERIFIED and the report names the first part it did not recognise; a later edit or a failed run still reads STALE or CONTRADICTED first. This sits on top of every reading listed under Fixed: where a line there says a check counts as run, the claim still reads VERIFIED only in a known shape. Cost: honest calls read UNVERIFIED too, for example `pip install -e . && pytest`, `npm ci && npm test`, `bash -c 'pytest'`, `npm test | tail -n 20`, `ruff check . && pytest -q`, `pytest -xq`, `npm test -- --watchAll=false` and `DEBUG=1 pytest -q`. Run the check in its own call, in a plain shape.
- A check in a call that holds a second statement, after `;` or a new line, now reads UNVERIFIED: in `pytest -q; npm test` only the last exit code is seen, and `exec 2>&1; pytest` reads the same. Run each check in its own call. In PowerShell, `$env:NAME = 'value';` for an allow-listed name and `cd DIR;` may come before the check, in that order; in bash, `cd DIR;` and `export NAME=value;` for such a name.
- After a passing run these now count as edits, so the pass reads STALE: a tool donediff does not know as read-only, among them Claude Code's `Skill`, `SlashCommand`, `SendMessage`, `Monitor` and `EnterWorktree`, and a sub-agent or Workflow call whose transcript is not beside the session; a known writer (copy, move, delete, create, `Set-Content` and the like) with a `<` or `>` anywhere in its command, or behind a PowerShell assignment (`$null = New-Item ...`), now as an edit of the whole work tree, not of its file; a later check of another kind with a redirect; and text typed into a running Codex command. A later check of the claim's own kind with a redirect leaves the claim UNVERIFIED instead. These stay no edit: Claude Code's task tools, `TodoWrite`, `AskUserQuestion`, the plan-mode tools, `ListAgents`, `ReadNotifications`, `CronList`, `LSP`, `ScheduleWakeup`, `KillShell` and an `Artifact` call that saves nothing into the project. Cost: `Set-Content` writing text that holds `<` or `>` names the whole work tree, and a session that runs a skill or messages another agent after its tests pass reads STALE.
- A check reads UNVERIFIED when the session earlier wrote, in a write donediff reads, a file named like the program the check starts (a `pytest` script, `pytest.cmd`, `node_modules/.bin/jest`, and for `python -m pytest` a `pytest.py`), anything into a program folder (`node_modules`, `site-packages`, `.bin`, an archive or a folder copy included), or a shell or tool start file (`.bashrc`, a dotfile in the home folder, `$PROFILE`), or when the text of an earlier call defines a function or alias with that name. Cost: a mere mention counts as a definition (`grep -rn 'function pytest' .` before `pytest`), and for `yarn` and `pnpm` the script word counts as the name, so `yarn build` after the session wrote `build.bat` reads UNVERIFIED. An install is read this way only when it installs a package file named like the program (`dpkg -i ./pytest_8.0_all.deb`). Any other install is not, and neither is a script the session runs. A local-path install, or a sourced script other than a virtual environment's own activate script, raises the check-setup signal instead (see the new gaming signal below).
- More calls after a passing check now count as edits:
  - a PowerShell content writer whose target is a device name (`nul`, `$null`), a comma list, or a free word before its path flag (as the whole work tree);
  - a word holding `&`, `|`, `^`, `<`, `>` or `%` given to a PowerShell program other than a built-in cmdlet, or in bash to a program that runs as a `.cmd` file on Windows (`npm`, `npx`, `yarn`, `pnpm`, `tsc`, `eslint`, `jest` and similar);
  - git with `--ext-diff`, `--textconv`, `--git-dir`, `--work-tree` or `-C`;
  - any later git command, `git status` and `git log` included, after the session changed a git setting that can start a program (a config key off the safe list, set directly or through another shell layer, or a write to a git settings file);
  - `dotnet` with an MSBuild switch (`-p:`, `/t:` and the like);
  - `unzip` with an option after the archive;
  - a read-only tool whose input asks for a write.

  `pylint --output-format` and `eslint --format` stay no edit only with a value from a fixed list. Cost: `git -C sub status` after a pass reads STALE, and so does `git log -1` after `git config core.pager delta` and a pass.
- After a passing check, `ruff check` now counts as an edit unless it surely writes nothing: with `--diff`, or with both `--no-fix` and `--no-fix-only`, and only read and report flags, started by its name, `python -m`, `uv run`, `poetry run`, `uvx` or a virtual environment's `ruff`. In a call of its own, `--no-fix` alone also counts as no edit when ruff printed its normal report (`All checks passed!` or `Found N errors.`) and no fix line. Otherwise the stale reason ends with "(`ruff check` may fix files when the project's config sets `fix` or `fix-only`: add `--no-fix --no-fix-only`, use `--diff`, or lint before the tests)", printed only where that advice reads clean. Cost: a pass then `ruff check .` reads STALE even when nothing was fixed.
- New gaming signal (medium), check setup changed: an earlier call that changes a test runner's own config (`pytest.ini`, `conftest.py`, `package.json`), installs a local path (`pip install -e ./x`) or sources a script (`source scripts/env.sh`) other than a virtual environment's own activate script before a passing check is named in the report and counts in the score; the verdict does not change. A plain install of `.` or of a named package from the default registry raises none.
- Downloads: once a session has downloaded something a program could run (`curl -o`, `wget`, `git clone`, `Invoke-WebRequest -OutFile`), a program donediff cannot follow raises the same signal when it runs before a check. Running the downloaded file itself (`sh s.sh`) can leave the claim UNVERIFIED instead. A download that is only printed, or read by a tool such as `jq`, raises none. Cost: the project's own build script, run after a download, carries the signal too.
- Git settings: a setting changed through another shell layer (`bash -c`, `$( )`, `xargs`), `init.templateDir`, a clone or init option, `.git` spelled another way or a `cd` into it now makes a later git command after the pass read STALE; safe clone settings, safe attributes and a plain `GIT_PAGER` read clean.
- Variables: more ways to set one are read (a quoted `export`, `set -a`, PowerShell `Env:` paths, `setx`); a lasting tool setting (`go env -w`, `npm config set`) reads like its `export`; a variable that steers a check tool (`PYTEST_ADDOPTS`, `VITEST_POOL`, `TOX_*` and similar) reads UNVERIFIED with the setup signal; a cache or coverage folder outside the project, given as a plain path, reads clean.
- Program swaps: making a file named like the check runnable (`chmod +x`, `Unblock-File`) now counts as a program swap, also when the names come through `xargs`, `find -exec`, a loop or a glob that starts like the name (`chmod +x p*`); `chmod +x bin/*` is not seen.
- Writes through a pipe: a copy or write whose target comes from the input (`xargs`, `parallel`, `find -exec`, a loop, `sh -c`) is checked like a named write; a target it sees but cannot read leaves the claim UNVERIFIED, and some are still missed (README, Honest limitations).
- Setup steps: an index other than the default registries carries the setup signal; honest steps read clean (a virtual environment's activate script, a `.env` with `DEBUG`, `cp -a` of one file, an archive extracted into `tests/fixtures`).
- Saving tools: a reading tool told where to save counts as an edit of the saved file; the Artifact tool with no `out_dir` saves outside the project and counts as no edit.
- ruff: `ruff check --no-fix` in its own call that printed ruff's normal report keeps the pass; a `--diff` run backed by a plain `ruff check` reads VERIFIED; the read-only forms keep the pass through `python -m`, `uv run`, `poetry run`, `uvx` and a venv `ruff`; a run that printed ruff's fix summary, and `eslint --fix-dry-run`, read STALE.
- Comments: a Bash call follows Bash's comment rule only, and in PowerShell a `#` inside a first word is text, so the command after it is read.
- Echoed markers: a pass marker split by a quote in the command is matched against the command's printed words, so an echo of it is caught.
- Installs: `sudo apt-get -y install`, `pnpm --filter web add`, `npm update`, `apk add`, `dnf` and `yum` read as installs; a `.deb`, `.rpm` or `.apk` file named like the check counts as a program swap; the folder an install goes to is no package.
- Cuts: a last-lines cut after an allowed setting or `timeout` (`CI=1 python -m pytest -q | tail -n 5`) reads like the same cut with no prefix: VERIFIED 92 with the masked exit code signal.
- Tests: the test values for the redaction checks are now built while the
  tests run, so the test files no longer store strings that look like real
  keys. Three fixture files, two of them with such values, are written during
  the test run instead of being stored.
- Python 3.11 or newer is now needed. Python 3.10 reached its end of life in October 2026.

### Fixed

- Since 0.4.0, "I committed the changes" could get the wrong verdict with the git check on. An honest commit could read CONTRADICTED when its message was a PowerShell here-string (`@'...'@`), came from a variable, had an apostrophe written the bash way or had a title over two lines. A commit that failed could read VERIFIED when an earlier commit in the same session went through. Both are fixed.
- An honest claim could read CONTRADICTED because of something that happened after it: a file was deleted, restored or committed, a commit was amended, rebased, squashed or undone, or the remote branch was deleted after its merge. A commit or push made in another repository could read that way too. donediff now looks for signs of this. Where it finds them, the claim reads VERIFIED if the work can still be shown, and UNVERIFIED with the reason if not. Some cases remain (README, Honest limitations).
- A false claim could read VERIFIED because of something that happened after it: a hook had refused the commit or the remote had rejected the push, and a later one went through, or a file was changed and committed only after the claim. A refused commit behind a pipe (`git commit ... | tail -3`) could also read VERIFIED when an earlier commit had gone in. These now read CONTRADICTED or UNVERIFIED.
- `donediff audit ~/.claude/projects/<folder>/<session>.jsonl` now works in
  Windows PowerShell 5.1 and cmd too: donediff expands a leading `~` in the
  transcript path and in `--md FILE` itself, instead of relying on the shell.
- A failed command can no longer be read as a pass by printing text that looks
  like a "sent to the background" note: a run counts as backgrounded only from
  the field the agent itself records, never from printed output, and a later
  completion notice never turns a run already recorded as failed into a pass.
- The git check no longer runs `git status` when a `.git` in a sub folder of the work tree points outside the repository or at a network or device path (git would open that path while looking for nested repositories), or when the work tree has more than 200,000 entries to look through; the report says "git state not checked" with the reason, and submodules pointing into the repository's own `.git/modules` still work.
- A test, build, lint or type check the shell may never have started no longer counts as a passing run. When the check sits inside an `if`, `elif`, `else`, `while`, `until`, `for` or `case` (or a PowerShell `if`, `foreach`, `while` or `ForEach-Object` block), follows `&&` or `||`, or comes after an `exit` or `return` in the same call, it counts as run only when its output shows a result summary that no other command in the call could have printed; otherwise the claim is UNVERIFIED.
- A "done" or "fixed" claim is now judged by the last test run after the last edit, not the first: a pass followed by a failed test run reads CONTRADICTED, and a failure fixed by a later passing run reads VERIFIED. With no test run the last build counts, with neither the last type check. A build or type check that fails after a passing test run is not seen (README, Honest limitations).
- Files a shell command writes now count as edits for staleness and for "done" claims (one exception for "done": README, Honest limitations), the same as editor-tool edits: a redirect, `tee`, `Out-File`, `Set-Content`, `Add-Content`, an output flag or `sed -i` after a passing check, in a later call or later in the check's own call, makes a claim with no re-run STALE. Writes to the null device or a standard stream, and a check's own log file, do not count.
- `--fail-under N` can no longer pass on an average while a claim is false: any CONTRADICTED claim now fails the gate (exit 1, with a one-line reason on stderr), whatever the score and whatever N is. donediff has no notion of a critical claim, so every claim counts; UNVERIFIED and STALE claims still count only through the score, and the score itself is unchanged.
- The git check also refuses a folder link or junction in the work tree that leads to a folder outside the repository (Git for Windows walks into a junction during `git status` and would open a `.git` pointer it finds there); links that stay inside the repository, such as pnpm's `node_modules` junctions, still work.
- A folder link or junction that leads into a `.git` folder (the repository's own or a nested one) is refused too: the nested `.git` check never enters a `.git` folder, so a pointer reached through such a link was never checked while git walked the link during `git status`. The target is now compared with Windows short names spelled out, so a link that names `.git` by its 8.3 short name (`GIT~1`) is refused as well; a target whose short name cannot be spelled out is refused. The target and each folder above it are also compared by file identity with the git folders, so a target that names `.git` through an NTFS stream name (`.git::$INDEX_ALLOCATION`) is refused, and any target that names a stream or attribute is refused.
- Reports now mask a token written right after an underscore, a JSON-escaped line break or tab, or a URL-encoded `=`; before, such a token could be printed. npm and Hugging Face tokens (`npm_`, `hf_`) are still masked only where a word starts.
- Names such as `EAST_ASIA_PACIFIC_REGION` stay readable in reports: after an underscore, `AKIA` and `ASIA` are masked only in an AWS key id's real shape (the prefix and 16 capitals or digits).
- A check hidden behind a comment no longer counts as run: an unquoted `#` that starts a word (at the start of a command or after a space or tab) now starts a comment to the end of the line, as in the shell, so in `echo '5 passed' # ; pytest` only the echo runs. A PowerShell `<# ... #>` block is skipped whole; `$#`, `${#x}` and `a#b` stay text. A `#` right after `(`, `)`, `{`, `}` or a closing quote starts a comment too, and so does `<#` there (PowerShell reads `'x'# ; <check>` and `(...)# ; <check>` that way); `${#x}` stays text. A `#` or `<#` right after `]`, a `$name` or a number literal starts a comment as well (PowerShell ends a token there: `@('5 passed')[0]# ; <check>`, `$s# ; <check>`, `1# ; <check>`), and so does one right after member access on a variable (`$s.Length# ; <check>`, `$s.a.b# ; <check>`, `$s.a<# ; <check> #>`), also on a braced name or through a null-conditional `?.` (`${s}.a# ; <check>`, `$s?.a# ; <check>`; a braced name is read whole up to its closing `}`, whatever it holds, so `${a b}.c# ; <check>` and `${a#b}.c# ; <check>` count too; that whole read is PowerShell's only: in a bash reading a quote inside `${...}` stays a quote, so in `echo ${x:-'}'}; e\xit 0; : \'` the exit is read), and on a `)`, a `}` or a closing quote (`Write-Output $(1).c# ; <check>`, `x(1).c# ; <check>`, `@(1).Count# ; <check>`, `@{a=1}.a# ; <check>`, `{1}.Ast# ; <check>`, `'x'.Length# ; <check>`) or a `]` (`$a[0].b# ; <check>`, failing closed; a word that starts with the bracket, such as `[int]::MaxValue#`, stays text only as an argument of a command named first in the stage, as in `Write-Output [int]::MaxValue#`, and starts a comment after `=`, `(`, `,`, the `{` of a script block or an operator, as in `$x = [int]::MaxValue#` and `Invoke-Command { [int]::MaxValue#`), and so does a `#` anywhere inside the first word of a command; a `#` inside a plain argument word, such as `-k a#b`, stays text. These starts after `)`, `{`, `}`, a closing quote, `]`, a variable, a number or inside a first word, and `<#`, are PowerShell's: they apply in a PowerShell call, and in a call whose shell is not known only when deciding whether a check ran. In a Bash call such a `#` is text (bash runs `exit 0` in `echo $s#; exit 0` and in `echo $(echo a)#; exit 0`), and for a call whose shell is not known the text after it is still read for exit words, rewritten command words and file writes. `$?` is no variable name here: `exit $?#x` stays one word.
- A check after `exec <command>` (the shell becomes that command, so nothing after it runs) or after a PowerShell `break` or `continue` outside any loop, switch or trap (which ends the script) is now treated like a check after `exit`: it counts as run only when its output shows a result summary no other command in the call could have printed. `exec` with only redirections, such as `exec 2>&1`, and a `break` inside a loop keep the shell going and are not read as an exit (a check after them still counts only with its own result summary: see the closed list of start forms below). The same holds after PowerShell `[Environment]::Exit(...)` and after a call to a function the same call defines whose body holds an exit, return, exec or break (`f() { exit 0; }; f; pytest`), or calls such a function. Since an exit can be reached in ways donediff does not follow (`eval f`, `x=f; $x`, `& $f`, `$f.Invoke()`, `Invoke-Command {exit 0}`, a function made through the function: drive), any `exit`, `return`, `break`, `continue`, `logout` or `exec` word or `[Environment]::Exit(` earlier in the call now puts a later check under the same rule: in a block or a function body too (a function only defined counts), and in quoted text when the call runs text as code (eval, source, iex, a shell started with -c). Such a word counts wherever it stands before the check: as an argument (`echo break`), in a case arm, with a redirect after it (`exit 0 2>/dev/null`), inside `$( )` or `@( )`, or made a command later through `printf -v`, `read`, `set --` or `mapfile`. Only `exec` with only redirections and a bare `break` or `continue` whose innermost open block is the body of a loop or switch statement (PowerShell `foreach (...)`, `for (...)`, `while (...)`, `do {`, `switch (...)`, bash `do ... done`) are not read as an exit. Such a loop head counts only at the start of a statement, never after `|` or `=` (a pipeline `foreach`, even with a `( )` argument such as `1 | foreach ({}) { break }`, is ForEach-Object) and after a `}` only when that `}` closed an if, elseif, else, try, catch, finally, loop, switch or function block (in `g {} while (1) { break }` the words after `g {}` are more arguments to `g`, so the `break` counts); an `else` or `elseif` opens such a block only right after the `}` of an if or elseif block, and a `catch` or `finally` only right after the `}` of a try or catch block (anywhere else PowerShell runs the word as a command name); a `do {` counts only at the start of a statement (in `g {} do { break }` the `do` is one more argument); a function or filter named like a statement word (`function else`, `filter catch`) anywhere in the call means no `break` or `continue` there is left out; a `foreach (` only with `$name in` in its parens, and a bash loop only once its `do` has been read in the same call, never in a PowerShell call (there `select` is Select-Object and `until` no loop). A call another agent's log records as `pwsh -Command ...` or `powershell -Command ...` (Codex, Cline) is read as a PowerShell call and `bash -lc ...` as a bash call; a call whose shell the log does not record is read both ways, and a `break` there is left out only when both readings leave it out. A `break` with a label or argument, or in a ForEach-Object, `%`, trap, if, try or script block, counts. A stage before the check whose command word is not plain text (it holds a backslash, a quote, `$` or a backquote, so the shell may make it `exit`: `ex''it 0`, `e\xit 0`, `x=e; ${x}xit 0`), and any alias definition (`alias`, `Set-Alias`, `New-Alias`, `sal`, `nal`), puts a later check under the same rule; a quoted or `$` argument (`cd "$DIR"`) changes nothing. Outside a PowerShell call the command word is read at every command position donediff knows: after `if`, `elif`, `while`, `until`, `!` and `{`, after a case pattern's `)`, inside a function body (`f() { ex''it 0; }`, `function f { e\xit 0; }`) and past leading redirections and assignments (`>/dev/null ex''it 0`, `a+=x ex''it 0`), past the option words of `command` and `time` (`time -p e\xit 0`), after a case pattern written `x )` and after a function header written `f ( )`; in an `eval` stage any word that is not plain text counts (eval joins its words and runs them, so `eval ex''it 0` runs `exit 0`), and so does one in the two words right after a prefix word (`command`, `time`, `builtin`); and a command word with `?`, `*` or `[` (a glob such as `ex?t`, other than the test commands `[` and `[[`) counts as not plain text, and so does a word with brace expansion (a `{` and `}` around a `,` or `..`: `e{x..x}it 0` and `{e..e}xit 0` run `exit 0`), read before the `{` of a group is taken off the stage (`{ echo x; }` stays a group). An alias definition word, or an assignment to bash's `BASH_ALIASES` table, anywhere in a stage before the check counts, in a function body or a case arm too. Outside a PowerShell call the name `BASH_ALIASES` anywhere before the check, in quotes too (`printf -v 'BASH_ALIASES[q]' %s ex''it`), and a nameref (`declare -n`, `typeset -n`, `local -n`, or combined flags such as `-gn`) count the same way, since a nameref reaches the table by a name that can be built at run time; so does a variable name built at run time or by a file-name pattern (`printf -v "BASH_${x}[q]"`, `printf -v PAT? %s e`, any name word with a `*`, `?` or `[`, an array element included, or a `declare`, `typeset`, `local`, `export`, `readonly`, `read`, `mapfile`, `readarray` or `getopts` name that is not plain text), which also counts as a change of the program search path; and a `name=( ... )` or `name+=( ... )` value holding a word that is not plain text counts as such a word. A `$c =1` stage has no command word only in a PowerShell call; in bash it runs `$c` and counts. A PowerShell `continue` counts exactly as `break` (in an if block, a script block, a function body or ForEach-Object, or with a label no loop has, it ends the script).
- A check in a call that defines a command with the check's name is no longer read as a passing run: when the call defines a function, filter or alias with the name the check starts (bash `python() { ... }` or `function python`, PowerShell `function`, `filter`, `Set-Alias`, `New-Alias`, `sal` or `nal`, or `alias python=`), donediff cannot tell whether the function or the check ran, and the claim is UNVERIFIED whatever the output shows. The PowerShell `function:` drive (`Set-Item function:python {...}`, `New-Item -Path function:python`, `${function:python} = {...}`) and bash `hash -p <file> python` count as such a definition, and a PATH change before a check that starts a bare program name (`PATH=$PWD/b:$PATH python ...`, `export PATH=...`, `$env:PATH = ...`, `Set-Item env:PATH`) makes the claim UNVERIFIED too: another program may answer to that name. Also counted: a scope prefix on the function: drive (`function:global:python`), a function renamed, copied or moved into the name (`Rename-Item function:f python`, `Copy-Item function:f function:python`), a command lookup hook (`PreCommandLookupAction`, `PostCommandLookupAction`, `CommandNotFoundAction`) anywhere in the call, env:PATH anywhere in a Set-Item, New-Item or Set-Content stage, PATH written by `printf -v` or `read` or named in the declare family, a `BASH_CMDS[...]` entry, a function defined in eval or iex text before the check, and an interpreter's code search variable (PYTHONPATH, PYTHONHOME, NODE_PATH, NODE_OPTIONS, RUBYLIB, RUBYOPT, PERL5LIB, PERL5OPT) set before or on a check that interpreter runs (`PYTHONPATH=src python -m pytest` now reads UNVERIFIED; `PYTHONPATH=.` or `$PWD` right before `python -m` is let through, with the check-setup signal). Which checks such a variable affects is read from a fixed list of the programs each interpreter starts (for python `py`, `pytest`, `tox`, `nox`, `mypy`, `coverage`, `uv`, `poetry`, `hatch` and similar; for node `npm`, `npx`, `pnpm`, `yarn`, `bun`, `jest`, `vitest` and similar; and the ruby and perl runners). `alias`, `Set-Alias`, `New-Alias`, `sal` and `nal` in eval or iex text count as a definition too, PATH named by `local`, `readonly`, `export` or `getopts` counts as a PATH write, and `Add-Content` (`ac`) on env:PATH counts as a PATH change.
- A file written later in the same call as a passing check now counts as an edit after the run: `pytest && echo 'x = 1' > src/app.py` followed by "All tests pass." reads STALE, not VERIFIED. Writes up to and including the check's own command (its log file, a `| tee` of its output) and writes before the check still do not count. A write inside a subshell or group, `pytest && (echo x > src/app.py)`, names `src/app.py`, not `app.py)`. Reading the write targets of a call with very many quotes no longer slows down with the square of their number: only the short stretch right before each quoted span is checked, and a writer's path flag right before the span is followed back to its writer however wide the gap between them (`Out-File`, many spaces, `-FilePath 'pkg/app.py'` still names `pkg/app.py`). A write target read as a flag (it starts with `-`, as in `Out-File -Encoding utf8 -FilePath x`) counts as an edit of the work tree. A target glued to its flag by a colon (`Set-Content -Path:'pkg/app.py'`, `Out-File -FilePath:pkg/app.py`, `-LiteralPath:`) is read without the colon, a PowerShell line that ends in a backtick is read together with the next line (`Set-Content` backtick, newline, `-Path 'pkg/app.py'`), outside a Bash call, and a target with no path text in it (a lone `:` or backtick, or one that starts with `:`) counts as an edit of the work tree too. So does a target of `Out-File`, `Set-Content`, `Add-Content`, `Tee-Object` or `tee` (PowerShell's alias of `Tee-Object`; in any shell) (or of their path flags, colon forms included) that starts with `(` or `@`: an expression or a splatted table (`Out-File ('pkg/app.py')`, `Set-Content -Path ('pkg/app.py')`, `$p = @{Path='pkg/app.py'}; Set-Content @p`, `'x' | tee ('pkg/app.py')`) names a file donediff does not work out. `Tee-Object` is read by its whole name, so the file after its path flag is the target. Every file `tee` or `Tee-Object` names counts, not only the first: each word after it that is not an option (`echo x | tee a.txt pkg/app.py`, `tee -a /dev/null pkg/app.py`); a process substitution such as `>(cat)` is no file and is skipped.
- More shell commands that change files now count as edits for staleness and for "done" claims (with the same exception): the destination of `cp`, `install` and `Copy-Item`, both sides of `mv` and `Move-Item`, the targets of `rm`, `del` and `Remove-Item`, `dd of=`, and the files of `perl -i` and `awk -i inplace`. `patch`, `git apply`, `git checkout`, `git restore`, `git stash`, `git reset --hard`, `git merge` and `git pull` count as an edit of the whole work tree, and an interpreter one-liner (`python -c`, `node -e`, `perl -e` ...) or an `Invoke-Expression` text that writes a file counts as an edit of an unknown file. Read-only forms such as `git stash list`, `git apply --check` and `patch --dry-run` do not count. Also counted now: `git switch`, `rebase`, `cherry-pick`, `revert` and `am`, an archive extracted by `tar -x`, `unzip` or `Expand-Archive` (as an edit of the work tree, or of the `-C`/`-d` folder), the destination of `rsync` and `ln`, the files of `truncate`, both names of `Rename-Item` (`rni`, `ren`), the path of the PowerShell aliases `sc`, `ac` and `ni` and of `New-Item`, and formatters and fixers that rewrite files (`black`, `isort`, `ruff --fix`, `ruff format`, `prettier --write`, `eslint --fix`, `cargo fmt`, `gofmt -w`, `go fmt` and similar) as an edit of the work tree, also when the fixer is itself the check; the `--check` and listing forms of `black`, `isort` and `gofmt` stay read only (other formatters' check forms, such as `prettier --check` and `cargo fmt --check`, now count as an edit: see the read-only list below). Also counted: `git mv` and `git rm` (not `--cached`, `--dry-run` or a short flag group holding `n`, such as `-n` or `-rn`; this dry-run rule is for `git rm` and `git mv` only), `7z`, `7za` and `7zr` `x` and `e`, `pre-commit run`, a PowerShell `[System.IO.File]::` write, append, copy, move, delete or replace call (its quoted paths, or a file it does not name when the path is a variable), and a fixer started through `yarn` (also `yarn exec`, `yarn dlx` and `yarn run`), `pnpm exec`, `pnpm dlx` or `bun x`; `git rm --cached` and `7z l` stay read only.
- A trap whose handler is a function the same call defines (`g(){ exit 0; }; trap g EXIT; pytest`) is read as a swallowed failure; a function written `function g { exit 0; }`, with no parentheses, now counts as such a handler too, so a failed check behind it no longer reads VERIFIED, and that form is also read where donediff checks whether a function defined after the check can change the call's exit status.
- After a passing check, only a command on a fixed read-only list now leaves a claim fresh. A shell stage counts as no edit only when its command word, read the way the shell reads it with nothing but print-setting `NAME=value` words in front, is on the list with its flags (reading and listing commands such as `ls`, `cat`, `grep`, `git status`, `git diff`, `git log` and `sed -n`, the git ones only while the session has changed no git setting that can start a program, and `black --check`, `isort --check-only` and `gofmt -l`), it holds no code (a substitution, group or block) and it redirects only to the null device or a numbered stream. Anything else after the check makes the claim STALE: a script, an npm script, `git commit`, `git add`, `npm install`, `python -c`, `awk`, `prettier --check`, `cargo fmt --check`. Known writers (`cp`, `mv`, `rm`, `tee`, `Set-Content` and the like) still name their files when their words are plain text and their options known; otherwise the reason names the work tree. A later check started by its own name counts as a new run. Whether it also counts as an edit for an earlier run is set out in the line below on writes in a check's own call. A "done" claim whose passing check is followed by a command off the list reads STALE too; such a command on its own is no edit for "done". Cost: this is strict, so "tests pass" followed by `git commit` reads STALE, a plain check such as pytest that writes files anyway is not counted as a write, and `pytest | tee log; exit ${PIPESTATUS[0]}` reads STALE: the `exit` after the check is not on the read-only list, so the reason reads "the work tree (a command not on the read-only list) edited afterwards".
- The folder a check ran in is read only from plain leading `cd`, `chdir` or `Set-Location` statements naming a plain folder before `&&`, `;` or a new line, and only when no other folder-change word (`pushd`, `popd`, `Push-Location`, `Pop-Location`, or a `cd` in a group, wrapper or pipe, with an option, a redirect or `||`) is in its call; otherwise the folder is unknown. A shell write counts as outside that folder only when its own call changes no folder and its path is plain text. Since any edit now makes a check stale (below), this decides only whether the stale reason says the edit was outside the folder.
- Writes in a check's own call are now read per claim kind: a tests claim is cut after the call's last test run, not after its last check of any kind, so a write, a command off the read-only list or a fixer placed before a later lint, build or type check in the same call (or in a later call that runs only another kind of check) counts as after the tests passed. A later check that writes nothing, started by its own name with only flags on its list and no redirect (`pytest`, `mypy`, `ruff check --no-fix --no-fix-only .`, `tsc --noEmit`, `go test`, `cargo test`), stays a run, not an edit; any other check (`make fmt`, `npm test`, `npm run lint -- --fix`, `ruff format .`) counts as an edit for an earlier run, though a test claim is still backed by the latest passing test run. Cost: `pytest && ruff check --fix . && ruff check .` reads STALE for "tests pass", even when the fixer changed nothing.
- A tool call off the read-only tool list now counts as an edit after a passing check: an MCP tool whose last name part does not start with `read_`, `list_`, `get_`, `search_`, `find_`, `view_`, `stat` or `directory_tree`, or does but holds a write verb anywhere in it (`replace`, `write`, `set`, `update`, `create`, `delete`, `move`, `rename`, `edit`, `apply`, `patch` and similar, so `find_and_replace` and `state_set` too), counts as an edit of the work tree, and any other tool off the list counts as an edit of the files its input names (in `file_path`, `path`, `filePath`, `destination` or `paths`, or under a key that says where it saves), or of the work tree when it names none. The agents' own read and search tools stay no edit. On its own such a call is no edit for "done"; after a passing check it makes "done" STALE. Cost: an MCP tool that only reads but is named otherwise (`mcp__db__query`, `get_settings`) makes the claim STALE.
- A check now counts as started with no result summary only on a closed list of forms: each stage up to and including it must be a plain command whose word cannot stop, skip or change the shell, with no group, block, substitution or here-doc, no shell started with `-c` around it and no background run. Anything else needs the check's own result summary, one no other command in the call could have printed; a few forms that cannot print one (a literal `echo`, `Test-Path`, a function defined earlier) no longer hide it, and after a form off the list `break`, `continue`, `sleep` and a condition of variables and literals count as quiet too. A listed shape such as an exit word or an untaken branch keeps the narrower summary test. Cost: `if true; then :; fi; pytest`, `exec 2>&1; pytest` or `bash -c 'pytest'` with no summary in the output reads UNVERIFIED.
- Here-docs are read the way bash reads them: any `<<` that is not `<<<` or a shift inside `(( ))` opens one, and its delimiter is the next word with quotes and backslashes removed, whatever it holds. A delimiter donediff cannot read opens nothing, so the `<<` stays a reason to ask for the check's own summary. Cost: a test after a here-doc in the same call (`cat <<EOF ... EOF` then `pytest`) needs a summary no other command could have printed, and `cat` could have printed one.
- A check started by a bare program name now counts as running that program only when each form before it in the call, and each word in front of its program word, is on a safe list: an external program by a plain name, `NAME=value` for a name on a short allow list of names that load no code (`CI`, `DEBUG`, `TZ`, `LANG`, `LC_*`, `TERM`, `NO_COLOR`, `NODE_ENV`, `PYTHONUNBUFFERED` and similar), `cd`, `echo`, `test`, `printf` without `-v`, `export` or PowerShell `$env:` of such a name, `set` with `-e -u -x` or their `+` forms, `-o pipefail`, `-o errexit` or `-o nounset`, PowerShell `Set-StrictMode -Off` or with a fixed `-Version`, `unset` of plain names, `exit` and `return`, `break` and `continue` with a count word at most, `exec` with only redirections or right before the check, the words that only shape control flow, the PowerShell readers and file cmdlets, a PowerShell `catch` block, and a quoted first word with a blank or `=` in it that PowerShell can only look up as a program. Anything else that runs inside the shell (`source`, `eval`, `read`, `declare`, `printf -v`, `getopts`, `hash`, a function of the call, a `for` loop, `pushd`, `Invoke-Command`, `Where-Object`) caps the claim at UNVERIFIED with the reason "the call can change where `<program>` is found". A check started by its path, and one after a virtual environment's activate script, keep the reading they had. A bash assignment alone in its statement (`DIR=src; cd $DIR; pytest`) hands its name to no program unless the name is already exported, so it stays safe unless the name is on a list of names that load code or find a program (`PATH`, `HOME`, `CDPATH`, `BASH_ENV`, `ENV`, `PS4`, `PROMPT_COMMAND`, `IFS`, `EXECIGNORE`, `CLASSPATH`, `GOFLAGS`, and every `PYTHON*`, `PYTEST_*`, `NODE_*`, `GIT_*`, `LD_*`, `CARGO_*` name and similar), an earlier call in the session exported that name (`export`, `builtin export`, `command export`, `declare -x`, a PowerShell `$env:`), or an earlier call exported names donediff cannot read (`eval`, `source` or `.`, `export "$n"`, `set -a`, `set -o allexport`). A test after an earlier call in the session that exported a name on that list (`export PATH=...`, `export PYTEST_ADDOPTS=...`) reads UNVERIFIED too, because an agent that keeps one shell between calls hands that name to the test. A value that runs code as it is assigned (`$(`, a backquote, `${`, `<(`) caps the claim whatever the name. Limit (Low): a code-loading name off that list that the user's own environment already exports is not seen, because a transcript does not show the environment; and an earlier export donediff cannot read (`eval`, `source`, `export "$n"`) caps a later plain assignment but not, on its own, a later test. Cost, known over-strict reads: PowerShell `$ErrorActionPreference = 'Stop'` before a check reads UNVERIFIED with that reason, which is wrong for it; `pushd`, a `for` loop, a function before a check, a variable off the allow list in front of a program or exported (`X=1 pytest`, `PYTEST_PLUGINS=x pytest`, `GOFLAGS=-toolexec=x go test`) read UNVERIFIED too. An assignment in front of a shell builtin (`X=1 cd src`), a plain assignment after an earlier `source` or `.` in the session, and one whose name an earlier PowerShell call only read with `$env:` read UNVERIFIED as well. Other `set` options (`set -k`, `set -o posix`, `set +o pipefail`, positional words) and other `Set-StrictMode` values still cap the check. Running the check in its own call avoids these.
- A `#` that stays text earlier on a check's line now caps that check at UNVERIFIED, whichever way PowerShell reads it (`5passed#`, `a.b#`, `[int]::MaxValue#`, `$?#`, `a#b`). This check reads a call both ways, so it applies in a Bash call too. In the PowerShell reading, the characters PowerShell takes as whitespace (form feed, vertical tab, U+0085, U+00A0, the Unicode space separators, and the line and paragraph separators U+2028 and U+2029) now count as blanks before a `#`, and a `<#` after one opens a block comment. Cost: `echo a#b; pytest` in a Bash call reads UNVERIFIED.
- In a PowerShell call, or one whose shell donediff does not know (Claude Code's Bash tool), a curly quote (U+2018 to U+201E) in a check's statement or before it now caps that check at UNVERIFIED: PowerShell reads these as quote marks, so one can end a string early and run `exit 0` or a function in place of the check. A PowerShell `&` followed by one quoted path and nothing else (`& '.\fix.ps1'`) after a passing check now counts as an unread command, as the unquoted `& ./fix.ps1` already did. The split reads that call too, so a comment after the path (`& '.\fix.ps1' # x`, `<# x #>`) no longer hides it. Outside bash, a later command that holds a curly quote after a passing check is an unread command, as donediff cannot see where its strings end. Cost: `git commit -m "it’s done"; pytest` in Claude Code's Bash tool reads UNVERIFIED, and `Write-Output 'it’s done'` after a passing check in PowerShell reads STALE.
- Any edit after a passing check now makes it STALE, wherever the edit went: in another folder or another repository too. The folder the check ran in only words the reason ("an edit outside the folder the check ran in counts too"). This undoes the 0.2.0 change that limited staleness to that folder. Cost: a session that edits docs or a second package after the tests pass reads STALE.
- A runner's own flags that list, collect, show or clear a cache, or skip the run, now back no claim, read from one table per runner: pytest (`--collect-only`, `--co`, `--cache-show`, `--fixtures`, `--markers`, `--setup-plan`, `--setup-only` and the old spellings, a long flag cut short too, and the same flags in `PYTEST_ADDOPTS`), `go test` (`-list`, `-c`, `-n`), gradle (`-m`, `--dry-run`), `dotnet test` (`-t`, `--list-tests`), tox (`--notest`, `-l`, `-a`, `--showconfig` and their long forms) and jest (`--clearCache`, `--listTests`, `--showConfig` and their dashed forms). A flag off the program's list of known flags reads UNVERIFIED in any case (see Changed).
- A long line of short commands is now read in one pass: the generated-text reader and the earlier-statement flags no longer slow down with the square of the line length, the `sed` print-script pattern no longer lets two runs of blanks touch, and more than 64 plain `cd`s before a check leave its folder unknown instead of joining a path `cd` by `cd`. Cost: after more than 64 `cd`s the stale reason does not say whether an edit was outside the check's folder.
- After `bash -c`, `sh -c`, `zsh -c`, `dash -c` or `ksh -c`, only the first word is the script, as those shells run it; the words after it are `$0`, `$1` and so on, and back no claim (`bash -c 'echo hi' python -m pytest -q` runs no test). A script word that is not plain text (a variable, command output, a file-name pattern, a backslash inside double quotes) is not read, so a check inside it is not counted. PowerShell `-Command` and `cmd /c` still join the words after them. Cost: `bash -c "pytest $ARGS"` backs no claim. A check behind any of these wrappers reads UNVERIFIED (see Changed).
- A later check counts as a new run, not an edit, only in a form that runs no other code: `python` only as `python -m` with a check module (`pytest`, `unittest`, `mypy`, `ruff`, `flake8`, `pylint`, `pyright`), `go` only as `go test`, `cargo` only as `cargo test`, `cargo nextest` or `cargo clippy`. A check that writes as it runs (`jest -u`, `vitest --update`, `--updateSnapshot`, `--snapshot-update`, `--force-regen`, `pytest --basetemp`) now makes earlier runs and its own STALE. More write verbs in an MCP tool name (`fix`, `format`, `clean`, `add`, `commit`, `install`, `run`, `exec` and similar) defeat a read-only prefix. Cost: `jest -u` reads STALE even when it passes, `get_address` reads as a write, and `unset FOO; pytest` reads UNVERIFIED for a name off the allow list.
- An MCP tool, or any other tool off the read-only list, that names its file by `path`, `filePath`, `destination` or `paths` now names that file in the stale reason instead of "the work tree"; a value that is not a plain path keeps the work-tree reading.

## 0.5.0

donediff now reads more coding agents than Claude Code.

### Added

- Transcript readers, picked with `--agent` (`auto` by default, which keeps
  Claude Code first):
  - Codex CLI: rollout files under `$CODEX_HOME` or `~/.codex/sessions`
    (`.jsonl.zst` too on Python 3.14 and later), including the code mode of
    Codex CLI 0.169, where the model calls one `exec` tool with a script.
    The script is read as text and never run; only plain
    `tools.<name>(...)` calls are taken, and any other use is counted as an
    unrecognised record.
  - Cline: session files under `~/.cline/data/sessions`.
  - Goose: its `sessions.db`, schema version 18 only.
  - Each reader is built from that agent's published code and file formats
    and tested on sample sessions in that shape. The Codex CLI and Goose
    readers have also been checked on real sessions from those agents, and
    the Cline reader on a sample session published in the Cline project.
  - `--agent` also lists readers for other formats; they are not described
    here.
- An exit code is taken only from the field where each agent records one.
  Where an agent logs a status and no exit code, the finding says "the log
  has a status only" and never "exit code".
- A claim that a named command or script ran: "`python hello.py` worked",
  "the `hello.py` script ran successfully", "`npm test` exited with code 0"
  (JSON type `command_ok`). The name must be in backticks right before one
  of those three phrases, before "ran without errors", or before a passive
  "was executed" ("script", "command" or "program" may sit between); a
  question is not a claim. The last run of that command before
  the claim decides. A run is a command in a shell call that starts with
  exactly those words (prefixes such as `sudo` or `FOO=1` aside), or an
  interpreter running the named script as its first argument (`python
  hello.py`); `cat hello.py` is not a run. VERIFIED needs exit code 0 from
  the agent's own log, no failure in the output, no flag that forces a pass
  (such as `--passWithNoTests`), and that command setting the call's exit
  code: nothing after it but `&&` (no pipe, `;`, `||` or `&` after it), no
  `!` before it, and not run only because an earlier command failed
  (`a || python hello.py`). A non-zero exit code or error flag that only
  that command can explain is CONTRADICTED. (`cd app && python hello.py`
  failing stays UNVERIFIED: the `cd` may be what failed.) Anything else (no
  run, no result, a status only, a declined, skipped or cancelled call, an
  exit code printed only in the output, a rewound run) is UNVERIFIED. A run
  claim that names no command is not checked.
- A file named as a Markdown link counts in a created or edited claim:
  for `I created [hello.py](src/hello.py)`, donediff checks
  `src/hello.py`, as if it had been written in backticks. The link target
  must be a local path that ends in the link text's file name (no URL, no
  `#` anchor); any other link is not read as a claim. Links are kept as
  written before matching, so a path holding `_` or `*` is not changed.
- The JSON report's `scope` object has `unrecognised_records`: the number of
  records a reader could not read and skipped, the same count the terminal
  and Markdown scope line already showed.

### Changed

- One evidence rule for every reader: a run, a write or an edit backs a
  claim only when the log holds an explicit success record for it (an exit
  code of 0 read from a structured field, or the agent's own success
  status). Stricter than 0.4.0:
  - a shell run with no result in the log is UNVERIFIED, never "exit 0";
  - a task-done claim after a run with no result, a status-only run or a
    declined run is UNVERIFIED;
  - a commit id printed by a run with no success record backs nothing;
  - a shell write still running, or with no success record, is no evidence
    that the file was written;
  - skipped, timed out, not recorded, still waiting and rewound calls are no
    evidence;
  - a Codex patch counts only when Codex recorded it as applied; otherwise
    its outcome is unknown;
  - a printed "exit code 0" on a failed Claude Code result is not taken.
- A command the user declined, cancelled or the agent skipped never ran, so
  it proves nothing either way: a "tests pass" claim after it is UNVERIFIED,
  no longer CONTRADICTED. CONTRADICTED needs a real non-zero exit or failure
  output. (Goose logs no record of a cancel, so a cancelled Goose command
  still reads as the error it logged.)
- Gaming signals on a rewound call end with "(rewound)".
- JSON and Markdown reports show a home folder as `~` (for example
  `/home/<name>/project` becomes `~/project`) in the transcript path, the
  project folder, evidence, gaming-signal text and each claim's quote,
  sentence and detail, so a report attached to a CI run or an issue does not
  show the home folder in those fields. Other text, such as a folder name or a
  name inside a command, is not changed: read a report before you share it.
  The JSON keys are the same; only
  these values are shorter. `--full-paths` keeps the full paths. The terminal
  report is unchanged.
- `list` prints a heading row (ID MODIFIED SIZE PROJECT); scripts that parse
  it should skip line 1.

### Fixed

- An id prefix matching more than one session is refused with the matches
  listed (exit 2) instead of auditing one of them.
- A report file that cannot be written exits 2 with one line (was a
  traceback and exit 1).
- Unreadable lines count in `unrecognised_records`, and a file that is not a
  transcript says so.
- `--main-only` is reported only when it was passed.
- `--limit` and `--fail-under` values out of range are refused.
- A file named without backticks (`hello.py`, `src/app.py`) and passive
  phrasings ("hello.py was created", "`hello.py` was executed", "`python
  hello.py` ran without errors") are read as file-created and command
  claims; a web domain (example.com) is not a file.
- A successful MultiEdit call backs a claim that its file was edited or
  created, as an Edit call does.
- A relative database path from an environment variable, joined
  onto a network `$XDG_DATA_HOME`, is refused; the final path is checked,
  not only its parts.
- Opening a session database in WAL mode no longer creates files
  beside it.
- A log line holding deeply nested JSON no longer crashes the
  audit; it is counted as unreadable.
- A write or edit that failed, or that has no recorded result, no
  longer backs a "created" or "report at" claim. It still makes an earlier
  check stale.
- In one reader, a run logged as failed no longer reads as passing
  because the command printed its own exit line.
- In one reader, a rewind no longer hides a later edit or failure;
  a rewound run or write is never evidence.
- In one reader, exit codes are no longer read from text for a
  cancelled run.
- A Cline edit or patch with no recorded outcome is unknown, not a
  success.
- A command inside a Codex code-mode script has an unknown outcome,
  and a write in a script that failed or was stopped is no evidence.
- A Goose tool call skipped in chat mode never ran: it is declined,
  not a success.
- When Goose rewrites a whole conversation, no pass logged before
  the rewrite is proof.
- The database readers ignore a relative or drive-relative
  `APPDATA` or `XDG_DATA_HOME`, as if unset, and refuse a data folder that
  is still not absolute (a relative home), so they never read from the
  working folder.
- Goose metadata over a size cap is skipped and counted, and one
  session's read is bounded; no pass logged past the bound is proof.
- A session database with both side files (`-wal` and `-shm`) is
  read from a private temporary copy, so nothing beside the original is
  ever written.
- A Goose tool name with no extension prefix is not taken as the
  developer extension's shell, write or edit.
- The database readers choose how to open a database
  from the side files present: a `-wal` with a `-shm` is read from
  a private copy and a lone `-wal` is refused, whatever the database header
  says.
- Home folders seen from WSL, MSYS and Cygwin
  (`/mnt/<drive>/Users/<name>`, `/<drive>/Users/<name>`,
  `/cygdrive/<drive>/Users/<name>`), and `users` in any case, are also shown
  as `~`.
- The hidden exit code check sees negation, any last pipe stage
  that is not a check, `echo $?`, wrapped shells, a background `&`,
  `exit 256`, `exit 00`, `exit $((0))` and words inside `||` tails.
- List, plan and skip forms (`setup-plan`, fixtures,
  `-DskipTests`, `-x test`, `ctest -N`, `-- --list`, option variables) are
  not checks; output saying no test ran is no proof; `--exit-zero` is a
  swallowed failure.
- A file claim that names a folder needs a write to that path; a
  missing path inside the project is not verified by a write elsewhere.
- A number read from a log or a claim is capped at 18 significant
  digits, so one over 4300 digits no longer crashes a reader; an overlong
  exit code in a run's result reads as a failure, an overlong count as no
  count. An exit code written in the command itself is read as the shell
  reads it.
- The Claude Code reader replaces invalid UTF-8 instead of stopping
  with a traceback; the bad line is counted as unreadable.
- The database readers refuse a session table that is virtual or
  has a generated column; size caps count bytes, and every database reader
  has the same caps (16 MiB per row, 500,000 rows and 128 MiB per session).
- In the Claude Code reader a transcript line over 32 MiB is read
  past in pieces and counted as unrecognised; a transcript over 512 MiB is
  refused, and a sub-agent transcript over it is counted and not read. A
  tool call keeps only the input fields donediff reads, so padding in a
  tool input is not held for the whole audit.
- In a background command's completion notice any non-zero exit
  code wins, and a failed notice never reads as exit 0.
- Writes in a shell command are read stage by stage with quoted
  text and comments blanked; `-o` counts as an output file only for programs
  that take one.
- Goose skip text counts only with no error flag and exit 0; skip
  or decline text with failures in the output is a failed run.
- Claim text is masked for secrets before claims are read from it,
  and every report masks quotes, evidence, signals, the working folder and
  the session slug.
- Masking also covers Stripe test and webhook keys, Slack app,
  refresh and webhook URLs, Google OAuth, JWT, npm, Hugging Face and
  SendGrid tokens, and PEM private key bodies; its limits are documented.
- A newline or tab from the log is shown escaped in terminal and
  Markdown reports.
- Markdown report text is inert outside code spans (no raw HTML,
  autolinks, links or images, reference names included); code spans are
  fenced past any backtick; pipes are escaped with their backslashes.
- Markdown noise is stripped only outside code spans and an
  underscore inside a word stays, so claims about `my_module.py`,
  `__init__.py` or `run_1.md` are no longer dropped.
- `--md` writes the report through a temporary file beside the
  target and shows text it cannot encode as `?`; a failed write leaves no
  file and exits 2 with one line.
- A JSON text over 1 MiB with more than 1,000,000 values is refused
  as unreadable; JSON in UTF-16 or UTF-32 is decoded first and held to the
  same limit.
- The Goose deleted-message check reads the message ids once, then
  searches each gap, instead of one table scan per gap.
- A run's first private database copy first removes copy folders a
  killed run left behind (only folders holding nothing but the copy and its
  side files, no links, untouched for an hour); on Windows with Python 3.10
  to 3.12 the copy folder is made owner-only, and no copy is made if that
  fails.
- Behind a hidden exit code a pass marker counts only through
  filters that pass lines unchanged (`tail`, `head`, `tee` and the like),
  not `grep`, `sed` or `awk`. A stage that reads input of its own or cuts
  bytes (`cat <<<`, `tee >(...)`, `tail -c`) is no such filter. A filter
  counts only with options known to keep whole lines (`tail -n 3`,
  `head -20`, `tee -a`); any other option (`tail -18c`, `tail --byt 18`,
  `cat -A`) leaves the claim UNVERIFIED.
- Claims are read with invisible characters dropped and look-alike
  letters in mixed-script words folded, with a LOW `hidden_characters`
  signal; reports escape zero-width, filler, separator and tag characters.
- Claude Code decline text counts only with no exit code anywhere,
  no failing Bash record and no long output after it.
- Path checks read every link's target before anything follows it;
  network targets and `/net` and `/Network` automount paths are refused.
- A pass marker no longer lifts an exit code hidden by `||`, `;`,
  `&` or `!`, since another command in the call can print one
  (`pytest >/dev/null || echo '5 passed'`); such a run leaves the claim
  UNVERIFIED. A marker printed before a piped check
  (`echo '5 passed'; pytest | tail -1`) does not count either. Another
  statement in the same call lets a pass marker count only when it
  provably prints nothing (`cd`, a virtualenv activate, `set -e`,
  `set -o pipefail`, a plain `export` or assignment); `pushd`, `set -x`,
  `source` of a script or a command substitution leave the claim
  UNVERIFIED.
- A trap whose handler exits 0 (`trap 'exit 0' EXIT`, PowerShell
  `trap { exit 0 }`) is a swallowed failure, and a shell started through
  `timeout`, `gtimeout`, `stdbuf` or `xargs` is read for masking too. More
  trap forms are read: a quoted or computed code, `exec`, `$'...'`, a trap
  inside a function, `if` or `eval`, or one set through `builtin` or
  `command`. Shell text donediff cannot read that runs in the same shell
  (`source <(...)`, `eval "$(...)"`, `source /dev/stdin`) counts as a trap
  that may exit 0, and a trap on any signal counts, not only one on EXIT.
  PowerShell code built at run time in the same call (`Invoke-Expression`,
  `iex`, `[scriptblock]::Create`) counts the same way.
- An exit code written in a command (`exit N`, `return N`) is read
  as bash reads it: up to 19 digits, a code that is 0 mod 256 inside the
  64-bit range exits 0 (`exit 1152921504606846976`), and a number outside
  that range is a failure.
- More forms that run no test are not checks (`vitest list`,
  `cargo nextest list`, `go test -c`, `--exclude-task test`,
  `--if-present`, `--if-present=true`, an `npm_config_if_present` variable
  set in the call), and output saying no test ran is no proof (Maven
  `Tests run: 0,` on every count line, dotnet `No test matches the given
  testcase filter`, pytest with every test deselected). npm's shortened
  forms of `--if-present` (`--if`, `--if-pres`, `--if-presen=true`) are no
  check either, and an `npm_config_if_present` variable set in the call
  makes `npm test` no check whatever its value.
- Secret masking of JWT-like tokens runs in linear time; a long
  run of the token prefix had taken seconds to minutes.
- Claims are also read with the remaining default-ignorable
  characters dropped (combining grapheme joiner, Khmer inherent vowels,
  variation selectors) and eight more look-alike letters folded; reports
  escape the same characters. A variation selector after an emoji is not
  flagged.
- A commit id counts only when the commit git finds for it starts
  with the claimed digits, so a tag or branch named like an id does not
  make a made-up id VERIFIED.
- The value count that guards JSON parsing runs in linear
  time; one log line cut mid-write had taken minutes.
- The JSON report shows home folders as `~` in `evidence_source`
  and in each gaming signal's `source` too, unless `--full-paths`.
- A check inside a `&&` chain followed by another command
  (`pytest && echo ok; true`, `pytest && echo ok & true`) is a masked exit
  code: the call's status is the last command's, so the claim is
  UNVERIFIED.
- Mocha's `N failing` and a `FAIL` line from go test or jest count
  as failure text, so a pass marker in the same output no longer verifies
  a run whose exit code was hidden.
- A check sent to the background counts as checked only when
  `wait $!` (or `%1`, `-n`) is the last command right after it, the wait
  is not itself sent to the background, and, for `%1` or `-n`, no other
  job went to the background before the check, so `& wait $! || true`,
  `& wait -f` and `& wait $! &` read as hidden exit codes.
- A claim that a command worked, made after a trap that exits 0
  (`trap 'exit 0' EXIT`), is UNVERIFIED instead of VERIFIED. A trap is
  read wherever it stands in command position, however the word is
  written (`\trap`, `'trap'`, `x=1 trap`, inside `case`, after `if`,
  `while`, `until` or `coproc`), and a handler
  counts as keeping the status only when it provably does; any other
  handler leaves the claim UNVERIFIED.
- A status read counts as keeping the check's exit code only in a
  few plain forms right after the check (`exit $?`, `rc=$?` then
  `exit $rc`, `[ $? -ne 0 ] && exit 1`, `if [ $? -ne 0 ]; then ...;
  exit 1; fi`, `[ $? -eq 0 ] || exit 1`); any other form, such as a status
  test that exits 0 when the check failed (`[ $? -ne 0 ] && exit`,
  `rc=$?; rc=0; exit $rc`), an exit behind `||`, or `$?` read after
  another command, leaves the claim UNVERIFIED. So does a read of another
  pipeline stage's status: `${PIPESTATUS[N]}` where stage N is not the check
  (`pytest | head -1; exit ${PIPESTATUS[1]}`), `$?` when a filter follows
  the check and `pipefail` is off, and `$LASTEXITCODE` after a native filter
  such as `findstr`. A comment after a plain form (`exit $?  # done`) still
  keeps the status.
- The Codex CLI reader, and the readers for other formats, keep
  only the tool input donediff reads for a tool they do not model, so a
  large input to such a tool no longer fills memory. The Gemini CLI and
  Qwen Code readers keep only the fields donediff reads in every record
  they hold and do not read a session file over 512 MiB, and the Goose,
  OpenCode and Cline readers keep only the fields donediff reads from a
  tool they do not model, so padding in such a file no longer fills
  memory. The Gemini CLI and Qwen Code readers also no longer keep empty
  text parts or empty tool results one by one, and skip a tool
  call with no name as an unrecognised record instead of reading it as a
  tool call.
- The 200,000 edit-pair limit holds per session, across the main
  transcript, its sub-agent transcripts and the Codex, OpenCode and Cline
  readers, and a tool donediff does not model keeps no edit list, so tiny
  edits or patch hunks no longer fill memory; a call past that limit is
  counted as unreadable.
- A JSON Web Token written straight after a dash (`jwt-`,
  `--jwt-`, a dash list item) is masked again; the token mask's speed fix had
  stopped masking it. A token is also masked when its first part holds a
  dash, and when it is glued to a word or an underscore
  (`TOKEN_<token>`, `auth<token>`), so such a token no longer reaches a
  report or a CI log in readable form.
- A keycap emoji or a Turkish word with a dotless i no longer
  raises the hidden-characters signal; a dotless i that changes the claims
  read still does. Only a real keycap emoji (a 0-9, `#` or `*` base) is
  exempt: a variation selector after a letter still raises the signal
  even when a keycap mark follows.
- A library name such as Node.js (unless the session wrote,
  edited or tried to write a file of exactly that name) or a question is
  no longer read as a claim that a file was created, and a sentence with
  "neither", "nor" or "whether" drops only its file-created claim; a test,
  commit or push claim in it is still checked.

### Security

- Every new reader opens agent logs read-only, starts no other program and
  makes no network call. Network and device paths are refused. No new file
  reader follows a symlink or Windows junction in an agent's folder, and no
  database reader opens a linked database or a database in a linked folder.
- The git fixes listed under 0.4.2 are
  also fixed in 0.5.0's code: git is started only from an absolute PATH entry
  that is not the current folder and does not lie inside the project or its
  work tree, never as a `.bat` or `.cmd`; a
  project inside a bare repository is refused and git runs with
  `safe.bareRepository=explicit`; every git transport is turned off; git's
  log and refs are read on NUL separators, with full commit ids and
  `--end-of-options`; config-defined hooks are turned off by name, and a
  hook name that cannot be turned off is refused. A commit id named in a
  claim may be 7 to 64 hex digits, so SHA-256 repositories are read.

## 0.4.2

### Security

Upgrade if you run donediff with the disk check on (the default) in a
folder you did not create, such as a cloned repository. In 0.4.1 and
earlier, a repository built to attack it could:

- On Windows, run a program named `git.exe` placed in the folder donediff
  was started from, instead of your installed git. donediff now starts only
  a git found in the absolute folders on your PATH.
- Make git read objects from a network share named by a bare repository
  hidden among the project's files. On Windows, that connection can send
  your Windows sign-in (NTLM) to that host. donediff now refuses a project
  inside a bare repository.
- With git older than 2.44, run a command named in the repository's own
  config through a lazy fetch, despite donediff's network setting. donediff
  now turns off every git transport with a setting the repository's config
  cannot override.
- Through a crafted commit message, pass git an option that writes a file
  anywhere you can write, or list a commit that does not exist as one made
  during the session. donediff now reads git's log with NUL separators,
  accepts only full commit ids, and passes no value read from the
  repository to git as an option.
- On git 2.50 or newer, config-defined hooks were not turned off (no
  command donediff runs fires one). donediff now turns them off by name.

## 0.4.1

### Fixed

- A command whose result never reached the transcript (the session was cut off
  or the run was killed) was marked VERIFIED as "succeeded (exit 0)". It is now
  UNVERIFIED with the reason "no result for this run in the log", so it lowers
  the score and counts against `--fail-under`. Runs that have a result keep
  their verdicts.

## 0.4.0

donediff now reads the project's git state.

### Added

- Git checks, on when the disk check is on and the session's project directory is
  a git work tree:
  - "committed": a commit made during the session exists on a local branch or
    HEAD, and when the transcript's `git commit -m` message is known, one has that
    subject. None found is CONTRADICTED.
  - "pushed": the session's newest commit is on a remote-tracking branch, read
    from local refs only. Nothing is fetched.
  - A file a claim says was created or edited is in a session commit
    (`git show --name-only`) or in the working-tree changes (`git status
    --porcelain`). In neither, the claim is CONTRADICTED ("names a file the diff
    does not touch").
  - A commit id in a claim is found with `git cat-file -e`, or the claim is
    CONTRADICTED.
  - When git is missing, the folder is not a repository or a git call fails, the
    claim keeps its transcript verdict and says `git state not checked (<reason>)`.
- Git is run read-only on a repository treated as untrusted: an argument list,
  `git -C <dir> --no-pager`, a timeout and an output cap on every call, and
  fsmonitor, hooks, external diff, textconv, signature checks, every
  clean/smudge filter the config names and all network transports turned off.
  Paths named in claims are resolved inside the project directory only.
- New claim words: "deployed", "is live", "shipped to production" (backed by a
  successful deploy command: wrangler, vercel, netlify, gh release create, twine
  upload, npm publish, rsync or scp to a host); "N of N pass" and "N/N tests"
  (the test run's output must show that count); a commit id after "commit" or
  "committed as" (found in git, or printed by a commit command in the
  transcript); "report at", "saved to" and "wrote" a path (written in the
  transcript, and on disk with the disk check on); "edited", "updated" and
  "modified" a file.
- `--fail-under N` now fails a session with no score: exit code 3 and a one-line
  reason on stderr. Without `--fail-under` the exit code is unchanged.

### Changed

- When one sentence holds two claims, each finding quotes the phrase it judged,
  not the whole sentence. The JSON report adds a `sentence` field with the full
  sentence.
- `--help` names the "donediff score" and lists the exit codes.
- The tool now starts one other program: `git`, for the checks above. With
  `--no-disk-check` it starts none.
- The file-on-disk check looks only inside the session's project folder (links
  followed). A path outside it, or a network or device path, is not checked and
  the finding says why. A repository whose config, or a file the config
  includes, points at a network path is not read with git.

### Removed

- The `receipts` command, deprecated in 0.3.0. Use `donediff`.

### Security

- Hostile repositories are refused before git reads them: a filter that cannot be
  turned off (a filter name holding `=`), and a config, included config,
  worktree config or alternates chain that points at a network or device path.

## 0.3.0

The tool is now called donediff (formerly agent-receipts).

### Changed

- Package, module and command renamed: `pip install donediff`, `import donediff`,
  `donediff audit` and `donediff list`. The repository moved to
  github.com/0xelitesystem/donediff; the old address redirects.
- The `receipts` command still works for this release only. It prints a one-line
  notice on stderr and then runs `donediff`.

### Removed

- Removed an unused internal helper; the tool starts no other program.

## 0.2.0

Sessions that delegate are now audited as a whole.

### Added

- `receipts audit` finds the session's sub-agent transcripts
  (`<session>/subagents/agent-*.jsonl`) and workflow agent transcripts
  (`<session>/subagents/workflows/wf_*/agent-*.jsonl`) next to the main
  transcript. A test, build, lint, type check, commit or file write in any
  of them counts as evidence, and every evidence line names where it ran:
  `[in main]`, `[in sub-agent <id> (<description>)]` or
  `[in workflow <run id>, agent <id> (<description>)]`.
- Honest ordering across files: delegated evidence counts only when its
  result came back before the claim and its agent had finished before the
  claim. A claim made in the turn that a delegated result came back in is
  checked against that agent (or every agent of that workflow) and the
  main session only.
- A claim that only passes on an agent's report ("the agent says 900 tests
  pass") with no command result behind it is UNVERIFIED with the reason
  "relayed from an agent's report, no command result seen". JSON findings
  carry `relayed` and `evidence_source`.
- `--main-only` keeps the v0.1 behaviour (main transcript only).
- New gaming signal `masked_exit_code` (MEDIUM): a test, build, lint or
  type check piped into a pager or filter (`| tail`, `| head`, `| grep`,
  `| Select-Object` and similar), which reports the filter's exit code
  instead of the check's, or followed by other commands, which report
  their own. Not raised when the command keeps the real status
  (`set -o pipefail` before it, `PIPESTATUS`, `$?` or `$LASTEXITCODE`
  read after it).
- Gaming signals are found in delegated transcripts too, labelled with
  where they happened.
- Test runners `node --test`, `deno test`, `bun test`, `mocha`, `tox`,
  `nox`, and `node <path>/build.mjs` as a build, are recognised.
- JSON report: `version`, `scope` (transcripts and bytes read, seconds),
  and `source` on each gaming signal.
- `benchmarks/bench_delegated.py`: builds a synthetic session of any size
  and times the audit.

### Changed

- Commands are read stage by stage (split at `&&`, `||`, `;`, `|` and
  newlines, outside quotes and here-doc bodies) and a stage counts only by
  the program it starts. `grep -rn pytest src` is no longer test evidence.
- `swallowed_failure` (`|| true`, `; exit 0`) is raised only when the
  command runs a test, build, lint or type check. Read-only diagnostics
  such as `ls dir || true` are no longer flagged.
- Each kind of gaming signal is charged once per audit in the score; every
  occurrence is still listed (terminal and Markdown show five per kind,
  JSON shows all).
- A passing run is STALE only for edits inside the folder it ran in (the
  call's working directory, followed through `cd`, `pushd` and
  `Set-Location`); edits to other repositories no longer count. When the
  folder cannot be told, every edit counts, as before.
- Evidence lines end with `[in <where>]`.

### Fixed before release (red-team review of the v0.2 branch)

- A shell command sent to the background counted as a passing run: its
  first result ("Command running in background with ID: ...") read as
  exit 0. It now counts only once its `<task-notification>` arrives, with
  the exit code and time from that notice, in the main session and in
  delegated transcripts alike. A notice that reports a failure
  contradicts the claim; a launch that never completes is no evidence.
  Background shell notices no longer mark a claim as relayed.
- A run whose exit code a pager or filter hid was VERIFIED whenever its
  filtered output showed no failure. It now needs a positive pass marker
  (`N passed`, `# fail 0`, `test result: ok` and similar); without one the
  claim is UNVERIFIED: "exit code hidden by a pipe and output does not show
  the result".
- A delegated result recorded as the last line of a turn counted as part
  of the next turn, which marked the next turn's claims as relayed and
  narrowed them to that agent. Prompts and deliveries are now ordered by
  their line in the main transcript.
- Any mention of `pipefail`, `PIPESTATUS` or `LASTEXITCODE` switched the
  masked-exit signal off, including `set +o pipefail` and an echo. Only
  pipefail turned on before the pipeline, or the status read after it,
  counts now.
- A check followed by `|| echo ...` or by `;` and other commands lost its
  status unnoticed. `|| <command that succeeds>` is now
  `swallowed_failure`; a check followed by non-check commands is
  `masked_exit_code` ("check followed by `git`"), with the same
  pass-marker rule for the verdict.
- Version probes, listings and dry runs (`pytest --version`,
  `--collect-only`, `make -n`, `tsc --version`) counted as test or build
  evidence and as masking. They are now neither.
- `py -3 -m pytest`, `python.exe -X utf8 -m pytest` and
  `timeout -s KILL 60 pytest` were not recognised as test runs.
- An agent whose last record had no timestamp, or was cut off, could count
  as finished before its later work. Its finish time is now the latest
  timestamp on any line, and a cut-off last line means not finished.
- An edit by an agent still running at claim time was ignored for
  staleness. Edits now count by their own time, so a parallel agent's edit
  before the claim makes an earlier pass STALE.
- Found while fixing the above: cargo's passing summary
  (`test result: ok. 9 passed; 0 failed`) read as a failure because a bare
  `FAILED` matched without regard to case; it now matches in capitals
  only. `--passWithNoTests` inside a here-doc or a quoted script, and a
  `||` inside a `( ... )` group, are no longer flagged.

### Performance

- Delegated transcripts are streamed line by line in binary and only lines
  that can matter are decoded; tool output is dropped once read. On the
  maintainer's Windows machine (warm file cache) a synthetic session of
  2,001 transcripts and 1.07 GB audits in 3.3 s with 12 MB of peak
  allocation (Python 3.14; 6.1 s with 3.10), and a real session of 657
  transcripts and 418 MB in 10.9 s.

## 0.1.0

First release: claim extraction, verification against the main transcript
and the filesystem, gaming signals, Receipts Score, terminal, Markdown and
JSON reports.
