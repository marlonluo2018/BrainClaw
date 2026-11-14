"""Record and verify how far an outbox draft was taken through the send gate.

Usage: py -3 assistant_brain/scripts/draft_state.py mark <file> <state> [--at ISO]
       py -3 assistant_brain/scripts/draft_state.py check <file>

Why this exists: EMAIL_WORKFLOW.md requires a reviewed draft approved by the user
before anything is sent, but "approved" used to live only in the conversation.
A new session could not read it back, so the rule was a prompt habit rather than
a checkable fact. This script writes that fact into the draft file itself, as a
machine-readable comment in the header:

    <!-- draft-state: presented -->
    <!-- draft-state: reviewed -->
    <!-- draft-state: approved approved_at: 2026-11-04T13:20:00+08:00 -->

States are ordered presented < reviewed < approved. Re-marking a draft with an
earlier state still records it (that is the honest record: the draft was revised
and needs review again), but it is warned about, because it takes the draft back
below the send gate.

check exit codes, and why the default is to let the send through:

  0 - the draft is approved, or the state cannot be established at all
      (missing file, unreadable file, no draft-state marker, unrecognised value).
      A warning goes to stdout/stderr; the send proceeds.
  1 - ONLY when the header explicitly says presented or reviewed, i.e. the file
      states on its own face that it has not been approved yet.

The asymmetry is deliberate. This check sits on the send path: refusing to send a
draft the user approved costs a real, immediate failure, while letting an
unmarked or unrecognisable draft through merely reproduces the guarantee that
worked before this script existed (the prompt rule). So ambiguity warns and
passes; only a positive, readable "not approved" blocks.
"""

from __future__ import annotations

import argparse
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

from shared_config import configure_utf8_stdio

configure_utf8_stdio()

STATES = ("presented", "reviewed", "approved")
STATE_RANK = {state: rank for rank, state in enumerate(STATES)}

# One line, hidden in an HTML comment, near the top of the file. The pattern is
# deliberately lenient about whitespace and about the approved_at value; what it
# must be strict about is the state word itself, since that is what the gate reads.
STATE_RE = re.compile(
    r"<!--\s*draft-state:\s*(?P<state>[A-Za-z_-]+)\s*(?P<rest>[^>]*?)\s*-->",
    re.IGNORECASE,
)
APPROVED_AT_RE = re.compile(r"approved_at:\s*(?P<at>[^\s>]+)", re.IGNORECASE)

# Comments are matched in the first slice of the file, not the whole body: a
# stale draft-state line copied into the visible body of a later draft must not be
# picked up. outbox HTML drafts carry a short header, so this is generous.
HEADER_SCAN_CHARS = 4000


def _now_iso() -> str:
    return datetime.now().astimezone().replace(microsecond=0).isoformat()


def _read_source_text(path: Path) -> tuple[str, list[str]]:
    """Return (text, warnings) for a draft file.

    Never raises for a missing or unreadable file: the caller decides, and both
    callers (mark and check) treat "cannot read" as an outcome to report, not a
    crash. utf-8-sig is used because a body written by an editor may carry a BOM.
    """
    try:
        return path.read_text(encoding="utf-8-sig"), []
    except FileNotFoundError:
        return "", [f"draft file not found: {path}"]
    except OSError as exc:
        return "", [f"could not read draft file {path}: {exc}"]


def _parse_state(text: str, path: Path) -> tuple[str | None, str | None, list[str]]:
    """Parse the header of already-read draft text. See read_state()."""
    warnings: list[str] = []
    match = STATE_RE.search(text[:HEADER_SCAN_CHARS])
    if not match:
        warnings.append(f"no draft-state marker found in {path}")
        return None, None, warnings

    state = match.group("state").lower()
    if state not in STATE_RANK:
        warnings.append(f"unrecognised draft-state value {match.group('state')!r} in {path}")
        return None, None, warnings

    approved_at = None
    if state == "approved":
        stamp = APPROVED_AT_RE.search(match.group("rest"))
        approved_at = stamp.group("at") if stamp else None
        if approved_at is None:
            warnings.append(f"approved draft {path} has no approved_at stamp")
    return state, approved_at, warnings


