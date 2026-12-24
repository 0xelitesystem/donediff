"""donediff: audit what your coding agent claimed against what it did.

Usage:
  donediff audit <transcript.jsonl | session-id-prefix | latest> [options]
  donediff list [--project NAME] [--limit N]

Options:
  --main-only       read only the main transcript (v0.1 behaviour); by default
                    the session's sub-agent and workflow transcripts count too
  --project NAME    only consider transcripts whose project folder matches
  --json            emit machine-readable JSON instead of the terminal report
  --md FILE         also write a Markdown report to FILE
  --no-disk-check   skip filesystem and git checks (transcript evidence only)
  --fail-under N    exit 1 if the donediff score is below N or any claim is
                    CONTRADICTED, exit 3 if the session has no score (CI gate)
  --no-color        disable ANSI colors
  --full-paths      JSON and Markdown reports show home folders in full; by
                    default a home folder (C:\\Users\\<name>, /home/<name>,
                    /Users/<name>) shows as ~
  --agent NAME      transcript reader: auto (default), claude-code, codex,
                    opencode, gemini, qwen, cline or goose (opencode and goose
                    target: a session id, the database path, or the database
                    path + "#<session id>")

Exit codes:
  0  audit ran (and, with --fail-under, the score is N or more and no claim
     is CONTRADICTED)
  1  with --fail-under N: the score is below N, or a claim is CONTRADICTED
  2  transcript not found or not a transcript, bad arguments, or a report
     could not be written
  3  --fail-under was given and the session has no score (no checkable claims)
"""

from __future__ import annotations

import argparse
import os
import re
import sys
import tempfile
import time
from datetime import datetime

from . import __version__
from .claims import extract_claims
from .gaming import detect_gaming
from .models import AuditResult, Verdict
from .readers import (AGENT_CHOICES, AmbiguousSession, NotATranscript, UnreadableSession,
                      not_a_transcript, select, select_for_list, short_ids)
from .report import render_json, render_markdown, render_terminal
from .score import score_audit
from .verify import verify_claims


EXIT_BELOW = 1  # score below --fail-under, or a claim is CONTRADICTED
_UNSAFE_ID = re.compile(r"[\x00-\x1f\x7f-\x9f\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]")
EXIT_NO_SCORE = 3  # --fail-under given and the session has no score

_EXIT_CODES = """exit codes:
  0  audit ran (and, with --fail-under, the score is N or more and no claim
     is CONTRADICTED)
  1  with --fail-under N: the score is below N, or a claim is CONTRADICTED
  2  transcript not found or not a transcript, bad arguments, or a report
     could not be written
  3  --fail-under was given and the session has no score (no checkable claims)"""


def run_audit(target: str, project: str | None = None, check_disk: bool = True,
              main_only: bool = False, agent: str = "auto") -> AuditResult:
    """Library entry point: audit a transcript and return the result.

    Unless main_only, the session's sub-agent and workflow transcripts are
    discovered next to it and their command results count as evidence.
    `agent` picks the transcript reader (donediff.readers).
    """
    reader = select(agent, target, project)
    path = reader.resolve(target, project)
    try:
        return _audit(reader, path, agent, check_disk, main_only)
    except (RecursionError, MemoryError):  # one odd call is a plain line and exit 2, never a traceback
        raise UnreadableSession(f"{path.name}: too deeply nested or too large to read, so nothing in it was checked") from None


def _audit(reader, path, agent: str, check_disk: bool, main_only: bool) -> AuditResult:
    started = time.perf_counter()
    session = reader.parse(path)
    if not session.events and not reader.detect(path):
        raise not_a_transcript(reader, path, session.unrecognised, agent)
    session.main_only = main_only  # the scope says --main-only only when it was given
    session.scan.files = 1
    try:
        session.scan.bytes = path.stat().st_size
    except OSError:
        pass
    if not main_only:
        reader.attach_sources(session)
        session.scan.files += len(session.sources)
    session.scan.seconds = time.perf_counter() - started
    claims = extract_claims(session)
    result = AuditResult(
        session=session,
        findings=verify_claims(session, claims, check_disk=check_disk),
        gaming_signals=detect_gaming(session),
    )
    return score_audit(result)


def _whole_number(low: int, high: int | None = None):
    """An argparse type: a whole number from low (to high), else a plain usage error."""
    def parse(text: str) -> int:
        try:
            value = int(text)
        except ValueError:
            raise argparse.ArgumentTypeError(f"{text} is not a whole number") from None
        if value < low or (high is not None and value > high):
            span = f"from {low} to {high}" if high is not None else f"{low} or more"
            raise argparse.ArgumentTypeError(f"{text} is out of range: use {span}")
        return value
    return parse


def expand_leading_tilde(value: str) -> str:
    """A path argument with a leading "~", "~/" or "~\\" joined to the current
    user's home, as bash and pwsh 7 do; Windows PowerShell 5.1 and cmd pass
    it through as typed. A tilde anywhere else, a "~user" form, or a home
    that cannot be found leaves the value as typed."""
    if value != "~" and not value.startswith(("~/", "~\\")):
        return value
    home = os.path.expanduser("~")
    if not home or home == "~":
        return value
    if value == "~":
        return home
    return home.rstrip("/\\") + value[1:]


def _cannot_write(where: str, exc: OSError) -> int:
    reason = exc.strerror or exc.__class__.__name__
    try:
        print(f"donediff: cannot write {where}: {reason}", file=sys.stderr)
    except OSError:
        pass
    return 2


