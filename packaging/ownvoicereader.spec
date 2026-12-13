# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for OwnVoiceReader — the cross-platform desktop binary.

The deliverable is **one native executable per platform** (no folder the user handles):
  * macOS  -> a real ``.app`` bundle (PyInstaller ``BUNDLE``): drag-to-install, a
    single app in Launchpad, an icon.
  * Linux  -> a one-dir bundle wrapped in an **AppImage** (a single runnable file).
  * Windows-> a one-dir bundle wrapped in an **Inno Setup .exe** (a single installer).

The binary is **self-contained and offline**. It ships a single executable that has
two modes, selected by a sentinel in ``argv`` (see ``ownvoicereader_entry.py``):
  * **GUI mode** (default): opens the viewer in its own native window and forces
    ``--window`` (the browser is a *loud* last resort only, inside ``launch_window``).
  * **Piper mode** (``--__ov_piper``): when the app needs speech it re-runs *itself*
    in Piper mode, so there is **no sibling piper exe** — the one binary doubles as
    the TTS subprocess. That is what lets macOS hold a single executable in the .app.

The bundle also carries:
  * the **viewer** assets (index.html, transport.js, vendored PDF.js + Phosphor, the
    branding imgs) and the **bundled voice** (en_US-lessac-medium), copied into the
    user cache on first run;
  * **core + vision + ocr** — the C-extension deps are collect_all'd so the native
    libs + in-package models ship.

The console is controllable via ``OV_CONSOLE`` (1 = a console window for
``--auto``/debug; 0 = a silent GUI build — the release default). The output is a
``.app`` on macOS, a one-dir on Linux/Windows. Build with:
  pyinstaller packaging/ownvoicereader.spec
