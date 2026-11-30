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
# "No Qt bindings could be found" / a blank view on a stock machine.
#
# This list is FROZEN, not derived per-build. The previous `ldd` + `dpkg -S` derivation ran
# on the CI build host and resolved a bundled lib to a package that exists ONLY on that host
# -- e.g. `libglycin-2-0`, a 26.04-only app-support lib for the GNOME `loupe` viewer, which
# then broke the .deb on a 24.04 target ("depends on libglycin-2-0 but it is not installable").
# A frozen list cannot drift with the build host. It lives in packaging/ubuntu-24.04.depends
# (extracted from a .deb that installs AND opens the window on a Pop!_OS 24.04 box, the 24.04
# "t64" transitional names for glibc 2.39).
#
# It is GATED: every name must resolve on the build host (`apt-cache show` / `dpkg -s`), or the
# build FAILS. The build host is pinned to ubuntu-24.04 (.github/workflows/build.yml), so these
# t64 names are valid there; build on any other Ubuntu and a name that no longer exists there
# fails the build loudly instead of shipping a phantom that breaks install on a user's machine.
CURATED_DEPS="$ROOT/packaging/ubuntu-24.04.depends"
if [ ! -f "$CURATED_DEPS" ]; then
  echo "error: curated Depends file not found: $CURATED_DEPS" >&2
  exit 1
fi

# Read the curated list into an array: strip comments + blank lines, trim, sort -u.
mapfile -t _deps < <(grep -v '^[[:space:]]*#' "$CURATED_DEPS" \
  | grep -v '^[[:space:]]*$' \
  | sed 's/^[[:space:]]*//; s/[[:space:]]*$//' | sort -u)
if [ "${#_deps[@]}" -eq 0 ]; then
  echo "error: curated Depends file has no packages: $CURATED_DEPS" >&2
  exit 1
fi

# Gate: every curated package must be resolvable on the build host, or the build fails. A
# phantom (a package that exists on one Ubuntu but not this one) is caught here -- not three
# months later on a user's machine. Installed packages resolve via `dpkg -s`; not-yet-installed
# ones via `apt-cache show` (the CI runner and a user's box both ship apt).
_missing=()
for _p in "${_deps[@]}"; do
  if ! dpkg -s "$_p" >/dev/null 2>&1 && ! apt-cache show "$_p" >/dev/null 2>&1; then
    _missing+=("$_p")
  fi
done
if [ "${#_missing[@]}" -gt 0 ]; then
  echo "error: ${#_missing[@]} curated package(s) are not resolvable on this build host:" >&2
  for _p in "${_missing[@]}"; do echo "  - $_p" >&2; done
  echo "" >&2
  echo "This normally means the build host is NOT Ubuntu 24.04 / Pop!_OS 24.04: the curated" >&2
  echo "list uses 24.04 't64' names. The build host is pinned to ubuntu-24.04 in" >&2
  echo ".github/workflows/build.yml; if you built on another distro, update" >&2
  echo "packaging/ubuntu-24.04.depends for that host. Failing so a phantom can never ship." >&2
  exit 1
fi

# Join as the control-field value (comma-separated, the dpkg convention).
DEPENDS="$(printf '%s, ' "${_deps[@]}")"
DEPENDS="${DEPENDS%, }"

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
Categories=Office;Viewer;Utility
MimeType=application/pdf
DESK

# 4) The icon (so the menu / launcher shows the app's icon, not a generic one).
if [ -f "$ICON_SRC" ]; then
  cp "$ICON_SRC" "$DEBDIR/usr/share/icons/hicolor/256x256/apps/ownvoicereader.png"
fi

# 5) control — package metadata + the curated, installability-gated Qt/Chromium runtime
#    deps ($DEPENDS, read from packaging/ubuntu-24.04.depends above). The app is
#    self-contained (Qt/Chromium/onnxruntime/piper are all bundled), so it needs only
#    the system runtime a base graphical Ubuntu/Debian may not ship (notably libEGL,
#    which libGL does not provide — the usual "No Qt bindings could be found" cause).
#    The list is frozen + gated: every name must resolve on the build host, so it
#    cannot drift into a host-only phantom that breaks install on a user's machine.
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

# 6) Maintainer scripts: refresh the desktop-entry + icon caches so the app
#    registers in the menu and shows its icon on the very install that ships it
#    (gnome-shell caches per session; without these the entry appears only after
#    a re-login or a manual `update-desktop-database`). Both no-op cleanly on a
#    headless install, so they never break a non-graphical host.
cat > "$DEBDIR/DEBIAN/postinst" <<'EOF'
#!/bin/sh
update-desktop-database -q /usr/share/applications 2>/dev/null || true
gtk-update-icon-cache   -q /usr/share/icons/hicolor 2>/dev/null || true
exit 0
EOF
chmod +x "$DEBDIR/DEBIAN/postinst"

cat > "$DEBDIR/DEBIAN/postrm" <<'EOF'
#!/bin/sh
update-desktop-database -q /usr/share/applications 2>/dev/null || true
gtk-update-icon-cache   -q /usr/share/icons/hicolor 2>/dev/null || true
exit 0
EOF
chmod +x "$DEBDIR/DEBIAN/postrm"

# --root-owner-group (dpkg 1.22.7+) silences a benign "root-owned files" warning; on
# older dpkg it is unknown, so fall back to a plain build (the cp is as the current
# user, so there's no root-ownership issue to begin with).
if dpkg-deb --root-owner-group --build "$DEBDIR" "$DST" 2>/dev/null; then
  :
else
  dpkg-deb --build "$DEBDIR" "$DST"
fi
echo "done: $DST ($(du -h "$DST" | cut -f1))"