def _write_report(target: str, text: str) -> None:
    """Write a report file through a temp file beside it, renamed into place,
    so a failed write leaves no empty or partial report. Text a log
    could not encode (a lone surrogate) is written as "?", never raised."""
    data = text.encode("utf-8", errors="replace")
    folder = os.path.dirname(os.path.abspath(target))
    fd, temp = tempfile.mkstemp(prefix=".donediff-", suffix=".tmp", dir=folder)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.replace(temp, target)
    except BaseException:
        try:
            os.unlink(temp)
        except OSError:
            pass
        raise


def _cmd_audit(args: argparse.Namespace) -> int:
    target = expand_leading_tilde(args.target)
    md_path = expand_leading_tilde(args.md) if args.md else args.md
    try:
        result = run_audit(target, args.project, check_disk=not args.no_disk_check,
                           main_only=args.main_only, agent=args.agent)
    except (FileNotFoundError, UnreadableSession, AmbiguousSession, NotATranscript) as exc:
        print(f"donediff: {exc}", file=sys.stderr)
        return 2

    # A report that cannot be written is one plain line and exit 2, never a
    # traceback and never exit 1, which means "below --fail-under".
    if args.md:
        try:
            _write_report(md_path, render_markdown(result, full_paths=args.full_paths))
        except OSError as exc:
            return _cannot_write(args.md, exc)
    try:
        if args.json:
            print(render_json(result, full_paths=args.full_paths))
        else:
            color = False if args.no_color else None
            print(render_terminal(result, color=color))
        if args.md and not args.json:
            print(f"  markdown report written to {args.md}\n")
        sys.stdout.flush()
    except OSError as exc:
        return _cannot_write("the report to standard output", exc)

    if args.fail_under is not None:
        if result.score is None:
            print(f"donediff: no score (no checkable claims), which fails "
                  f"--fail-under {args.fail_under} (exit {EXIT_NO_SCORE})", file=sys.stderr)
            return EXIT_NO_SCORE
        # The gate never passes on an average while a claim is shown false:
        # there is no notion of a critical claim, so every claim counts.
        contradicted = sum(f.verdict is Verdict.CONTRADICTED for f in result.findings)
        if contradicted:
            print(f"donediff: {contradicted} claim{'s' if contradicted != 1 else ''} "
                  f"CONTRADICTED, which fails --fail-under {args.fail_under} "
                  f"whatever the score (exit {EXIT_BELOW})", file=sys.stderr)
            return EXIT_BELOW
        if result.score < args.fail_under:
            return EXIT_BELOW
    return 0


def _cmd_list(args: argparse.Namespace) -> int:
    reader = select_for_list(args.agent, args.project)
    found = reader.discover(args.project)
    transcripts = found[: args.limit]
    if not transcripts:
        where = f" matching --project {args.project}" if args.project else ""
        print(f"no transcripts found under {reader.location}{where}", file=sys.stderr)
        return 2
    # ids long enough that each names one session, so `audit <id>` gets that row
    ids = [_UNSAFE_ID.sub("?", i) for i in short_ids(found, transcripts, reader.session_keys,
                                                  getattr(reader, "id_width", 8))]
    width = max(len(i) for i in ids + ["ID"])
    print(f"{'ID'.ljust(width)}  {'MODIFIED':<16}  {'SIZE':>9}  PROJECT")
    for path, short_id in zip(transcripts, ids):
        mtime = datetime.fromtimestamp(path.stat().st_mtime)
        size_kb = path.stat().st_size // 1024
        _, project = reader.describe(path)
        print(f"{short_id.ljust(width)}  {mtime:%Y-%m-%d %H:%M}  {size_kb:>6} KB  "
              f"{project}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="donediff",
        description="Audit what your coding agent claimed against what it actually did.",
    )
    parser.add_argument("--version", action="version", version=f"donediff {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    audit = sub.add_parser("audit", help="audit one session transcript",
                           epilog=_EXIT_CODES,
                           formatter_class=argparse.RawDescriptionHelpFormatter)
    audit.add_argument("target", help="a transcript file, the first characters of a session id "
                       "from 'donediff list', or 'latest'")
    audit.add_argument("--project",
                       help="only sessions whose project folder name contains this text")
    audit.add_argument("--main-only", action="store_true",
                       help="read the main transcript only, not its sub-agents and workflows")
    audit.add_argument("--json", action="store_true", help="JSON output")
    audit.add_argument("--md", metavar="FILE", help="write Markdown report to FILE")
    audit.add_argument("--no-disk-check", action="store_true",
                       help="check the transcript only; do not look at your project folder or git")
    audit.add_argument("--fail-under", type=_whole_number(0, 100), metavar="N",
                       help="exit 1 if the donediff score is below N or any claim "
                            "is CONTRADICTED, exit 3 if the session has no score (for CI)")
    audit.add_argument("--no-color", action="store_true", help="plain output")
    audit.add_argument("--full-paths", action="store_true",
                       help="JSON and Markdown keep home folders in paths (shown as ~ by default)")
    audit.add_argument("--agent", choices=AGENT_CHOICES, default="auto",
                       help="which coding agent wrote the transcript (default: auto)")
    audit.set_defaults(func=_cmd_audit)

    lst = sub.add_parser("list", help="list recent session transcripts")
    lst.add_argument("--project", help="only sessions whose project folder name contains this text")
    lst.add_argument("--limit", type=_whole_number(1), default=15, metavar="N",
                     help="show at most N sessions, newest first (default: 15)")
    lst.add_argument("--agent", choices=AGENT_CHOICES, default="auto",
                     help="which coding agent's sessions to list (default: auto)")
    lst.set_defaults(func=_cmd_list)

    return parser


def main(argv: list[str] | None = None) -> int:
    # Windows consoles often default to cp1252, which can't print ✓/✗/⚠.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
