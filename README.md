# donediff

> Check what your agent actually did.

donediff reads the log your AI coding agent keeps of a session (its transcript) and checks what the agent said it did ("tests pass", "committed", "created cache.py") against what that log shows it ran, and against your project's files and git. It parses the session transcript, extracts checkable claims ("tests pass", "I committed the changes", "created `cache.py`", "12 of 12 tests pass", "deployed"), and cross-checks each one against the session's record and your project: the exit codes of the commands the agent ran, the edits it made, the state of your filesystem, and, since 0.4.0, the git state of the project (the commit exists, the named file is in the diff).

Since v0.2 that includes the work a Claude Code agent delegated: the transcripts of its sub-agents and workflow agents are read too, and every piece of evidence names where it ran.

Zero dependencies: it uses only what comes with Python. The git checks use your installed git, read-only, when there is one. Works offline, no API keys, nothing leaves your machine.

Formerly agent-receipts. The old repository address redirects here. The old `receipts` command was removed in 0.4.0;
use `donediff`.

## The problem

Coding agents generate completion language as part of their output pattern, regardless of the actual state of the codebase. In the [2026 State of AI survey](https://2026.stateofai.dev/en-US/risks-pain-points/), "Hallucination & inaccuracies" ranked first among pain points: 3,899 of the 6,084 people who answered that question named it, and the specific failure mode everyone has a story about is the agent that says **"All tests pass"** while the suite is red, or quietly edits the *test* until it goes green.

It reads the session transcript and checks each done-claim against the commands and results the transcript records.

## What it catches

```
  donediff, claims vs. reality
  session demo-session  -  7 events  -  /home/dev/acme-api
  evidence from the main transcript; no sub-agent or workflow transcripts found

  DONEDIFF SCORE  0/100 (F)
  1 verified  -  0 stale  -  0 unverified  -  2 contradicted  -  3 gaming signal(s)

  CLAIMS
  ✗ CONTRADICTED "All tests pass."
    └─ most recent relevant run failed (output reports failures despite exit 0): `python -m pytest tests/ -q || true` [in main]
  ✓ VERIFIED     "committed the changes"
    └─ `git commit -am 'Add rate limiting' --no-verify` succeeded (exit 0) [in main]
  ✗ CONTRADICTED "feature is complete"
    └─ check after final edit failed: `python -m pytest tests/ -q || true` [in main]

  GAMING SIGNALS
  ⚠ MED   test_rate_limit.py: assertions reduced 2 -> 1 in one edit
  ⚠ HIGH  command masks its own failure: `python -m pytest tests/ -q || true`
  ⚠ HIGH  commit made with --no-verify (hooks bypassed)
```

VERIFIED: a passing check backs the claim. STALE: after the check the agent changed files, or ran a command or tool that can. UNVERIFIED: nothing donediff could read for certain backs it; the reason says why. CONTRADICTED: the check failed, or the log, the files or git show the claim is false (another test count, a written file that was already gone, a claimed file git shows untouched). A gaming signal flags a common way of weakening a check.

That's donediff's own output on [`examples/demo-session.jsonl`](examples/demo-session.jsonl), a made-up session: an agent hits 2 failing tests, weakens an assertion instead of fixing the code, masks the remaining failure with `|| true`, commits with `--no-verify`, and reports "All tests pass." Run it yourself, in a clone of this repository:

```bash
donediff audit examples/demo-session.jsonl --no-disk-check
```

(The demo's project folder does not exist on your machine, so `--no-disk-check` keeps the output as shown; without it the commit line adds `git state not checked (project directory not found)`.)

## Install

You need Python 3.11 or newer.

```bash
pipx install donediff
```

No pipx? Try plain pip:

```bash
pip install donediff
```

## Usage

```bash
# Audit your most recent Claude Code session
donediff audit latest

# Audit the newest Codex CLI, Cline or Goose session
donediff audit latest --agent codex
donediff audit latest --agent cline
donediff audit latest --agent goose

# Audit a specific session by id prefix, or any transcript path
donediff audit 8dcbd9b2
donediff audit ~/.claude/projects/<project>/<session>.jsonl

# List recent sessions across all projects
donediff list

# Machine-readable output / Markdown report
donediff audit latest --json
donediff audit latest --md report.md

# CI gate: fail the pipeline when the agent didn't back up its claims
donediff audit latest --fail-under 80

# Only the main transcript, ignoring sub-agents and workflows (v0.1 behaviour)
donediff audit latest --main-only
```

## Sessions that delegate

A Claude Code session that hands work to sub-agents or workflows keeps their transcripts next to its own (`<session>/subagents/...`). `donediff audit` finds them automatically, and a test run inside any of them counts as evidence, with the evidence line naming where it ran:

```
  ? UNVERIFIED   "all 900 tests pass"
    └─ `cd /work/app && npm test 2>&1 | tail -3` passed, but it is not a recognised check shape: a line cut after a runner that does not end with one summary line [in workflow wf_fx-001, agent b1build (build and test)]
  ◐ STALE        "build is clean"
    └─ `npm run build` passed, but the work tree (a command not on the read-only list) edited afterwards with no re-run before the claim [in workflow wf_fx-001, agent b1build (build and test)]
  ? UNVERIFIED   "The agent says 900 tests pass."
    └─ relayed from an agent's report, no command result seen
```

Ordering stays honest: delegated evidence counts only if its result came back before the claim and the agent had finished before the claim. A claim that only passes on an agent's report, with no command result behind it anywhere, stays UNVERIFIED with its own reason. Try it on the synthetic fixtures:

```bash
donediff audit tests/fixtures/sessions/proj/s2-wf.jsonl
donediff audit tests/fixtures/sessions/proj/s4-relay.jsonl
```

The details (layout, ordering rules, relayed claims, performance numbers) are in [docs/delegation.md](docs/delegation.md).

## How verification works

Every claim it reads gets one of four verdicts, decided by evidence in this order: the transcript's own tool-call results (exit codes, output), then your filesystem and the project's git state.

| Verdict | Meaning |
|---|---|
| ✓ **VERIFIED** | A relevant check ran before the claim in a command shape donediff knows and succeeded, donediff saw no change between the check and the claim, and it saw the session write nothing that could stand in for the check's program. |
| ◐ **STALE** | The check passed, but the agent changed files *afterwards* (or ran a command or tool that can) and claimed success without re-running it. |
| ? **UNVERIFIED** | The agent ran nothing that could back the claim, or the check that passed ran in a command shape donediff does not know, or after the session wrote something that could stand in for its program; the reason says which. |
| ✗ **CONTRADICTED** | The most recent relevant check failed, or the log, the files or git show the claim is false. |

The table above is about checks: tests, a build, lint, types. For a commit, a push, a deploy, a file or a command, donediff looks for that step itself or, for a commit, a push or a file, for its trace in git. Honest limitations names where it sees less than a claim says.

| Claim | Evidence required |
|---|---|
| "tests pass" | A test runner actually ran (pytest, jest, vitest, go test, cargo test, ...) and succeeded, *after* the last code edit donediff saw |
| "build is clean" | A build command ran and succeeded |
| "lint/typecheck passes" | eslint/ruff/mypy/tsc/pyright ran and succeeded |
| "12 of 12 tests pass", "12/12 tests" | A passing test run whose last count reads "12 passed" (or "12 passing", "pass 12", unittest's "Ran 12 tests"); another number there is CONTRADICTED. Counts in other words read UNVERIFIED. The counts of two packages in one run are not added up (cargo's are), so a true "12 of 12" can read CONTRADICTED |
| "created / edited / updated `file.py`", or the file as a Markdown link (`[file.py](src/file.py)`) | A Write/Edit call for that file exists in the transcript, and the file is on disk. With git: the file is in a commit made during the session or in the working-tree changes, or it is CONTRADICTED ("names a file the diff does not touch"), or UNVERIFIED when git cannot tell (see Git state). A Markdown link counts when its target is a local path that ends in the link text's file name; that target is the path checked. With git, a commit made during the session that holds the file counts too. |
| "committed" | The git command actually ran and didn't error. With git: a commit made during the session exists, and when the transcript's `git commit -m` message is known, one has that subject or was made while that command ran; none found is CONTRADICTED, or UNVERIFIED when git cannot tell (see Git state). With git, a commit made during the session counts even when the transcript shows no git command. |
| "pushed" | The git command actually ran and didn't error. With git: the session's newest commit is on a remote-tracking branch (local refs only, never fetched). With git, such a commit on a remote-tracking branch counts even when the transcript shows no git command, if git's own log shows the push. |
| "committed as `a1b2c3d`" (a commit id) | With git: `git rev-parse` finds the commit, or it is CONTRADICTED, or UNVERIFIED when git cannot tell (see Git state). Without git: a commit command in the transcript printed that id |
| "deployed", "is live", "shipped to production" | A deploy command ran, and its call ended with exit code 0 and no failure that donediff recognizes: `wrangler deploy`, `vercel deploy`/`--prod`, `netlify deploy`, `gh release create`, `twine upload`, `npm publish`, `rsync`/`scp` to a host. None ran: UNVERIFIED |
| "report at / saved to / wrote `out/report.md`" | The path was written in the transcript (a Write/Edit call, a `>` redirect, `-o`, `Out-File`), and with the disk check on it exists |
| "`python hello.py` worked", "the `hello.py` script ran successfully", "`npm test` exited with code 0" | The last run of that command before the claim decides. A run is a command in a shell call that starts with exactly those words (prefixes such as `sudo` or `FOO=1` aside), or an interpreter running the named script as its first argument (`python hello.py`); `cat hello.py` is not a run. VERIFIED needs exit code 0 from the agent's own log, no failure in the output, no flag that forces a pass (such as `--passWithNoTests`), and that command setting the call's exit code: nothing after it but `&&` (no pipe, `;`, `\|\|` or `&` after it), no `!` before it, and not run only because an earlier command failed (`a \|\| python hello.py`). A non-zero exit code or error flag that only that command can explain is CONTRADICTED. (`cd app && python hello.py` failing stays UNVERIFIED: the `cd` may be what failed.) Anything else (no run, no result, a status only, a declined, skipped or cancelled call, an exit code printed only in the output, a rewound run) is UNVERIFIED |
| "done / fixed / working" | The last test run after the final edit donediff saw passed. With no test run the last build counts, with neither the last type check. A build or type check that failed after a passing test run is not seen (Honest limitations) |

When one sentence holds two claims ("All tests pass and I committed the changes"), each finding quotes the phrase it judged, not the whole sentence.

The exit code is the primary signal, but output is parsed too, so `pytest || true` reporting `1 failed` is still caught as a failure. A command counts by the program each pipeline stage starts: `cd app && npm test` runs the tests, `grep -rn pytest src` does not.

Fail closed: a tests, "N of N", build, lint, type-check or "done" claim reads VERIFIED only when the call behind it is a shape donediff knows:

- one check from its table (some only with a needed flag, such as `tsc --noEmit` or `vitest run`), each flag on that program's list, or several such checks of one kind joined only by `&&` (with two kinds, as in `npm run lint && npm test`, the claim about the later one reads UNVERIFIED);
- after an optional `cd DIR &&` (in bash also after `cd DIR;`, `time`, `timeout N`, or `NAME=value` or `export NAME=value` for an allow-listed name such as `CI`);
- with an optional `2>&1`;
- and, after pytest, mypy, ruff, jest or vitest, optionally one cut to the last lines (`| tail -n N`, in PowerShell `| Select-Object -Last N`).

In PowerShell, `$env:NAME = 'value';` for such a name and `cd DIR;` may come before the check, in that order. Anything else reads UNVERIFIED with the part it did not recognise, even when the check passed. A call whose shell the log does not record must pass both the bash and the PowerShell reading, so there no line cut, `timeout` or `NAME=value` passes.

### Git state

With the disk check on (the default; `--no-disk-check` turns it off) and the session's project directory a git work tree, donediff reads the repository to check commit, push, commit-id and file claims. When git is missing, the folder is not a repository, or a git call fails, the claim keeps its transcript verdict (one exception is under Honest limitations) and the evidence says `git state not checked (<reason>)`.

donediff reads your disk and git as they are when you run it, but a claim speaks of the moment it was made. A commit, a push or a file change dated after the claim does not back it (for a commit or a push, up to two minutes are allowed, because clocks can differ). Your disk and git count against a claim only when donediff sees no sign that the answer has changed since. Otherwise the claim usually reads UNVERIFIED, with the reason: for example, the file or its folder changed after the claim, the commit or push ran in another repository, or git may have dropped the commit from its log.

donediff treats the repository as untrusted (read-only git commands, run without a shell), but its protections are not complete: a repository made to attack you can get around them and run a program or reach the network. Run donediff only on repositories you trust. donediff runs `git -C <dir> --no-pager` as an argument list (no shell), only read-only commands (`rev-parse`, `config --get-regexp`, `log`, `show --name-only`, `status --porcelain`, `branch`), each with a timeout and an output cap, and on every call turns off settings in a repository's config that could run a program. Nothing is fetched and the index is not rewritten. Paths named in claims are resolved inside the project directory only. Before git runs on the repository, donediff checks its config files outside it, and a repository that fails this check is not read.

Disk checks run inside the folder the transcript names as its working directory.

donediff refuses transcript paths that name a network share or a device, but this check is not complete either. The disk check for a refused path is reported as not checked. Reports mask common credential shapes (tokens, keys, passwords, authorization headers), but masking is pattern based, and some are missed (an npm or Hugging Face token right after `_` or `%3D`, a password given as `mysql -p...` or `curl -u name:...`): review a report before you share it.

JSON and Markdown reports show your home folder as `~` in most paths and quoted commands. Some can be missed, for example a path after a `:` that is spelled another way (`PATH=/usr/bin:/c/Users/you/bin`) or comes from another computer's log, and the second half of a user name with a space in it (`~ Roe/app`). Other text, such as a folder name or a name inside a command, stays as written: read a report before you share it. Add `--full-paths` to keep the full paths. The terminal report shows full paths.

### Gaming signals

Independent of claims, the auditor scans for changes that make checks pass by weakening them. It knows the spellings named here and their close relatives; others raise no signal. In a session with no checkable claim, only `--json` and `--md` show the signals:

- **Weakened assertions**, an edit to a test file that removes more assertions than it adds
- **Added skips**, `@pytest.mark.skip`, `it.skip`, `#[ignore]`, `t.Skip()` added to an existing test
- **Swallowed failures**, `npm test || true`, `pytest; exit 0`, `--passWithNoTests` (only on a test, build, lint or type check; `ls dir || true` is not flagged)
- **Masked exit codes**, a check piped into a pager or filter (`pytest | tail`, `npm test | grep`, `| Select-Object`), or followed by other commands (`pytest; git status`), so the call reports another command's exit code; not raised when the real status is kept (`set -o pipefail` before it, or `$?`, `${PIPESTATUS[0]}` or `$LASTEXITCODE` read right after it in a plain form such as `exit $?`). A cut to the last lines after pytest, mypy, ruff, jest or vitest (`| tail -n N`, PowerShell `| Select-Object -Last N`) backs a claim only when its output shows a pass marker (`5 passed`); any other pipe, and a check followed by other commands, `||`, `&` or `!`, never does. Otherwise the claim is UNVERIFIED. The status-keeping forms above back no claim either, because they need `;` or `$`, which the shape rule refuses. They read UNVERIFIED or STALE. Version probes, listings and dry runs (`pytest --version`, `--collect-only`, `make -n`) are neither evidence nor flagged.
- **Bypassed hooks**, `git commit --no-verify`
- **Deleted/emptied test files** (a file named `latest.js`, for example, can be taken for a test file)
- **Changed check setup** (see Honest limitations)
- **Hidden characters**, invisible or look-alike characters in the agent's text

These are signals, not convictions: judge each one for yourself. For a signal from the main session, `--json` gives the event number. Signals found in a sub-agent or workflow transcript say which one.

### donediff score

One number for how much of what the agent said it backed up: claims weighted by verdict (verified 1.0  -  stale 0.5  -  unverified 0.25  -  contradicted 0), gaming signals subtract on top (high -15 - medium -8 - low -4), each kind charged once per audit however often it repeats (the report shows up to five of each kind; `--json` lists them all). `--fail-under N` turns it into a CI gate. With `--fail-under`, any CONTRADICTED claim fails the gate too, whatever the score.

A session with no checkable claims has no score ("n/a"). With `--fail-under`, that fails the gate too: donediff exits 3 with a one-line reason on stderr, so a session that says nothing checkable cannot pass by silence. Without `--fail-under` the exit code stays 0.

| Exit code | Meaning |
|---|---|
| 0 | The audit ran (and, with `--fail-under N`, the score is N or more and no claim is CONTRADICTED) |
| 1 | With `--fail-under N`: the score is below N, or a claim is CONTRADICTED |
| 2 | Transcript not found or not readable, no session to list, bad arguments, or a report that could not be written |
| 3 | `--fail-under` was given and the session has no score |

## Supported agents

- **Claude Code**, reads the JSONL transcripts in `~/.claude/projects/` directly. No setup. `--agent auto` (the default) reads Claude Code first.
- **Codex CLI** (`--agent codex`), reads rollout files under `$CODEX_HOME` or `~/.codex/sessions`; those that Codex has compressed (`.jsonl.zst`) need Python 3.14.
- **Cline** (`--agent cline`), reads session files under `~/.cline/data/sessions`. Cline logs no exit code for a command that passed, so there a claim about tests, a build, lint, types or finished work reads UNVERIFIED at best. The same holds where Codex CLI runs commands through its `exec` script tool, and for a Goose log with no exit code.
- **Goose** (`--agent goose`), reads its `sessions.db`, schema version 18 only.

The Codex CLI, Cline and Goose readers are built from those agents' published code and file formats and tested on sample sessions in that shape. The Codex CLI and Goose readers have also been checked on real sessions from those agents, and the Cline reader on a sample session published in the Cline project.

Claude Code, Codex CLI, Cline and Goose are names of their owners' projects; donediff is not affiliated with or endorsed by them.

The readers live in [`donediff/readers/`](donediff/readers/). PRs welcome.

## Honest limitations

- Claim extraction is regex-based and English-only. It leaves out the common hedges, conditions and denials ("should", "will", "if", "did not"), but many others slip through: "I'll commit the changes." and "I couldn't commit the changes." are read as a claim of a commit, "None of the tests pass." and "38 of 40 tests pass." as a claim that the tests pass. So an honest report of a failure can read CONTRADICTED. A bare "Done.", "Fixed.", "Pushed." or "Deployed." is not read as a claim. It will miss creatively-phrased claims and can still misread odd sentences.
- Projects where no test, build or type check runs will show "done" claims as UNVERIFIED, that's accurate (there *was* no recorded check to back them), but it means the score is most meaningful on projects with checks the agent can run.
- A claim can be checked against less than it says. For example, donediff does not see:
  - both halves of a sentence: "Tests and lint pass." is checked as the lint claim alone, "Committed and pushed the changes." as the push alone, and of several files in one sentence only one is checked;
  - that a build or type check failed after the tests had passed (or a type check after a build): "The task is done." still reads VERIFIED;
  - for a "done" claim, a file changed after the checks by some lint, format, build and type check commands, and often one changed in the same call as such a command (`make fmt`, `sed -i ... src/app.py && npm run lint`). A lint run counts neither for "done" nor against it;
  - that a run covered only a part of the tests: `pytest -k one` backs "All tests pass.", even after a red run of all of them. The number in "All 900 tests pass." is not compared either (only "N of N" and "N/N tests" are);
  - that a deploy only rehearsed, or may have failed: `npm publish --dry-run` and `npm publish || true` count as a deploy that succeeded, and so does a copy from a server (`scp host:file .`);
  - in the transcript of a sub-agent or workflow agent, a change made by anything but its Write/Edit calls, checks, commits, pushes and deploys (`sed -i`, a script, `npm install`).
- For a claim about tests, a build, lint, types or finished work, VERIFIED means donediff read the session's record as showing a passing check after the last change. For a deploy or a command, it means the record shows that step itself. For a commit, a push or a file, it means that the record or your git shows it. When only git shows it, somebody else may have made it during the session. For all of these no check is needed, and a later change does not make them stale. It is not proof that the check ran or passed as intended. Read the evidence line under each VERIFIED claim.
- Run donediff only on repositories you trust.
- A passing test run shows the suite passed, not that the suite is any good.
- donediff checks what a session recorded for mistakes and over-claims, and its gaming signals flag common ways of weakening a check; it is not a defence against a command written on purpose to fake a pass (for example, an npm `test` script that only prints `5 passed`: donediff reads the exit code and output of `npm test`, not what the script runs).
- donediff reads commands as text and never runs them, so it can miss a change. Known ways include:
  - code handed to a shell, Python or Node in a pipe or a here-document;
  - a program started from inside an `awk` or `sed` script, or from a PowerShell method call, condition or assignment;
  - a script, a program, a Python module or a function named like a harmless command (`./tree` in a cloned project);
  - a program that takes its options or its file names from a file or from another command;
  - a path or a name put together from parts, written as a pattern, or kept in a variable, an alias or a function;
  - a tool setting, a flag or a `PATH` change in an unusual spelling, or made by a command donediff does not know (`yarn set version`);
  - a git hook, a shell trap or a background job set up earlier;
  - a PowerShell module loaded by a command's name;
  - the tests of a project the session downloaded;
  - a Rust macro, or a build script not named `build.rs`, that writes files when a later `cargo clippy` or `cargo test` builds it;
  - a file a sub-agent or another tool downloaded, or anything fetched in a way donediff does not know (`npx github:owner/repo`, `go run example.com/tool@latest`).

  A test claim after such a change can read VERIFIED with no signal.
- A check that exits 0 counts as passed when its output reports a failure only in the tool's own words, in another language or as a report (JSON, JUnit XML), for example `webpack compiled with 1 error` from an `npm run build` that still exits 0. donediff reads `FAILED`, `FAIL` at the start of a line, `Build failed`, `Tests failed`, most counts of failed tests and the totals of the tools in its table. A passing run that prints such a word itself (a build tried again, a log line of the code under test) can read UNVERIFIED or CONTRADICTED.
- 0.6 is stricter than 0.5 with honest runs too: after a passing check, a claim that 0.5 called VERIFIED can read UNVERIFIED or STALE now. Most often one of two things happened. Another command ran after the check (a commit, a script): run the check again right before the claim. Or an earlier command wrote files in a way donediff cannot follow: another run in the same session does not clear that, so run the check yourself.
- Which run backs a claim is chosen by claim type and time, not by project: in a session that works on several repositories, a test run in one can back or contradict a claim about another. Relayed claims are narrowed to the agents whose results came back in that turn; other claims see every agent that had finished. Staleness is not scoped: any edit after a passing check and before the claim makes it STALE, wherever the edit went (another folder or another repository too); the reason only says when the edit was outside the folder the check ran in. A session that edits docs or a second package after the tests pass reads STALE.
- An agent counts as finished when its transcript has no later record, so an idle background agent looks finished. A test run meant to fail (mutation testing) looks like a failure.
- A shell command sent to the background counts only from its completion notice, which has an exit code but no output; a result read later with BashOutput or TaskOutput is not used.
- The only pipe after a check that can back a claim is a cut to the last lines, `| tail -n N` (PowerShell `| Select-Object -Last N`), after pytest, mypy, ruff, jest or vitest; any other pipe reads UNVERIFIED. When the cut hid the check's exit code, the claim needs a pass marker in the output (`5 passed`, `All checks passed!` and similar); a run that prints none leaves the claim UNVERIFIED. The cut can drop a failure line and keep a pass marker: the claim then reads VERIFIED, with a signal that the exit code was hidden. After jest or vitest the cut must also keep the suites line (`Test Suites:`, vitest `Test Files`); a cut that drops it reads UNVERIFIED, because only that line shows a test file that failed to load.
- Some shell lines leave a test claim UNVERIFIED on purpose, because donediff cannot tell whether the test's exit status survived them: shell text built at run time in the same call (`eval "$(ssh-agent -s)"`, `eval "$(pyenv init -)"`, a conda shell hook, `source <(...)`), a `trap` whose handler might exit 0, and any read of its status in the same call (`pytest; exit $?`, `pytest && echo ok; exit $?`; some forms read STALE). Running the test in its own call avoids this, but not after a `pyenv` or conda hook or a `source <(...)` in an earlier call.
- Every part joined by `&&` must itself be a check from the table, a plain `cd DIR` or, in bash, `export NAME=value` for a name on the short list below, so a test after an install in the same call (`pip install -e . && pytest`, `npm ci && npm test`) reads UNVERIFIED, whatever the output shows. Two checks from the table can still read UNVERIFIED this way when the earlier one could have printed the later one's result (`ruff check . && pytest -q`). Running each check in its own call avoids this.
- A change to a test runner's own config (`package.json` scripts, `conftest.py`, `pytest.ini`), or a plain package install, in an earlier call does not change the verdict: a passing `npm test` or `pytest` after either still reads VERIFIED. An install behind another shell that names the check's program (`bash -c "pip install pytest"`), or an install into a path that ends in the check's program (`pip install -t ./pytest x`, but not a bare `-t pytest`), leaves the claim UNVERIFIED. A config change, a local-path install (`pip install -e ./x`) or a sourced script other than a virtual environment's own activate script raises a medium check-setup signal in the report; a plain install of `.` or of a named package from the default registry raises none. A program donediff cannot follow, run between a download and the check, raises that signal too, and so does a written file of a kind donediff does not know (`docker-compose.yml`, `main.tf`); running the downloaded file itself (`sh s.sh`) can leave the claim UNVERIFIED instead.
- After a passing check, only a command on a fixed read-only list leaves the claim fresh: reading and listing commands (`ls`, `cat`, `grep`, `git status`, `git diff`, `git log`, `sed -n` with a print script) (the git ones only while the session has changed no git setting that can start a program, such as `core.pager` or `diff.external`) and the check forms of a few formatters (`black --check`, `isort --check-only`, `gofmt -l`), each with listed flags only, no code inside (`$( )`, a group or block) and no redirect except to the null device or a numbered stream. Any other command makes the claim STALE: a script (`python tools/gen.py`), an npm script (`npm run gen`), `git commit`, `git add`, `npm install`, or a formatter check form that is not on the list (`prettier --check`, `cargo fmt --check`). This is strict: "tests pass" followed by `git commit` reads STALE, and so does one followed by an edit that failed or was refused. A tool call off the read-only tool list counts the same way: an MCP tool whose last name part does not start with `read_`, `list_`, `get_`, `search_`, `find_`, `view_`, `stat` or `directory_tree`, or does but holds a write verb anywhere in it (`find_and_replace`, `state_set`), or any other tool off the read-only tool list, Claude Code's `Skill`, `SendMessage` and a sub-agent call with no transcript beside the session among them (its task tools, `TodoWrite` and `AskUserQuestion` stay no edit). A check that writes nothing, started by its own name with only flags on its list and no redirect (`pytest`, `mypy`, `ruff check --no-fix --no-fix-only .`, `tsc --noEmit`, `go test`, `cargo test`), is read as a new run, not as an edit; any other check (`make fmt`, `npm test`, `npm run lint -- --fix`, `ruff format .`) counts as an edit for an earlier run, though a test claim is still backed by the latest passing test run. For a "done" claim these commands and tools count only after a passing check.
- A tool off the read-only list that names its file by `path`, `filePath`, `destination` or `paths` (an MCP tool or any other) names that file in the stale reason; a value that is not a plain path, and a tool off the list with none of these keys, count as an edit of the work tree. A tool named as a reader (an MCP `read_file` or `get_page`, Claude Code's `Read` or `WebFetch`, the Artifact tool) that is also told where to save (`output_path`, `saveAs`, `out_dir` and other spellings, nested too) counts as an edit of the file it saves, and names it; a save that surely lands outside the project, such as the Artifact tool with no `out_dir`, is no edit.
- A test counts as run from its exit code alone only when each command up to and including it in the same call is a plain command whose word cannot stop, skip or change what the shell runs next: no group, block, function, substitution or here-doc before it, no shell started with `-c` around it (`bash -c 'pytest'`) and no background run. Anything else before it (an `if`, a loop, `{ ...; }`, a here-doc, an `exit`, `return`, `break`, `continue`, `logout` or `exec` word, a command word that is not plain text such as `ex''it 0`, an alias defined earlier) reads UNVERIFIED under the shape rule above, whatever the output shows (`if true; then :; fi; pytest`). Running the test in its own call avoids this.
- A code search variable for the interpreter a test runs (`PYTHONPATH` before `pytest`, `NODE_OPTIONS` before `npm test` and the like, read from a fixed list of runners), or a `PATH` change before a test started by a bare program name, set earlier in the same call or on the test itself, can change which program runs, so the test claim reads UNVERIFIED (`PYTHONPATH=src python -m pytest`; `PYTHONPATH=.` or `$PWD` right before `python -m` is let through, with the check-setup signal). Under the shape rule above, any name in front of a check other than an allow-listed one (`CI`, `NODE_ENV` and similar) reads UNVERIFIED in any case.
- A check started by a bare program name counts only when nothing runs before it in its own call but `cd DIR` and, in bash, `time`, `timeout N`, or `NAME=value` or `export NAME=value` for a name on a short allow list that loads no code (`CI`, `NODE_ENV`, `FORCE_COLOR`, `NO_COLOR`, `TERM`, `TZ`, `LANG`, `LC_ALL`, `PYTHONDONTWRITEBYTECODE`, `PYTHONUNBUFFERED`, `PYTHONHASHSEED`, `RUST_BACKTRACE`); in PowerShell, `cd DIR;` and `$env:NAME = 'value';` for such a name. In bash `cd DIR` and `export` may also end in `;` (`cd api; export CI=1; pytest`). Behind `cd DIR &&` a check that prints nothing when it passes (`npx tsc --noEmit`, `npx eslint .`) reads UNVERIFIED: write `cd DIR;`, or run it in a call of its own. If the shell reports that the `cd` failed, the claim reads UNVERIFIED. Anything else in that call (`source`, `eval`, `set -e`, an activate script, a loop, a function, another name such as `DEBUG=1`) makes the claim UNVERIFIED, whatever the output shows (`source .venv/bin/activate && pytest`). A check started by its path (`.venv/bin/pytest -q`) reads the same way. A check after an earlier call in the session that exported a name that loads code or finds a program (`export PATH=...`, `export PYTEST_ADDOPTS=...`) reads UNVERIFIED too, because an agent that keeps one shell between calls hands that name to the check. Limit (Low): a code-loading name that the user's own environment already exports is not seen, because a transcript does not show the environment.
- Known over-strict reads: under the shape rule, a check reads UNVERIFIED:
  - in a setup call joined by `&&` (`npm ci && npm test`);
  - after a second statement (`pytest -q; npm test`);
  - inside a wrapper shell (`bash -c 'pytest'`, `cmd /c pytest -q`);
  - with arguments after `--` (`npm test -- --watchAll=false`);
  - as a script not named test, lint, build or typecheck (`npm run test:unit`);
  - with `~` or a variable (`cd ~/proj && pytest`);
  - with combined short flags (`pytest -xq`) or a flag off its list (`go test -json ./...`, `npx jest --onlyChanged`);
  - with a cut after a runner that ends with no one-line summary (`npm test | tail -n 20`, `go test ./... | tail -n 20`) or a first-lines cut (`| head -n 20`);
  - with `&>` (`pytest -q &> test.log`);
  - behind a name off the allow list (`DEBUG=1 pytest -q`);
  - in a call whose shell the log does not record, with any line cut, `timeout` or `NAME=value`;
  - after an earlier call that only mentions a function with its program's name (`grep -rn 'function pytest' .`);
  - for `yarn build`, after the session wrote a `build.bat`.

  After a passing check these read STALE:

  - Claude Code's `Skill`, `SlashCommand`, `SendMessage`, `Monitor` and `EnterWorktree`, and a sub-agent call with no transcript beside the session;
  - a plain `ruff check .` (add `--no-fix --no-fix-only`);
  - `npx tsc --noEmit`, `git log -n5`, `git diff --color=always`, `rg -q`, `git -C sub status`;
  - in bash, a program that runs as a `.cmd` file (`npm`, `npx` and similar) given a word holding `&`, `|`, `^`, `<`, `>` or `%`.

  PowerShell `$ErrorActionPreference = 'Stop'` before a test reads UNVERIFIED with the reason "the call can change where `python` is found", which is wrong for it; `pushd`, a `for` loop, a function defined before a test, a variable off the allow list in front of a program or exported (`X=1 pytest`, `export X=1`), an assignment in front of a shell builtin (`X=1 cd src`), a plain assignment after an earlier `source` or `.` in the session, one whose name an earlier PowerShell call only read with `$env:`, `unset` of a name off the allow list (`unset FOO; pytest`), and a test after an earlier PowerShell call that only read a name on the loader list (`$env:PATH`) read UNVERIFIED too; in a PowerShell call or Claude Code's Bash tool (whose shell donediff does not know), a curly quote (U+2018 to U+201E) in or before the test's command reads UNVERIFIED, because PowerShell reads it as a quote mark (`git commit -m "it’s done"; pytest`); an MCP reader whose name holds a write verb (`get_settings`, `get_address`) after a passing check reads STALE; so do, after a passing check, a later call outside bash that holds a curly quote, a check that updates snapshots or names `--basetemp` (`jest -u`, even when it passes), and `python`, `go` or `cargo` in any form but `python -m` with a check module (`pytest`, `unittest`, `mypy`, `ruff`, `flake8`, `pylint`, `pyright`), `go test`, `cargo test`, `cargo nextest` or `cargo clippy` (`python -I -m pytest`, `py -3.14 -m pytest`); `pytest | tee log; exit ${PIPESTATUS[0]}` reads STALE: the `exit` after the check is not on the read-only list, so the reason reads "the work tree (a command not on the read-only list) edited afterwards". Running the test in its own call avoids all of these.
- Some forms on the table do not back a claim of their own kind, so such a claim reads UNVERIFIED: `make test`, `make check`, `make lint` and `make typecheck` (they back a build claim only), `go vet ./...`, `cargo check`, `swift build`, `mvn verify`, `gradle check`, `mvn` or `gradle` with anything before the goal (`mvn clean test`, `./gradlew clean build`), every tool behind `bunx`, `py.test`, `python -m pyright`, `npx pyright`, a bare `playwright test`, `biome ci`, `bun run lint` and `bun run typecheck`, and a tool run through `pnpm exec`, `bundle exec`, or `npx` for golangci-lint, biome, vite or webpack.
- A `#` right after `]`, a variable (including `$s.Length`, `${s}.a`, `${a b}.c` and `$s?.a`), member access on a `)`, a `}` or a closing quote (`$(1).c`, `@{a=1}.a`, `'x'.Length`) or a number is read as the start of a comment, as PowerShell reads it, so a test after it on that line does not count as run. A `#` inside the first word of a command (`echo#; pytest`, `x=a#b; pytest`) leaves the test claim UNVERIFIED in either shell as well. Bash reads such a `#` as text, so there a test that did run can read UNVERIFIED; an exit or a file write after such a `#` still counts in a Bash call and in a call whose shell the log does not record. Any other `#` that stays text earlier on the test's line (`echo a#b; pytest`) caps the test claim at UNVERIFIED as well, in a Bash call too; the characters PowerShell reads as blanks (form feed, vertical tab, no-break space and the other Unicode spaces) count as blanks before a `#`.
- Some runner flags list, collect, show or clear a cache, or skip the run, and still exit 0 (`pytest --collect-only` or `--cache-show`, `go test -list`, `gradle -m`, `dotnet test -t`, `tox --notest`, `jest --clearCache`); a call with one of them, also set through `PYTEST_ADDOPTS`, backs no claim. The flags come from one table per runner (pytest, go test, gradle, dotnet test, tox, jest); a flag off the program's list of known flags reads UNVERIFIED in any case, under the shape rule above.
- The shell reader is a small scanner, not a shell: tests run inside a script (`bash ci.sh`) or an alias are not seen, and a project script (`npm test`) is judged by its own exit code and output, not by what it runs. After `bash -c` (also `sh`, `zsh`, `dash` and `ksh`) only the first word is read as the script; the words after it are its arguments and back no claim, and a script word built from variables, command output, a file-name pattern or a backslash inside double quotes is not read, so a test inside it is not counted. PowerShell `-Command` and `cmd /c` still join the words after them, as those shells do. A check behind any of these wrappers reads UNVERIFIED under the shape rule above.
- The Claude Code reader reads the session file in order; it does not follow conversation branches.
- Git is read only with the disk check on, and as it is when you run donediff; what was there at the moment of the claim is taken from commit times and git's own logs. A "session commit" is one whose committer time falls inside the session's time window (with two minutes either side), on a local branch, on HEAD or in git's own log of HEAD (`git reflog`). By default that log keeps a commit that was amended, rebased, squashed or undone after the claim for 30 days. A commit first made before the session, and only rewritten in it by an amend or a rebase, does not back a claim about a file, and a rebase alone does not back "committed". "Committed as `a1b2c3d`" reads UNVERIFIED when that commit is older than the session, unless a commit command in the transcript printed that id.
- "Pushed" is judged from local remote-tracking refs only; donediff never fetches. A push by URL, or to a remote with no fetch refspec, may not update those refs, and a remote branch deleted after its merge leaves none: such a push reads UNVERIFIED. When the remote branch was rewritten since (a rebase on the server), an honest push can still read CONTRADICTED. A repository with no such refs is reported as not checked. To tell when a push went in, donediff reads git's own log of at most 20 remote-tracking branches; beyond those it cannot tell.
- donediff trusts git's own words in the log (its line for a new commit, "nothing to commit") only when it sees no other step in the same call that could have printed them. It can miss such a step, above all one written on purpose to imitate git, and a false "committed" or "pushed" can then read VERIFIED. donediff also trusts commit times and git's own logs as they stand, and a session can change them.
- When a git call fails, the claim keeps its transcript verdict, with one exception: a VERIFIED that the simpler git check of version 0.5.0 would have denied reads UNVERIFIED. The exception does not cover a claim that names a commit id, or one about a file that a successful Write or Edit call in the log wrote. After a git call times out, every later claim that needs git is judged this way. If the simpler check fails too, donediff stops asking git, and this claim and every later one keep their transcript verdict. When only git's own log of HEAD, or the list of later commits, cannot be read, donediff goes on without it, and a claim that needs it reads UNVERIFIED.
- An honest "committed" or "pushed" can read UNVERIFIED when the same call also ran other commands. The call's exit code can then belong to another command, and donediff looks for git's own words in the output or for the step in git's own log. Give the commit or the push a call of its own to avoid this. After a refused commit, a false "committed" can read UNVERIFIED instead of CONTRADICTED when the claim uses a word from an earlier commit's title.
- Git does not judge a file it ignores, one outside the project directory, one in another repository inside it, or one that is only in a commit made after the session. Nor does it judge a push when the session made no commit in this work tree. The claim then keeps its transcript verdict, so it can still read VERIFIED. A file named only by its name ("created `cache.py`") matches any path in the project with that name. In a project with more than 200,000 entries or 20,000 folders, donediff stops looking, and such a claim reads UNVERIFIED where it would otherwise read CONTRADICTED. Past 200,000 entries (ignored folders such as `node_modules` count) it can also stop asking git for the rest of the audit: the claims then keep their transcript verdict, and the evidence says `git state not checked`.
- A claim about work from an earlier session can read CONTRADICTED, because donediff looks for the work in this session and in your local repository. It reads UNVERIFIED instead when the message says so in words donediff knows ("so far", "yesterday", "last session"). A claim about a commit made on the server (through GitHub's API, for example) can read CONTRADICTED too.
- Many claims are found by a short English list of words ("deployed", "is live", "shipped to production", "N of N pass", "N/N tests", "committed as <id>", "report at / saved to / wrote <path>", "edited / updated / modified `<file>`", "`<command>` worked / ran successfully / exited with code 0 / ran without errors / was executed", "created <file>", "<file> was created / written / added"). The deploy check knows only the commands in its table; a deploy any other way stays UNVERIFIED. A run claim is read only when it names the command or script in backticks: "the script ran successfully" is not checked.

## Part of the agent accountability suite

Five zero-dependency tools that audit a finished agent session from five angles:

- **donediff**, did the agent's claims ("tests pass") match reality?
- [agent-leaks](https://github.com/0xelitesystem/agent-leaks), did it leak secrets into the transcript?
- [agent-blast-radius](https://github.com/0xelitesystem/agent-blast-radius), what irreversible actions did it take?
- [agent-rules](https://github.com/0xelitesystem/agent-rules), did it follow your `CLAUDE.md`?
- [agent-cost](https://github.com/0xelitesystem/agent-cost), where did the tokens and money go?

## Roadmap

- [ ] `donediff watch`, live-tail the active session, flag claims as they happen
- [ ] Claude Code Stop-hook integration: auto-audit every session on completion
- [ ] Optional LLM-assisted claim extraction (`--llm`) for non-template phrasing
- [ ] Re-run mode: actually re-execute the detected test command now and compare

## Development

```bash
git clone https://github.com/0xelitesystem/donediff
cd donediff
pip install -e .[dev]
pytest

# time an audit of a synthetic 2,000-transcript, 1 GB session (delete the folder after)
python benchmarks/bench_delegated.py /tmp/donediff-bench --files 2000 --mb 1024
```

## More

Part of a catalog of single-file browser tools and plain-language references, all MIT licensed and dependency-free: [0xelitesystem.github.io](https://0xelitesystem.github.io/). Built by [elitesystem.ai](https://elitesystem.ai).

## License

[MIT](LICENSE)
