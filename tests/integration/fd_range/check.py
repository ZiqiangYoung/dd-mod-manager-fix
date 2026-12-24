"""Observe helper launches, reported states and resource usage in a scratch prefix."""

import json
import re
import shutil
import subprocess
import time
from pathlib import Path
from unittest.mock import patch

from src.cli import manage
from src.core import BUILD, Context, check, hash_file
from src.fixes.fd_range import fix, pck
from src.fixes.powershell_shim.wine import wine_context

FRAMES = {"baseline": 540, "scenario": 660, "stress": 2000, "idle": 2800}


def prepare_offline(work: Path, ctx: Context, original: Path) -> None:
    """Use the verified stock manager backup without copying any live game tools."""
    print("fd-range: stock manager with offline helper, Steam and Godot fixtures")
    game = work / "dependencies"
    extension = BUILD / "TestExtension.dll"
    helper = BUILD / "TestHolder.exe"
    for name in (
        "addons/conflict_analyzer/bin/dd1_conflict_gdextension.dll",
        "tools/mod_manager/addons/dson_converter/bin/dson_converter_gdextension.dll",
        "tools/mod_manager/addons/archive_extractor/bin/archive_extractor_gdextension.dll",
        "tools/mod_manager/addons/steam_cloud_register/bin/steam_cloud_register_gdextension.dll",
        fix.API,
    ):
        target = game / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(extension, target)
    shutil.copyfile(helper, game / fix.HELPER)
    (game / "steam_appid.txt").write_text("262060")
    (game / "pin").touch()
    component = {
        "id": "workshop_cli",
        "relative_path": str(fix.HELPER),
        "required_files": [str(fix.API)],
        "version": "0.9.22",
        "sha256": hash_file(helper),
    }
    manifest = {
        "schema": 1,
        "platform": "windows",
        "arch": "x86_64",
        "components": {"cli": [component]},
    }
    (game / "manifest.json").write_text(json.dumps(manifest))
    with patch.multiple(fix, HELPER_HASH=hash_file(helper), API_HASH=hash_file(extension)):
        prepare(work, ctx, game, original)


def prepare(work: Path, ctx: Context, game: Path, original: Path) -> None:
    check(hash_file(original) == pck.ORIGINAL, f"Expected stock DD1 MM 0.9.22: {original}")
    fix.verify_dependencies(game)
    common = work / "steam/steamapps/common"
    common.mkdir(parents=True)
    patched = ctx.game
    (common / "DarkestDungeon").symlink_to(patched)
    for folder in (work / "baseline", patched):
        folder.mkdir()
        for name in ("tools", "addons"):
            shutil.copytree(game / name, folder / name)
        for name in ("steam_appid.txt", "pin", "manifest.json"):
            shutil.copy2(game / name, folder / name)
        shutil.copy2(original, folder / fix.NAME)

    manage("install", ctx, only=["fd-range"])
    check(
        hash_file(patched / fix.DLL) == hash_file(BUILD / "ddfix_fd_probe.dll"), "Wrong probe DLL"
    )
    holder = BUILD / "TestHolder.exe"
    check(holder.stat().st_size < 50_000, "Unexpected test process size")
    for name in ("TestHolder.exe", "Darkest.exe"):
        shutil.copyfile(holder, patched / name)
    shutil.copyfile(Path(__file__).with_name("stress.gd"), work / "stress.gd")


def find_manager(directory: Path) -> Path | None:
    for proc in Path("/proc").glob("[0-9]*"):
        try:
            if not (proc / "comm").read_bytes().startswith(b"DD1 Mod Manager"):
                continue
            if (proc / "cwd").resolve() == directory:
                return proc
        except OSError:
            continue
    return None


def sample(proc: Path) -> tuple[int, int, int] | None:
    try:
        fds = [int(item.name) for item in (proc / "fd").iterdir()]
        return len(fds), max(fds), len((proc / "maps").read_bytes().splitlines())
    except (ValueError, OSError):
        return None


