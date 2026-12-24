"""Read-only identification of supported Steam Win64 file pairs."""

from dataclasses import dataclass
from pathlib import Path
from typing import Self

from ...core import hash_file

EXE = Path("_windows/win64/Darkest.exe")
SDL = EXE.with_name("SDL2.dll")

# A build is supported only if both files match the same entry.
SUPPORTED = {
    (
        "f9d914ca1d7d9ad3ff4f151a46e4853e532ce1f5f109f700b0c1381a3f7e0d12",
        "7ba3aa8b03e43690e2b1d4696a3beb90611224a9fee77ca2d4a19295bb4961dd",
    ): "27064903",
}


@dataclass(frozen=True)
class GameFiles:
    exe: str | None
    sdl: str | None

    @classmethod
    def inspect(cls, game: Path) -> Self:
        return cls(hash_file(game / EXE), hash_file(game / SDL))

    @property
    def build(self) -> str | None:
        return SUPPORTED.get((self.exe, self.sdl))
