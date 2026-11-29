#!/usr/bin/env bash
# packaging/make_deb.sh — wrap the Linux one-dir bundle in a native .deb, the
# one-click installer for Ubuntu/Debian: double-click -> install (Ubuntu Software /
# GDebi), then launch from the app menu. Self-contained: it bundles the whole app
# (core + vision + ocr + the windowed host + the bundled voice + the Piper TTS), so
# it needs only a base C + GL/X11 system — present on any graphical Ubuntu/Debian.
#
# Produces dist/ownvoicereader_<ver>_<arch>.deb.
#
# Usage:  bash packaging/make_deb.sh
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ONEDIR="$ROOT/dist/OwnVoiceReader"
OUTDIR="$ROOT/dist"
DEBDIR="$ROOT/build/deb"
APP="ownvoicereader"        # .deb package name (lowercase, the dpkg convention)
# The .deb version is the single source of truth in pyproject.toml ([project].version);
# parse it here so the installer filename tracks the package version (never hardcoded
# in this script — a bump in pyproject.toml propagates automatically).
VERSION="$(cd "$ROOT" && python - <<'PY'
import re, pathlib, sys
txt = pathlib.Path("pyproject.toml").read_text(encoding="utf-8")
m = re.search(r'(?m)^version\s*=\s*"([^"]+)"', txt)
if not m:
    sys.exit("error: could not read project version from pyproject.toml")
print(m.group(1))
PY
)"
if [ -z "$VERSION" ]; then
  echo "error: could not read the version from $ROOT/pyproject.toml" >&2
  exit 1
fi
# dpkg arch name (amd64 / arm64); differs from the AppImage's x86_64 spelling.
ARCH="$(dpkg --print-architecture)"
DST="$OUTDIR/${APP}_${VERSION}_${ARCH}.deb"
ICON_SRC="$ROOT/ownvoicereader/viewer/imgs/ownvoicereader-icon-256.png"

# The Qt/Chromium *runtime* the app bundles its own Qt binaries for but does NOT ship:
# the system .so's a base install may lack. Without these the window fails with
# "No Qt bindings could be found" / a blank view on a stock machine. We resolve each to
# the package name that ACTUALLY EXISTS on the build host: the .deb is built on one
# distro (CI's ubuntu-latest, 24.04 today) and is meant to install on that family, but
# Ubuntu 24.04 renamed a few via the "t64" transition (libglib2.0-0 ->
# libglib2.0-0t64, libasound2 -> libasound2t64), so a hardcoded canonical list would
# fail to install on 24.04 ("no installation candidate"), while the t64 names do not
# exist on 22.04. Resolving per-host keeps the .deb installable on the distro it was
# built for. The curated fallback covers a host without dpkg (never a Debian/Ubuntu CI).
DEPENDS="$(cd "$ROOT" && python - <<'PY'
import subprocess
candidates = [
    "libc6", "libstdc++6", "libgcc-s1",
    "libgl1", "libegl1", "libgbm1",
    "libx11-6", "libxext6", "libxrender1", "libxrandr2",
    "libxcomposite1", "libxdamage1", "libxfixes3", "libxcb1", "libxkbcommon0",
    "libglib2.0-0", "libdbus-1-3", "libnss3", "libnspr4",
    "libfontconfig1", "libfreetype6", "libasound2",
]

def exists(name):
    try:
        return subprocess.run(["dpkg", "-s", name],
                              stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL).returncode == 0
    except FileNotFoundError:
        return False

resolved = []
for c in candidates:
    if exists(c):
        resolved.append(c)
    elif exists(c + "t64"):           # Ubuntu 24.04 "t64" transition
        resolved.append(c + "t64")
# The launcher itself needs the base C/GL/X11 even when dpkg is absent:
for base in ("libc6", "libgl1", "libx11-6"):
    if base not in resolved:
        resolved.append(base)
