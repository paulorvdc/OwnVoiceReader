#!/usr/bin/env python3
"""packaging/diagnose_build.py — dump the on-disk build layout + tool versions.

A platform-specific packaging quirk (a malformed .app, a missing _internal/, a renamed
installer directive, a wrong tool version) shows up in the CI logs *here* instead of as
a cryptic failure three steps later (a bootloader that can't find _internal/Python, an
ISCC that rejects a directive). CI calls `python packaging/diagnose_build.py` right
after the bundle is built, on every OS. Shell-agnostic (a plain script — no du/find).
"""
from __future__ import annotations

import shutil
import sys
from pathlib import Path


def main() -> int:
    print(f"python: {sys.version.split()[0]}  at {sys.executable}")
    for tool in ("pyinstaller", "iscc", "appimagetool", "hdiutil", "sips"):
        path = shutil.which(tool)
        print(f"  {tool:<12}: {path or 'NOT FOUND'}")

    # The Python shared library is what a frozen bootloader loads as "_internal/Python"
    # (macOS) / the embedded runtime. Confirm the build's own runtime is present.
    lib = Path(sys.executable).parent
    print(f"runtime dir: {lib}")

    dist = Path("dist")
    if not dist.is_dir():
        print("no dist/ yet — nothing to diagnose")
        return 0

    # A .app on macOS, a one-dir on Linux/Windows: surface the structure the bootloader
    # and the packaging scripts expect. Directories + files >1 MB, top 4 path levels
    # (enough to see Contents/MacOS, Contents/Resources/_internal, _internal/voice/...).
    print(f"\ndist/ layout (dirs + files >1 MB, top 4 levels):")
    for p in sorted(dist.rglob("*")):
        rel = p.relative_to(dist)
        if len(rel.parts) > 4:
            continue
        if p.is_dir():
            print(f"  {rel}  [dir]")
        elif p.stat().st_size > 1_000_000:
            print(f"  {rel}  [{p.stat().st_size // 1_048_576} MB]")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
