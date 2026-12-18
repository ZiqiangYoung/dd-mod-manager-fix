#!/usr/bin/env python3
"""Inspect, install or restore the DD1 Mod Manager 0.9.22 status fix on Linux."""

import argparse
import sys
from pathlib import Path

from dd1_status_fix import config
from dd1_status_fix.installer import manage


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.ArgumentDefaultsHelpFormatter
    )
    parser.add_argument(
        "action", choices=["status", "install", "uninstall"], nargs="?", default="status"
    )
    parser.add_argument(
        "--game-dir", type=Path, default=config.GAME, help="Darkest Dungeon directory"
    )
    parser.add_argument(
        "--state-dir", type=Path, default=config.STATE, help="Backup and installation state"
    )
    args = parser.parse_args()
    try:
        manage(args.action, args.game_dir.expanduser(), args.state_dir.expanduser())
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"dd1-status-fix: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