seen, out = set(), []
for p in resolved:                     # de-dup, keep order
    if p not in seen:
        seen.add(p)
        out.append(p)
print(", ".join(out))
PY
)"
if [ -z "$DEPENDS" ]; then
  echo "warning: could not resolve Qt/Chromium runtime deps; using the canonical fallback" >&2
  DEPENDS="libc6, libgl1, libx11-6"
fi

if [ ! -x "$ONEDIR/OwnVoiceReader" ]; then
  echo "error: $ONEDIR/OwnVoiceReader not found — run the PyInstaller build first:" >&2
  echo "       pyinstaller packaging/ownvoicereader.spec" >&2
  exit 1
fi

rm -rf "$DEBDIR"
mkdir -p \
  "$DEBDIR/DEBIAN" \
  "$DEBDIR/usr/lib/$APP" \
  "$DEBDIR/usr/bin" \
  "$DEBDIR/usr/share/applications" \
  "$DEBDIR/usr/share/icons/hicolor/256x256/apps"

# 1) The whole onedir -> /usr/lib/ownvoicereader (the exe stays beside _internal/).
cp -a "$ONEDIR/." "$DEBDIR/usr/lib/$APP/"

# 2) A launcher on PATH (so it's runnable from a terminal and from the menu).
cat > "$DEBDIR/usr/bin/$APP" <<'EOF'
#!/bin/sh
exec /usr/lib/ownvoicereader/OwnVoiceReader "$@"
EOF
chmod +x "$DEBDIR/usr/bin/$APP"

# 3) The menu entry: one-click launch from the app grid, a PDF association, the icon.
cat > "$DEBDIR/usr/share/applications/$APP.desktop" <<'DESK'
[Desktop Entry]
Type=Application
Name=OwnVoiceReader
GenericName=Local paper reader
Comment=Read a paper aloud with a local voice; your model, your voice, your machine.
Exec=ownvoicereader %F
Icon=ownvoicereader
Terminal=false
Categories=Office;Viewer;Utility;
MimeType=application/pdf;
DESK

# 4) The icon (so the menu / launcher shows the app's icon, not a generic one).
if [ -f "$ICON_SRC" ]; then
  cp "$ICON_SRC" "$DEBDIR/usr/share/icons/hicolor/256x256/apps/ownvoicereader.png"
fi

# 5) control — package metadata + the Qt/Chromium runtime deps resolved for the build
#    host above ($DEPENDS). The app is self-contained (Qt/Chromium/onnxruntime/piper
#    are all bundled), so it needs only the system runtime a base graphical
#    Ubuntu/Debian may not ship (notably libEGL, which libGL does not provide — the
#    usual "No Qt bindings could be found" cause). Resolving the names per-host keeps
#    the .deb installable on the distro it was built on across the "t64" transition.
cat > "$DEBDIR/DEBIAN/control" <<EOF
Package: $APP
Version: $VERSION
Section: utils
Priority: optional
Architecture: $ARCH
Maintainer: Paulo Viviurka do Carmo <paulorvdc@users.noreply.github.com>
Homepage: https://github.com/paulorvdc/OwnVoiceReader
Depends: $DEPENDS
Description: OwnVoiceReader - read a paper aloud with a local voice
 Your model, your voice, your machine. A cross-platform desktop app that opens a
 paper in its own native window and reads it aloud with a fully local TTS voice
 (offline, no cloud). Ships core + vision + ocr + a bundled voice.
EOF

# --root-owner-group (dpkg 1.22.7+) silences a benign "root-owned files" warning; on
# older dpkg it is unknown, so fall back to a plain build (the cp is as the current
# user, so there's no root-ownership issue to begin with).
if dpkg-deb --root-owner-group --build "$DEBDIR" "$DST" 2>/dev/null; then
  :
else
  dpkg-deb --build "$DEBDIR" "$DST"
fi
echo "done: $DST ($(du -h "$DST" | cut -f1))"
