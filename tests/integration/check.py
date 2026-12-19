"""Observe helper launches, reported states and resource usage in a scratch prefix."""

import json
import os
import re
import subprocess
import time
from pathlib import Path

from src import fix_proton_fd_range_overflow as fix

FRAMES = {"baseline": 540, "scenario": 660, "stress": 2000, "idle": 2800}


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
        if line.startswith("[fix-proton-fd-range-overflow] {")
    ]
    if label != "stress":
        print(label, "observations", len(observations), "status launches", launches)
    fix.check(
        "ERROR:" not in text and "were leaked at exit" not in text, f"{label}: Godot error or leak"
    )
    if label == "baseline":
        fix.check(launches >= 4, "The stock control did not launch enough status helpers")
        return
    fix.check("steam_workshop_helper.exe" not in text, f"{label}: unexpected Workshop helper")
    if label == "stress":
        fix.check("STRESS PASS 20000" in text, "Stress run did not finish")
        counts = [
            (int(match[1]), float(match[2]))
            for line in lines
            if (match := re.fullmatch(r"sample (\d+) ([0-9.]+)", line))
        ]
        fix.check(
            [n for n, _ in counts] == list(range(2000, 20001, 2000)), "Missing stress samples"
        )
        fix.check(len({value for _, value in counts}) == 1, f"Godot object count changed: {counts}")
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
        fix.check(
            event["process_scan_ok"] and event["launch_ready"] == (state == "ready"),
            f"Inconsistent status: {event}",
        )
        if not transitions or state != transitions[-1]:
            transitions.append(state)
    print("transitions", transitions)
    expected = ["ready", "game", "ready", "lease", "ready"] if label == "scenario" else ["ready"]
    fix.check(
        transitions == expected and len(observations) >= 6, f"Unexpected {label} observations"
    )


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
        b"Native session gate installed"
        if label == "stress"
        else b"Main window initialization completed"
    )
    deadline = time.monotonic() + 210
    proc = None
    initialized = None
    samples = []
    while manager_process.poll() is None:
        now = time.monotonic()
        fix.check(now < deadline, f"{label}: timed out")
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
    fix.check(
        work.parent == Path("/tmp") and work.name.startswith("ddfix.") and not work.is_symlink(),
        "Only run in an isolated scratch test directory",
    )
    manager = work / ("baseline" if label == "baseline" else "test")
    env = os.environ.copy()
    for key in (
        "DISPLAY",
        "WAYLAND_DISPLAY",
        "PROTON_FD_RANGE_TRACE",
        "XDG_CONFIG_HOME",
        "XDG_CACHE_HOME",
        "XDG_DATA_HOME",
        "XDG_STATE_HOME",
    ):
        env.pop(key, None)
    env.update(
        HOME=str(work / "home"),
        WINEPREFIX=str(work / "prefix"),
        WINEFSYNC="1",
        WINEDLLOVERRIDES="winemenubuilder.exe=d;mscoree,mshtml=d",
        WINEDEBUG="-all",
    )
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
        env.update(WINEDEBUG="-all,+process", PROTON_FD_RANGE_TRACE="1")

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
                fix.check(code == 0, f"{label}: {child.args[1]} exited with {code}")
            verify(label, logfile.read_text(errors="replace"))
        except Exception:
            print(logfile.read_text(errors="replace")[-3000:])
            raise
        finally:
            for child in children:
                if child.poll() is None:
                    child.kill()
                    child.wait()
