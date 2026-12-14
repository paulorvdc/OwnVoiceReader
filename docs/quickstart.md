# Quick Start

This is the **guided install** for OwnVoiceReader: the **core** (a local,
cloud-free paper reader) plus **each optional extra**, one section per extra, with
the system dependencies each one needs. It is written to slot straight into the
project's ReadTheDocs site later — the heading levels, the relative cross-links,
and the callouts are already RTD-ready.

> **One-liner:** OwnVoiceReader renders an academic PDF and reads it **aloud** in a
> local voice, with a **local** LLM explaining each figure/table at its first
> reference. **Nothing leaves your machine**: the only LLM is the local **Ollama**
> server you run, and the voice is **Piper** on your machine. There are **no API
> keys and no cloud accounts** to set up.

> **This is `v0.4.6` — the initial build plan (M0–M6) is complete, with M7 + M8
> and the Qwen3-TTS in-app add-on on top** (shipped in
> **`v0.2.0`**); **`v0.2.1`** hardened the macOS install and **`v0.2.2`** hardens the
> **desktop install in general** — how the native window fails safely when it can't
> open, on every OS. Both finishing milestones — **M5** (the low-vision-first UI revamp)
> and **M6** (the native installers) — are in this release, so the native binaries ship
> here. Every feature from `v0.1.0` still works; M5 + M6 are new on top of it. **On
> macOS the `.app` is ad-hoc code-signed, so a first launch offers the no-terminal
> *System Settings → "Open Anyway"* path (with `xattr -cr` as the fallback — see §2.4).**
>
> **`v0.2.2` — desktop-install reliability:** when a native window can't open, the app
> now opens the UI in the browser **and hands the server to a *visible* terminal** (you
> can watch it and stop it with Ctrl-C) instead of the old silent `thread.join()` hang;
> the **Windows post-install console-less crash** is fixed (a log file stands in for the
> missing `stdout`/`stderr`); the **Linux AppImage** ships again; and the **Linux
> `.deb`** declares its Qt/Chromium runtime deps so the window opens on a stock machine.
>
> **`v0.2.3` — desktop-install fixes, completed end-to-end:** the **Linux AppImage**
> now actually builds (a working-directory bug had it silently drop out of even
> `v0.2.2`'s release); the **Linux `.deb`** declares the *complete* Qt/Chromium runtime
> (derived from the bundled binaries at build time — ~120 libs, the ones behind
> *"No Qt bindings"*); and a **menu-launched** window failure now writes its diagnostics
> and the browser/terminal handoff to a per-user **log file** (on a Linux menu launch
> `stdout` is `/dev/null`, so `v0.2.2`'s fix was invisible there — the "no fallback I
> can see" report).
>
> **`v0.2.4` — repairs the Linux artifacts `v0.2.3` shipped:** GitHub's `ubuntu-latest`
> runner silently rolled `24.04 → 26.04` (glibc `2.39 → 2.43`), so the CI-built
> **`.deb`/AppImage** broke on a Pop!_OS **24.04** target — the window wouldn't open
> (the bundled `libglib` needs a `GLIBC_2.43` the `2.39` target lacks → *"No Qt
> bindings"*) and the `.deb` wouldn't install (its `Depends` named `libglycin-2-0`, a
> `26.04`-only package → *"no installation candidate"*). The build host is now **pinned
> to `ubuntu-24.04`**, with a **glibc canary** and a **frozen, installability-gated
> `.deb` `Depends`** so a future runner roll fails the build loudly instead of shipping
> a broken installer.
>
> **`v0.2.5` — two install-time defects `v0.2.4` left:** on **Windows** the reader zipped
> through the paper with **no audible voice** (a frozen GUI `.exe` does not flush its
> stdout through a pipe, so Piper's `--output-raw` handed the app 0 bytes per cue — the
> *synthesis* was fine, the *delivery* broke; it now writes the WAV to a temp file and
> reads it back, the path delivered on every OS); on **Linux** the `.deb` installed and
> opened the window but **never showed in the application menu** (its `.desktop` had
> `GenericName:` with a colon instead of `GenericName=`, so the entry was invalid and
> skipped — fixed, with `postinst`/`postrm` refreshing the caches so the entry + icon
> register on install).
>
> **`v0.3.0` — reading order + section structure, hardened (a key-aspect fix, no
> feature broken, so a minor bump):** a **full-width table or figure no longer
> collapses a 2-column page to one column** — it reads as a single spanning lane and
> the body around it keeps its left-then-right order (so the body below a wide table
> is no longer *interleaved*); the false **"abstract" / "references"** section breaks
> are gone (a table cell like *"Abstract of not all…"* or a body sentence like
> *"references citation contexts…"* no longer opens a section — landmarks are
> recognized by **heading shape + position + singleton**, so each paper gets its **one
> real Abstract and one real References**), and it is **font-cue-free** (works on
> OCR'd scans too). To report a reading-order or section bug there is deliberately
> **no `--dump-order` flag** — run with **`-vv`** and file the log at
> <https://github.com/paulorvdc/OwnVoiceReader/issues> (see *"Reporting a
> reading-order or section bug"* in the README).
>
> **`v0.3.1` — continues the `v0.3.0` hardening of reading order + section
> detection (a patch, no feature broken):** the **ACL 2-column** and **SBC**
> templates still *collapsed their body into one "abstract" section* (ACL splits
> the section *number* onto its own baseline, "1" beside "Introduction"; SBC
> uses a dot, "1. Introduction"), so skip/rollback could only move *abstract →
> acknowledgments → references*. Reading order now **un-glues a heading from its
> body** (a lone number/label is fused with its same-baseline title, and the
> merge loop flushes at a numbered heading), and section detection gains a
> **generalized numbered regex** (space *or* dot), a **two-tier prominence**
> floor (a *numbered* heading is accepted a hair above the body font; an
> *un-numbered* one still needs the 1.12× jump, so body-font list items stay
> out), and **label guards** (a heading must have a letter, no URL, and a number
> ≤ 30 — killing a decorative "123", a "3 http://…" footnote, and a "2024. …"
> year). After **References**, an *un-numbered* section must stand out by
> **size**, not just bold, so reference-entry fragments stop masquerading as
> sections. The ACL body now yields its **5 numbered sections** (was 1) and SBC
> its **5 dotted sections** (was 1), so `next_section` / `prev_section` /
> `prev_section_skip` navigate the body on both; **ACM / 1-col Springer / IEEE
> are unchanged**. 287 tests pass.
>
> **`v0.4.0` — M7 + M8, and the Qwen3-TTS in-app add-on:** **M7** — full
> figure/table explanations (as many cues as needed), the re-generate button
> with live status, settings collapse anytime. **M8** — **Qwen3-TTS**, a
> second heavier TTS engine with natural-language style instructions (§5.3;
> the `[qwen]` extra). **This release** — Qwen3-TTS becomes available in the
> **packaged binary without bundling it**: the ~5 GB ML stack would blow past
> GitHub's 2 GiB per-asset release limit, so the app downloads it once at
> runtime, for the machine it runs on — an **"Install Qwen3-TTS…"** card on
> the landing (before a paper loads; **never shown again once installed**), a
> machine probe (CUDA / CPU / **MPS** on Apple Silicon), and checksum-verified
> wheels from committed lockfiles (§5.3). The voice model stays a separate
> first-use download. 356 tests pass.
>
> **`v0.4.1` — the landing fix for the add-on:** a fresh launch was purely
> REST (the WS only connected once a paper loaded), so the **"Install
> Qwen3-TTS…"** card never appeared on the landing screen — the landing now
> connects the transport at boot, and the card gates from the `hello` frame.
>
> **`v0.4.2` — the frozen-app fixes your checks found** (all verified by a
> CI-equivalent frozen repro — clean cp312 build + add-on + cold model cache →
> first cue synthesized to audio): HTTPS downloads verify against **`certifi`**
> (macOS/Windows have no system CA store for the bundled OpenSSL — every
> download failed the certificate check there); the frozen build carries the
> add-on's **stdlib footprint** (a bare `pickletools` ImportError was skipping
> every cue) and the installer **preserves wheel exec bits** (triton's `ptxas`
> extracted without `+x`); an add-on built for **another Python is never
> prepended** into this environment (a cp312 add-on dir in a cp313 source run
> broke every `qwen_tts` import — the card disables with the pip hint); the
> spec **excludes the qwen stack** (a dev-machine build shipped 6.6 GB); and a
> failed stack import **surfaces its real cause** instead of the misleading
> "extra is not installed". If you installed the add-on under v0.4.0/v0.4.1,
> remove + re-install it once — the v0.4.2 installs are correct.
>
> **`v0.4.3` — the first-run voice-model download is visible, and a voice
> failure is named.** The one-time multi-GB weights fetch used to block the
> first cue *in silence*; it now shows a **progress bar** (percent + MB, from
> the HF cache). And a cue whose voice fails **names the real cause** in the
> notice ("skipped (voice unavailable: …)") instead of a bare skip — so a
> broken download is diagnosable from the screen, not just the log.
>
> **`v0.4.4` — the log is capped, and the screen's messages are mirrored into
> it.** The windowed log (Windows `%LOCALAPPDATA%\OwnVoiceReader\logs`, macOS
> `~/Library/Logs/OwnVoiceReader/logs`, Linux
> `~/.local/state/OwnVoiceReader/logs`) **trims itself at ~1 MB** and now
> carries **every colored message the reader shows** with its *full* cause — a
> Windows/macOS stack failure names its real cause in the file, not just the
> screen.
>
> **`v0.4.5` — a Windows VC++ runtime failure is named.** torch 2.13+ needs the
> Microsoft Visual C++ Redistributable **14.38+** (`VCRUNTIME140_THREADS.dll`
> — [pytorch/pytorch#199106]); an older one failed with a bare `WinError 126`
> blaming `shm.dll`. The notice and the log now name the remedy (install the
> latest: <https://aka.ms/vc14/vc_redist.x64.exe>), and the install card
> **gates on the component** — an install that could never run is never
> offered.
>
> **Two ways to install — pick one:**
>
> 1. **Fastest, no Python — the native app (M6).** Download a single, self-contained,
>    *offline* installer from the **GitHub Releases** page: `OwnVoiceReader-x86_64.AppImage`
>    (+ `ownvoicereader_<ver>_amd64.deb`, the one-click **Ubuntu/Debian** installer) on
>    **Linux**, `OwnVoiceReader-arm64.dmg` on **macOS (Apple Silicon only)**, and
>    `OwnVoiceReader-Setup-x86_64.exe` on **Windows**. It opens the viewer in its **own
>    window** — double-click and run, no Python, no setup. The `.deb` filename carries
>    the release version (read from `pyproject.toml`, never hardcoded).
> 2. **From the CLI** (developers, headless/CI, or *any* architecture incl. Intel Macs):
>    `conda` + `pip install -e .` as in §2 below — the same app, in a browser window.
>
> No Apple-Silicon Mac? The macOS build is **arm64 only**; the **command-line version**
> (option 2) works on *any* architecture, so Intel Macs use it. See §2.4.

---

## What you get by default

The **core** install gives you a fully working reader with **no extra setup**:

- A local web viewer (PDF.js) that opens your browser to a clean landing page.
- **Upload a PDF** (drag-drop or *Open a PDF…*) or point the CLI at one.
- The paper **read aloud** in a local Piper voice, reading the **2-column layout
  in the right order**, with a follow-along highlight, a "now reading" bar, and a
  live transcript.
- Media-style **voice controls**: play / pause / resume / stop / skip / replay,
  plus live **voice** switching.
- **Figures & tables** explained at their first textual reference, by **caption +
  context** (a clean spoken summary). This is the **base** — it needs no optional
  extra at all.
- **Config file** (`~/.ownvoicereader/config.yaml`) + **live switching** of
  model / voice / local-only / Ollama host, saved with one click.
- **Headless** read: `ownvoicereader paper.pdf --auto --no-browser`.

The three **optional extras** only *enhance* this core; the reader **never stops
or goes silent without any of them**.

---

## 1. Requirements

| Need | Core | Vision extra | OCR extra |
|---|---|---|---|
| **Python ≥ 3.10** | ✅ | ✅ | ✅ |
| A voice model (**~63 MB**, auto-downloaded on first run) | ✅ | | |
| A local **Ollama** server + a vision model | — | ✅ | |
| An OCR engine (**RapidOCR**, ships with its pip package) | — | | ✅ |
| `aplay`/ALSA *(Linux only, headless system audio)* | optional | optional | optional |
| A system **Tesseract** binary *(only if you pick the `tesseract` OCR engine)* | — | — | optional |

The recommended setup is a **conda environment**, so the heavy optional deps never
touch your base environment. The console command after install is
**`ownvoicereader`**.

> **Offline / locked-down note.** Core has **no network at runtime**: PDF.js is
> vendored in the package, and the only thing that ever downloads is the **Piper
> voice model** on first use. On a machine with no internet you can pre-fetch that
> model yourself (see §4, *Voice (Piper)*).

---

## 2. Install the core

### 2.1 Create the environment

```bash
conda create -n ownvoicereader python=3.13 -y
conda activate ownvoicereader
```

> **pip index gotcha.** If your pip is pointed at an unreachable *extra* index
> (e.g. NVIDIA's `pypi.ngc.nvidia.com`), point pip at the public index for this
> install. A ready-made config **ships in this repo** (use it for *any* extra below):
>
> ```bash
> PIP_CONFIG_FILE="$PWD/.pip-ownvoicereader.conf" pip install -e ".[test]"
> ```
>
> (Replace `.[test]` with the extra you want, or just `.` for core.)

### 2.2 Install the package

```bash
pip install -e .
```

Core is **voice-first**: `pymupdf`, `fastapi`, `uvicorn[standard]`, `pydantic`,
`pydantic-settings`, `jinja2`, `websockets`, `python-multipart`, **`piper-tts`**,
and `pyyaml` — the `pip install -e .` above already gives you the `piper` binary.
The heavy extras are gated so a bare install stays light:

| Extra | Adds | When you want it |
|---|---|---|
| `vision` | the `ollama` library → a local Ollama vision model | you want the LLM to *describe* figures/tables |
| `ocr` | `rapidocr` (+ `pytesseract` alt) | you have **scanned / image-only** PDFs |
| `server` | the web-server stack (already in core) | rarely needed on its own |
| `test` | `pytest` | you are running the test suite |
| `all` | `server` + `ocr` + `vision` | "just give me everything" |

You can install one or several at once, e.g. `pip install -e ".[vision,ocr]"`.

### 2.3 (Optional) PDF.js

The vendored PDF.js build ships in `ownvoicereader/viewer/vendor/pdfjs/`, so the
app works **offline / local-only with no network at runtime**. Nothing to do.

### 2.4 (Optional) Desktop app — the native installers (M6)

A **single, self-contained, offline** package per OS ships on the **GitHub
Releases** page (no Python, no setup — it opens the viewer in its own window):
`OwnVoiceReader-x86_64.AppImage` (plus `ownvoicereader_<ver>_amd64.deb`, the
one-click **Ubuntu/Debian** installer — its filename carries the release version,
read from `pyproject.toml`) on **Linux**, `OwnVoiceReader-Setup-x86_64.exe`
on **Windows**, and `OwnVoiceReader-arm64.dmg` on **macOS (Apple Silicon only)**.

> **Got an Intel Mac?** The macOS `.dmg` is arm64 and won't run on Intel. Use the
> **command-line version** instead — it works on any architecture:
> `pip install "ownvoicereader[server,ocr,vision]"`, then
> `ownvoicereader paper.pdf` (opens the browser) or
> `ownvoicereader paper.pdf --no-browser` (headless). You lose only the native
> window — the voice, OCR, and vision are identical. See the README's
> *Get the native app (M6)*.

> **First launch on macOS — allow it in System Settings (no terminal).** The `.dmg` is
> a community release (**not code-signed / notarized by a known Apple developer**), so
> *Gatekeeper* blocks the **first** launch — *expected*, not a defect. Drag
> `OwnVoiceReader.app` into *Applications* and double-click it; when it's blocked, go
> to **System Settings → Privacy & Security** and click **"Open Anyway"** for
> *OwnVoiceReader*, then launch again — the path for *"…cannot be opened… Apple cannot
> check it"* (**since `v0.2.1` the `.app` is ad-hoc signed, so this is the common
> case**).
>
> **Fallback — Terminal, one line** (if *no* "Open Anyway" button shows, e.g. you get
> *"is damaged… move it to the Trash"* — that variant has **no** GUI option), after the
> app is in *Applications*:
>
> ```bash
> xattr -cr /Applications/OwnVoiceReader.app
> ```
>
> Works for **both** variants; `xattr -cr` is the reliable floor on any macOS version.

---

## 3. Run it

```bash
# Landing page + drag-drop upload (the primary flow)
ownvoicereader

# Open a specific PDF directly (convenience / headless)
ownvoicereader path/to/paper.pdf

# No browser (headless / CI); reads the paper to completion
ownvoicereader path/to/paper.pdf --auto --no-browser

# Headless with the system audio device instead of the browser
ownvoicereader path/to/paper.pdf --auto --no-browser --playback system
```

A banner prints the local URL, e.g. `serving: http://127.0.0.1:6767/`. The browser
opens automatically; press **Ctrl-C** to stop. The server binds `127.0.0.1` (never
your LAN) on a **fixed default port `6767`**, falling back to a free port if that
one is busy.

| Flag | Effect |
|---|---|
| `--host` | bind host (default `127.0.0.1`) |
| `--port N` | bind port (default `6767`; `0` = a random free port) |
| `--no-browser` | do not open a browser (headless / CI) |
| `--auto` | headless start-to-finish read |
| `--playback browser\|system\|null` | where audio plays (default `browser`) |
| `--llm <model>` | vision/LLM model on local Ollama (default `lfm3-vl:2b`) |
| `--voice <id>` | TTS voice id |
| `--local-only` | forbid any cloud egress (**the default**) |
| `-v` / `-vv` | more logging |

### The UI-upload flow

1. Run `ownvoicereader` (no arguments).
2. The browser opens to a drop zone.
3. **Drag a PDF onto the page** (or click *Open a PDF…*).
4. The PDF uploads to the local server and renders instantly.
5. Use page navigation / zoom in the control bar.

> The PDF is stored in a temporary directory for the session and deleted when the
> server stops. No copy is kept on disk beyond the run.

---

## 4. Voice (Piper) — ships in core

TTS is **Piper**, a local neural TTS engine (**no cloud, no API key**). Because a
paper reader *is* a voice tool, `piper-tts` ships in the **core** install — the
`pip install -e .` above already gave you the `piper` binary. Only the **voice
model** (~63 MB, `en_US-lessac-medium`) is fetched on first use, into
`~/.cache/ownvoicereader/voices/`.

```bash
# the `piper` binary already comes with the core install — nothing to install here
# first run downloads en_US-lessac-medium automatically …
# …or fetch a voice yourself (a handy fallback for offline / locked-down setups):
curl -L -o ~/.cache/ownvoicereader/voices/en_US-lessac-medium.onnx \
https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_US/lessac/medium/en_US-lessac-medium.onnx
```

Point the app at a different Piper binary or voice dir with
`OWNVOICEREADER_PIPER_BIN` / `OWNVOICEREADER_VOICE_DIR`. If **no** Piper binary or
voice is present, the app still runs — it reports the voice as *unavailable* in the
UI and skips TTS (headless `--auto` reads with a `null` player and produces no
sound).

> **Headless system audio.** The `--playback system` path uses **`aplay`** (ALSA)
> on Linux (`ffplay` if present); a missing audio device is handled gracefully.

> **A second engine — Qwen3-TTS.** Piper is the light default; a heavier,
> natural-sounding engine with natural-language *style* control (**Qwen3-TTS**)
> is an optional extra. In the **packaged binary** it is an in-app add-on
> (v0.4.0): the landing screen offers **"Install Qwen3-TTS…"** before a paper
> loads, and the engine option appears in the viewer's **TTS engine** dropdown
> (the ⚠ marks it) only once the add-on is installed. On a pip install, the
> dropdown lists it as soon as `pip install 'ownvoicereader[qwen]'` lands.
> See [§5.3](#53-qwen--qwen3-tts-natural-voices--style-instructions-m8).

---

## 5. Optional extras

Each extra is **independent** and **graceful**: without it the reader still runs,
it just uses the base path (caption + context) instead of the enhanced one.

### 5.1 `[vision]` — figure/table explanations (the LLM describes them)

The vision LLM **enhances** each figure/table explanation with a short spoken
description of **what a figure shows** and **what a table's data means**, computed
in the background at load. It is **optional and non-essential**: with no vision
model the reader simply speaks the **caption + context** summary instead — one code
path, no crash, no stall. When a model *is* present it talks to a **local Ollama**
server via the `ollama` library; nothing leaves the machine.

```bash
pip install -e ".[vision]"        # 1. add the `ollama` library (core stays light)
ollama pull lfm3-vl:2b           # 2. the default vision model (small, ~1.5 GB)
# 3. Ollama's server must be running. Point the app at a non-default host with:
#      export OLLAMA_HOST=http://127.0.0.1:11434   # (the default) — or another server
# pick a different model:
#      ownvoicereader paper.pdf --llm llama3.2-vision
#      export OWNVOICEREADER_LLM_MODEL=llama3.2-vision
```

- **System requirement:** a running **Ollama** server (install from
  ollama.com; run `ollama serve`). The default model is **`lfm3-vl:2b`**.
- **Where to point it:** `--llm` / `OWNVOICEREADER_LLM_MODEL` for the *model*,
  `OLLAMA_HOST` for the *server*. In the viewer you can also set a **different
  Ollama host** with the **⟳ Refresh models** button and **save** it (M4).
- **The status badge** (next to the Piper voice badge) tells you the vision state:
  a **green** chip naming the model in use (`vision: lfm3-vl:2b`) when Ollama is
  reachable, or a **red** `vision: … · off` chip when it is not — your cue that you
  still need to start Ollama and/or pull the model. The badge distinguishes
  "*extra not installed*" (`pip install .[vision]`) from "*installed but the
  server is down*".

### 5.2 `[ocr]` — read scanned / image-only PDFs

A page with **no text layer** (a scanned or "print-as-image" PDF) is read with a
local OCR engine so it reads the **same** as a typed one. The default is
**RapidOCR** (`rapidocr`, fully local — its models ship with the package, **no
download**); **Tesseract** is the alt. Without the extra, a scanned page is simply
left unread and the typed pages still read — one code path, no crash. A typed-only
PDF pays nothing (the engine is built only when a page needs it).

```bash
pip install -e ".[ocr]"          # 1. add RapidOCR (+ the pytesseract alt)
# a scanned PDF is read automatically — no flag, no config:
ownvoicereader path/to/scanned.pdf            # open it in the viewer
ownvoicereader path/to/scanned.pdf --auto     # headless read of a scan
# pick the alt engine / resolution from the OS environment (A6: never persisted):
#   export OWNVOICEREADER_OCR_ENGINE=tesseract
#   export OWNVOICEREADER_OCR_DPI=300
```

- **`rapidocr` (default):** pure-Python, its models ship in the pip package —
  **no system binary, no download.**
- **`tesseract` (alt):** drives the **system `tesseract` binary**, which you must
  install yourself (`apt install tesseract-ocr`, `brew install tesseract`, etc.).
  Enable it with `OWNVOICEREADER_OCR_ENGINE=tesseract`.
- Resolution for rasterized pages: `OWNVOICEREADER_OCR_DPI` (default `300`).

### 5.3 `[qwen]` — Qwen3-TTS: natural voices + style instructions (M8)

A **second TTS engine** — **Qwen3-TTS** — with natural-sounding voices and
natural-language *style* control ("speak in a calm and clear academic tone").
It is **opt-in and heavier** than Piper: pick it in the viewer's **TTS engine**
dropdown (the ⚠ marks it), or with `--tts-engine qwen3-tts` /
`OWNVOICEREADER_TTS_ENGINE=qwen3-tts`. The model weights download **on first
use** (a one-time fetch from Hugging Face, like `pip install`); after that,
synthesis is fully local.

```bash
pip install -e ".[qwen]"           # 1. the qwen-tts library (the ML stack)
```

- **CUDA first** (a GPU makes it fast): the PyPI stack ships CUDA builds — on a
  GPU machine they just work. If your env already pins a **CPU-only** torch,
  align it to the CUDA builds:

  ```bash
  pip install "torch==2.14.1+cu130" "torchaudio==2.11.0+cu130" \
      --index-url https://download.pytorch.org/whl/cu130
  ```

- **CPU fallback** (no GPU): the same command with the `+cpu` builds keeps a
  CPU-only machine light:

  ```bash
  pip install "torch==2.14.1+cpu" "torchaudio==2.11.0+cpu" \
      --index-url https://download.pytorch.org/whl/cpu
  ```

- **flash-attn** (optional, GPU): lowers GPU memory use — the engine uses it
  **automatically when present** (`pip install flash-attn --no-build-isolation`;
  building it from source needs the CUDA toolkit).
- The **speaker** is required — the viewer's dropdown lists the 9 timbres as
  "Speaker (Native language)"; the **style instruction** is a text box defaulting
  to "speak in a calm and clear academic tone" (more ideas: the
  [Qwen3-TTS repo](https://github.com/QwenLM/Qwen3-TTS)). Only the **1.7B**
  model uses the instruction; the **0.6B** model is smaller/faster without it.
- If the ML stack can't load (a mismatched torch/torchaudio), the engine
  **degrades gracefully** — a notice per cue, never a crash; the install notes
  above are the fix.

**The packaged binary (v0.4.0) — an in-app add-on, not a bundle.** The release
binary cannot carry the stack: ~5 GB unpacked would blow past GitHub's
**2 GiB per-release-asset limit**. So the app **downloads it at runtime,
once, for your machine**: before a paper loads, the landing screen offers
**"Install Qwen3-TTS…"** — it probes the machine (an NVIDIA GPU with a
CUDA-13-capable driver — ≥ 580.65, Turing+ — gets the **CUDA** build;
everything else the **CPU** build; Apple Silicon the **MPS** build), fetches
the wheels from a committed, checksum-verified lockfile
(`packaging/qwen-lockfiles/`, generated by
`packaging/generate_qwen_lockfiles.py`), and extracts them into a per-platform
user data dir — **Linux** `~/.local/share/OwnVoiceReader/qwen`, **macOS**
`~/Library/Application Support/OwnVoiceReader/qwen`, **Windows**
`%LOCALAPPDATA%\OwnVoiceReader\qwen` — each holding `lib/` (the stack, put on
`sys.path`) and `INSTALL.json` (the install marker). Once installed, the option
**never shows again** and **Qwen3-TTS** appears in the settings' **TTS
engine** dropdown; the settings carry a *remove* link. The voice **model**
(~4.5 GB) stays a separate first-use download from Hugging Face — never part
of the add-on. Override the add-on dir with `OWNVOICEREADER_QWEN_DIR`.

### 5.4 `[server]`, `[test]`, `[all]`

- **`[server]`** lists the web-server stack (`fastapi`, `uvicorn[standard]`,
  `jinja2`, `websockets`, `python-multipart`) — these are **already in core**, so
  you rarely need it on its own. It is what the CLI names if it can't import the
  server: `pip install 'ownvoicereader[server]'`.
- **`[test]`** adds `pytest`; install it to run the suite (see *Testing*).
- **`[all]`** is `server` + `ocr` + `vision` + `qwen` — "just give me everything".

---

## 6. Configuration

Settings layer, **highest precedence last**:

```
defaults  →  ~/.ownvoicereader/config.yaml  →  OWNVOICEREADER_* env  →  CLI flags
```

- The **config file** holds your **durable** choices — `host`, `port`,
  `open_browser`, `local_only`, `playback`, `director`, `llm_provider`,
  `llm_model`, `ollama_host`, `voice`, `tts_engine`, `qwen_model`,
  `qwen_speaker`, `qwen_instruct` — written by the viewer's
  **💾 Save** button and read on launch. The per-run `pdf_path` argument is
  **never** saved.
- A host *endpoint* (`ollama_host`, the local Ollama server) is **not** a secret,
  so it **is** saved; **no credential is ever written to disk** (A6).
- The file is **optional and best-effort**: a missing or malformed `config.yaml` is
  ignored (the reader degrades to the lower layer, it never crashes). Point it
  elsewhere with `OWNVOICEREADER_CONFIG=path/to/config.yaml`.

```yaml
# OwnVoiceReader settings — written by the viewer's 'Save' button.
llm_model: lfm3-vl:2b
ollama_host: http://10.0.0.5:11434
voice: en_US-lessac
local_only: true
```

Environment variables (prefix `OWNVOICEREADER_`):

| Variable | Default | Meaning |
|---|---|---|
| `OWNVOICEREADER_HOST` | `127.0.0.1` | bind host |
| `OWNVOICEREADER_PORT` | `6767` | bind port (`0` = a random free port) |
| `OWNVOICEREADER_PLAYBACK` | `browser` | `browser` (HTML5) / `system` (aplay) / `null` |
| `OWNVOICEREADER_LOCAL_ONLY` | `true` | forbid cloud egress |
| `OWNVOICEREADER_LLM_MODEL` | `lfm3-vl:2b` | vision/LLM model on local Ollama |
| `OWNVOICEREADER_OLLAMA_HOST` | `http://localhost:11434` | the Ollama server the vision LLM uses (the **saved** host, overridable by env, settable live) |
| `OLLAMA_HOST` | `http://localhost:11434` | the `ollama` library's own var, used as the fallback when no host is saved |
| `OWNVOICEREADER_VOICE` | `en_US-lessac-medium` | Piper voice id |
| `OWNVOICEREADER_VOICE_DIR` | `~/.cache/ownvoicereader/voices` | Piper voice dir |
| `OWNVOICEREADER_PIPER_BIN` | auto (`piper`) | override the Piper binary path |
| `OWNVOICEREADER_ESPEAK_BIN` | auto | override the espeak-ng binary path |
| `OWNVOICEREADER_OCR_ENGINE` | `rapidocr` | OCR engine: `rapidocr` (default) / `tesseract` |
| `OWNVOICEREADER_OCR_DPI` | `300` | rasterization resolution for OCR'd pages |
| `OWNVOICEREADER_CONFIG` | `~/.ownvoicereader/config.yaml` | the saved-settings file |

---

## 7. Testing

```bash
pip install -e ".[test]"
pytest            # hermetic: generates its own PDF fixtures; skips heavy extras cleanly
```

The suite is hermetic — it generates its own PDF fixtures and **skips** tests that
need an optional extra (OCR, a live Ollama vision model, a real Piper binary) when
that extra or sample is absent, so a bare `pytest` always runs green.

---

## 8. Common problems

| Symptom | Fix |
|---|---|
| `pip install` stalls or fails | Your pip points at an unreachable extra index. Use `PIP_CONFIG_FILE="$PWD/.pip-ownvoicereader.conf"` (see §2.1). |
| `ownvoicereader: command not found` | The env isn't activated, or the install didn't finish. `conda activate ownvoicereader`, then `pip install -e .` again. |
| `could not start its server` / "Install the server extras" | `pip install -e ".[server]"`. |
| Voice *unavailable* in the UI | No Piper voice is present. Let the first run download it, or pre-fetch it (see §4). |
| `vision: … · off` (red badge) | Start Ollama (`ollama serve`) and/or `ollama pull lfm3-vl:2b`; the base caption+context read still works. |
| Scanned page reads nothing | Install `[ocr]` (`pip install -e ".[ocr]"`); a scanned page is left unread without it. |
| Headless `--playback system` is silent | No `aplay`/ALSA device on this machine; audio degrades gracefully (nothing crashes). |
| Port `6767` is busy | The server auto-falls-back to a free port; pin another with `--port N` (or `--port 0` for a random one). |
| `espeak-ng` wanted instead of Piper | Set `OWNVOICEREADER_ESPEAK_BIN` to a working espeak-ng binary; the engine auto-selects it if a binary ever appears. |

### Reporting a reading-order or section bug

If a paper reads **out of order** (a 2-column page whose columns come out
interleaved after a wide table), or a **section is missed / over-reported**
("Abstract" / "References" headings that are really table cells or body
sentences), tell us — there is no `--dump-order` flag (the fix is
heuristics-only), so the **`-vv` log** is what pins down the regression:

```bash
ownvoicereader path/to/paper.pdf -vv 2> reading.log   # headless
# or start the server with `ownvoicereader --vv` and upload the PDF in the UI
```

Then open an issue at
<https://github.com/paulorvdc/OwnVoiceReader/issues> with the PDF (or a
transcript of the offending passage — the page + printed page number + the
surrounding lines), the version (`ownvoicereader --version`), your OS, and the
`-vv` log (or the relevant slice of it). The log shows the columns the gutter
detector found and the sections it opened, which is what tells us *why* it went
wrong. The full write-up is in [`../README.md` → "Reporting a
reading-order or section bug"](../README.md#reporting-a-reading-order-or-section-bug).

---

## 9. What's local, what's not

- **Local-only by default.** The server binds `127.0.0.1` (never your LAN) and
  `--local-only` is the default (and the only mode) — there is **no** cloud option
  to opt into.
- **No cloud egress, ever.** The app pings **no proprietary cloud provider**; the
  whole configuration surface (the env allow-list + the settings the "Save" button
  writes) must stay clear of every proprietary provider — guarded by
  `tests/test_config.py::test_no_credentials_are_ever_persisted`.
- **One-time model downloads, nothing else.** The Piper voice (~63 MB, bundled
  since M6) and — if you opt into the `[qwen]` extra — the Qwen3-TTS weights are
  fetched **once** from their package/weight hosts (the same kind of fetch as
  `pip install`); after that, reading is fully local. No cloud *API* is ever
  called for TTS or vision.

---

## Next

This page is the install guide; the full architecture, milestone plan, and locked
design decisions (A1–A13) live in [`../BUILD_PLAN.md`](../BUILD_PLAN.md), and the
project overview in [`../README.md`](../README.md). When this project grows a
ReadTheDocs site, this file is intended to be the **`quickstart`** page.
