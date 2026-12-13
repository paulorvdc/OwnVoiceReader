# OwnVoiceReader

> **your model, your voice, your machine.**

OwnVoiceReader is a lightweight **local web app** that renders an academic PDF,
lets you read the **whole paper** (jumping between its **sections**) aloud in a
chosen **voice**, and uses
**your LLM** (the local Ollama server you run) to explain
figures and tables **at the right moment**. Text and scanned (OCR) PDFs are
handled interchangeably.

You **upload the PDF in the UI** (drag-drop or file picker). The CLI can also
open a PDF directly — that path exists for headless / CI use
(`--auto --no-browser`).

---

![OwnVoiceReader — "your model, your voice, your machine"](ownvoicereader/viewer/imgs/ownvoicereader-banner-dark.svg)

---

### Current UI with the dark high contrast theme:
![OwnVoiceReader — User Interface reading a paper and explaining a Figure](docs/imgs/OwnVoiceReader-dark-UI.png)

---

## Status

**OwnVoiceReader is at `v0.4.1` — the initial build plan (M0–M6) is complete,
with M7 + M8 and the Qwen3-TTS in-app add-on on top**
(shipped in **`v0.2.0`**); **`v0.2.1`** hardened the **macOS** install and
**`v0.2.2`** hardens the **desktop install in general** — how the native window
behaves when it can't open, on every OS. Every milestone in
[`BUILD_PLAN.md`](BUILD_PLAN.md) is done and listenable. **`v0.2.0`** shipped the
two features that finish the plan — **M5**, the high-contrast, low-vision-first
**UI revamp**, and **M6**, the cross-platform **native desktop binaries** — a
single, self-contained, **offline** installer per OS that opens the viewer in its
**own native window** while keeping the web app. **`v0.2.1`** hardened the macOS
install: the `.dmg`'s `.app` is now **ad-hoc code-signed** in CI, so a first launch
offers the no-terminal **System Settings → "Open Anyway"** path instead of the
terminal-only *"is damaged"* case. **`v0.2.2`** makes that window fail *safely* on
every platform: when a native window can't open, the app now opens the UI in the
browser **and hands the running server to a *visible* terminal** (so you can watch
it and stop it with Ctrl-C) instead of the old silent, unstoppable `thread.join()`
hang; it fixes the **Windows post-install crash** (a console-less launch has no
`stdout`/`stderr`, which crashed uvicorn's logging before the window could open — a
log file now stands in); it **restores the Linux AppImage**, which had been
silently dropping out of releases; and it makes the **Linux `.deb` declare its
Qt/Chromium runtime deps** (`libEGL`, `libnss3`, …, resolved per build-distro so it
installs on both Ubuntu 22.04 and 24.04), so the window opens on a stock machine
instead of *"No Qt bindings could be found"*. **`v0.2.3`** closes the three gaps that
left `v0.2.2`'s fixes only half-landed: the **Linux AppImage** now actually builds (a
working-directory bug had it silently drop out of even `v0.2.2`'s release, despite being
"restored"); the **Linux `.deb`** now declares the *complete* Qt/Chromium runtime
(derived from the bundled binaries at build time — ~120 libs incl. `libepoxy0`,
`libxcb-*`, `libgtk-3-0`, the ones behind *"No Qt bindings"*); and a **menu-launched**
window failure now writes its diagnostics and the browser/terminal handoff to a per-user
**log file** (on a Linux menu launch `stdout` is `/dev/null`, not `None`, so `v0.2.2`'s
fix was invisible there — the "no fallback I can see" report). **`v0.2.4`** repairs the
Linux artifacts `v0.2.3` shipped: GitHub's `ubuntu-latest` runner silently rolled
`24.04 → 26.04` (glibc `2.39 → 2.43`) between releases, so every artifact CI cut since was
built on a glibc-`2.43` host and broke on a Pop!_OS **24.04** install target — the window
wouldn't open (the bundled `libglib` needs a `GLIBC_2.43` the `2.39` target lacks, so
*"No Qt bindings"*) and the `.deb` wouldn't install (its `Depends` named `libglycin-2-0`, a
`26.04`-only package, so *"no installation candidate"*). It now **pins the build host to
`ubuntu-24.04`** (matching the `2.39` target) and adds **two guards** so a future runner roll
fails the build loudly instead of shipping broken artifacts: a **glibc canary**
(`diagnose_build.py` fails if any bundled lib needs `GLIBC > 2.39` — the *"window won't open"*
guard) and a **frozen, installability-gated `.deb` `Depends`** (`make_deb.sh` reads a
hand-verified package list and fails if any name is unresolvable on the build host — the
*"won't install"* guard). **Every feature from `v0.1.0` still
works** (voice-first reading, OCR, optional vision, live config); M5 + M6 are *new*
capabilities layered on top, which is why the plan-completing release was the
**minor** bump (`0.2.0`) and these are **patch** bumps on top of it. **`v0.2.5`** fixes
the two install-time defects `v0.2.4`'s artifacts still had. On **Windows** the reader
**zipped through the paper with no audible voice**: a frozen GUI-subsystem `.exe` (the
`OV_CONSOLE=0` release build) does not flush its stdout through a pipe, so Piper's
`--output-raw` handed the app **0 bytes per cue** — a 0-length WAV (`dur=Infinity`) the
`<audio>` element ended instantly, advancing the cue without sound; the *synthesis* was
fine (3.5 s of audio on the box), it was the *delivery* that broke. It now writes Piper's
WAV to a **temp file** (`--output-dir`) and reads it back — the one path delivered on every
OS — and a **model-free unit guard** plus a **`diagnose_tts.py`** probe (now run in CI on
every OS) close the blind spot that let the bug ship: `smoke_tts.py` had tested the
`--output-dir` path the *app* no longer used, so CI stayed green while Windows was broken.
On **Linux** the `.deb` installed and opened the window but **never appeared in the
application menu**: its `.desktop` had `GenericName:` (a colon) instead of `GenericName=`,
which made the entry invalid, so `Gio.DesktopAppInfo` returned `NULL` and gnome-shell
skipped it; the trailing `;` on `Categories`/`MimeType` is dropped and `postinst`/`postrm`
refresh the desktop-entry + icon caches so the entry and icon register **on the very
install that ships them**. **`v0.3.0`** hardens the **reading order and the section
structure** — the two things that decide *what the narration hears and in what order*
— a key-aspect change but **no feature is broken or removed**, so it is a **minor**
bump on the `0.2.x` line rather than a major. **Reading order:** a **full-width element
(a wide table or figure) no longer collapses a 2-column page to a single column** — it
is now read as a **single spanning lane** (its rows in reading order) and the body
around it keeps its **left-column-then-right-column** order, so the body below a wide
table (e.g. Springer's *Table 7*) is no longer read with the two columns *interleaved*;
the slow table detection runs **once** (the figure/table blocks and their bboxes come
from a single pass) and a genuinely single-column paper is never dragged into false
columns. **Sections:** the false **"abstract" / "references"** section breaks are gone —
a table cell like *"Abstract of not all papers…"* or a body sentence like
*"references citation contexts…"* no longer opens a section, because a landmark is
recognized by its **heading shape** (the keyword must *open* the block — start, then a
separator, then a Capital or the end, not a lowercase continuation) plus **position**
(abstract in the front matter, references in the back matter) plus a **singleton** rule,
so each paper gets its **one real Abstract and one real References** instead of a dozen
echoes; the check is **font-cue-free**, so it holds on OCR'd scans. **Reporting:** a new
*"Reporting a reading-order or section bug"* section (here and in the quickstart) — there
is deliberately **no `--dump-order` flag** (the fix is heuristics-only), so a **`-vv`
log** plus the issue tracker is how a regression is reported. **`v0.3.1`**
continues hardening the **reading order and section detection** that `v0.3.0`
started — the same *what the narration hears, and in what order* axis, **no
feature broken or removed**, so it is a **patch** on the `0.3.x` line. Two
templates still **collapsed their body into a single "abstract" section** — the
**ACL 2-column** layout (where the section *number* sits on its own baseline
beside the title, "1" next to "Introduction", the body below) and **SBC**
(whose headings use a dot, "1. Introduction") — so the heading glued onto its
body, the short-heading cap failed, and skip/rollback could only move *abstract
→ acknowledgments → references*. **Reading order** now **un-glues a heading from
its body**: a lone section number / label is **fused with the title on its own
baseline** ("1" + "Introduction" → "1 Introduction") and the merge loop
**flushes at a numbered heading** so it never glues onto the paragraph below
(a wrapped heading's short lowercase continuation line stays with it; keyword
openers like "Abstract." / "References" stay on the existing marker split).
**Sections** gain a **generalized numbered regex** (a space *or* a dot after the
number → both "1 Introduction" and "1. Introduction" open sections), a
**two-tier prominence** floor (a *numbered* heading is accepted a hair above the
body font, while an *un-numbered* one still needs the 1.12× jump, so body-font
list items stay out), and three **label guards** — a heading label must contain
a letter (a decorative "123" is not a heading), carry no URL (a "3
http://dblp.org/…" footnote is not), and start with a number ≤ 30 (a "2024. …"
reference year is not). A **region guard** keeps the back matter clean: after
**References**, an *un-numbered* section must stand out by **size**, not merely
bold, so a bold body-font reference-entry fragment no longer masquerades as a
section (a genuine size-prominent appendix is still kept). The result: the ACL
body now yields its **5 numbered sections** (was 1) and SBC its **5 dotted
sections** (was 1), so `next_section` / `prev_section` / `prev_section_skip`
navigate the body on both templates; **ACM, 1-column Springer, and IEEE are
unchanged and green**. The only residuals are deferred and documented in
`BUILD_PLAN.md` (M1.6b): 2-column Springer still exposes its numbered **list
items** (structurally identical to its real nested subsections "2.4.1 / 2.4.2 /
2.4.3" — a tight, validated follow-up), and IEEE's **roman-numeral** headings
are out of scope.

**`v0.4.0` — M7 + M8, and the Qwen3-TTS in-app add-on:** **M7** makes the
vision explanations *full* (as many cues as a figure/table needs), adds the
settings-bar **re-generate** button with its live status, and lets the
settings **collapse anytime**. **M8** adds **Qwen3-TTS** — a second, heavier,
natural-voice TTS engine with natural-language *style instructions* (the
`[qwen]` extra; the reader-style presets are gone, Piper keeps its fixed
default reading). **This release** then makes Qwen3-TTS available in the
**packaged binary without bundling it**: the ~5 GB ML stack would blow past
GitHub's 2 GiB per-asset release limit, so the app **downloads it once at
runtime, for the machine it runs on** — an **"Install Qwen3-TTS…"** card on
the landing (offered before a paper loads; **never shown again once
installed**), a machine probe (NVIDIA GPU + a CUDA-13-capable driver → CUDA;
else CPU; Apple Silicon → **MPS**), and checksum-verified wheels from
committed lockfiles (`packaging/qwen-lockfiles/`). The voice **model** stays
a separate first-use download. 356 tests pass; the installer was live-verified
end-to-end on a CUDA box (107 wheels / 3.3 GB in 53 s; `torch` + `qwen_tts`
imported from the extracted dir; `cuda:0` + bfloat16).

**`v0.4.1` — the landing fix for the add-on:** a fresh launch was purely REST
(the WS only connected once a paper loaded), so the **"Install Qwen3-TTS…"**
card never appeared on the landing screen — the landing now connects the
transport at boot (with the reader-specific status side-effects
landing-guarded), and the card gates from the `hello` frame.
What works today:

- ✅ `ownvoicereader` starts a local server (127.0.0.1, fixed default port
  **6767**) and opens your browser to a clean viewer.
- ✅ **Upload a PDF in the UI** — drag-drop onto the landing page or use the
  "Open a PDF…" button. The PDF is served back to the browser over HTTP.
- ✅ **PDF.js** renders the document (page navigation, zoom, fit-width, keyboard).
- ✅ **Reads the paper aloud** in a local voice (Piper), reading the
  **2-column layout in the right order** (left column fully, then the right),
  with a follow-along highlight, a "now reading" bar, and a live transcript.
- ✅ **Voice controls** — play / pause / resume / **stop / skip / replay**
  (media-style), and live **voice** switching.
- ✅ **Headless read** — `ownvoicereader paper.pdf --auto --no-browser` speaks
  the whole paper to a system or null player (no browser needed).
- ✅ **Figures & tables + optional vision** (M2 + M2.5) — at each `Fig. 3` /
  `Table 2(b)`'s *first textual reference* the reader speaks a short
  explanation. With a local vision model (`lfm3-vl:2b`, the `[vision]` extra) it
  describes **what the figure shows** / **what the table's data means** — each
  figure and each table gets its *own* description (a same-kind, 2-D proximity
  link keeps a figure's pixels off a table). Because a single cue is too short to
  explain a figure or table, an explanation may **span several spoken cues** (its
  text is split into TTS-sized chunks, spoken in full even when the vision
  description lands late), and the reader **brackets it with spoken markers** —
  "Now, a closer look at this figure…" / "Back to the text." — so a listener who
  can't see the page knows when the reader diverts and when it returns. A
  **status badge** shows the state
  (green = model reachable, red = "set up Ollama"); **without a vision model the
  reader runs fully** and falls back to a clean **caption + context** summary
  (A2 base) — it never stops, never goes silent. Vision is computed in the
  background at load, so the read is never blocked. See *(Optional) Vision LLM*
  below.
- ✅ **Scanned papers via OCR** (M3) — a page with no text layer (a scanned or
  "print-as-image" PDF) is detected by its sparse text layer, rasterized, and
  read with a local OCR engine (**RapidOCR**, the `[ocr]` extra; Tesseract the
  alt), so a **scanned PDF reads the same as a typed one** — the OCR'd lines
  flow through the *exact same* reading pipeline (tagged `source=ocr`), no
  branching on origin. A typed-only PDF pays nothing of note: the engine is built
  cheaply (import-only, ~1 ms) but its **model is loaded only when a sparse page
  actually needs it**. **Without the `[ocr]` extra the reader still runs** and
  simply leaves a scanned page unread (graceful, never a crash).
- ✅ **Config file + live switching** (M4) — your **model / voice / local-only
  / Ollama host** choices live in a `~/.ownvoicereader/config.yaml` file that the
  viewer's **💾 Save** button writes, and that is read on launch. The settings
  **switch live** in the UI (a model picker, a voice picker, a local-only
  toggle, and a **⟳ Refresh models** button that re-points the vision LLM at a
  *different* Ollama host — each takes effect immediately via a WS frame and can be
  **saved** to the file with one click). Resolution layers, highest precedence last:
  **defaults → `config.yaml` → `OWNVOICEREADER_*` env → CLI flags** — so a saved
  choice applies on next launch, but an env var or a flag still wins. The file is
  optional: a missing or malformed one degrades to the lower layer, never a crash.
- ✅ JSON API (`/api/info`, `/api/load`, `/api/unload`, **`/api/save`**) + a PDF
  byte endpoint
  (`/pdf`, with HTTP range support for large files) + a `/ws` transport for
  events + audio.
- ✅ Server hygiene (A13): binds `127.0.0.1` only, a **fixed default port
  (6767)** that falls back to a free port if busy, local-only by
  default. Provider secrets are read from the OS environment **by name only**
  (never printed, never written to disk) — see *Security*.
- ✅ **Low-vision-first UI revamp** (M5): a high-contrast, **lyrics-style**
  follow-along reader — the cue being *heard* enlarged and centred with dimmed
  neighbours, a one-button **theme cycler** (light high-contrast *default* → dark
  high-contrast → **Dracula**), a responsive **settings side bar** (drag-drop,
  voice, the vision group, local-only + **💾 Save**), and the markdown of the
  table/figure being explained shown alongside.
- ✅ **Native desktop binaries** (M6 — the other headline feature of `v0.2.0`): a
  **single, self-contained, offline** package per OS (**AppImage** + a native
  **`.deb`** on Linux, a real **`.dmg`** on macOS, an **`.exe`** on Windows) that
  opens the viewer in its **own native window** while keeping the web app — one
  executable, no Python, no folder to handle. The macOS `.dmg` is **Apple Silicon
  only** (Intel Macs use the command-line version). **As of `v0.2.1`** the macOS
  `.app` is **ad-hoc code-signed**, so first launch offers the no-terminal *System
  Settings → "Open Anyway"* path (with `xattr -cr` as the fallback). See *Get the
  native app (M6)* below.

The **initial build plan (M0–M6) is complete** — nothing in it remains. The locked
design decisions (A1–A13) and ideas *beyond* the plan live in `BUILD_PLAN.md`.

> **Voice engine:** M1 uses **Piper** as the local voice
> (`en_US-lessac-medium`, 22050 Hz). espeak-ng was the plan's first choice but
> could not be provisioned on this machine (see `BUILD_PLAN.md` M1 note); the
> `TtsEngine` abstraction still auto-selects espeak-ng if a binary ever appears.
> Piper is the **only** cloud-free TTS in core — no cloud TTS is used.

---

## Get the native app (M6) — one click, no Python

A **cross-platform desktop binary** ships on the **GitHub Releases** page (built by
`.github/workflows/build.yml`, one per OS). Each is a **single, self-contained,
offline** package — no Python, no setup: the whole app (core + vision + ocr + the
windowed host + a bundled voice) is inside, and it re-runs *itself* for the Piper
TTS subprocess, so there is one executable, not a folder. The app opens the viewer
in **its own native window**; the browser is a *loud* last resort for the rare case
no window can open. Pick the row for your OS, download it from the release, and run
it:

| OS | Package | Install |
|---|---|---|
| **Linux** | `OwnVoiceReader-x86_64.AppImage` — run it anywhere, no install | `chmod +x …` then run / double-click |
| **Linux — Ubuntu/Debian** | `ownvoicereader_<ver>_amd64.deb` — the native one-click installer | double-click → *Ubuntu Software* / *GDebi* |
| **macOS — Apple Silicon** | `OwnVoiceReader-arm64.dmg` — a real `.app` | double-click → drag to *Applications* |
| **Windows** | `OwnVoiceReader-Setup-x86_64.exe` — the Inno Setup installer | double-click → wizard |

The **`.deb`** is the true one-click on **Ubuntu/Debian**: it installs the app and
adds a menu entry + a PDF association. The **AppImage** is the run-anywhere fallback
on other Linux distros — it needs **FUSE** (present on modern distros); if it won't
launch, mark it executable with `chmod +x OwnVoiceReader-x86_64.AppImage` or run it
with `APPIMAGE_EXTRACT_AND_RUN=1`. The **`.deb` filename carries the release version**
(read once from `pyproject.toml`, never hardcoded); the `.AppImage` / `.dmg` / `.exe`
names carry no version.

> ### 🎙 Qwen3-TTS — the in-app add-on (v0.4.0)
>
> The heavier **Qwen3-TTS** voice engine is *not* bundled in the binary — its ML
> stack (~5 GB unpacked) would blow past GitHub's **2 GiB per-release-asset
> limit**. Instead it is **downloaded from inside the app**: before a paper
> loads, the landing screen offers **"Install Qwen3-TTS…"**, which detects
> *your* machine and fetches the right stack once — the **CUDA** build when an
> NVIDIA GPU with a CUDA-13-capable driver (≥ 580.65, Turing+) is present, the
> **CPU** build otherwise (Apple Silicon: **MPS**). Once installed, the option
> **never shows again**, and **Qwen3-TTS** appears in the settings' **TTS
> engine** dropdown; the voice *model* (~4.5 GB) stays a separate first-use
> download. On a pip install, use `pip install 'ownvoicereader[qwen]'`
> instead — see [quickstart §5.3](docs/quickstart.md#53-qwen--qwen3-tts-natural-voices--style-instructions-m8).

> ### ⚠️ macOS is Apple Silicon (arm64) only
>
> The macOS `.dmg` is an **arm64** `.app`; it runs on **M-series** (Apple Silicon)
> Macs and will **not** run on an **Intel** Mac (the binary has no x86_64 slice).
>
> **Got an Intel Mac? Use the command-line version — it works on any architecture:**
>
> ```bash
> pip install "ownvoicereader[server,ocr,vision]"   # the app + the extras
> ownvoicereader path/to/paper.pdf                   # opens the viewer in your browser
> ownvoicereader path/to/paper.pdf --no-browser      # headless, no browser
> ```
>
> On an Intel Mac the viewer runs in your **browser** (the app's last-resort path);
> you lose only the *native window*. Everything else — the local Piper voice, OCR,
> optional vision, local-only — is identical.

> ### ⚠️ First launch on macOS — allow it in System Settings (no terminal)
>
> The macOS `.dmg` is a **community release — not code-signed or notarized by a
> known Apple developer** — so *Gatekeeper* **blocks the very first launch**. That's
> *expected*, not a defect: the app is fully local/offline. You allow it **once**; it
> then opens normally on every later launch.
>
> **Preferred — no terminal.** Drag `OwnVoiceReader.app` into *Applications* and
> double-click it; when it's blocked, open **System Settings → Privacy & Security**
> and click the **"Open Anyway"** button that appears for *OwnVoiceReader* near the
> bottom, then launch it again. This is the path for the
> *"…cannot be opened because Apple cannot check it for malicious software"* message —
> and **since `v0.2.1` the `.app` is ad-hoc code-signed, so this is the case most
> users hit.**
>
> **Fallback — Terminal, one line** (use this if *no* "Open Anyway" button shows, e.g.
> you get *"[App] is damaged and can't be opened. You should move it to the
> Trash."* — that variant offers **no** GUI option). Run it **after** the app is in
> *Applications*:
>
> ```bash
> xattr -cr /Applications/OwnVoiceReader.app
> ```
>
> `-c` clears *all* extended attributes (the `com.apple.quarantine` flag macOS stamps
> on anything downloaded) and `-r` applies it *recursively* across the whole `.app`;
> then open it. `xattr -cr` works for **both** error variants, so it's the reliable
> floor on any macOS version.

---

## Install

OwnVoiceReader runs in an isolated environment. A **conda env** is recommended
(so the heavy optional deps never touch your base environment). The console
command after install is `ownvoicereader`.

### 1. Create the environment

```bash
conda create -n ownvoicereader python=3.13 -y
conda activate ownvoicereader
```

> **pip index note:** if your pip is configured with an unreachable extra index
> (e.g. NVIDIA's `pypi.ngc.nvidia.com`), point pip at the public index for the
> install. A ready-made config ships in this repo:
>
> ```bash
> PIP_CONFIG_FILE="$PWD/.pip-ownvoicereader.conf" pip install -e ".[test]"
> ```

### 2. Install the package (core = M0)

```bash
pip install -e .
```

Core is **voice-first**: `pymupdf`, `fastapi`, `uvicorn`, `pydantic`,
`pydantic-settings`, `jinja2`, `websockets`, `python-multipart`, and **`piper-tts`**
(the local TTS engine — a paper reader is a voice tool, so it ships in core). The
heavy extras are gated so a bare install stays light: `[vision]` (the `ollama`
library → a local Ollama server, M2.5) and `[ocr]` (RapidOCR, M3).

### 3. (Optional) PDF.js

The vendored PDF.js build already ships in
`ownvoicereader/viewer/vendor/pdfjs/` (downloaded at setup), so the app works
**offline / local-only** with no network at runtime.

### 4. Voice — Piper ships in core (only the voice model downloads)

TTS is powered by **Piper**, a local neural TTS engine (no cloud, no API key).
Because a paper reader *is* a voice tool, **`piper-tts` ships in the core
install** — the `pip install -e .` above already gives you the `piper` binary.
Only the **voice model** (~63 MB) is fetched on first use, into
`~/.cache/ownvoicereader/voices/` (override with `OWNVOICEREADER_VOICE_DIR`):

```bash
# the `piper` binary already comes with the core install — nothing to install here
# first run downloads en_US-lessac-medium automatically …
# …or fetch a voice yourself (a handy fallback for offline / locked-down setups):
curl -L -o ~/.cache/ownvoicereader/voices/en_US-lessac-medium.onnx \
https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_US/lessac/medium/en_US-lessac-medium.onnx
```

Point the app at a different Piper binary or voice dir with
`OWNVOICEREADER_PIPER_BIN` / `OWNVOICEREADER_VOICE_DIR`. If no Piper binary or
voice is present, the app still runs — it just reports the voice as
*unavailable* in the UI and skips TTS (headless `--auto` will read with a
`null` player and produce no sound).

> Audio output for the **headless** path uses **`aplay`** (ALSA) when
> `--playback system`; a missing audio device is handled gracefully.

### 5. (Optional) Vision LLM — figure/table explanations (M2.5)

The vision LLM is **optional and non-essential** — it *enhances* each
figure/table explanation with a short spoken description of **what a figure shows**
and **what a table's data means**, computed in the background at load. The reader
**does not depend on it and never stops or goes silent without it**: when no vision
model is available it simply speaks the **caption + context** summary (the A2 base)
instead — one code path, no crash, no stall. This is the behavior that is coded:
the `NullLlmClient` makes every vision call return empty, the composer falls back
to the A2 base, and the vision work runs in a background *daemon* thread the
reading loop never waits on — so the read is **never silent and never blocked**.

When a vision model *is* present it talks to a **local Ollama** server via the
`ollama` library (the `[vision]` extra); nothing leaves the machine.

**Requirements to enable it** — every step is optional (skip all of them for a
text-only read):

```bash
pip install -e ".[vision]"        # 1. add the `ollama` library (core stays light)
ollama pull lfm3-vl:2b           # 2. the default vision model (small, ~1.5 GB)
# 3. Ollama's server must be running. Point the app at a non-default host with:
#      export OLLAMA_HOST=http://127.0.0.1:11434   # (the default) — or another server
# pick a different model with:  ownvoicereader paper.pdf --llm llama3.2-vision
#   (or export OWNVOICEREADER_LLM_MODEL=llama3.2-vision)
```

The model is chosen via `--llm` / `OWNVOICEREADER_LLM_MODEL` and the server via
`OLLAMA_HOST`; in the viewer you can also set a different Ollama host with the
**⟳ Refresh models** button and save it (M4). A host *endpoint* is a durable
setting the viewer persists to `config.yaml`; **API credentials are never
persisted** — they are read from the OS environment only (A6).

**The viewer shows a status badge** (next to the Piper voice badge) so you always
know the vision state: a **green** chip naming the model in use
(`vision: lfm3-vl:2b`) when Ollama is reachable, or a **red** `vision: … · off`
chip when it is not — the red one is your cue that you still need to start Ollama
and/or pull the model. The badge is **read-only** (it reflects the *configured*
model + host, `client.model` / `client.effective_host`; the *control* is the model
**picker** and the **⟳ Refresh models** button in the settings group — M4), and it
distinguishes "extra not installed" (`pip install ".[vision]"`) from
"installed but the server is down".

---

### (Optional) OCR — read scanned / image-only PDFs (M3)

A page with **no text layer** (a scanned or "print-as-image" PDF) is read with a
local OCR engine so it reads the **same** as a typed one. The default is
**RapidOCR** (`rapidocr`, fully-local — its models ship with the package, no
download); **Tesseract** is the alt. The reader **does not depend on it**: without
the extra a scanned page is simply left unread and the typed pages still read —
one code path, no crash. A typed-only PDF pays nothing (the engine is built only
when a page needs it):

```bash
pip install -e ".[ocr]"          # 1. add RapidOCR (+ pytesseract alt)
# a scanned PDF is read automatically — no flag, no config:
ownvoicereader path/to/scanned.pdf            # open it in the viewer
ownvoicereader path/to/scanned.pdf --auto     # headless read of a scan
# pick the alt engine / resolution from the OS environment (A6: never persisted):
#   export OWNVOICEREADER_OCR_ENGINE=tesseract
#   export OWNVOICEREADER_OCR_DPI=300
```

---

### (Optional) Qwen3-TTS — natural voices + style instructions (M8)

A **second TTS engine** — **Qwen3-TTS** — with natural-sounding voices and
natural-language *style* control ("speak in a calm and clear academic tone").
Piper stays the light default; Qwen3-TTS is **opt-in and heavier**, so you choose
it in the viewer's **TTS engine** dropdown (the ⚠ marks it) or with
`--tts-engine qwen3-tts` / `OWNVOICEREADER_TTS_ENGINE=qwen3-tts`. Its model
weights download **on first use** (a one-time fetch from Hugging Face, like
`pip install`); after that, synthesis is fully local:

```bash
pip install -e ".[qwen]"         # 1. add the qwen-tts library (the ML stack)
```

- **CUDA first** (a GPU makes it fast): the PyPI stack ships CUDA builds. If your
  env already pins a **CPU-only** torch, align it to the CUDA builds:
  `pip install "torch==2.14.1+cu130" "torchaudio==2.11.0+cu130" --index-url https://download.pytorch.org/whl/cu130`
- **CPU fallback** (no GPU): `pip install "torch==2.14.1+cpu" "torchaudio==2.11.1+cpu" --index-url https://download.pytorch.org/whl/cpu`
- **flash-attn** (optional, GPU): the engine uses it **automatically when present**
  to lower GPU memory use (`pip install flash-attn --no-build-isolation`).
- The **speaker** is required — the dropdown lists the 9 timbres as "Speaker
  (Native language)"; the **style instruction** is a text box (default "speak in a
  calm and clear academic tone"; more ideas in the
  [Qwen3-TTS repo](https://github.com/QwenLM/Qwen3-TTS)). Only the **1.7B** model
  uses the instruction — the **0.6B** model is smaller/faster without it.
- If the ML stack can't load (a mismatched torch/torchaudio), the engine
  **degrades gracefully** — a notice per cue, never a crash.

---

### Config file — your settings, saved (M4)

Your **model / voice / local-only / Ollama host** choices are saved to
`~/.ownvoicereader/config.yaml` and read on launch. In the viewer's settings group
you can **switch them live** (a model picker, a voice picker, a local-only
toggle, and a **⟳ Refresh models** button that re-points the vision LLM at a
*different* Ollama host and re-probes its model list — each takes effect at once) and
then click **💾 Save** to write them to the file. On the next launch the saved
settings apply. The host field is free-text: type any `http://host:port` (e.g. a
remote machine on your LAN) and click **⟳ Refresh** to point the reader at it.

Resolution layers, **highest precedence last**:

```
defaults  →  ~/.ownvoicereader/config.yaml  →  OWNVOICEREADER_* env  →  CLI flags
```

So a saved choice wins over the built-in defaults, but an exported env var or a CLI
flag still wins over the file. The file is **optional and best-effort**: a missing
or malformed `config.yaml` is ignored (the reader degrades to the lower layer, it
never crashes). Point it elsewhere with `OWNVOICEREADER_CONFIG=path/to/config.yaml`.

The file holds only *durable settings* — `host`, `port`, `open_browser`,
`local_only`, `playback`, `director`, `llm_provider`, `llm_model`, `ollama_host`,
`voice`, `tts_engine`, `qwen_model`, `qwen_speaker`, `qwen_instruct`. The
per-run `pdf_path` argument is never
written, and **no secrets are ever persisted** (A6) — provider keys stay in the OS
environment. A host *endpoint* (`ollama_host`) is not a secret, so it is saved.
A sample:

```yaml
# OwnVoiceReader settings — written by the viewer's 'Save' button.
llm_model: lfm3-vl:2b
ollama_host: http://10.0.0.5:11434
voice: en_US-lessac
local_only: true
tts_engine: piper
qwen_speaker: Aiden
qwen_instruct: speak in a calm and clear academic tone
```

> **Scope note:** switching the *vision model* or the *Ollama host* is live for the
> **next** document load / re-read — the open document's figure/table descriptions are
> computed in the background, so the new model/host fully takes effect when you load a
> new paper. The **⟳ Refresh models** button re-probes the (possibly new) host *now*,
> repopulating the model picker + badge without a page reload. Voice switches
> instantly mid-read.

---

## Run

```bash
# Landing page + drag-drop upload (the primary flow)
ownvoicereader

# Open a specific PDF directly (convenience / headless)
ownvoicereader path/to/paper.pdf

# No browser (headless / CI); reads the paper to completion
ownvoicereader path/to/paper.pdf --auto --no-browser

# Headless with the system audio device instead of the browser
ownvoicereader path/to/paper.pdf --auto --no-browser --playback system

# Pin a specific port (default is 6767); 0 = a random free port
ownvoicereader --port 8000
ownvoicereader --port 0
```

A banner prints the local URL, e.g. `serving: http://127.0.0.1:6767/`. The
browser opens automatically; press **Ctrl-C** to stop.

### The UI-upload flow (M0)

1. Run `ownvoicereader` (no arguments).
2. The browser opens to a drop zone.
3. **Drag a PDF onto the page** (or click *Open a PDF…*).
4. The PDF uploads to the local server and renders instantly.
5. Use page navigation / zoom in the control bar.

> The PDF is stored in a temporary directory for the session and deleted when
> the server stops. No copy is kept on disk beyond the run.

---

## How it works (M1)

```
ownvoicereader/            # the Python package
├─ ingest/
│  ├─ pdf_source.py        # open PDF → page count + metadata (M0)
│  ├─ text_extractor.py    # lines + bboxes; flag sparse/empty pages (M1)
│  └─ reading_order.py     # 2-col L→R, then down; merge → blocks (M1)
├─ model.py                # Block / ReadingDocument / Reference / ReadingEvent
├─ config.py               # defaults → env (OWNVOICEREADER_*) → CLI flags
├─ voice/
│  ├─ tts_engine.py        # Piper (local) + espeak-ng fallback, WAV wrap
│  └─ player.py            # system (aplay) / null / browser players
├─ reader/
│  └─ orchestrator.py      # cues; pause/resume/stop/skip/replay (M1)
├─ server/
│  ├─ app.py               # FastAPI app + server runner (127.0.0.1, port 6767)
│  ├─ api.py               # /api/info, /api/load, /api/unload (+ voice info)
│  └─ stream.py            # /ws transport: events + audio + controls (M1)
├─ viewer/
│  ├─ index.html           # landing + PDF.js + control bar + transcript
│  ├─ transport.js         # WS client + audio queue + highlight + controls
│  └─ vendor/pdfjs/        # vendored PDF.js (offline)
└─ cli.py                  # the `ownvoicereader` entry point
```

At load time the ingest layer turns the PDF into an ordered list of `Block`s
(2-column reading order, page numbers / running headers filtered out). The
reader turns those into short **cues** (~200 chars), and Piper synthesises each
cue into a 16-bit mono **WAV** streamed to the browser over one binary WS frame.
The browser pulls the next cue with a 1-cue lookahead, so **pause/stop are
instant** and the highlight + transcript follow along.

The **unified `Block`** shape (see `BUILD_PLAN.md` §4) is the contract that
lets text and OCR feed the *same* reader pipeline (M3: a scanned page is read
via OCR and merged in as `source=ocr` blocks, indistinguishable downstream):

```
Block(kind: Text|Figure|Table, source: text|ocr, text, image,
      page, bbox, caption, table_grid)
```

---

## Security

- **Local-only by default (A13).** The server binds `127.0.0.1` (never your LAN)
  on a **fixed default port (6767)** — easy to open and reason about — falling
  back to a free port if that one is already busy.
- **No cloud egress, ever (A6).** The app pings **no proprietary cloud provider** —
  the only LLM is the local **Ollama** server you run, and TTS is on-machine
  (**Piper** / espeak-ng). `--local-only` is the default (and the only mode): there
  is no cloud option to opt into, so there are **no API keys or tokens to handle**.
  The whole configuration surface — the env allow-list + the settings the "Save"
  button writes — must stay clear of every proprietary provider, guarded by
  `tests/test_config.py::test_no_credentials_are_ever_persisted`.
- **The only thing saved is local settings.** A host *endpoint* (`ollama_host`, the
  local Ollama server, via `OWNVOICEREADER_OLLAMA_HOST` / the saved config) is **not**
  a secret, so it *is* a durable setting the viewer saves. No credential is ever
  written to disk.

---

## Configuration

Config layers are **defaults → `~/.ownvoicereader/config.yaml` → environment →
CLI flags** (the YAML layer is the *saved* settings written by the viewer's
💾 Save button; M4). See *Config file* above.

Environment variables (prefix `OWNVOICEREADER_`):

| Variable | Default | Meaning |
|---|---|---|
| `OWNVOICEREADER_HOST` | `127.0.0.1` | bind host |
| `OWNVOICEREADER_PORT` | `6767` | bind port (`0` = a random free port) |
| `OWNVOICEREADER_PLAYBACK` | `browser` | `browser` (HTML5) / `system` (aplay) / `null` |
| `OWNVOICEREADER_LOCAL_ONLY` | `true` | forbid cloud egress |
| `OWNVOICEREADER_LLM_MODEL` | `lfm3-vl:2b` | vision/LLM model on local Ollama (M2.5); `--llm` overrides |
| `OWNVOICEREADER_OLLAMA_HOST` | `http://localhost:11434` | the Ollama server the vision LLM uses (M4); the **saved** host, overridable by env, settable live via the ⟳ Refresh button |
| `OLLAMA_HOST` | `http://localhost:11434` | the Ollama server — the `ollama` library's own var, used as the fallback when no host is saved |
| `OWNVOICEREADER_VOICE` | `en_US-lessac-medium` | Piper voice id |
| `OWNVOICEREADER_VOICE_DIR` | `~/.cache/ownvoicereader/voices` | Piper voice dir |
| `OWNVOICEREADER_PIPER_BIN` | auto (env `piper`) | override Piper binary path |
| `OWNVOICEREADER_ESPEAK_BIN` | auto | override espeak-ng binary path |
| `OWNVOICEREADER_OCR_ENGINE` | `rapidocr` | OCR engine: `rapidocr` (default) / `tesseract` (M3) |
| `OWNVOICEREADER_OCR_DPI` | `300` | rasterization resolution for OCR'd pages |
| `OWNVOICEREADER_CONFIG` | `~/.ownvoicereader/config.yaml` | the saved-settings file (M4); read on launch |

---

## Testing

```bash
pip install -e ".[test]"
pytest            # hermetic: generates its own PDF fixtures
```

M1 adds `tests/test_reading_order.py` (2-column ordering, gutter detection,
page-number / stray-line filtering, a generated 2-column PyMuPDF PDF) and
`tests/test_voice.py` (WAV wrapping; a Piper smoke test that
skips cleanly when no engine is present). M3 adds `tests/test_ocr.py` — the
"same shape" contract (OCR `Line`/`Block` tagged `source=ocr`), the pixel→PDF
geometry mapping, graceful degradation, and a **conditional parity test** that
reads the scanned CEUR sample with the real engine and checks it recovers the
typed twin's content (skipping itself when the `[ocr]` extra or sample is
absent). M4 adds `tests/test_config.py` (the layering: defaults →
`config.yaml` → env → CLI, type coercion, graceful missing/malformed files, the
path override, and a save→load round-trip) and `tests/test_m4.py` (the
orchestrator's live `set_model` / `set_voice` / `set_local_only`
setters, the `POST /api/save` writer, and the `/api/info` `settings` payload).
It also hardens the M4 surface: `tests/test_llm_client.py` pins the
`OllamaClient` model-list cache (empty before a probe, cached after, cached even
when the configured model is absent, and cleared by `refresh`); `tests/test_m4.py`
adds the orchestrator's robustness cases (`status` with no shared config)
and the WS edge branches (the `"model"` key alias,
the default-`True` `local_only`, and the `set_voice` `state` resync);
and `tests/test_server_api.py` covers the `_settings_payload` fallbacks
(model → `DEFAULT_MODEL`, engine → `piper`) and an empty-body `POST /api/save`.
The Ollama **host control** adds the `set_ollama_host` path end-to-end: `tests/test_llm_client.py`
(`build_llm_client` honors `config.ollama_host`, `OllamaClient.set_host` re-points and
invalidates the handle + caches, the null client is a no-op), `tests/test_m4.py`
(orchestrator `set_ollama_host` updates the shared client + config, and a WS
`set_ollama_host` → `vision` reply with the re-probed model list + host), and
`tests/test_config.py` / `tests/test_server_api.py` (the host persists via the layering
and via `POST /api/save`, and `/api/info` reports it). The **A6 guard**
(`tests/test_config.py::test_no_credentials_are_ever_persisted`) pins the local-only
hard rule: no proprietary cloud provider is referenced anywhere in the configuration
surface (the env allow-list + the persisted settings), no field is credential-shaped,
and a save with every provider env var exported leaks none — while the host *endpoint*
still is.

---

## Reporting a reading-order or section bug

OwnVoice reads a paper by (1) laying the text out in reading order
(columns → full-width tables/figures as *lanes* → body columns), then
(2) marking **sections** (abstract, keywords, references, …) for the
narration's structural cues. If a paper reads out of order, or a section is
missed / over-reported — for example, "Abstract" / "References" headings that
are really table cells or body sentences, or a 2-column page whose columns
come out *interleaved* after a wide table — that is exactly the kind of bug
we want to hear about.

There is no `--dump-order` flag by design: the fix for these bugs is
**heuristics-only** (geometry + heading shape, no VLM/OCR refinement), so the
only thing that pins down a regression is the log. To report one:

1. **Reproduce with verbose logging.** Run the paper with `-vv` and keep the
   log — it prints the detected reading order, the gutter/columns found per
   page, and the sections the detector opened:

   ```bash
   ownvoicereader path/to/paper.pdf -vv 2> reading.log   # headless
   # or, from the web UI, start the server with:
   ownvoicereader --vv 2> reading.log                     # then upload the PDF
   ```

2. **Say what you expected vs. what you got**, and point at the spot:
   - *Reading order* — "on page N (printed page M) the right column is read
     before the left" / "a table at the top made the body below come out
     column-by-column interleaved".
   - *Sections* — "a 'References' heading in the body was announced as a
     section" / "the real Abstract was not announced".

3. **Open an issue** at
   <https://github.com/paulorvdc/OwnVoiceReader/issues> with:
   - the PDF (or, if you can't share it, a short transcript of the offending
     passage — the page, the printed page number, and the surrounding lines);
   - the version (`ownvoicereader --version`) and OS;
   - the `-vv` log (or the relevant slice of it).

   The log + the page / printed-page location is all we need: it shows the
   columns the gutter detector found and the sections it opened, which is what
   tells us *why* the order or the section split went wrong.

---

## Roadmap

See `BUILD_PLAN.md` for the full milestone plan (M0–M6) and the locked design
decisions (A1–A13). The **initial build plan is complete**: every milestone M0–M6
is done — including **M5** (the high-contrast, low-vision-first UI revamp) and **M6**
(cross-platform packaging), both shipped in **`v0.2.0`** — so there is no milestone
left in the plan. The vision LLM (M2.5) is optional
throughout — the reader runs fully without it (see *(Optional) Vision LLM*).
