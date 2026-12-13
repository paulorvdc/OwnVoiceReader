#!/usr/bin/env python3
"""packaging/generate_qwen_lockfiles.py — v0.4.0: build the Qwen3-TTS add-on
lockfiles the in-app installer downloads.

**Why lockfiles.** The release binary cannot bundle the ML stack: unpacked it
is ~5 GB, which blows past GitHub's **2 GiB per-asset release limit** — it can
never ship inside the AppImage / .deb / .exe. So the app downloads it at
runtime (``ownvoicereader/voice/qwen_install.py``). For that download to be
*reproducible* and *verified* without pip inside the binary, each target's
full dependency closure is resolved **here, once**, and committed as
``packaging/qwen-lockfiles/<target>.json``: the exact wheel URLs + sha256 +
sizes. The installer downloads those wheels, checks the checksums, and extracts
them — no resolver, no pip, no surprises.

**Targets** (all cp312 — the Python the frozen build ships):

    linux-x86_64-cuda   torch 2.14.1+cu130   (NVIDIA GPU, CUDA-13-capable)
    linux-x86_64-cpu    torch 2.14.1+cpu     (no / incompatible GPU)
    win-x86_64-cuda     torch 2.14.1+cu130
    win-x86_64-cpu      torch 2.14.1+cpu
    mac-arm64           torch 2.14.1         (Apple Silicon: CPU + MPS)

The pins mirror ``docs/quickstart.md`` §5.3 and the ``[qwen]`` extra. Re-run
this when a pin moves (qwen-tts / torch / torchaudio), when a target is added,
or to refresh the ``generated`` date. Needs network + pip; run it from anywhere
— it writes into ``packaging/qwen-lockfiles/``.

**Platform strategy.** The Linux targets resolve against the *build host's own
platform* (no ``--platform`` flags): the host is glibc 2.39 (Ubuntu 24.04) —
the same floor the release artifacts are pinned to — so the wheel set pip
picks is exactly the set the target runs.

The Windows/macOS targets cannot resolve that way: pip evaluates PEP 508
markers (``platform_system == "Linux"``) on the *build host*, so a straight
``--platform win_amd64`` resolution drags in the Linux-only deps (nvidia-*,
triton, cuda-toolkit, …) and dies on them. Instead each cross target is
*derived* from its Linux base: the target's own pins win over the base's
versions (the mac base is the Linux ``+cpu`` closure; the mac target ships the
plain PyPI releases), torch's Linux-only CUDA stack is dropped by name (its
markers exclude it on Windows/macOS anyway — keeping the win_amd64 wheels
would waste ~1 GB), every remaining package is kept only when it ships a wheel
for the target platform — taking the nearest version that does when the pinned
one predates the platform, printed loudly so a gap is never silent — and the
kept set is re-downloaded with ``pip download --no-deps`` for the target's
wheel tags.

Usage:
    python packaging/generate_qwen_lockfiles.py                 # all five
    python packaging/generate_qwen_lockfiles.py --targets mac-arm64
    python packaging/generate_qwen_lockfiles.py --keep-wheels /tmp/whls
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request
from datetime import date
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
OUT_DEFAULT = REPO / "packaging" / "qwen-lockfiles"

# The frozen build ships Python 3.12 (CI's PYTHON_VERSION) — every wheel here
# must be cp312-compatible.
PYTHON_VERSION = "3.12"
ABI_TAGS = ["cp312", "none"]
_PY_TAG = "cp312"

EXTRA_INDEX = "https://pypi.org/simple"
PYPI_JSON = "https://pypi.org/pypi/{name}/{version}/json"

# flavor: what the engine will run on after the install (cuda / cpu / mps).
# platforms: the wheel tags pip accepts for the target. ``None`` means "the
# build host's own platform" — used for the Linux targets, whose wheel set is
# then *exactly* the host's compatibility set (glibc 2.39 host == the pinned
# 24.04 target floor). An explicit manylinux list would be whack-a-mole — the
# nvidia wheels alone span 2_17…2_28+ tags. Windows is a single tag; macOS
# arm64 starts at 11_0 (torch 2.14 ships 14_0).
# cross: for the Windows/macOS targets, the Linux manifest they are derived
# from (see the module docstring) + the wheel-tag kind to keep.
TARGETS: dict[str, dict] = {
    "linux-x86_64-cuda": {
        "flavor": "cuda",
        "index": "https://download.pytorch.org/whl/cu130",
        "pins": ["torch==2.14.1+cu130", "torchaudio==2.11.0+cu130"],
        "platforms": None,
    },
    "linux-x86_64-cpu": {
        "flavor": "cpu",
        "index": "https://download.pytorch.org/whl/cpu",
        "pins": ["torch==2.14.1+cpu", "torchaudio==2.11.0+cpu"],
        "platforms": None,
    },
    "win-x86_64-cuda": {
        "flavor": "cuda",
        "index": "https://download.pytorch.org/whl/cu130",
        "pins": ["torch==2.14.1+cu130", "torchaudio==2.11.0+cu130"],
        "platforms": ["win_amd64"],
        "cross": {"base": "linux-x86_64-cuda", "kind": "win"},
    },
    "win-x86_64-cpu": {
        "flavor": "cpu",
        "index": "https://download.pytorch.org/whl/cpu",
        "pins": ["torch==2.14.1+cpu", "torchaudio==2.11.0+cpu"],
        "platforms": ["win_amd64"],
        "cross": {"base": "linux-x86_64-cpu", "kind": "win"},
    },
    "mac-arm64": {
        "flavor": "mps",
        "index": EXTRA_INDEX,          # torch+torchaudio mac wheels live on PyPI
        "pins": ["torch==2.14.1", "torchaudio==2.11.0"],
        "platforms": [
            "macosx_15_0_arm64", "macosx_14_0_arm64", "macosx_13_0_arm64",
            "macosx_12_0_arm64", "macosx_11_0_arm64",
        ],
        "cross": {"base": "linux-x86_64-cpu", "kind": "mac"},
    },
}

# The qwen-tts library itself (its closure — transformers, accelerate, librosa,
# gradio, … — pip resolves; the rest of the ML stack comes along with it).
COMMON_PINS = ["qwen-tts==0.1.1"]

_UA = {"User-Agent": "OwnVoiceReader-lockfile-gen"}


# --------------------------------------------------------------------------- #
# wheel-tag matching (which files serve a target platform)
# --------------------------------------------------------------------------- #
def _wheel_tags_ok(filename: str, kind: str) -> bool:
    """Does this wheel filename serve the target platform ``kind``?

    The trailing fields are ``-{python}-{abi}-{platform}`` (a build tag, when
    present, sits before them); the platform field may be compound
    (``a.b``). ``any`` (pure) always counts. Python tags: ``cp312``, any
    ``py3*``, or ``cpNN-abi3`` with NN ≤ 312 (abi3 wheels run on 3.12).
    macOS accepts ``_arm64`` **and** ``_universal2`` (universal2 covers both
    arches — several deps ship only that spelling for mac).
    """
    parts = filename[:-len(".whl")].split("-")
    if len(parts) < 5:
        return False
    pytag, abitag, plat = parts[-3], parts[-2], parts[-1]
    if pytag.startswith("cp"):
        py_ok = pytag == _PY_TAG or (
            abitag == "abi3" and pytag[2:].isdigit() and int(pytag[2:]) <= 312)
    else:
        py_ok = pytag.startswith("py")
    if not py_ok:
        return False
    plats = plat.split(".")
    if "any" in plats:
        return True
    if kind == "win":
        return "win_amd64" in plats
    if kind == "mac":
        return any(p.startswith("macosx_") and
                   (p.endswith("_arm64") or p.endswith("_universal2"))
                   for p in plats)
    return False


def _norm(name: str) -> str:
    """PEP 503 project-name normalization (markdown_it_py -> markdown-it-py)."""
    return re.sub(r"[-_.]+", "-", name).lower()


# torch's CUDA stack is marked ``platform_system == "Linux"`` — on Windows /
# macOS the torch wheel carries its own (or no) CUDA libs, so these packages
# are never needed there: a cross target drops them by name (keeping them
# would waste ~1 GB of downloads on Windows, where win_amd64 wheels exist).
_LINUX_ONLY_PREFIXES = ("nvidia", "cuda")


def _is_linux_only(name: str) -> bool:
    n = _norm(name)
    return n.startswith(_LINUX_ONLY_PREFIXES) or n == "triton"


# --------------------------------------------------------------------------- #
# index lookups (cached)
# --------------------------------------------------------------------------- #
_PYPI_FILES: dict[tuple[str, str], list[dict]] = {}
_INDEX_FILES: dict[tuple[str, str], list[tuple[str, str]]] = {}


def _pypi_files(name: str, version: str) -> list[dict]:
    """Every file of one PyPI release: ``{filename, url, sha256, size}``.

    ``[]`` when the release is not on PyPI (a ``+cu130`` / ``+cpu`` local
    version lives on the PyTorch index instead).
    """
    key = (_norm(name), version)
    if key not in _PYPI_FILES:
        files: list[dict] = []
        try:
            req = urllib.request.Request(
                PYPI_JSON.format(name=key[0], version=version), headers=_UA)
            with urllib.request.urlopen(req, timeout=30) as r:
                data = json.load(r)
            for u in data.get("urls", []):
                files.append({
                    "filename": u.get("filename"),
                    "url": u.get("url"),
                    "sha256": (u.get("hashes") or u.get("digests") or {}).get("sha256"),
                    "size": u.get("size") or u.get("filesize"),
                })
        except Exception:  # noqa: BLE001, S110
            pass
        _PYPI_FILES[key] = files
    return _PYPI_FILES[key]


def _index_files(name: str, index: str) -> list[tuple[str, str]]:
    """``(unquoted filename, url)`` per wheel on one PyTorch-index page."""
    key = (_norm(name), index)
    if key not in _INDEX_FILES:
        files: list[tuple[str, str]] = []
        page = f"{index.rstrip('/')}/{_norm(name)}/"
        try:
            req = urllib.request.Request(page, headers=_UA)
            with urllib.request.urlopen(req, timeout=30) as r:
                html = r.read().decode("utf-8", "replace")
            for m in re.finditer(r'href="([^"]+)"', html):
                href = m.group(1)
                frag = href.split("#", 1)[1] if "#" in href else ""
                clean = href.split("#", 1)[0]
                full = urllib.parse.urljoin(page, clean)
                base = urllib.parse.unquote(
                    urllib.parse.urlparse(full).path.rsplit("/", 1)[-1])
                if base.endswith(".whl"):
                    files.append((base, full))
        except Exception:  # noqa: BLE001, S110
            pass
        _INDEX_FILES[key] = files
    return _INDEX_FILES[key]


def _target_has_wheel(name: str, version: str, kind: str, index: str) -> bool:
    """Does ``name==version`` ship a wheel for the target platform? The
    Linux-only deps (nvidia-*, triton, cuda-toolkit, cuda-bindings, …) answer
    ``False`` — torch's own markers exclude them on Windows/macOS, and pip's
    cross-platform resolution cannot evaluate those markers against the target
    (it evaluates them on the build host), so the derivation drops them."""
    if any(_wheel_tags_ok(f["filename"], kind)
           for f in _pypi_files(name, version) if f.get("filename")):
        return True
    for fname, _url in _index_files(name, index):
        parts = fname.split("-")
        if len(parts) >= 2 and parts[1] == version \
                and _norm(parts[0]) == _norm(name) \
                and _wheel_tags_ok(fname, kind):
            return True
    return False


_RELEASES: dict[str, list[str]] = {}


def _vkey(v: str) -> tuple:
    """A rankable (not perfectly ordered) version key — good enough to pick
    the nearest version that ships a wheel for the target."""
    return tuple(int(x) for x in re.findall(r"\d+", v))


def _releases(name: str) -> list[str]:
    """Every published version of ``name`` on PyPI, newest first."""
    key = _norm(name)
    if key not in _RELEASES:
        try:
            req = urllib.request.Request(
                f"https://pypi.org/pypi/{key}/json", headers=_UA)
            with urllib.request.urlopen(req, timeout=30) as r:
                _RELEASES[key] = sorted(
                    json.load(r).get("releases", {}).keys(),
                    key=_vkey, reverse=True)
        except Exception:  # noqa: BLE001
            _RELEASES[key] = []
    return _RELEASES[key]


def _nearest_version_with_wheel(name: str, version: str, kind: str,
                                index: str) -> str | None:
    """The newest version of ``name`` that ships a ``kind`` wheel — for the
    rare dep whose pinned version predates the platform (e.g. a mac-only
    wheel gap). ``None`` when no version does."""
    for v in _releases(name):
        if _target_has_wheel(name, v, kind, index):
            return v
    return None


# --------------------------------------------------------------------------- #
# resolution
# --------------------------------------------------------------------------- #
def _pip_env() -> dict:
    """Isolated pip config when the repo ships one — it bypasses an
    unreachable user-level NVIDIA extra-index that would stall resolution."""
    env = dict(os.environ)
    conf = REPO / ".pip-ownvoicereader.conf"
    if conf.is_file():
        env["PIP_CONFIG_FILE"] = str(conf)
    return env


def _pip_download(pins: list[str], cfg: dict, tmp: Path, *,
                  no_deps: bool) -> list[Path]:
    cmd = [sys.executable, "-m", "pip", "download", "--no-cache-dir",
           "--dest", str(tmp), "--only-binary=:all:",
           "--python-version", PYTHON_VERSION, "--implementation", "cp"]
    for abi in ABI_TAGS:
        cmd += ["--abi", abi]
    for plat in cfg["platforms"] or []:
        cmd += ["--platform", plat]
    if no_deps:
        cmd.append("--no-deps")
    cmd += pins
    cmd += ["--index-url", cfg["index"]]
    if not cfg["index"].startswith(EXTRA_INDEX):
        cmd += ["--extra-index-url", EXTRA_INDEX]
    proc = subprocess.run(cmd, check=False, capture_output=True, text=True, env=_pip_env())
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or "")[-3000:]
        raise SystemExit(f"pip download failed:\n{tail}")
    wheels = sorted(tmp.glob("*.whl"))
    if not wheels:
        raise SystemExit("pip download produced no wheels")
    return wheels


def _pypi_url(name: str, version: str, filename: str) -> str | None:
    """The files.pythonhosted.org URL for one wheel (PyPI JSON API)."""
    for f in _pypi_files(name, version):
        if f.get("filename") == filename and f.get("url"):
            return f["url"]
    return None


def _index_url(name: str, filename: str, index: str) -> str | None:
    """The download.pytorch.org URL for one wheel (PEP 503 page scrape)."""
    for fname, full in _index_files(name, index):
        if fname == filename:
            return full
    return None


def _verify(url: str) -> None:
    """The URL must actually serve the wheel (HEAD, or a 1-byte ranged GET)."""
    try:
        req = urllib.request.Request(url, method="HEAD", headers=_UA)
        with urllib.request.urlopen(req, timeout=30):
            return
    except Exception:  # noqa: BLE001, S110
        pass
    try:
        req = urllib.request.Request(url, headers={**_UA, "Range": "bytes=0-0"})
        with urllib.request.urlopen(req, timeout=30) as r:
            if r.status not in (200, 206):
                raise OSError(f"HTTP {r.status}")
    except Exception as exc:  # noqa: BLE001
        raise SystemExit(f"URL for {url} is not reachable: {exc}")


def _describe(wheel: Path, cfg: dict) -> dict:
    stem = wheel.name[:-len(".whl")]
    parts = stem.split("-")
    if len(parts) < 5:
        raise SystemExit(f"unparseable wheel filename: {wheel.name}")
    name, version = parts[0], parts[1]
    url = _pypi_url(name, version, wheel.name)
    if url is None:
        url = _index_url(name, wheel.name, cfg["index"])
    if url is None:
        raise SystemExit(
            f"could not resolve a URL for {wheel.name} (checked PyPI + "
            f"{cfg['index']})")
    _verify(url)
    return {
        "name": name,
        "version": version,
        "filename": wheel.name,
        "url": url,
        "sha256": hashlib.sha256(wheel.read_bytes()).hexdigest(),
        "size": wheel.stat().st_size,
    }


def _write(target: str, cfg: dict, packages: list[dict], outdir: Path) -> dict:
    manifest = {
        "target": target,
        "flavor": cfg["flavor"],
        "python": PYTHON_VERSION,
        "generated": date.today().isoformat(),
        "index": cfg["index"],
        "extra_index": EXTRA_INDEX
        if not cfg["index"].startswith(EXTRA_INDEX) else None,
        "pins": cfg["pins"] + COMMON_PINS,
        "packages": packages,
        "total_bytes": sum(p["size"] for p in packages),
    }
    outdir.mkdir(parents=True, exist_ok=True)
    out = outdir / f"{target}.json"
    out.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"[{target}] wrote {out} — {len(packages)} packages, "
          f"{manifest['total_bytes'] / 1e9:.2f} GB of wheels", flush=True)
    return manifest


def _keep(wheels: list[Path], dest: Path) -> None:
    """Copy the resolved wheels under ``dest`` (the --keep-wheels debug aid)."""
    import shutil
    dest.mkdir(parents=True, exist_ok=True)
    for w in wheels:
        d = dest / w.name
        if not d.exists():
            shutil.copy2(w, d)


def _generate(target: str, cfg: dict, outdir: Path,
              keep_wheels: Path | None) -> dict:
    """Resolve one target with pip (full closure) and write its manifest."""
    tmp = Path(tempfile.mkdtemp(prefix=f"ov_lock_{target}_"))
    try:
        print(f"[{target}] resolving {len(cfg['pins'] + COMMON_PINS)} pins "
              f"({cfg['flavor']}) …", flush=True)
        wheels = _pip_download(cfg["pins"] + COMMON_PINS, cfg, tmp,
                               no_deps=False)
        print(f"[{target}] resolved {len(wheels)} wheels", flush=True)
        if keep_wheels is not None:
            _keep(wheels, keep_wheels / target)
        packages = [_describe(w, cfg) for w in wheels]
        return _write(target, cfg, packages, outdir)
    finally:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)


def _generate_cross(target: str, cfg: dict, outdir: Path,
                    keep_wheels: Path | None) -> dict:
    """Derive a Windows/macOS manifest from its Linux base: keep every base
    package that ships a wheel for the target platform, drop the Linux-only
    deps (printed — a gap is never silent), then re-download the kept set with
    ``pip download --no-deps`` for the target's wheel tags."""
    cross = cfg["cross"]
    base_path = outdir / f"{cross['base']}.json"
    if not base_path.is_file():
        print(f"[{target}] generating the base ({cross['base']}) first …",
              flush=True)
        _generate(cross["base"], TARGETS[cross["base"]], outdir, None)
        base_path = outdir / f"{cross['base']}.json"
    base = json.loads(base_path.read_text(encoding="utf-8"))

    # The target's own pins win over the base's versions: the mac base is the
    # Linux *cpu* closure (torch 2.14.1+cpu), while the mac target ships the
    # plain PyPI release (torch 2.14.1) — the +local version exists nowhere
    # else. A pinned package is looked up under its pinned version.
    pin_versions = {}
    for pin in cfg["pins"] + COMMON_PINS:
        nm, _, ver = pin.partition("==")
        pin_versions[_norm(nm)] = ver

    kept: list[tuple[str, str]] = []
    dropped_linux_only: list[str] = []
    bumped: list[str] = []
    for pkg in base["packages"]:
        name = pkg["name"]
        if _is_linux_only(name):
            dropped_linux_only.append(name)
            continue
        version = pin_versions.get(_norm(name), pkg["version"])
        if _target_has_wheel(name, version, cross["kind"], cfg["index"]):
            kept.append((name, version))
            continue
        # the pinned version may predate the platform — take the nearest one
        # that ships a wheel, and say so loudly (a silent drop would ship a
        # stack with a hole in it)
        nv = _nearest_version_with_wheel(name, version, cross["kind"],
                                         cfg["index"])
        if nv is None:
            raise SystemExit(
                f"[{target}] {name}=={version} has no {cross['kind']} wheel "
                f"and no nearby version does — the derivation is incomplete")
        bumped.append(f"{name} {version} -> {nv}")
        kept.append((name, nv))
    if dropped_linux_only:
        print(f"[{target}] dropped (Linux-only deps — torch's markers exclude "
              f"them on {cross['kind']}): "
              f"{', '.join(sorted(set(dropped_linux_only)))}", flush=True)
    if bumped:
        print(f"[{target}] version bumps (no {cross['kind']} wheel at the "
              f"pinned version): {', '.join(bumped)}", flush=True)

    pins = [f"{n}=={v}" for n, v in kept]
    tmp = Path(tempfile.mkdtemp(prefix=f"ov_lock_{target}_"))
    try:
        print(f"[{target}] re-downloading {len(pins)} kept pins "
              f"({cross['kind']}) …", flush=True)
        wheels = _pip_download(pins, cfg, tmp, no_deps=True)
        if keep_wheels is not None:
            _keep(wheels, keep_wheels / target)
        packages = [_describe(w, cfg) for w in wheels]
        got = {_norm(p["name"]) for p in packages}
        missing = [n for n, _v in kept if _norm(n) not in got]
        if missing:
            raise SystemExit(
                f"[{target}] pip returned no wheel for: {', '.join(missing)}")
        return _write(target, cfg, packages, outdir)
    finally:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="Generate the Qwen3-TTS add-on lockfiles (one per target).")
    ap.add_argument("--targets", nargs="*", default=None,
                    choices=sorted(TARGETS), help="a subset of targets")
    ap.add_argument("--out", default=str(OUT_DEFAULT),
                    help="output dir (default: packaging/qwen-lockfiles)")
    ap.add_argument("--keep-wheels", default=None, metavar="DIR",
                    help="keep the downloaded wheels under DIR/<target>/ "
                         "instead of deleting them")
    args = ap.parse_args(argv)

    selected = args.targets or sorted(TARGETS)
    outdir = Path(args.out)
    keep = Path(args.keep_wheels) if args.keep_wheels else None
    for target in selected:
        cfg = TARGETS[target]
        if "cross" in cfg:
            _generate_cross(target, cfg, outdir, keep)
        else:
            _generate(target, cfg, outdir, keep)
    print("done:", ", ".join(selected))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())