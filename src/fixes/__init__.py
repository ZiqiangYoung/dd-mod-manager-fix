"""Mod Manager fixes in execution order."""

from collections.abc import Sequence

from ..core import Fix
from .fd_range import FdRangeFix
from .powershell_shim import PowerShellShimFix
from .workshop_ready import WorkshopReadyFix

FIXES: tuple[Fix, ...] = (FdRangeFix(), PowerShellShimFix(), WorkshopReadyFix())
FIX_BY_ID: dict[str, Fix] = {fix.id: fix for fix in FIXES}


def select_fixes(only: Sequence[str] | None = None) -> tuple[Fix, ...]:
    if not only:
        return FIXES
    requested = set(only)
    unknown = requested.difference(FIX_BY_ID)
    if unknown:
        raise ValueError(f"Unknown fix ID(s): {', '.join(sorted(unknown))}")
    return tuple(fix for fix in FIXES if fix.id in requested)
