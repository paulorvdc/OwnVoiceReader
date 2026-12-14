#!/usr/bin/env bash
# packaging/build_linux_local.sh — the CI's Linux job, run on THIS machine.
#
# WHY: a v* tag is the only thing that triggers .github/workflows/build.yml, so
# until now the first you saw a packaging error was *after* a push + a CI run +
# a download + an install on the target. This mirrors that job's Linux path step
# for step — locally — so a packaging error surfaces HERE, before a tag is cut.
# Same host floor as CI: Ubuntu 24.04 / glibc 2.39, Python 3.12 (CI's
# PYTHON_VERSION). The repo is never modified: a throwaway venv + build tree
# live under ${OV_LOCAL_TMP:-/tmp/ov-linux-ci}, and the finished artifacts land
# in dist/ (both gitignored).
#
#   bash packaging/build_linux_local.sh
#   OV_CONSOLE=1 bash packaging/build_linux_local.sh   # debuggable console twin
#
# WHAT THIS MIRRORS (the CI's Linux build job, in order):
#   1. a clean Python 3.12 venv +  pip install ".[server,ocr,vision,desktop]" pyinstaller
#   2. pyinstaller --noconfirm --clean packaging/ownvoicereader.spec   (OV_CONSOLE=0)
#   3. packaging/diagnose_build.py   — layout + tool versions + the glibc floor
#   4. packaging/smoke_tts.py        — the BUNDLED PIPER synthesizes a WAV
#   5. packaging/diagnose_tts.py     — the app's real per-cue output path
#   6. packaging/make_appimage.sh    — the AppImage (loud tarball fallback)
#   7. packaging/make_deb.sh         — the native .deb
#
# WHAT THIS CATCHES — and the one thing it does NOT:
#   catches   build/packaging errors: a bad spec, a missing dep, a glibc-floor
#             breach, a malformed bundle, the bundled-Piper TTS path — the
#             CI's own guards, on this machine, before a tag.
#   does NOT  stop there: the last step runs the Qwen3-TTS add-on first-run
#             check (packaging/frozen_repro.py) against the binary it just
#             built — the one path CI's Piper smoke never touches. A clean
#             build + the installed add-on + a COLD model cache -> the first
#             cue is driven to audio, so a stdlib import / a torch DLL / a
#             weights download that breaks the add-on surfaces HERE, with its
#             real cause named, before a tag. (It needs a paper to read —
#             OV_REPRO_PDF — and the add-on installed; when either is absent
#             it is skipped with a note and never masks the artifacts above.)
set -euo pipefail
cd "$(dirname "$0")/.."
REPO="$PWD"
TMP="${OV_LOCAL_TMP:-/tmp/ov-linux-ci}"
VENV="$TMP/venv"

# --- the interpreter: CI's PYTHON_VERSION (3.12), not the 3.13 dev env --------
PY=""
for c in python3.12 /usr/bin/python3.12 python3; do
    if command -v "$c" >/dev/null 2>&1 \
       && "$c" -c 'import sys; sys.exit(0 if sys.version_info[:2] == (3, 12) else 1)'; then
        PY="$c"; break
    fi
done
if [ -z "$PY" ]; then
    echo "error: no Python 3.12 interpreter found (CI's PYTHON_VERSION) — the" >&2
    echo "       build must match the release's cp312 wheels." >&2
    exit 1
fi

PIP_CONF="$REPO/.pip-ownvoicereader.conf"
run_pip() { env PIP_CONFIG_FILE="$PIP_CONF" "$VENV/bin/pip" "$@"; }

echo "== local Linux CI build =="
echo "   python : $PY ($("$PY" --version 2>&1))"
echo "   venv   : $VENV"
echo "   console: OV_CONSOLE=${OV_CONSOLE:-0} (0 = the release build)"

rm -rf "$TMP"; mkdir -p "$TMP"
"$PY" -m venv "$VENV"
run_pip install --quiet --upgrade pip
run_pip install --quiet ".[server,ocr,vision,desktop]" pyinstaller
echo "== venv ready (core + vision + ocr + desktop + pyinstaller) =="

# --- 2) the bundle (default distpath -> dist/, where the scripts look) -------
export OV_CONSOLE="${OV_CONSOLE:-0}"
"$VENV/bin/pyinstaller" --noconfirm --clean packaging/ownvoicereader.spec
echo "== built: dist/OwnVoiceReader/ =="

# --- 3-5) diagnose + the bundled-Piper TTS smoke -----------------------------
"$VENV/bin/python" packaging/diagnose_build.py
"$VENV/bin/python" packaging/smoke_tts.py
"$VENV/bin/python" packaging/diagnose_tts.py
echo "== TTS smoke green (the bundled Piper path) =="

# --- 6-7) the native packages ------------------------------------------------
bash packaging/make_appimage.sh
bash packaging/make_deb.sh

echo "== done — artifacts in dist/ =="
ls -la dist/OwnVoiceReader-x86_64.AppImage dist/ownvoicereader_*.deb 2>/dev/null || true

# --- 8) the Qwen3-TTS add-on first-run check (the path CI never touches) -----
# The SAME path the .deb / AppImage / .exe take on first run: the binary just
# built + the installed add-on + a COLD model cache -> drive the first cue to
# audio. A NOTICE here names the real cause (a stdlib import, a torch DLL, a
# weights download) — the errors that were invisible until a tag was cut.
echo "== Qwen3-TTS add-on first-run check (frozen repro) =="
PDF="${OV_REPRO_PDF:-test_pdfs/1-column_ceur.pdf}"
if [ -f "$PDF" ]; then
    rm -rf "$TMP/hf-cold"
    HF_HOME="$TMP/hf-cold" OV_REPRO_BIN="dist/OwnVoiceReader/OwnVoiceReader" \
        OV_REPRO_PDF="$PDF" \
        "$VENV/bin/python" packaging/frozen_repro.py \
        && echo "== add-on check: GREEN — the first cue reached audio ==" \
        || echo "== add-on check: FAILED — the frames / log above name the cause =="
else
    echo "   (skipped — no paper at $PDF; set OV_REPRO_PDF to run the add-on"
    echo "    first-run check against the binary just built)"
fi