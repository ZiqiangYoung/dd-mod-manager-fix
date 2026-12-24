"""Manage DD1 Mod Manager fixes under Proton. All fixes are selected by default."""

import argparse
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path
from typing import Literal

from .core import COMMAND, GAME, PREFIX, STATE, VERSION, Action, Change, Context, Fix, state_lock
from .fixes import FIXES, select_fixes

EXPECTED_ERRORS = (OSError, RuntimeError, ValueError, subprocess.CalledProcessError)


def exit_code_for(exc: Exception) -> int:
    if isinstance(exc, OSError):
        code = exc.errno
    elif isinstance(exc, subprocess.CalledProcessError):
        code = exc.returncode
    else:
        return 1
    return code if isinstance(code, int) and 1 <= code <= 125 else 1


def _status(fixes: Sequence[Fix], ctx: Context) -> int:
    """Report every selected fix and return the first failure's exit code."""
    code = 0
    reports = []
    for fix in fixes:
        try:
            report = fix.status(ctx)
        except EXPECTED_ERRORS as exc:
            print(f"[{fix.id}] {exc}", file=sys.stderr)
            code = code or exit_code_for(exc)
            continue
        lines = [f"[{report.fix_id}] {report.state}", f"  target: {report.target}"]
        lines.extend(f"  {key}: {value}" for key, value in report.details)
        reports.append("\n".join(lines))
    if reports:
        print("\n\n".join(reports))
    return code


def manage(
    action: Literal["status"] | Action, ctx: Context, only: Sequence[str] | None = None
) -> int:
    fixes = select_fixes(only)
    if action == "status":
        return _status(fixes, ctx)
    if action not in ("install", "uninstall"):
        raise ValueError(f"Unknown action: {action}")

    forbidden = {parent for fix in fixes for parent in fix.forbidden_state_parents(ctx)}
    with state_lock(ctx.state, forbidden):
        ctx = replace(ctx, batch=frozenset(fix.id for fix in fixes))
        changes: list[tuple[Fix, Change]] = [(fix, fix.preflight(ctx, action)) for fix in fixes]
        if action == "uninstall":
            changes.reverse()
        for fix, apply in changes:
            print(f"[{fix.id}] {apply()}")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog=COMMAND,
        description=__doc__,
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
        epilog=" ".join(f"{fix.id}: {fix.summary}" for fix in FIXES),
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {VERSION}")
    parser.add_argument(
        "action",
        choices=["status", "install", "uninstall"],
        nargs="?",
        default="status",
        help="Check, install or remove the selected fixes",
    )
    parser.add_argument(
        "--only",
        action="append",
        choices=[fix.id for fix in FIXES],
        metavar="FIX",
        help="Filter by fix ID (repeatable)",
    )
    parser.add_argument("--game-dir", type=Path, default=GAME, help="Darkest Dungeon directory")
    parser.add_argument("--prefix", type=Path, default=PREFIX, help="Proton prefix directory")
    parser.add_argument("--state-dir", type=Path, default=STATE, help="Backups and install records")
    parser.add_argument("--wine", type=Path, help="Override the Proton Wine executable")
    args = parser.parse_args(argv)
    try:
        ctx = Context(
            game=args.game_dir.expanduser(),
            prefix=args.prefix.expanduser(),
            state=args.state_dir.expanduser(),
            wine=args.wine.expanduser() if args.wine else None,
        )
        return manage(args.action, ctx, args.only)
    except EXPECTED_ERRORS as exc:
        print(f"{COMMAND}: {exc}", file=sys.stderr)
        return exit_code_for(exc)
