"""Exercise the installed shim and SDL provider with scratch game and save fixtures."""

import base64
import shutil
import subprocess
from pathlib import Path
from unittest.mock import patch

from src.cli import manage
from src.core import BUILD, Context, check, hash_file
from src.fixes.powershell_shim import fix as shim
from src.fixes.powershell_shim import wine
from src.fixes.workshop_ready import builds, fix
from tests.fixtures import snapshot

from ..powershell_shim.check import quote, windows

FIXES = (shim.PowerShellShimFix(), fix.WorkshopReadyFix())
ONLY = [item.id for item in FIXES]


def status(ctx: Context, expected: str) -> None:
    for item in FIXES:
        report = item.status(ctx)
        check(report.state == expected, f"Expected {expected}: {report}")


def launch(ctx: Context, case: str) -> None:
    loader, env = wine.wine_context(ctx.prefix, ctx.wine)
    env["DDFIX_TRACE"] = "1"
    if case == "conflict":
        env["SDL_DYNAMIC_API"] = r"C:\External\foreign.dll"
    directory = ctx.game.parent / case
    saves = directory / "saves"
    saves.mkdir(parents=True)
    slot = saves / "slot.bin"
    slot.write_bytes(bytes(range(256)))
    (saves / "persist.json").write_bytes(b'{"day":1}\n')
    before = snapshot(saves)
    args = '-skipfeflow -profile steam_profile_1 -mod_profile "C:/test profile.json" -case '
    script = (
        f"Start-Process -FilePath {quote(windows(ctx.game / builds.EXE))} "
        f"-WorkingDirectory {quote(windows(directory))} -ArgumentList {quote(args + case)}"
    )
    data = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    subprocess.run(
        [loader, ctx.prefix / shim.TARGET, "-NoProfile", "-EncodedCommand", data],
        cwd=directory,
        env=env,
        timeout=45,
        check=True,
    )
    # The shim closes its handles immediately. Wait for the child and its log writes.
    wine.flush_wineserver(loader, env)
    report = (directory / "result.log").read_text()
    check(report.endswith(f"PASS {case}\n"), f"{case} did not finish: {report}")
    if case == "delayed":
        check("RELEASED 1 Steam mods" in report, report)
        check(slot.read_bytes() == bytes(range(256)) + b"!", "Expected exactly one auto-load")
    else:
        check(snapshot(saves) == before, f"{case}: scratch saves changed")
    if case in ("delayed", "missing", "timeout"):
        check("21 -> 1 held for 8 frames" in report, report)
    if case in ("missing", "timeout"):
        check(
            "permanent ABORTING, SDL_QUIT received" in report and "RELEASED" not in report, report
        )
        if case == "missing":
            check("ABORTING missing Steam ID: 123" in report, report)
        else:
            check("ABORTING Workshop timeout after 15000 ms" in report, report)
            check(report.count("WAITING_WORKSHOP") >= 6, report)
    print(
        f"PASS workshop-ready {case}",
        "one simulated save" if case == "delayed" else "saves unchanged",
    )


def run(work: Path, ctx: Context, source: Path) -> None:
    check(
        work.parent == Path("/tmp")
        and work.name.startswith("ddfix.")
        and work.resolve() == work
        and ctx.prefix.resolve() == work / "prefix",
        "Expected an isolated scratch prefix",
    )
    ctx = Context(work / "workshop", ctx.prefix, ctx.state, ctx.wine)
    binary = ctx.game / builds.EXE
    binary.parent.mkdir(parents=True)
    shutil.copyfile(source, ctx.game / builds.SDL)
    shutil.copyfile(BUILD / "TestAdapter.exe", binary)
    shutil.copyfile(BUILD / "TestGame.exe", binary.parent / "TestGame.exe")
    files = builds.GameFiles.inspect(ctx.game)
    check(
        any(
            files.sdl == sdl and build == "27064903" for (_, sdl), build in builds.SUPPORTED.items()
        ),
        f"Expected build 27064903 SDL2.dll, got {files.sdl}",
    )
    (ctx.prefix / "drive_c/test profile.json").write_text(
        '{"version":1,"mods":[{"source":"Steam","name":"123"}]}'
    )
    target = ctx.prefix / shim.TARGET
    target.unlink(missing_ok=True)
    loader, env = wine.wine_context(ctx.prefix, ctx.wine)
    previous = wine.saved_override(ctx.prefix)
    # Only the Python installer accepts the fixture. The native build guard stays intact.
    with patch.dict(builds.SUPPORTED, {(files.exe, files.sdl): "27064903"}):
        status(ctx, "stock")
        manage("install", ctx, ONLY)
        status(ctx, "installed")
        dll = ctx.prefix / fix.DLL
        check(hash_file(dll) == hash_file(fix.RUNTIME), "Installed runtime differs from build")
        result = subprocess.run(
            [loader, "TestGame.exe"],
            cwd=binary.parent,
            env=env,
            timeout=30,
            check=True,
            stdout=subprocess.PIPE,
            text=True,
        )
        check("844 slots OK" in result.stdout, result.stdout)
        print(result.stdout.strip())
        logs = list(
            (ctx.prefix / "drive_c/users").glob(
                "*/AppData/Local/dd-mod-manager-fix/workshop-ready.log"
            )
        )
        check(len(logs) == 1, "Expected one runtime log")
        log = logs[0]
        check(
            log.read_text().count("TestGame SDL_DYNAPI_entry v1 0x1a60 OK") == 1,
            "Missing or repeated SDL bootstrap",
        )
        for case in ("delayed", "missing", "timeout", "conflict"):
            launch(ctx, case)
        moved = dll.rename(work / dll.name)
        try:
            launch(ctx, "missing-dll")
        finally:
            moved.rename(dll)
        text = log.read_text()
        check(
            text.count("BOOTSTRAP SDL_DYNAPI_entry") == 3
            and text.count("DISABLED unsupported build") == 3,
            text,
        )
        manage("uninstall", ctx, ONLY)
        status(ctx, "stock")
        for path in (
            target,
            ctx.prefix / fix.ROOT.parent,
            ctx.state / fix.RECORD,
            ctx.state / shim.RECORD,
        ):
            check(not path.exists(), f"Leftover {path}")
        check(wine.saved_override(ctx.prefix) == previous, "Override not restored")
    print(
        "PASS workshop-ready install, installed status, SDL bootstrap, uninstall and stock status"
    )