"""

import os
import re
import sys

from PyInstaller.utils.hooks import collect_all, collect_data_files

# SPECPATH is the dir holding this .spec (packaging/); the repo root is its parent.
REPO = os.path.dirname(os.path.abspath(SPECPATH))
VIEWER = os.path.join(REPO, "ownvoicereader", "viewer")
VOICE = os.path.join(REPO, "ownvoicereader", "voice", "models")

IS_DARWIN = sys.platform == "darwin"

# The version is the single source of truth in pyproject.toml ([project].version).
# It is parsed here with the SAME regex make_deb.sh and make_installer.ps1 use, so the
# bundle's internal version matches the .deb / .exe installers — nothing hardcodes it.
# The build always runs from the repo root, so pyproject.toml is always at hand.
_pm = re.search(
    r'(?m)^version\s*=\s*"([^"]+)"',
    open(os.path.join(REPO, "pyproject.toml"), encoding="utf-8").read(),
)
APP_VERSION = _pm.group(1) if _pm else "0.0.0"

# console=1 (debuggable) for local builds; the release GUI build sets OV_CONSOLE=0.
CONSOLE = os.environ.get("OV_CONSOLE", "1") == "1"

# The C-extension / heavy deps that PyInstaller's static analysis can't see fully —
# their native libs + in-package models must be collected wholesale. "piper_tts" is
# here because the single binary runs Piper's own CLI in its Piper mode (self-exec),
# so Piper + onnxruntime must be inside this one executable. piper-tts 1.9.0 (Dec
# 2026) renamed the package piper -> piper_tts (a collision with libratbag/piper), so
# the real code (the .so + espeak-ng data + __main__) lives under piper_tts/; the pin
# (piper-tts>=1.9 in pyproject) guarantees that layout, so only piper_tts is collected.
HEAVY = [
    "pymupdf", "pydantic_core", "yaml", "uvicorn",
    "rapidocr", "onnxruntime", "cv2", "numpy",
    "ollama", "piper_tts", "PySide6", "qtpy", "webview",
    "fastapi", "starlette", "pydantic", "websockets", "python_multipart",
]

all_datas: list = []
all_binaries: list = []
all_hidden: list = []

# --- trim the non-essential layer of PySide6 ----------------------------------
# A Qt *Widgets*-based webview (QtWebEngineWidgets, what pywebview's Qt backend
# uses) loads the QtWebEngine/Chromium C++ core but NOT Qt's UI translations,
# its QML/Quick data, the Qt command-line dev tools, or build-time type stubs.
# Trimming them cuts ~110 MB off PySide6 (673 MB -> ~560 MB) with no effect on the
# window. The 457 MB Qt/lib (libQt6WebEngineCore + Chromium) is the actual
# renderer and is kept. Match on exact path components (not substrings) so, e.g.,
# "qml" trims the Qt/qml data dir but not the QtQml module binding. metatypes is
# deliberately kept (Qt's meta-object system; borderline for a pure-Widgets app).
_PYSIDE6_TRIM_DIRS = {
    "translations", "qml", "include", "typesystems",
    "qmlls", "qmlformat", "qmlscene", "assistant", "linguist",
    "lupdate", "lrelease", "designer",
}


def _trim_pyside6(items):
    out = []
    for it in items:
        src = it[0] if isinstance(it, (list, tuple)) else it
        s = str(src)
        if s.lower().endswith(".pyi"):
            continue
        parts = set(s.replace("\\", "/").split("/"))
        if parts & _PYSIDE6_TRIM_DIRS:
            continue
        out.append(it)
    return out


for _pkg in HEAVY:
    try:
        _d, _b, _h = collect_all(_pkg)
    except Exception as _exc:  # pragma: no cover - a missing extra shouldn't abort the build
        print(f"warning: collect_all({_pkg!r}) failed: {_exc}")
        continue
    if _pkg == "PySide6":
        _d = _trim_pyside6(_d)
        _b = _trim_pyside6(_b)
    all_datas += _d
    all_binaries += _b
    all_hidden += _h

# rapidocr ships its onnx models inside the package; collect their data explicitly.
try:
    all_datas += collect_data_files("rapidocr")
except Exception:  # pragma: no cover
    pass

# Conda's Python is linked against conda's OpenSSL; PyInstaller otherwise bundles the
# system libcrypto, which lacks the symbols conda's _ssl needs (OPENSSL_3.x). Detect
# the building Python's own lib dir (conda: <env>/lib) and bundle its libcrypto/libssl
# so the frozen _ssl loads. For a venv/system build there's no such lib dir here, so
# this is a no-op and the system OpenSSL (consistent with that Python) is used.
import sys as _sys
_own_libdir = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(_sys.executable))), "lib"
)
for _ssl_lib in ("libcrypto.so.3", "libssl.so.3"):
    _ssl_path = os.path.join(_own_libdir, _ssl_lib)
    if os.path.isfile(_ssl_path):
        all_binaries.append((_ssl_path, "."))

# The app's own submodules, collected explicitly in case any are lazily imported.
APP_MODULES = [
    "ownvoicereader", "ownvoicereader.cli", "ownvoicereader.config",
    "ownvoicereader.ingest", "ownvoicereader.reader", "ownvoicereader.llm",
    "ownvoicereader.voice", "ownvoicereader.server",
    "ownvoicereader.server.app", "ownvoicereader.server.api",
    "ownvoicereader.server.window",
    # M8/v0.4.0: the Qwen3-TTS engine + its in-app add-on installer (the installer
    # is pure stdlib — it runs in the lean base app and downloads the heavy
    # stack at runtime; see qwen_install.py).
    "ownvoicereader.voice.qwen_engine", "ownvoicereader.voice.qwen_install",
]

# App data: the viewer (served from _MEIPASS/viewer) + the bundled voice (copied to
# the user cache on first run). Target paths match the frozen resolvers in
# server/app.py (_viewer_dir) and voice/tts_engine.py (_bundled_voice_dir).
APP_DATAS = [
    (VIEWER, "viewer"),
    (VOICE, "voice/models"),
]

# v0.4.0: the Qwen3-TTS add-on lockfiles — the in-app installer downloads the ML
# stack from these manifests at runtime (the stack itself is far too heavy to
# bundle: unpacked it is ~5 GB, which would blow past GitHub's 2 GiB per-asset
# release limit). The frozen resolver in voice/qwen_install.py reads
# _MEIPASS/qwen-lockfiles; a dev run reads packaging/qwen-lockfiles directly.
QWEN_LOCKFILES = os.path.join(REPO, "packaging", "qwen-lockfiles")
if os.path.isdir(QWEN_LOCKFILES):
    APP_DATAS.append((QWEN_LOCKFILES, "qwen-lockfiles"))

# v0.4.2: the add-on's stdlib footprint. PyInstaller bundles only the stdlib
# modules the BASE app reaches — the add-on (downloaded at runtime) reaches
# others (`pickletools` is the real-world case: a frozen app cannot import a
# stdlib module that was never bundled, so every cue failed with a bare
# ImportError). The list is the committed footprint of the full chain —
# packaging/qwen_stdlib_imports.txt, traced end-to-end (import + load +
# generate) in a clean cp312 env against the add-on; re-trace when the
# stack's pins move. A missing file is a no-op (CI's clean env never had the
# problem — this only guards dev-machine builds and the add-on's runtime).
QWEN_STDLIB_FILE = os.path.join(REPO, "packaging", "qwen_stdlib_imports.txt")
QWEN_STDLIB: list = []
if os.path.isfile(QWEN_STDLIB_FILE):
    with open(QWEN_STDLIB_FILE, encoding="utf-8") as _fsi:
        QWEN_STDLIB = [ln.strip() for ln in _fsi
                       if ln.strip() and not ln.startswith("#")]

MAIN_ENTRY = os.path.join(SPECPATH, "ownvoicereader_entry.py")

# --- icon --------------------------------------------------------------------
# macOS wants a .icns (the CI mac step generates one from the 256 PNG via sips +
# iconutil and passes it via OV_ICON; a missing .icns never breaks the build — we
# fall back to PyInstaller's default). Linux/Windows take the PNG.
ICON = os.environ.get("OV_ICON")
if ICON:
    # OV_ICON is given relative to the repo root (CI sets it that way); make it
    # absolute. PyInstaller resolves icon= relative to the *spec's own directory*
    # (packaging/), so a relative path would look in packaging/<OV_ICON> and miss the
    # real file at <repo>/<OV_ICON>.
    ICON = ICON if os.path.isabs(ICON) else os.path.join(REPO, ICON)
if not ICON or not os.path.isfile(ICON):
    if IS_DARWIN:
        _icns = os.path.join(VIEWER, "imgs", "ownvoicereader.icns")
        ICON = _icns if os.path.isfile(_icns) else None
    else:
        _png = os.path.join(VIEWER, "imgs", "ownvoicereader-icon-256.png")
        ICON = _png if os.path.isfile(_png) else None

# --- the single executable ----------------------------------------------------
# One Analysis, one EXE. The piper TTS subprocess is a *mode* of this binary (it
# re-runs itself with the PIPER_SENTINEL), not a second Analysis — so there is no
# sibling exe to place, and the .app holds exactly one executable.
#
# The Qwen3-TTS ML stack is EXCLUDED on purpose (v0.4.2): the binary must stay
# lean — the stack (~5 GB unpacked) is the in-app add-on's job (it would blow
# past GitHub's 2 GiB per-asset release limit inside the binary). PyInstaller
# otherwise *bundles* it whenever the BUILD machine happens to have the [qwen]
# extra installed (it follows the engine's lazy import) — a dev-machine build
# would ship a 6.6 GB binary. CI's clean env never had the problem; the excludes
# make every build correct.
QWEN_STACK_EXCLUDES = [
    "qwen_tts", "torch", "torchaudio", "transformers", "accelerate",
    "librosa", "gradio", "numba", "llvmlite", "soundfile", "sox",
]
a = Analysis(
    [MAIN_ENTRY],
    pathex=[REPO],
    binaries=all_binaries,
    datas=all_datas + APP_DATAS,
    hiddenimports=all_hidden + APP_MODULES + ["piper_tts", "piper_tts.__main__", "onnxruntime"] + QWEN_STDLIB,
    hookspath=[],
    runtime_hooks=[],
    excludes=QWEN_STACK_EXCLUDES,
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="OwnVoiceReader",
    debug=False,
    strip=False,
    upx=False,
    console=CONSOLE,
    icon=ICON,
)

# --- platform output: a real .app on macOS, a one-dir on Linux/Windows --------
if IS_DARWIN:
    # A real .app bundle: the macOS-native single app (drag-to-install, Launchpad,
    # icon). BUNDLE is a no-op off-darwin, so this is safe to keep in the spec.
    info_plist = {
        "CFBundleName": "OwnVoiceReader",
        "CFBundleDisplayName": "OwnVoiceReader",
        "CFBundleShortVersionString": APP_VERSION,
        "CFBundleVersion": APP_VERSION,
        "NSHighResolutionCapable": True,
        "LSMinimumSystemVersion": "10.13",
        "LSApplicationCategoryType": "public.app-category.education",
    }
    BUNDLE(
        exe,
        a.binaries,
        a.datas,
        name="OwnVoiceReader",
        bundle_identifier="com.paulorvdc.ownvoicereader",
        icon=ICON,
        version=APP_VERSION,
        info_plist=info_plist,
    )
    OUTPUT_ROOT = os.path.join(DISTPATH, "OwnVoiceReader.app")
    # Some PyInstaller builds / OSes drop the .app extension on the bundle dir. Without
    # it the bootloader does NOT recognize the folder as an .app, so it looks for the
    # Python runtime in the one-dir location (Contents/MacOS/_internal/) instead of the
    # .app's (Contents/Resources/_internal/) and fails with "_internal/Python not found"
    # (exactly the CI symptom). Restore the .app extension if a bare dir was produced.
    if not os.path.isdir(OUTPUT_ROOT):
        _bare = os.path.join(DISTPATH, "OwnVoiceReader")
        if os.path.isdir(_bare):
            os.rename(_bare, OUTPUT_ROOT)
            print(f"restored .app extension: {_bare} -> {OUTPUT_ROOT}")
else:
    coll = COLLECT(
        exe,
        a.binaries,
        a.datas,
        name="OwnVoiceReader",
        strip=False,
        upx=False,
        contents_directory=".",
    )
    OUTPUT_ROOT = os.path.join(DISTPATH, "OwnVoiceReader")

# --- trim Qt data the built-in PySide6 hook pulled in but a Widgets webview never
# --- loads. These come from PyInstaller's PySide6 hook (not collect_all), so they're
# --- removed post-build from the output. A glob finds them regardless of the layout
# --- (a .app's Contents/Resources/_internal on macOS, or the onedir on Linux/Windows).
import shutil as _shutil
import glob as _glob

# Qt/qml: a Qt*Widgets* webview (QtWebEngineWidgets, what pywebview's Qt backend
# uses) never loads the QML/Quick data — confirmed: the window renders without it.
for _qt in _glob.glob(os.path.join(OUTPUT_ROOT, "**", "PySide6", "Qt", "qml"), recursive=True):
    if os.path.isdir(_qt):
        # Size is for the log only; rmtree is the real work. Skip broken symlinks / removed
        # files — PyInstaller leaves dangling QML module refs (e.g. QtWebSockets/qmldir) —
        # so a cosmetic size computation can never crash the build.
        _mb = 0.0
        for _r, _d, _fs in os.walk(_qt):
            for _f in _fs:
                try:
                    _mb += os.path.getsize(os.path.join(_r, _f))
                except OSError:
                    pass
        _shutil.rmtree(_qt, ignore_errors=True)
        print(f"trimmed PySide6/Qt/qml ({_mb / 1e6:.0f} MB)")

# Nested QML *demo* apps (…/PySide6/*__dot__app — e.g. Assistant__dot__app): the Qt
# Quick examples PySide6 ships. A Qt*Widgets* webview never loads them (confirmed:
# zero QML/QQuick imports in ownvoicereader), so they're dead weight — and they break
# ad-hoc signing: `codesign --deep` ELOOPs on Assistant__dot__app/Contents/MacOS/
# Assistant ("Too many levels of symbolic links", a cyclic symlink inside the demo
# bundle). Removing them fixes the sign and trims the bundle. PyInstaller escapes a
# nested ".app" name as "__dot__app", so that suffix reliably marks the demos; the
# live QtWebEngineProcess.app helper keeps its real ".app" name and is untouched.
for _demo in _glob.glob(os.path.join(OUTPUT_ROOT, "**", "*__dot__app"), recursive=True):
    if os.path.isdir(_demo):
        _shutil.rmtree(_demo, ignore_errors=True)
        print(f"trimmed nested QML demo bundle {_demo}")

# Qt/translations: trim the Qt UI *.qm files but KEEP qtwebengine_locales/ —
# Chromium's locale .pak files, which QtWebEngine loads at start (dropping it makes
# the webview log a benign "could not find translation file for en-US.pak" warning).
for _tr in _glob.glob(os.path.join(OUTPUT_ROOT, "**", "PySide6", "Qt", "translations"), recursive=True):
    _removed = 0
    for _qm in _glob.glob(os.path.join(_tr, "*.qm")):
        try:
            os.remove(_qm)
            _removed += 1
        except OSError:
            pass
    if _removed:
        print(f"trimmed {_removed} Qt UI .qm files from PySide6/Qt/translations")

print(f"output: {OUTPUT_ROOT}")
