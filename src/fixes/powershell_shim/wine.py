"""Read Wine's persisted load order and manage the live override through the shim."""

import errno
import os
import subprocess
from pathlib import Path


def saved_override(prefix: Path) -> str | None:
    """Read the raw HKCU value, including its quotes, without starting Wine."""
    try:
        registry = (prefix / "user.reg").open(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return None
    in_overrides = False
    with registry:
        for line in registry:
            line = line.lstrip()
            if line.startswith("["):
                in_overrides = line.lower().startswith(r"[software\\wine\\dlloverrides]")
            elif in_overrides:
                name, separator, value = line.partition("=")
                if separator and name.strip().lower() == '"powershell.exe"':
                    return value.strip()
    return None


def wine_context(prefix: Path, explicit_wine: Path | None = None) -> tuple[Path, dict[str, str]]:
    prefix = prefix.resolve()
    env = os.environ.copy()
    for key in ("WINESERVERSOCKET", "WINELOADERNOEXEC", "WINEPRELOADRESERVE", "LD_PRELOAD"):
        env.pop(key, None)
    env["WINEPREFIX"] = str(prefix)
    env.setdefault("WINEFSYNC", "1")
    env["WINEDEBUG"] = "-all"

    if explicit_wine is not None:
        wine = explicit_wine.resolve()
        if not wine.is_file():
            raise FileNotFoundError(errno.ENOENT, "Wine executable not found", str(wine))
        if not os.access(wine, os.X_OK):
            raise PermissionError(errno.EACCES, "Wine is not executable", str(wine))
        return wine, env

    original = prefix / "drive_c/windows/system32/WindowsPowerShell/v1.0/powershell.exe"
    if not original.is_symlink():
        raise RuntimeError(f"Cannot locate Proton without the original PowerShell link: {original}")
    modules = original.resolve(strict=True).parent
    for relative in ("../i386-unix/wine64", "../../../bin/wine64", "../../../bin/wine"):
        wine = (modules / relative).resolve()
        if wine.is_file() and os.access(wine, os.X_OK):
            return wine, env
    raise RuntimeError(f"Cannot find Proton's Wine executable for {prefix}")


def _run(command: list[str], env: dict[str, str]) -> str:
    try:
        result = subprocess.run(command, env=env, capture_output=True, text=True, timeout=30)
    except (OSError, UnicodeError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError(f"Could not run {command[0]}: {exc}") from exc
    if result.returncode:
        reason = result.stderr.strip() or f"exit code {result.returncode}"
        raise RuntimeError(f"Wine command failed ({' '.join(command)}): {reason}")
    return result.stdout.rstrip("\r\n")


def flush_wineserver(wine: Path, env: dict[str, str]) -> None:
    """Wait for Wine to persist user.reg before a read-only status check."""
    server = wine.with_name("wineserver")
    # Proton also ships the loader in lib/wine/i386-unix with the server in bin.
    if not server.is_file() and wine.parent.parts[-3:] == ("lib", "wine", "i386-unix"):
        server = (wine.parent / "../../../bin/wineserver").resolve()
    if server.is_file() and os.access(server, os.X_OK):
        _run([str(server), "-w"], env)


def _registry(wine: Path, env: dict[str, str], binary: Path, *args: str) -> str:
    # After restoring the override, Wine can dispatch its builtin PowerShell for
    # the final --get-override in system32. Force native only for this process.
    overrides = env.get("WINEDLLOVERRIDES", "")
    env = env | {"WINEDLLOVERRIDES": f"{overrides};powershell.exe=n".lstrip(";")}
    return _run([str(wine), str(binary), *args], env)


def get_override(wine: Path, env: dict[str, str], binary: Path) -> str | None:
    value = _registry(wine, env, binary, "--get-override")
    if value == "MISSING":
        return None
    if value.startswith("VALUE:") and "\n" not in value:
        return value.removeprefix("VALUE:")
    raise RuntimeError(f"Unexpected Wine override response: {value!r}")


def set_override(wine: Path, env: dict[str, str], binary: Path, value: str) -> None:
    _registry(wine, env, binary, "--set-override", value)
    flush_wineserver(wine, env)


def delete_override(wine: Path, env: dict[str, str], binary: Path) -> None:
    _registry(wine, env, binary, "--delete-override")
    flush_wineserver(wine, env)