def read_state(path: Path) -> tuple[str | None, str | None, list[str]]:
    """Return (state, approved_at, warnings) as recorded in a draft's header.

    state is None when no marker is present or its value is not a known state;
    whether that should block sending is the caller's decision, not this
    function's — see should_allow_send().
    """
    text, warnings = _read_source_text(path)
    if not text:
        return None, None, warnings
    return _parse_state(text, path)


def should_allow_send(state: str | None) -> bool:
    """True unless the file itself says the draft is not approved yet.

    Only the two pre-approval states block. Anything unresolved — None from a
    missing marker, an unreadable file, or a value this code did not anticipate —
    passes: see the module docstring for why the default points that way.
    """
    return state not in ("presented", "reviewed")


def mark(path: Path, state: str, at: str | None = None) -> tuple[str | None, list[str]]:
    """Write a draft-state marker for path. Returns (new state, warnings).

    The marker goes in the header: the existing marker line is rewritten in
    place when present, otherwise the line is inserted at the top of the file.
    Insertion at the top (rather than below the first line) is what keeps the
    marker discoverable by read_state()'s bounded header scan no matter how much
    boilerplate a draft opens with.
    """
    state = state.strip().lower()
    if state not in STATE_RANK:
        raise ValueError(f"unknown state {state!r}; expected one of {', '.join(STATES)}")

    # mark only ever writes, so an unreadable draft is an error here — unlike
    # check, which reports it and lets the send through.
    try:
        text = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError as exc:
        raise FileNotFoundError(f"draft file not found: {path}") from exc
    except OSError as exc:
        raise OSError(f"could not read draft file {path}: {exc}") from exc

    warnings: list[str] = []
    previous, _previous_at, _previous_warnings = _parse_state(text, path)

    if state == "approved":
        stamp = at or _now_iso()
        line = f"<!-- draft-state: approved approved_at: {stamp} -->"
        described = f"approved (approved_at: {stamp})"
    else:
        line = f"<!-- draft-state: {state} -->"
        described = state

    if previous is not None and STATE_RANK[state] < STATE_RANK[previous]:
        warnings.append(
            f"state moved backwards: {previous} -> {state}; the draft must be reviewed again before it can be sent"
        )

    existing = STATE_RE.search(text[:HEADER_SCAN_CHARS])
    if existing:
        updated = text[: existing.start()] + line + text[existing.end():]
    else:
        updated = line + "\n" + text

    try:
        path.write_text(updated, encoding="utf-8")
    except OSError as exc:
        raise OSError(f"could not write draft file {path}: {exc}") from exc

    # Report what was written: this file travels by git and by hand, and a silent
    # rewrite of the draft body is exactly the kind of change that must be visible.
    print(f"{path}: {described}")
    return state, warnings


def check(path: Path) -> int:
    """Gate the send. Returns the process exit code (0 allow, 1 block)."""
    state, approved_at, warnings = read_state(path)

    if state == "approved":
        detail = f" approved_at={approved_at}" if approved_at else ""
        print(f"ALLOW: {path} is approved{detail}")
        return 0

    if should_allow_send(state):
        reason = "no readable draft-state" if state is None else f"state={state}"
        print(f"ALLOW with warning: {reason} for {path} — sending is not blocked, but approval is unverified")
        for warning in warnings:
            print(f"WARNING: {warning}")
        return 0

    print(f"BLOCK: {path} is only '{state}' — it has not been approved, do not send")
    print("Refusing the send is the correct outcome here: the draft file states it is not approved yet.")
    for warning in warnings:
        print(f"WARNING: {warning}")
    return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Record or verify the review/approval state of an outbox draft",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    mark_parser = sub.add_parser("mark", help="write a draft-state marker into the draft header")
    mark_parser.add_argument("file", type=Path)
    mark_parser.add_argument("state", choices=STATES)
    mark_parser.add_argument(
        "--at",
        default=None,
        help="ISO timestamp for approved_at (default: now, local timezone)",
    )

    check_parser = sub.add_parser("check", help="exit 1 only when the draft says it is not approved")
    check_parser.add_argument("file", type=Path)

    args = parser.parse_args(argv)

    if args.command == "mark":
        try:
            _state, warnings = mark(args.file, args.state, args.at)
        except (ValueError, FileNotFoundError, OSError) as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 2
        for warning in warnings:
            print(f"WARNING: {warning}")
        return 0

    return check(args.file)


if __name__ == "__main__":
    raise SystemExit(main())
