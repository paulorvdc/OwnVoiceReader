"""packaging/sign_macos.py — ad-hoc sign the macOS .app, inside-out (no --deep).

WHY NOT `codesign --deep`: it is deprecated (Apple) and, on a PySide6 / QtWebEngine
bundle, it ELOOPs — "Too many levels of symbolic links" inside a nested QML demo
bundle (…/PySide6/Assistant__dot__app/Contents/MacOS/Assistant). The non-deprecated
method signs the nested code objects *inside out* (deepest first) and the outer
.app last, so each bundle's seal covers the already-signed contents beneath it.

Ad-hoc (`-` = a valid signature with NO Apple Developer ID) downgrades the worst
Gatekeeper case — "is damaged / move it to the Trash" (which offers NO "Open
Anyway" button) — to "cannot be opened … Apple cannot check it", which DOES offer
System Settings -> Privacy & Security -> "Open Anyway". So most Mac users need no
Terminal; the README's `xattr -cr /Applications/OwnVoiceReader.app` stays the
universal fallback for both variants. A prompt-free first launch would need
Developer ID + Apple notarization (a paid program) — out of scope here.

Signing order (deepest first so each seal is valid):
  1. every nested *.app / *.framework / *.dylib / *.so / *.bundle under the app
     (e.g. QtWebEngineProcess.app, the Qt6 frameworks, the bundled onnxruntime);
  2. the main executable (Contents/MacOS/OwnVoiceReader);
  3. the outer .app — last, so its seal covers everything signed above.

Stdlib only (subprocess / sys / pathlib): no deps, runs on the CI's setup-python.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

# Nested code objects to sign (deepest first). A nested .app's inner exe +
# frameworks are deeper, so they're signed before the .app that contains them.
# QtWebEngineProcess.app (a live Chromium helper, NOT a demo) keeps its real
# ".app" name and is signed; the dead QML demo bundles (*__dot__app) are removed
# by the spec's post-build trim, so the sweep here is clean of the ELOOP source.
_NESTED_SUFFIXES = (".app", ".framework", ".dylib", ".so", ".bundle")
_MAIN_EXE = Path("Contents/MacOS/OwnVoiceReader")


def _sign(item: Path, critical: bool) -> bool:
    """Ad-hoc sign `item`. A critical seal (main exe / outer .app) MUST succeed;
    a nested-leaf failure is logged but does not abort (no worse than leaving it
    unsigned), so one odd object can never sink the whole sweep."""
    r = subprocess.run(["codesign", "--force", "--sign", "-", str(item)], check=False)
    if r.returncode != 0:
        kind = "critical" if critical else "nested"
        print(f"codesign {kind} FAILED on {item}", file=sys.stderr)
    return r.returncode == 0


def main() -> int:
    app = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("dist/OwnVoiceReader.app")
    if not app.is_dir():
        print(f"error: not a .app directory: {app}", file=sys.stderr)
        return 1

    # 1) nested code objects, deepest first. A cyclic/broken link (the QML demo
    #    bundles, removed upstream) is guarded so it can never raise here either.
    nested: list[Path] = []
    for p in app.rglob("*"):
        if p == app:
            continue
        name = p.name
        if name.endswith(_NESTED_SUFFIXES):
            # *.framework / *.app are signable *bundles* (directories); *.dylib /
            # *.so / *.bundle are signable *files*.
            try:
                is_bundle = p.is_dir()
            except OSError:
                continue
            if is_bundle and not name.endswith((".framework", ".app")):
                continue  # a stray non-bundle dir that happened to match a suffix
            nested.append(p)
    # Deepest first: a bundle's seal is valid only if its contents are signed
    # before it. Sibling order doesn't matter (no cross-sibling dependency).
    nested.sort(key=lambda p: len(p.relative_to(app).parts), reverse=True)

    failed = 0
    for p in nested:
        if not _sign(p, critical=False):
            failed += 1

    # 2) the main executable, 3) the outer .app — last (its seal covers the rest).
    main_exe = app / _MAIN_EXE
    ok = True
    if main_exe.exists():
        ok = _sign(main_exe, critical=True) and ok
    ok = _sign(app, critical=True) and ok

    print(
        f"ad-hoc signed {app}: {len(nested)} nested objects "
        f"({'ok' if failed == 0 else str(failed) + ' nested failures'}) "
        f"+ main exe + outer .app"
    )
    # surface the resulting ad-hoc signature for the CI log
    try:
        out = subprocess.run(
            ["codesign", "-dv", str(app)], check=False, capture_output=True, text=True
        )
        sys.stderr.write("\n".join(out.stderr.splitlines()[:3]) + "\n")
    except Exception:  # pragma: no cover - the echo is best-effort  # noqa: BLE001, S110
        pass
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
