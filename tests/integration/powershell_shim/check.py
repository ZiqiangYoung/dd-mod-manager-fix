"""Launch the installed shim and a real child process inside the scratch prefix."""

import base64
import shutil
import subprocess
import time
from pathlib import Path

from src.cli import manage
from src.core import BUILD, Context, check, hash_file
from src.fixes.powershell_shim import PowerShellShimFix, fix, wine


def quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def windows(path: Path) -> str:
    return "Z:" + str(path.resolve()).replace("/", "\\")


def verify_child(directory: Path, report: Path, arguments: list[str]) -> None:
    # Start-Process returns before the child has necessarily finished writing.
    expected = [windows(directory), windows(report), *arguments, ""]
    size = len("\0".join(expected).encode("utf-16-le"))
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        if report.exists() and report.stat().st_size >= size:
            break
        time.sleep(0.05)
    check(report.exists(), f"Probe did not write {report}")
    records = report.read_bytes().decode("utf-16-le").split("\0")
    check(records == expected, f"Expected cwd and argv {expected!r}, got {records!r}")


def invocations(work: Path, loader: Path, env: dict[str, str], binary: Path) -> None:
    def invoke(arguments: list[str], expected: int = 0) -> bytes:
        result = subprocess.run(
            [loader, binary, *arguments], cwd=work, env=env, capture_output=True, timeout=30
        )
        check(
            result.returncode == expected,
            f"{arguments!r}: expected {expected}, got {result.returncode}, "
            f"stdout={result.stdout!r}, stderr={result.stderr!r}",
        )
        return result.stdout

    def encoded(script: str, expected: int = 0) -> None:
        data = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
        invoke(
            ["-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-EncodedCommand", data],
            expected,
        )

    check(
        b"dd-mod-manager-fix powershell-shim 0.2.0" in invoke(["--version"]), "Wrong shim version"
    )
    directory = work / "中文 O'Brien"
    directory.mkdir()
    child = directory / "probe child.exe"
    shutil.copyfile(BUILD / "probe.exe", child)
    file_arg = quote(windows(child))
    dir_arg = quote(windows(directory))
    cases = [
        [
            "-profile",
            "steam_profile_1",
            "-mod_profile",
            "C:/users/steamuser/有 空格/launch_options.json",
        ],
        [
            "",
            "含 空格的参数",
            "O'Brien",
            'embedded"quote',
            "C:\\trailing space\\",
            "; & $(literal)",
        ],
    ]
    for i, arguments in enumerate(cases):
        report = directory / f"result {i}.bin"
        raw = subprocess.list2cmdline([windows(report), *arguments])
        encoded(
            f"Start-Process -FilePath {file_arg} -WorkingDirectory {dir_arg} -ArgumentList {quote(raw)}"
        )
        verify_child(directory, report, arguments)

    # ArgumentList arrays join their elements with spaces, preserving explicit quoting.
    report = directory / "array.bin"
    arguments = ["-profile", "steam_profile_2"]
    parts = [subprocess.list2cmdline([windows(report)]), *arguments]
    array = "@(" + ",".join(map(quote, parts)) + ")"
    encoded(f"Start-Process -WorkingDirectory {dir_arg} -ArgumentList {array} -FilePath {file_arg}")
    verify_child(directory, report, arguments)

    missing_file = quote(windows(directory / "missing.exe"))
    missing_dir = quote(windows(directory / "missing"))
    script = f"Start-Process -FilePath {missing_file} -WorkingDirectory {dir_arg} -ArgumentList ''"
    encoded(script, 2)
    invoke(["-Command", script], 160)
    encoded(
        f"Start-Process -FilePath {file_arg} -WorkingDirectory {missing_dir} -ArgumentList ''", 3
    )
    for script in (
        "Write-Output 'unsupported'",
        "Start-Process -FilePath 'unterminated",
        "Start-Process -FilePath 'x' -FilePath 'y' -WorkingDirectory 'z' -ArgumentList ''",
        "Start-Process -FilePath 'x' -WorkingDirectory 'z' -ArgumentList ''; Write-Output 'x'",
        "Start-Process -FilePath 'x' -WorkingDirectory 'z' -ArgumentList @('unterminated'",
        "Start\0-Process",
    ):
        encoded(script, 160)
    for data in ("!invalid!", "AA=A", base64.b64encode(b"a").decode("ascii")):
        invoke(["-EncodedCommand", data], 160)


def run(work: Path, ctx: Context) -> None:
    check(
        work.parent == Path("/tmp")
        and work.name.startswith("ddfix.")
        and work.resolve() == work
        and ctx.prefix.resolve() == work / "prefix",
        "Expected an isolated scratch prefix",
    )
    loader, env = wine.wine_context(ctx.prefix, ctx.wine)
    shim = PowerShellShimFix()
    target = ctx.prefix / fix.TARGET
    # Even a source prefix with the fix installed should start the test at stock.
    target.unlink(missing_ok=True)
    previous = wine.saved_override(ctx.prefix)
    check(shim.status(ctx).state == "stock", "Expected stock PowerShell status")
    manage("install", ctx, only=[shim.id])
    check(shim.status(ctx).state == "installed", "Shim or native override missing after install")
    check(hash_file(target) == hash_file(fix.SHIM), "Installed shim differs from build")
    invocations(work, loader, env, target)
    manage("uninstall", ctx, only=[shim.id])
    check(shim.status(ctx).state == "stock", "Expected stock status after uninstall")
    check(not target.exists() and not (ctx.state / fix.RECORD).exists(), "Shim files left behind")
    check(wine.saved_override(ctx.prefix) == previous, "Persisted Wine override was not restored")
    print("PASS powershell-shim install, status, child cwd and argv, error handling and uninstall")
