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
DEPENDS="$(cd "$ROOT" && ONEDIR="$ONEDIR" APP="$APP" python - <<'PY'
import os, subprocess

onedir = os.environ.get("ONEDIR", "dist/OwnVoiceReader")
qtroot = os.path.join(onedir, "_internal", "PySide6", "Qt")
od = os.path.abspath(onedir)
app = os.environ.get("APP", "ownvoicereader")


def run(*cmd):
    try:
        return subprocess.run(list(cmd), capture_output=True, text=True)
    except FileNotFoundError:
        return None


def exists(name):
    r = run("dpkg", "-s", name)
    return bool(r and r.returncode == 0)


# --- 1) the system libs the bundled Qt/Chromium NEED but we do NOT ship. A hand list
# --- always drifts (a missing libepoxy0 / libxcb-* / libgtk-3-0 -> "No Qt bindings
# --- could be found"), so derive the complete set at build time: walk every bundled
# --- Qt .so + the Chromium renderer and keep the *system* target of each (bundled =
# --- under the onedir, "not found" = an optional SQL/PCSC driver the host lacks).
libs = {}
bins = []
if os.path.isdir(qtroot):
    for root, _, files in os.walk(qtroot):
        for f in files:
            if f.endswith((".so", ".so.6", ".so.1")):
                bins.append(os.path.join(root, f))
proc = os.path.join(qtroot, "libexec", "QtWebEngineProcess")
if os.path.exists(proc):
    bins.append(proc)
for b in bins:
    r = run("ldd", b)
    if not r or r.returncode != 0:
        continue
    for line in r.stdout.splitlines():
        if "=>" not in line:
            continue
        left = line.split("=>", 1)[0].strip()
        right = line.split("=>", 1)[1]
        if "not found" in right:        # an optional driver the host lacks (SQL/PCSC)
            continue
        tgt = right.split(" (", 1)[0].strip()
        if not tgt.startswith("/"):
            continue
        if os.path.abspath(tgt).startswith(od):   # bundled — we ship it ourselves
            continue
        libs[os.path.basename(tgt)] = tgt

# --- 2) map each system lib -> the apt package that owns it on THIS host. Resolving per
# --- host makes the 24.04 "t64" transition resolve itself (libglib2.0-0 ->
# --- libglib2.0-0t64, libasound2 -> libasound2t64, …) instead of a hardcoded name that
# --- fails to install on one distro. amd64 only; drop the app's own package, any -dev
# --- package (a build dep, not a runtime dep), and any application/meta package that
# --- merely *bundles* a copy of the lib (firefox ships its own libFLAC/libsndfile, so a
# --- bare soname lookup can shadow the real library with it — never depend on an app).
# --- Fall back to the curated base when ldd/dpkg is unavailable (never on a Debian/Ubuntu
# --- CI).
# Application/meta packages that bundle copies of these libs: probe the unambiguous
# resolved *path* first (a path has exactly one owner) and denylist them anyway, so a
# `Depends` never drags in the whole browser or office suite.
_APP_DENY = {
    "firefox", "chromium", "chromium-browser", "chromium-chromedriver",
    "libreoffice-core", "libreoffice-common", "libreoffice-writer",
    "vlc", "gimp", "thunderbird", "evince",
}


_ARCHES = ("amd64", "i386", "arm64", "armhf", "armel", "mips", "ppc64el", "s390x")


def _owners(r):
    """The apt package names from `dpkg -S` output that own a lib, amd64 only.

    Output is 'pkg:arch: /path' or 'pkg: /path'; the package name itself has no colon, so
    field 0 is always the package and field 1 (when a known arch) is the arch. We skip
    non-amd64 (i386/arm… — this is an amd64 build). The naive ``line.split(':',1)[0]``
    would yield just the bare package (the ``:amd64`` sits in field 1) and miss the arch
    entirely — so the arch must be read from field 1.
    """
    owners = []
    for line in r.stdout.splitlines():
        fields = line.split(":")
        pkg = fields[0]
        arch = fields[1] if (len(fields) >= 3 and fields[1] in _ARCHES) else None
        if arch in ("i386", "armhf", "arm64"):
            continue
        owners.append(pkg)
    return owners


def pkg_for(soname, path):
    owners = []
    for probe in (path, soname):       # path first: unambiguous; the soname can list
        r = run("dpkg", "-S", probe)    # several owners (the real lib + an app that
        if r and r.returncode == 0:     # bundles a copy of it).
            owners.extend(_owners(r))
    if not owners:
        return None
    # Prefer a real library package over an app/meta package that merely bundles the lib.
    for name in owners:
        if name.startswith("lib") and name not in _APP_DENY:
            return name
    for name in owners:
        if name not in _APP_DENY:
            return name
    return None

pkgs = set()
for soname, path in libs.items():
    p = pkg_for(soname, path)
    if p and not p.endswith("-dev") and p != app:
        pkgs.add(p)

# A curated base is always unioned in: it covers a host without ldd/dpkg, a partial
# bundle, and the few libs no bundled binary reports directly. t64-aware per the
# exists()/+t64 check, so a 24.04 build yields the t64 names a 24.04 install needs.
base = [
    "libc6", "libstdc++6", "libgcc-s1",
    "libgl1", "libegl1", "libgbm1", "libepoxy0",
    "libx11-6", "libxext6", "libxrender1", "libxrandr2", "libxcomposite1",
    "libxdamage1", "libxfixes3", "libxcb1", "libxkbcommon0", "libxkbcommon-x11-0",
    "libglib2.0-0", "libgtk-3-0", "libdbus-1-3",
    "libnss3", "libnspr4", "libfontconfig1", "libfreetype6", "libasound2",
]
for b in base:
    if exists(b):
        pkgs.add(b)
    elif exists(b + "t64"):            # the 24.04 "t64" transition
        pkgs.add(b + "t64")
    else:
        pkgs.add(b)

out = []
for p in sorted(pkgs):                 # de-dup, stable order
    if p not in out:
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