def verify(label: str, text: str) -> None:
    lines = text.splitlines()
    launches = sum(
        "steam_workshop_helper.exe" in line
        and "--status" in line
        and "CreateProcessInternalW" in line
        for line in lines
    )
    observations = [
        json.loads(line.split("] ", 1)[1])
        for line in lines
        if line.startswith("[ddfix:fd-range] {")
    ]
    if label != "stress":
        print(label, "observations", len(observations), "status launches", launches)
    check(
        "ERROR:" not in text and "were leaked at exit" not in text, f"{label}: Godot error or leak"
    )
    if label == "baseline":
        check(launches >= 4, "The stock control did not launch enough status helpers")
        return
    check("steam_workshop_helper.exe" not in text, f"{label}: unexpected Workshop helper")
    if label == "stress":
        check("STRESS PASS 20000" in text, "Stress run did not finish")
        counts = [
            (int(match[1]), float(match[2]))
            for line in lines
            if (match := re.fullmatch(r"sample (\d+) ([0-9.]+)", line))
        ]
        check([n for n, _ in counts] == list(range(2000, 20001, 2000)), "Missing stress samples")
        check(len({value for _, value in counts}) == 1, f"Godot object count changed: {counts}")
        print("Godot objects", counts)
        print(next(line for line in lines if "STRESS PASS" in line))
        return
    transitions = []
    for event in observations:
        if event["game_running"]:
            state = "game"
        elif event["lease_busy"]:
            state = "lease"
        else:
            state = "ready"
        check(
            event["process_scan_ok"] and event["launch_ready"] == (state == "ready"),
            f"Inconsistent status: {event}",
        )
        if not transitions or state != transitions[-1]:
            transitions.append(state)
    print("transitions", transitions)
    expected = ["ready", "game", "ready", "lease", "ready"] if label == "scenario" else ["ready"]
    check(transitions == expected and len(observations) >= 6, f"Unexpected {label} observations")


def monitor(manager_process, manager, log, label, env, wine, children):
    """Launch each stand-in once, timed from the manager's initialization message."""
    scenario = (
        [
            (1.0, "Darkest.exe", "game", "2100"),
            (4.5, "TestHolder.exe", "mutex", "2200"),
        ]
        if label == "scenario"
        else []
    )
    marker = (
        b"[ddfix:fd-range] Native session gate installed"
        if label == "stress"
        else b"Main window initialization completed"
    )
    deadline = time.monotonic() + 210
    proc = None
    initialized = None
    samples = []
    while manager_process.poll() is None:
        now = time.monotonic()
        check(now < deadline, f"{label}: timed out")
        if initialized is None and marker in log.read_bytes():
            initialized = now
        if initialized is not None:
            if scenario and now - initialized >= scenario[0][0]:
                _, exe, mode, duration = scenario.pop(0)
                child = subprocess.Popen(
                    [wine, manager / exe, mode, duration],
                    cwd=manager,
                    env=env,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.STDOUT,
                )
                children.append(child)
            proc = proc or find_manager(manager)
            if proc and (metrics := sample(proc)):
                samples.append(metrics)
        time.sleep(0.25)
    if samples:
        peak = tuple(map(max, zip(*samples, strict=True)))
        print(
            f"{len(samples)} samples (fds/maxfd/maps): first {samples[0]}, last {samples[-1]}, peak {peak}"
        )


def probe(work: Path, wine: Path, label: str) -> None:
    check(
        work.parent == Path("/tmp") and work.name.startswith("ddfix.") and not work.is_symlink(),
        "Only run in an isolated scratch test directory",
    )
    manager = work / ("baseline" if label == "baseline" else "test")
    _, env = wine_context(work / "prefix", wine)
    args = [
        wine,
        manager / fix.NAME,
        "--headless",
        "--audio-driver",
        "Dummy",
        "--max-fps",
        "60",
        "--quit-after",
        str(FRAMES[label]),
        "--log-file",
        f"Z:{work}/{label}.log",
    ]
    if label == "stress":
        args.extend(["--verbose", "--script", f"Z:{work}/stress.gd"])
    else:
        env.update(WINEDEBUG="-all,+process", DDFIX_TRACE="1")

    logfile = work / f"{label}.out"
    children = []
    print("Running", label)
    with logfile.open("wb") as out:
        manager_process = subprocess.Popen(
            args, env=env, cwd=manager, stdout=out, stderr=subprocess.STDOUT
        )
        children.append(manager_process)
        try:
            monitor(manager_process, manager, logfile, label, env, wine, children)
            for child in children:
                code = child.wait(timeout=5)
                check(code == 0, f"{label}: {child.args[1]} exited with {code}")
            verify(label, logfile.read_text(errors="replace"))
        except Exception:
            print(logfile.read_text(errors="replace")[-3000:])
            raise
        finally:
            for child in children:
                if child.poll() is None:
                    child.kill()
                    child.wait()
