#!/usr/bin/env python3
"""packaging/diagnose_build.py — dump the on-disk build layout + tool versions.

A platform-specific packaging quirk (a malformed .app, a missing _internal/, a renamed
installer directive, a wrong tool version) shows up in the CI logs *here* instead of as
a cryptic failure three steps later (a bootloader that can't find _internal/Python, an
ISCC that rejects a directive). CI calls `python packaging/diagnose_build.py` right
after the bundle is built, on every OS. Shell-agnostic (a plain script — no du/find).

It also runs the Linux build-host CANARY: the .deb / AppImage must install and open the
window on Pop!_OS 24.04 (glibc 2.39). If the CI runner rolls to a newer Ubuntu (it did,
Oct 2026, 24.04 -> 26.04 / glibc 2.43), the bundled runtime embeds a GLIBC_2.43
requirement the 2.39 target cannot satisfy, so Qt fails to init and the window will not
open — even though the build "succeeded". The build host is pinned to ubuntu-24.04 in
.github/workflows/build.yml, but a pin can silently move, so the canary fails the build
loudly if the on-disk artifacts betray a too-new host.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

# The Pop!_OS / Ubuntu 24.04 target's glibc. A bundle that needs a newer GLIBC than this
# cannot open its window there; the build host is pinned to 24.04 to keep it at this floor.
TARGET_GLIBC = (2, 39)


def main() -> int:
    print(f"python: {sys.version.split()[0]}  at {sys.executable}")
    for tool in ("pyinstaller", "iscc", "appimagetool", "hdiutil", "sips"):
        path = shutil.which(tool)
        print(f"  {tool:<12}: {path or 'NOT FOUND'}")

    # Record the build host in the log: a pin can move (it did, Oct 2026), so this is the
    # breadcrumb for "why did this artifact break on the target?" — printed on every OS.
    if sys.platform == "linux":
        host = os.environ.get("RUNNER_NAME") or os.environ.get("HOSTNAME") or "unknown"
        print(f"build host: {host}")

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

    # --- Linux build-host canary -------------------------------------------------------
    # Fail loud if the bundled runtime needs a GLIBC version the 24.04 target (glibc 2.39)
    # cannot provide — the signature of a build host that moved to a newer Ubuntu. This is
    # the "window won't open" guard; the .deb "won't install" guard is the Depends gate in
    # make_deb.sh. Together they catch both regressions the 24.04 -> 26.04 migration caused.
    if sys.platform == "linux":
        required = _max_glibc_in_bundle()
        if required is None:
            print("  glibc canary: no GLIBC-versioned symbols found in the bundle (skipped)")
        else:
            print(f"  bundled runtime requires GLIBC up to: GLIBC_{required}")
            if _glibc_key(required) > TARGET_GLIBC:
                print(
                    f"  ERROR: the bundled runtime requires a GLIBC version newer than the\n"
                    f"  Pop!_OS 24.04 target (glibc {TARGET_GLIBC[0]}.{TARGET_GLIBC[1:]}). The\n"
                    f"  build host is too new — the window will not open on the target (Qt fails\n"
                    f"  to init: 'No Qt bindings could be found'). Pin the runner to\n"
                    f"  ubuntu-24.04 in .github/workflows/build.yml and rebuild. The .deb /\n"
                    f"  AppImage here was built on a newer Ubuntu than the target it must run on.",
                    file=sys.stderr,
                )
                return 1
    return 0


# --- glibc canary helpers ----------------------------------------------------------

def _glibc_key(version: str) -> tuple[int, int]:
    """'2.43' -> (2, 43) so GLIBC versions compare numerically, not as strings
    (a string compare would rank '2.9' above '2.39')."""
    m = re.match(r"(\d+)\.(\d+)", version)
    return (int(m.group(1)), int(m.group(2))) if m else (0, 0)


def _glibc_required_for_lib(lib: Path) -> str | None:
    """The highest GLIBC_* version `lib` requires, read from its dynamic symbol table
    via `objdump -T` (preferred) or `readelf --dyn-syms`. None if neither tool exists or
    the lib carries no GLIBC-versioned symbols (e.g. a static build)."""
    for cmd in (["objdump", "-T"], ["readelf", "--dyn-syms"]):
        if not shutil.which(cmd[0]):
            continue
        try:
            out = subprocess.run([*cmd, str(lib)], capture_output=True, text=True).stdout
        except OSError:
            continue
        versions = re.findall(r"GLIBC_(\d+\.\d+)", out)
        if versions:
            return max(versions, key=_glibc_key)
    return None


def _max_glibc_in_bundle() -> str | None:
    """The highest GLIBC requirement across the bundle's glibc-sensitive libs.

    Whether the window opens on the target is decided by the glibc the bundled runtime was
    linked against: a build on a newer host (glibc 2.43) embeds a GLIBC_2.43 requirement a
    2.39 target cannot meet. We check the libs most likely to carry it, in priority order —
    the bundled libglib (the exact lib in the 'no GLIBC_2.43 available' traceback), then Qt
    Core, then the onedir executable as a weaker last resort — and report the maximum.
    """
    dist = Path("dist")
    if not dist.is_dir():
        return None

    libs: list[Path] = []
    for name in ("libglib-2.0.so.0", "libglib-2.0.so", "libQt6Core.so.6", "libQt6Core.so"):
        libs.extend(sorted(dist.rglob(name)))
    exe = dist / "OwnVoiceReader" / "OwnVoiceReader"
    if exe.is_file():
        libs.append(exe)

    best: str | None = None
    for lib in libs:
        req = _glibc_required_for_lib(lib)
        if req and (best is None or _glibc_key(req) > _glibc_key(best)):
            best = req
    return best


if __name__ == "__main__":
    raise SystemExit(main())
