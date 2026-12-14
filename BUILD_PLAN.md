# OwnVoiceReader — Build Plan

> **Tagline:** *your model, your voice, your machine.*
> A lightweight **local web app** that renders an academic PDF, lets you read the
> **whole paper** (jumping between its **sections**),
> and reads it aloud in a chosen **voice + style** — using **your LLM** (local
> Ollama) to explain figures and tables at the **right moment**. Handles
> text **and** scanned (OCR) PDFs interchangeably.

This document is the **build-mode** plan. It uses **checkboxes** for task status
and **`📝 comment:`** lines for your input. **Do not start coding until Section 1
(decisions) is reviewed and checked off.**

---

## 0. How to use this file

- **Checkboxes:** `- [ ]` not started · `- [~]` in progress · `- [x]` done.
- **Comment lines:** every `> 📝 comment:` is a blank space for your notes,
  objections, or a decision. Grep `📝 comment` to find them all.
- **Decision lines** (Section 1) end in `- [ ] accept / - [ ] override`. Tick one.
- **Legend for milestones:** `M0` skeleton → `M6` packaging. v1 = M0–M5.
- **Single source of truth:** this file supersedes the earlier architecture
  sketch in `~/.opencode/plan/plan.md`.

> 📝 comment: _(overall notes / anything that changes the whole direction)_

---

## 1. Decisions — confirm before build

> Tick **accept** or **override** each. Override → write your value in the comment.

### 1.1 Locked earlier (re-confirm)
- [ x] **A1 TTS default** — offline-first **Piper**, cloud (OpenAI/ElevenLabs) opt-in
  - [ ] accept  - [ x] override → no cloud option for TTS
  > 📝 comment:
- [ x] **A2 No-vision fallback** — caption + context **text summary** (mandatory, not optional)
  - [ x] accept  - [ ] override →
  > 📝 comment:
- [x ] **A3 Table detector** — **PyMuPDF** `find_tables()` + vision fallback for unstructured tables
  - [ x] accept  - [ ] override →
  > 📝 comment:
- [x ] **A4 OCR engine** — **RapidOCR** default, Tesseract alt
  - [ x] accept  - [ ] override →
  > 📝 comment:
- [x ] **A5 Interface** — **local web app** (Python server + browser **PDF.js** viewer)
  - [ x] accept  - [ ] override →
  > 📝 comment:
- [ x] **A6 LLM client** — **`ollama` library** → local Ollama `/api/chat` (one interface; vision via M2.5, `lfm3-vl:2b`)
  - [ ] accept  - [ ] override →
  > 📝 comment: UI model picker to match machine; minimal installs; optional cloud API. Tokens from OS env, never stored (keeps secrets out of our hands).
- [ x] **A7 Explanation timing** — **first textual reference** default; `--director` opt-in (LLM places them)
  - [ x] accept  - [ ] override →
  > 📝 comment:
- [ x] **A8 Reader styles** — 4 presets (`academic-calm`, `quick-scan`, `narrative`, `lecture`) + user override
  - [ x] accept  - [ ] override →
  > 📝 comment:

### 1.2 New — need your call
- [ x] **A9 Audio playback location** — **in-browser HTML5 `<audio>`** default; `--playback system` for headless/OS audio
  - [ x] accept  - [ ] override →
  > 📝 comment: allow keyboard/headphone controls for forward/rollback, not just play/pause
- [ x] **A10 Section detection** — v1 = **font-size + numbering heuristics** (PyMuPDF font metadata + `§3.1` regex); LLM refine optional flag
  - [ x] accept  - [ ] override →
  > 📝 comment: fallback to llm
- [x ] **A11 Packaging** — v1 = `pip install ownvoicereader` console script (`ownvoicereader`); true cross-platform **binary** (PyInstaller/Briefcase) deferred to M6
  - [ x] accept  - [ ] override →
  > 📝 comment: pip install yes; make setup.py; I handle distribution later
- [ x] **A12 Headless/CI** — keep `ownvoicereader paper.pdf --auto --no-browser` (full auto-read to system audio, no UI)
  - [ x] accept  - [ ] override →
  > 📝 comment:
- [ x] **A13 Server security** — bind **`127.0.0.1`** only, **fixed default port 6767** (0 = random free port, falls back to free if busy), `--local-only` forbids any cloud egress
  - [ x] accept  - [ ] override →
  > 📝 comment:

### 1.3 Open (your call — answer or skip)
- [ x] **Dev OS / environment** — Linux now; cross-platform later? _(Linux assumed)_
  > 📝 comment: cross-platform wherever Python runs — Windows + Mac
- [ x] **Local LLM now?** — will you have **Ollama** running for dev, or cloud-only first?
  > 📝 comment: local only first
- [ x] **First sample paper** — which PDF do we validate reading-order on?
  > 📝 comment: test_pdfs/3799682.3840189.pdf
- [x ] **Language** — English-only for v1, or multilingual from the start?
  > 📝 comment: english-only v1

---

## 2. Milestones (check as you go)

### M0 — Skeleton: viewer + server  _status: [x] done_
- [x] `pyproject.toml` with `ownvoicereader` console entry point + extras (`[local] [cloud] [ocr] [vision] [server]`)
- [x] `ingest/pdf_source.py` — open PDF, page count, metadata
- [x] `server/app.py` — FastAPI/uvicorn on `127.0.0.1:<port>`, auto-opens browser
- [x] `viewer/index.html` + **PDF.js** renders the PDF
- [x] `ownvoicereader paper.pdf` opens the viewer; `ownvoicereader` (no args) → landing page + drag-drop
> 📝 comment: DONE 2026-11-24. Renamed `ownvoice`→`ownvoicereader` (exclusivity); conda env + isolated pip config `.pip-ownvoicereader.conf` (bypasses broken NVIDIA index). **Primary flow = UI upload** (`POST /api/load`); CLI `paper.pdf` kept for convenience + headless `--auto`. `/pdf` = top-level route w/ HTTP range support. Provider secrets by name only. Hermetic tests. PDF.js vendored offline.


### M1 — Text reader  _status: [x] done_
- [x] `ingest/text_extractor.py` — text blocks + bboxes; flag sparse/empty pages
- [x] `ingest/reading_order.py` — merge blocks into one ordered sequence (2-col L→R, then down)
- [x] `voice/tts_engine.py` — **Piper** local engine (espeak-ng pivot; see note) + espeak fallback
- [x] `voice/player.py` — stream audio to **browser** (HTML5 `<audio>`); null/system for headless
- [x] `server/stream.py` — WebSocket: position, transcript, events, controls
- [x] `viewer/transport.js` — WS client + audio queue + highlight + transcript + controls
- [x] `reader/orchestrator.py` — read text aloud; **pause / resume / stop / skip / replay**
> 📝 comment: _DONE 2026-11-24. 135 cues / 31 blocks / 6pp on the 2-col sample; headers filtered, left col read before right. Voice = Piper `en_US-lessac-medium` — **espeak-ng unprovisionable** (conda/apt/pip all need a system binary we lack), so per decision went to Piper; abstraction still auto-selects espeak-ng if a binary appears. Audio = 16-bit mono WAV, one WS frame/cue, 1-cue lookahead → instant pause/stop. 17 tests pass; `transport.js` esprima-clean. _Smoke test found 2 defects (chunker drop, pause/skip) → fixed in **M1.5 C1**._

### M1.5 — Section-aware navigation + playback integrity  _status: [x] C1 + C2 + C3 done · confirmed by listen · M1.5 closed_
> Context: after the M1 audio smoke test two things surfaced — (1) **prose is
> skipped** while listening, and (2) the **skip / rollback** controls are
> **unpredictable** (they jump by an arbitrary 200-char cue, not by paper
> section). M1.5 fixes both and adds the **authors/institutions** front-matter
> block so the base reader is *reliable* before M2's figures/tables. It pulls
> forward the navigation-relevant slice (section detection) **without** the
> (now-removed) multi-scope selection UI, per A10.

**Diagnosis (root causes, confirmed on the 1-col Springer sample)**
- **Chunker drops whole sentences — THE single-run skip (CONFIRMED, ~40% word loss).**
  `_split_into_chunks` has a logic bug: when the running chunk is non-empty and the
  next sentence doesn't fit *and* that sentence is itself under the max, the code
  flushes the running chunk, resets it to empty, and — because the sentence isn't
  "over-long" — never assigns it back to the accumulator. **The sentence is
  silently dropped.** On the Springer front-matter block it loses 4 sentences
  (106 of 174 words), including the *opening and middle of the abstract* — exactly
  "authors → middle of abstract", in a single continuous run. Affects every paper,
  at essentially every chunk boundary. The one-line fix (carry the remainder into
  the accumulator) recovers 100%.
- **Pause/resume skip — CONFIRMED (secondary).** `transport.js` `pause()` runs
  `this.queue.length = 0`, discarding the 1-cue *lookahead* — but the server had
  already advanced its playhead `pos` past that cue. On resume the server emits the
  *next* cue, so the dropped lookahead is **never heard**.
- **Skip/rollback are cue-granular.** `skip()` advances `pos` by 1 *and* drops the
  lookahead (loses ~2 cues); `replay()` re-speaks `_last` (the lookahead cue) without
  resuming. A 200-char sentence-group is not a meaningful unit → "hard to predict".
- **TTS-failure NOTICE stall (latent).** A cue whose synthesis fails emits a `notice`
  with **no audio**; the client's `waitingForCue` flag never clears, stalling the
  stream until the user re-presses play.
- **Front matter is one merged block.** Title, authors, institutions, abstract and
  keywords all merge into a single full-width block (gap-based merge), so they aren't
  distinct sections; the author list also reappears as a running header (a *different*
  string), so it is spoken **twice** instead of once.

**Checkpoint 1 — playback integrity ("no prose is ever skipped, reliable pause/skip") — DONE 2026-11-24**
- [x] **Fix the chunker (headline).** `_split_into_chunks` now carries the remainder
      forward, so a sentence is **never dropped** (verified 174/174 words on the Springer
      front-matter block; previously ~40% were lost, incl. the abstract opening + middle).
      3 hermetic tests pin the invariant.
- [x] **Playback integrity.** `resume` / `start` are **state-only** on the server; `continue`
      is the sole forward producer, so the server's playhead is the single source of truth.
      The client **keeps its 1-cue lookahead across pause** (no `queue.length = 0`), so
      resume is lossless. `skip` / `replay` are now **client-side and predictable**: skip =
      advance exactly one cue; replay = re-hear the last *finished* cue (rollback). A
      TTS-failure `notice` now un-stalls the client (clears `waitingForCue`, pulls next).
- [x] **Tests + esprima.** 3 new chunker tests (no-sentence-loss, over-long word-break,
      Springer regression) → **20 tests pass**. `transport.js` esprima-clean. A faithful
      client/server simulation proves: continuous play = every cue once, in order; pause/
      resume = no gap / no duplicate; skip = +1 cue; replay = last finished cue. A live
      server read-through confirms the previously-vanishing abstract sentence is now spoken.

**Checkpoint 2 — section-aware navigation — DONE 2026-11-25 (awaiting your listen)**
> You chose: skip granularity = **section + subsection**; announce section names = **ON**.
> Both confirmed on a live WS read-through over the ACM 2-col sample.
- [x] `reader/sections.py` — `detect_sections` builds a flat
       list of **sections** over the *spoken* blocks, each with a `block_start` (and
       `cue_start`/`cue_end` filled by the orchestrator): `title`, `authors`+`affiliations`,
       `abstract`, `keywords`, `ccs`, numbered/bold **section / subsection** headings,
       `references`, `acknowledgments` (A10 heuristics: font prominence + bold + `^N(\.N)*`
       / `Abstract` / `CCS Concepts` / `References` / `Acknowledg…`). LLM refine stays opt-in.
- [x] **Carry font info into `Block`** — `Block`/`text_block` gained `font_size` /
       `is_bold`; `reading_order._merge_into_blocks` now propagates the dominant font
       (max line size) + bold (longest line), and splits blocks at a **font transition**
       (`_FONT_SPLIT_PT=1.5`) or a **marker** line (`_MARKER_RE`) so front matter +
       headings don't merge into the following body.
- [x] **Front-matter ordering + author de-dup** — front matter reads title → authors →
       abstract → keywords (the split makes each its own block); the author running-header
       *variant* is dropped by **role+position** (`_is_running_header`: page>0, top band,
       not a genuine heading), so authors are spoken **once** even when the repeated line
       differs from the front-matter one.
- [x] **Section-aware skip / rollback (A9)** — new server commands `next_section` /
       `prev_section` move the playhead to section starts by cue index; `⏭`/`⏮` now jump by
       section (+ a live cue counter + a "now reading: § <section>" chip). A fine per-cue
       `skip`/`replay` stays client-side (lossless) and is kept as a fallback.
- [x] **Announce section names (ON)** — on a *jump* the first cue leads with "Section 3,
       Method" (`_lead_in_spoken` replaces a standalone heading cue to avoid "Section 3,
       Method 3. Method"); front-matter kinds are not announced (they name themselves).
- [x] **Tests** — 12 new hermetic tests in `tests/test_sections.py` (front-matter + body
       detection, variant-author de-dup, the `allow_prominent`/`seen_numbered_section` gate
       that stops 2-col author names becoming sections, cue-range contiguity, next/prev
       navigation by cue index, the spoken lead-in) → **32 tests pass**; `transport.js`
       esprima-clean.
- [x] **transport.js + the "now reading" bar** — the cue counter now updates **live on
       every event** (and on a section-jump `state` frame, so a jump shows the paragraph it
       skipped); a `#now-section` chip shows the current section; a section jump clears the
       stale lookahead and holds cues until the jump's `state` frame resyncs. `esprima`-clean.

**Checkpoint 3 — fine jump/rollback + on-the-fly document swap — DONE 2026-11-25 (awaiting your listen)**
> Three refinements you asked for after the C2 listen.
- [x] **Fine paragraph jump / rollback (the buttons C2 had hidden).** C2 rewired
       `⏭`/`⏮` to *section* jumps and left the per-cue `skip`/`replay` unwired. Now both
       granularities are visible: `⏩`/`⏪` (fine, one cue ≈ a paragraph) sit between the
       coarse `⏭`/`⏮` (section). They share one server-side mechanism with the section
       jumps (`_jump` + a `state` reply), so the live counter + "now reading" chip resync
       the same way.
- [x] **`⏪` rolls back *one cue*, not to the section start** (your specific point). New
       server commands `next_cue` / `prev_cue` = `pos ± 1`; the coarse `prev_section`
       still snaps to the current section's start when you're mid-section, but the fine
       `prev_cue` always moves exactly one paragraph — so from the start of a cue it
       re-hears the *previous* paragraph instead of jumping to the section start. A fine
       jump that *lands* on a section start still speaks the lead-in ("Section 3, Results").
- [x] **"Change PDF…" button (on-the-fly document swap, no server restart).** The server
       already supported it (`POST /api/load` + `onDocument`, used by the landing drop
       zone); C3 exposes it in the reading bar. Clicking it opens the file picker, uploads
       to `POST /api/load`, and `onDocument` tears down the old reader/WS + loads the new
       PDF + re-renders — all in the running server. Verified live: swapping ACM → Springer
       mid-session makes a fresh WS handshake report the new document's `cue_count` (253→445).
- [x] **Double-click on `⏮` skips a *whole* section** (a follow-on you asked for after the
        C3 listen). A single `⏮` still re-hears the current section; a *double-click* lands at
        the start of the section *before* the current one — a real "skip a chapter", not a
        re-hear. It is a genuinely new server command `prev_section_skip` (= start of the
        *previous* section, clamped to 0 at the first), not a reuse of the re-hear path. A short
        timer on the client detects the double so the two clicks that precede a `dblclick` do not
        each fire a jump. (An earlier attempt put this on the fine button lazily; that was
        rolled back — `git reset` of that commit — and done properly here.)
- [x] **Tests** — 3 more hermetic tests in `tests/test_sections.py` (`prev_section_skip` lands on
        the *previous* section start, distinct from the single-click re-hear; a skip landing on a
        numbered section announces its name; it clamps to 0 at the first) → **39 tests pass**;
        `transport.js` esprima-clean; live WS read-through confirms `prev_section_skip` goes
        further back than `prev_section` (from mid "Authors & institutions" pos 3: re-hear → pos 1,
        skip → pos 0 / the title).

> 📝 comment: _All 3 M1.5 checkpoints built + verified + **user-confirmed**. Follow-on:
> **double-click `⏮` skips a whole section back** (single click re-hears) — a new
> `prev_section_skip` command. 39 tests pass; live WS confirms the skip goes further
> back. **M1.5 closed** → M2. Hard-refresh `Ctrl+Shift+R` for the JS change._

### M1.6b — Enhanced section detection: un-collapse ACL / SBC bodies (skip/rollback)  _status: [x] core done · list-run suppression deferred_
> Context: a new test PDF `test_pdfs/2-column_acl.pdf` produced **no body section
> markers** — `detect_sections` yielded only `title / authors / abstract /
> acknowledgments / references`, so the whole body collapsed into one "abstract"
> section and skip/rollback could only move abstract → acknowledgments → references.
> Root causes (confirmed on the PDFs, not guessed): (1) the template splits the
> section *number* onto its own baseline ("1" beside "Introduction", body below),
> so the heading glues onto its body and fails the short-heading cap; (2) the
> numbered-heading regex accepted only *digit + space*, missing SBC's "1.
> Introduction" (dot); (3) the 1.12x prominence gate rejected ACL/SBC headings at
> ~1.08x.

**Fix (core — components 1–4) — DONE**
- [x] **Reading order un-glues a heading from its body** (`ingest/reading_order.py`).
      A `_pair_join` pre-pass fuses a lone section number / label ("1", "3.2",
      "Appendix A") with the Capitalized title on its *own baseline* → "1
      Introduction"; the merge loop then flushes at a *numbered* heading so the
      heading never glues onto the body below. A wrapped second heading line (a
      short lowercase continuation, e.g. "3 …" / "approaches") does NOT end the
      block (`_is_heading_continuation`). Keyword openers ("Abstract.",
      "References") are left to the existing `marker` split so they stay merged
      with their own paragraph.
- [x] **Generalized numbered regex** (`reader/sections.py`):
      `^(\d+(?:\.\d+)*)[.\s]+([A-Z]\S.*)$` accepts a *space or dot* after the
      number → catches both ACL "1 Introduction" and SBC "1. Introduction"; the
      `[A-Z]`-after-number guard still rejects "10 experiments…".
- [x] **Two-tier prominence**: keep `_PROMINENT_MULT = 1.12` for *un-numbered*
      headings (their only signal is weight, so body-font list items stay out),
      add `_PROMINENT_MULT_NUMBERED ≈ 1.05` for *numbered* shapes (the number is
      the signal, so a heading a hair above the body — ACL/SBC ~1.08x — counts,
      while a body-font list item at exactly 1.0x does not).
- [x] **Label guards** (`_label_ok`, applied before any shape match): must contain
      a letter (kills a decorative "123" token a page repeats), carry no URL
      (kills "3 http://dblp.org/…"), and a leading number ≤ 30 (kills a "2024. …"
      reference year). The year guard lives in `_label_ok` so it covers the
      *un-numbered* path too.
- [x] **Region guard** (`detect_sections`): after the `References` landmark an
      *un-numbered* section must stand out by *size* (not merely bold) — kills the
      bold body-font reference-entry fragments (2-col Springer's "analysis and
      publication…" etc.) while keeping a genuine size-prominent appendix
      ("APPENDICES A …", ~1.2x body).
- [x] **Tests** — 8 hermetic (`tests/test_sections.py`: pair-join, dot format,
      two-tier prominence, the letter/URL/year guards, the region guard, the glued
      boundary, an ACL-like navigation round-trip) + 4 real-PDF regressions
      (`tests/test_reading_order.py`, skip-if-absent): ACL ≥3 body sections +
      singleton abstract/references, SBC dotted sections, ACM + 1-col Springer
      no-regression, 2-col Springer's 7 real sections present. **287 pass.**
> 📝 comment: _Calibrated on the real `test_pdfs/` (gitignored; the ACL PDF is
> local-only, so the regressions skip if absent). Before → after section counts:
> **ACL 5 → 10** (5 body sections, the primary goal), **SBC 4 → 9**, **ACM 14
> (unchanged, green)**, **1-col Springer 15 (unchanged, appendices kept)**,
> **2-col Springer 16 → 49** (was already broken), **IEEE 4 (unchanged, out of
> scope)**. The 2-col-Springer residual is ~33 *numbered list items* ("5. Citation
> placeholders…", "1. Strict 'citation re-prediction'…") that are **structurally
> identical** to its real subsections "2.4.1/2.4.2/2.4.3" (same font, same 2-block
> spacing, same word count) — see the deferred items below._

**Deferred (TODOs)**
- [ ] **List-run suppression** — the 2-col-Springer residual. A numbered candidate
      that sits in a *run* of ≥2 sibling numbered items (next block: same column,
      small gap, similar font, incrementing numbers) is a **list**, not a section.
      This is the **riskiest** change: a real section's next numbered neighbour is a
      whole section away, but real *nested* subsections ("2.4.1/2.4.2/2.4.3") look
      exactly like list items ("5/6/8/9"), so it must be guarded tightly (e.g. only
      body-font *non-prominent* numbered items in a dense run) and validated against
      all six `test_pdfs/`. Deferred to a follow-up; the core fix lands ACL/SBC/ACM/
      1-col green without it.
- [ ] **IEEE roman-numeral headings** (`2-column_ieee.pdf`: `I. INTRODUCTION /
      II. RELATED WORK / IV. …`) — **out of scope per the user's decision**; the
      regex accepts only arabic digits. Left as a future refinement.
- [ ] **Heading-continuation-line handling** (partially done via
      `_is_heading_continuation`) — a wrapped heading's second short lowercase line
      is kept with the heading; revisit if a template wraps headings with a
      *capitalized* continuation.

---

### M2 — Figures & tables  _status: [~] C1 + C4 + C2 + M2.5 (vision + status badge) done · C3 optional_
- [x] `ingest/figure_table.py` — **PyMuPDF** `find_tables()` (tables→grid+bbox) + `get_pixmap(clip=…)` (figures→PNG+bbox); de-dup + min-size; append FIGURE/TABLE blocks; `render_region` (M2.5)
- [x] `reader/references.py` — detect `Fig. 3 / Figure 3 / Fig. 3a / Table 2(b) / Tbl. 2 / TABLE I`; build reference index; **`caption_target` now trims a merged caption+body block to its caption sentence(s)** (C2)
- [x] `reader/timeline.py` — **"right-moment"** engine (A7): fire an `EXPLAIN` at each figure/table's *first prose reference*; composer prefers a **vision** phrase, else the A2 caption+context base
- [x] orchestrator emits + speaks `EXPLAIN` events (pending-queue, navigation-safe); **starts a background vision-precompute thread** (M2.5)
- [x] `llm/explainer.py` — vision **figure** description + **table meaning** (rendered region + grid text); *spoken*, short, no LaTeX/markdown (M2.5)
- [x] `llm/client.py` — **`ollama` library** → local Ollama `/api/chat` (no litellm, no httpx); streaming; vision inputs; user-configurable host (M2.5)
> 📝 comment: _**C1 + C4 done + verified.** `reader/references.py` builds a `ReferenceIndex`
> — one entry per figure/table: **caption**, **first prose reference** (A7 "right moment"),
> mention count. `reader/timeline.py` maps each to the cue that *speaks* it; spoken text =
> **caption + context** (A2 base, LLM-free) if a caption exists, else the reference sentence;
> M2.5 layers vision. Orchestrator emits `EXPLAIN` as a **pending follow-on** (queued after the
> reference cue, *not* a new cue) → navigation untouched.
>
> _**C2 done 2026-11-25.** `ingest/figure_table.py` populates **TABLE** (`find_tables()` grid +
> bbox) + **FIGURE** (`get_pixmap(clip=…)` PNG + bbox) blocks, de-dup'd + min-size-filtered;
> runs after `order_lines`. `caption_target` trims a merged caption+body block to its caption
> sentence(s), closing C4's "…is referenced here:" gap.
>
> _**Calibration:** captions on every sample — **SBC 1→6/6, IEEE 5→9/10, Springer 0→3/15, ACM
> 0→2/4**; EXPLAINs use real captions. **8 + 4 → 81 tests.** **Limits → C3/M2.5:** table
> captions still include row text (noisy); a few captionless entries (`fig:3a` sub-panels,
> IEEE `TABLE I`) fall back to the reference sentence. **Decision resolved:** vision optional
> (M2.5); A2 base shipped (LLM-free, testable model-less); `lfm3-vl:2b` wired in M2.5._

### M2.5 — Vision LLM through ollama python library  _status: [x] done · listenable_
- [x] using `lfm3-vl:2b` as the default model add the optional vision description into the caption + context design whenever this or another config vision model is available on that machine. make sure
- [x] make sure the vlm can also explain meaning from tables
- [x] try and calculate vlm explanations in the background (when indexing) and serve them at the appropriate time
- [x] use client and then chat so that a different ollama server can be configured by the user
- [x] update pyproject.toml without litellm and pdfplumber. also move piper-tts with the voice installation into the core dependencies. ollama should be in vision.
> 📝 comment: _**pyproject done 2026-11-25:** dropped `litellm`/`httpx`/`pdfplumber`;
> `piper-tts` → **core**; `ollama>=0.6` → new **`vision`** extra (M2.5 client talks to a
> local Ollama server via the `ollama` library). Stale `litellm` refs cleaned. 69 tests pass._
>
> _**M2.5 done + verified 2026-11-25.** New `llm/client.py` + `llm/explainer.py`.
> - **Client (A6):** wraps the **`ollama`** lib (`OllamaClient`) behind `LlmClient` (mirrors
>   `voice/tts_engine.py`): `chat`/`describe`/`list_models`/`has_model`/`available`.
>   `NullLlmClient` = graceful "off" → degrades to A2 base, never crashes. Host user-configurable
>   via `OLLAMA_HOST`/`--llm` from OS env, never persisted; lazy import (core install still loads).
> - **Explainer:** `link_media` pairs each figure/table **block** with its caption target
>   (C2-deferred type-aware match, needed since vision needs pixels). Two invariants → **each
>   figure/table its own description**: (1) **same kind** — FIGURE↔`fig:`, TABLE↔`table:`;
>   (2) **2-D proximity** — nearest caption by *x+y*, not y-only (once swapped a left-col table
>   with a right-col figure). Cross-page/captionless → A2. `describe` sends the **figure image**
>   to the VLM and, for a **table**, the *rendered region + grid text* (explains *meaning*);
>   `precompute` fills `ExplainItem.vision`, recomposing to **prefer vision over A2**.
> - **Background (A7):** orchestrator runs `precompute` for the whole paper in a **daemon thread**
>   at load; if vision off/slow, A2 caption+context is spoken — read never silent/blocked. Vision
>   phrase tidied (`_clean_vision`) to drop "this figure shows…" lead-ins.
> - **Wiring + badge:** `get_llm_client(state)` (cached, like `get_tts_engine`) feeds web +
>   headless. **Vision badge** (read-only chip, like Piper's, via `_vision_info` in WS `hello`)
>   shows the resolved model **green when reachable / red "off" when not**; hello *probes*
>   reachability in a thread; `/api/info` cache-only.
> - **Calibration (real `lfm3-vl:2b` listenable):** **SBC 4/6, IEEE 9/10, ACM 2/2, Springer 2/3**
>   enhanced; rest → clean A2 base. Clip at `/tmp/opencode/m25_vision_demo.wav`.
> - **Tests:** 15 `test_llm_client` + 23 `test_llm_explainer` + 6 `test_server_api` → **125 pass.**
>
> _**Limits → later:** captionless/cross-page figures stay on A2 (caption clean → text fine);
> vision thread best-effort (no hot-path wait). Captionless tables (IEEE `TABLE I`) use the A2
> reference sentence for context, still get a vision description when linked._
>
> _**M2.5 follow-up — multi-cue explanations + spoken markers (2026-11-26).** A single cue
> is too short for a figure/table, so an explanation now **spans several cues**: its composed
> text is split into TTS-sized chunks **at fire time** (a vision description that lands in the
> background is spoken in full), each its own `EXPLAIN` event + WAV. The group is **bracketed by
> spoken markers** — a start ("Now, a closer look at this figure/table.") and an end ("Back to the
> text.", spoken **only when prose follows**) — so a listener who can't see the page knows when
> the reader diverts and when it returns. Markers are tagged `meta.phase`
> ("start"/"body"/"end"); the viewer styles them (italic body, accented markers). A group shares
> **one** start + **one** end (an interleaved 2-column cue can reference several at once).
> `orch.explain_markers` toggles the bookends (default on). The headless summary now reports
> *spoken units* vs *text cues* (e.g. **266 / 253** on ACM). +7 tests → **132 pass.**_

### M3 — OCR (text/OCR interchangeable)  _status: [x] done · listenable_
- [x] `ingest/ocr.py` — **RapidOCR** fallback for pages/regions without a text layer
- [x] OCR emits the **same `Block` shape** as `text_extractor`
- [x] **parity test**: a scanned paper reads identically to a text-based one
- [ ] maybe use the OCR to help confirm the table and figure captions limits
> 📝 comment: _**M3 done + verified 2026-11-26.** New `ingest/ocr.py` — the OCR side of the
> "interchangeable contract" (§4): a scanned page reads the same as a typed one, with **no
> downstream branching on origin**.
> - **Shape:** the OCR path emits the **same** `Line`/`Block` shape as the text layer, tagged
>   `source = BlockSource.OCR` (new on `Line` + propagated through `reading_order` → `Block`).
>   OCR leaves `font_size`/`is_bold` at their defaults (a scan has no font metadata) — the shape
>   is identical; only the *cue* is honestly absent.
> - **Pipeline:** `flag_sparse_pages` (< 30 chars) already marks the OCR candidates; for each we
>   rasterize (`get_pixmap`, 300 dpi) and run an `OcrEngine`, mapping each line's pixel box back
>   to PDF user space (`pdf_x = rect.x0 + px/scale`) and merging the `Line`s with the text layer,
>   so one `reading_order` pass reads scanned + typed pages together.
> - **Engine abstraction** (mirrors `tts_engine`/`llm/client`): `RapidOcrEngine` (default, A4 —
>   the `rapidocr` lib, fully-local, models ship with the package), `TesseractEngine` (alt —
>   `pytesseract` over the system binary, PSM 6), and a graceful `NullOcrEngine` (the "OCR off"
>   state: reports unavailable, yields nothing, the reader degrades to text-only — never crashes).
>   `build_ocr_engine` picks the best available (RapidOCR → Tesseract → null); `OWNVOICEREADER_OCR_ENGINE`
>   / `OWNVOICEREADER_OCR_DPI` override.
> - **Wiring:** `build_document(ocr=…)` OCRs sparse pages and merges them; **skips figure/table
>   extraction on fully-scanned pages** (a scan's single raster is the whole page, not a figure).
>   Server: `get_ocr_engine(state)` caches one engine (the model loads lazily on
>   the first *sparse* page — building the engine is import-only, ~1 ms);
>   `/api/info` reports an `ocr` status. A text-only PDF pays nothing of note —
>   the engine is built cheaply but its model is never loaded.
> - **`pyproject`:** `ocr` extra now `rapidocr>=3.0` (+ `pytesseract`) — the old
>   `rapidocr-onnxruntime` line caps at Python <3.13, so the maintained `rapidocr` package is used.
> - **Calibration (real `rapidocr` on the new CEUR sample pair):** the typed `1-column_ceur.pdf`
>   reads 23,564 chars / 53 blocks; its scanned twin `1-column_ceur_scanned.pdf` is **OCR'd to
>   22,893 chars / 34 blocks (~97% recovery)** — every block `source=ocr`. Listenable proof at
>   `/tmp/opencode/m3_scanned_ocr.wav` (8 OCR'd cues, Piper). **Parity test**
>   (`test_parity_scanned_reads_like_text`) asserts the scan recovers the typed twin's content
>   (skips itself if the `[ocr]` extra or the sample is absent). **+14 tests → 146 pass.**
>
> _**Limits → later:** OCR'd lines have no font cues (section detection is weaker on scans — a known
> limitation); a text-less page with OCR *off* still surfaces its raster as a display figure (the
> spoken path is unaffected); the "use OCR to confirm caption limits" stretch goal is deferred._

### M4 — Config & models  _status: [x] done 2026-11-26_
- [x] `config.py` — layering: defaults → `~/.ownvoicereader/config.yaml` → env `OWNVOICEREADER_*` → CLI flags
- [x] live change of **model / voice / style** from the viewer UI
- [x] `--local-only` (no cloud egress) + Ollama-first path
- [x] **Save-settings button** (new): the viewer writes the current model/voice/style/local-only to `config.yaml`
- [x] **Ollama host control** (new): a host input + a "⟳ Refresh models" button in the settings group —
      re-point the vision LLM at a *different* Ollama server and re-probe the model list live
      (a `set_ollama_host` WS frame → a `vision` reply); the host is a saved setting too.
> 📝 comment: _M4 done. The config file is the user's **saved** settings (the
> model/voice/style they pick in the UI, written by the "💾 Save" button) and
> sits *below* env + CLI in the layering — a saved choice applies on next launch,
> but an exported `OWNVOICEREADER_*` var or a flag still wins. The file is
> optional + best-effort: a missing or malformed `config.yaml` degrades to the
> lower layer, never a crash. `OWNVOICEREADER_CONFIG` overrides its location.
>
> **Live switching** is via WS frames: `set_voice`/`set_style` (already M2.5) and
> the new `set_model`/`set_local_only` — each updates the orchestrator (and the
> shared config, so "Save" persists it) and a `state` reply resyncs the UI.
> **Scope note:** a model switch is *live* for the next document load / re-read —
> the open document's vision is pre-computed in the background, so the new model
> fully takes effect on the next load (noted in the picker's tooltip). The badge
> shows *status*; the picker in the settings group is the *control*.
>
> **What the file holds** (durable settings only — `pdf_path` is per-run and never
> saved): `host`, `port`, `open_browser`, `local_only`,
> `playback`, `director`, `llm_provider`, `llm_model`, `ollama_host`, `voice`,
> `style`. A host *endpoint* (not a credential) is persisted; the app pings **no
> proprietary cloud provider** (A6), so nothing secret is ever written. Write
> is atomic (temp + rename). `POST /api/save` (the button) →
> `save_settings` → `config.save_config`; `/api/info` reports the current
> `settings` + `vision.models` (cache-only) for the viewer. +25 tests → 172 pass.
>
> **Test hardening** (no new feature, deeper coverage of the M4 surface): the
> `OllamaClient` model-list cache (`list_cached_models` empty-before-probe / cached
> after / cached even when the configured model is absent / `refresh` clears it),
> orchestrator robustness (`set_style` on an unknown name degrades to the default,
> `status` with no shared config), the WS `set_model`/`set_local_only` edge branches
> (the `"model"` key alias, the default-`True` when omitted) and the `set_voice`/
> `set_style` `state` resync, plus `_settings_payload` fallbacks (style → default
> preset, model → `DEFAULT_MODEL`) + an empty-body `POST /api/save` + config edge
> cases (unset config path, non-numeric `port`, bool coercion from int). +15 → 189.
>
> **Ollama host control** (a "⟳ Refresh models" button + a host input in the settings
> group, requested after M4's first pass): the user can point the vision LLM at a
> *different* local Ollama server from the UI. The new `set_ollama_host` WS frame
> re-points the *shared* client (so the next probe / document load reaches the new
> server) and re-probes, replying with a `vision` frame (fresh model list + the host
> the reader now points at) so the picker + badge refresh *without a reload*; the host
> is also a saved setting (`config.ollama_host`, persisted by "Save", overridable by
> `OWNVOICEREADER_OLLAMA_HOST`). The host input is free-text and **typeable from the
> start**; a user-typed value is flagged so a later `hello` pre-fill (e.g. after a
> "Change PDF" reconnect) never clobbers it.
>
> **A6 guard (hard rule, user-stated): the app pings *no proprietary cloud
> provider* — only local settings, including the host *endpoint*, are durable.**
> `tests/test_config.py::test_no_credentials_are_ever_persisted` pins it: the whole
> configuration surface (the env allow-list `PROVIDER_ENV_VARS` + the persisted
> `PERSIST_FIELDS`) references **no** provider from `CLOUD_PROVIDERS` and no
> credential-shaped field, and a save with *every* provider env var exported writes
> none to disk (while the host endpoint still is). +13 tests → **202**, +1 guard →
> **203 pass.**_

### M5 — UI revamp  _status: [x] C1–C7 done · M5 UI revamp complete_
- [x] make sure the cue being read is the one in now reading at all times as it changes to the next cue to soon in previous versions
  - _✅ **C1 done.** "now reading" (text / section chip / cue counter / transcript current-line) + auto page-scroll all key off the cue being *heard*, not the one the server merely produced — the lookahead buffer was making it jump to the next cue too soon. The PDF **overlay highlight was scrapped** (it went off-track on section/block jumps); C3/C4 add a transcript-based follow-along instead. `pump()` wires the critical path first (`onended`→`play()`) and runs the cosmetic now-reading update *guarded* so it can never stall the audio.
- [x] make a light UI with high contrast as default but give a dark high contrast option. also add a dracula theme
  - _✅ **C2 done.** One header button (top-right) cycles **light (high-contrast — the default) → dark (high-contrast) → Dracula** and shows the *current* scheme's icon (🌞 / 🌙 / 🧛). The three schemes are CSS-variable blocks keyed off `<html data-theme>`; a new `--on-accent` var drives text on accent fills so `#open-btn` stays legible in every theme. The pick is saved to `localStorage` (`ownvoicereader.theme`) and a tiny inline `<head>` script applies it *before first paint* so a saved Dracula doesn't flash as light on reload. Status badges + inline `code` (previously hardcoded dark) are now theme-adaptive so the light default reads at high contrast. The white PDF page is left white in all themes (it's the paper)._
- [x] change to the now reading and transcript parts of the UI: text (particularly now reading) should have high contrast an larger for low-vision users (primary target of this tool). previous cues and forward cues should also show up similar the lyrics UI in Apple Music instead of the block system in place for previous milestones. show the now reading in the middle with a large font and one previous cue and the next in the bottom with smaller font.
  - _✅ **C3 done.** The now-reading bar + the toggleable transcript block are now **one lyrics-style follow-along panel** (`#lyrics`): the cue being *heard* is enlarged (24px) + high-contrast + **centred in the middle**, with the neighbouring cues dimmed + smaller (15px) above/below — Apple-Music style, replacing the old block system. **Previous cues are capped at 3** (the first-said cue drops out of the DOM once a 4th would appear), so the window stays tight (≈3 prev · current · a few next) rather than growing. The M2.5 explanation line styles (`notice` / `explain` / `explain-marker`) carry over._
- [x] transcript block can stay to the right of the paper view when screen space is afforded. when no space on the side is available make it show one line in the bottom with no option to make it larger.
  - _✅ **C4 done.** The panel sits to the **right of the PDF** as a rounded, slightly-elevated **420px card** (thicker right margin so it floats centrally rather than hugging the edge). As the window narrows the **margins collapse first** — thick right gap → 16px at ≤1120px, all margins → 0 (flush) at ≤1000px — and only at **≤900px** does it drop to a **single full-width bottom line** (head + list hidden, no enlarge option). Pure CSS media queries — no JS layout logic._
- [x] **settings side bar (responsive; C6→C5).** The model / host / voice / save controls move out of the bottom bar into a **responsive settings side bar** — a **420px card, same aesthetic as the now-reading panel**. It **shrinks its margins and collapses *before* the now-reading**, reopening via a **burger icon**. Inside, in order: (1) a **drag-and-drop area + an "Open a PDF…" button** (like the landing screen), (2) the **voice + style dropdowns**, (3) when vision is on, the **Ollama host textbox + a Refresh button on its right**, then the **list of Ollama models**. The **bottom bar keeps only the media + PDF-viewer controls**. At the **final collapse** the now-reading **stays** and the **PDF viewer collapses entirely**.
  - _✅ **C5 done.** The controls moved out of the bottom bar into a **responsive settings side bar** — a **420px card of the same rounded/elevated aesthetic** as the now-reading panel, on the **left** of the PDF (a 3-column row: **settings · PDF · now-reading**, the latter widened to **500px**). Contents, in order: (1) a compact **drag-and-drop + "Open a PDF…"** (reusing the landing's hidden file input), (2) **voice + reader-style** selects, (3) the **vision group** — Ollama host input + **⟳ Refresh** on one row, then the **Ollama models** list (kept **always visible** so the host can be pointed at before vision is up), (4) **local-only** + **💾 Save**. **Collapse sequence** as the window narrows: thick inner margins shrink first (**≤1280px**) → the **settings card collapses to a ☰ burger** slide-over anchored *below the header* (**≤1080px**, *before* the now-reading) → the **PDF collapses last** (**≤900px**) while the **now-reading stays** full-width. At that final collapse the PDF and now-reading are **mutually exclusive** via a **single centered 📄/📖 cycler** (icon reflects the panel that's up; a click swaps to the other, so the page fills the space instead of being squeezed). The **footer keeps only media + PDF-viewer controls**. General font bump for the low-vision target (base 14→16px; config-bar labels/selects 12/13→14/15px)._
- [x] show markdown version of table and the figure being explained whenever that's happening on the new transcript/now reading UI. the image and table view should show the cut sent to the VLM below the text and disappear once it goes back to prose.
  - _✅ **C6 done.** While the reader diverts to explain a figure/table, the **now-reading panel shows the "cut sent to the VLM" below its head**: a **figure** as its cropped image, a **table** as its cell grid rendered as a markdown-style HTML table. **Server** (`orchestrator`): each figure/table *target* is linked to its media block — reusing M2.5's `link_media`, computed **unconditionally** (a cheap block scan, no LLM) so the cut shows *with or without vision* — and `meta.media` (`{kind, caption, image?/grid?}`) is attached to the `EXPLAIN` event: a figure's cropped PNG as a **base64 data URI** (self-contained in the frame, no extra fetch), a table's **`grid`** as the "markdown version of the table". **Viewer** (`#lyrics-media` card, below the head, capped at ~45% of the panel so the transcript scrolls beneath it): shown while the explanation plays, **deduped by target** (the many body chunks of one long description rebuild the media once, not per chunk), and **hidden via the global `.hidden`** the moment the next unit carries no media — the "Back to the text." marker or the next prose cue — so it **disappears once prose resumes**; also cleared on stop / new document. Table cells are set via `textContent` (never `innerHTML`) so PDF text can't inject markup. +3 tests → **206**._
- [x] unify icon style with a single minimalist icon pack (maybe give me some options). pdf viewer should open with Fit to screen option by default. make sure buttons next to each other are the same and the local-only toggle matches the style and is near the vision block. use distinctive icons from passing the pdf pages to the play button in the audio. (maybe fontawesome icons?)
  - _✅ **C7 done.** One minimalist icon pack — **Phosphor (regular weight)**, vendored **offline** (`viewer/vendor/phosphor/Phosphor.woff2` + a trimmed `phosphor.css` with only the ~18 glyphs used; follows the existing pdfjs-vendoring pattern, no CDN/network). Every control now uses the same family: the **header** (☰ settings, the 📄↔📖 cycler, and the theme toggle — sun / moon / palette), the **footer** (page-nav, zoom, and the reading transport, all **uniform square `.icon-btn`s**), and the **settings** (⟳ refresh + 💾 save glyphs). The **PDF opens fit-to-width by default** (was a fixed 110%); the "Fit" button + `f` key re-fit. Buttons that sit next to each other are now **uniform**, and the **local-only toggle moved *into* the vision group** with a full-contrast label so it matches that block's style. The dynamic icons (theme, the PDF/reading cycler, play/pause) swap via a small `innerHTML` helper, and two status strings that used a literal ▶ glyph were de-staled to words. Viewer-only — no new tests; full suite still **206**._
> 📝 comment:

### M6 — Packaging (later, post-v1)  _status: [x] hardening + window host + voice + installers/CI done · ready_
> **Hardening first, then the binary.** The old *Hardening* milestone was folded
> here: its pending items lead the packaging work. The two already-decided items are
> not carried as tasks — graceful LLM-down / TTS-down degradation already shipped with
> M2.5 / M1, and the **resume checkpoint (A14) was scrapped** as not needed: it would
> add complications for a local reader.
- [x] **hardening:** error handling + unit tests across ingest / references / timeline
  - _✅ **M6 hardening done.** Added the missing input-validation / None-guards so the
    pure helpers **degrade on a bad or missing input instead of crashing** —
    `find_mentions` / `build_index` / `build_explain_schedule` / `order_lines` now
    tolerate `None` / non-string / empty input — and pinned the "degrade, never
    abort" contract in a new hermetic `tests/test_hardening.py` (**+28 → 234 pass**):
    a malformed page is swallowed by the per-page ingest paths; the pure helpers
    yield nothing on empty / `None`; an unavailable OCR engine falls through to the
    `NullOcrEngine`; `render_region` degrades to `None` on a bad page/region; and
    `pdf_source`'s input-validation boundary raises a **clean** `FileNotFoundError` /
    `ValueError` (not a PyMuPDF traceback) for a missing / not-a-file / not-a-PDF path
    — the errors the CLI actually shows the user._
- [x] **hardening:** a guided install doc for the core + each optional extra
  - _✅ **M6 hardening done.** Added `docs/quickstart.md` — a guided install for the
    **core** and **each optional extra** (`vision`, `ocr`, `server`, `test`, `all`):
    prerequisites + the `pip`-index gotcha, the `pip install -e .` core (Piper ships
    in core, only the voice model downloads on first use), the UI-upload + headless
    flows, each extra's install + system deps + env vars, the config layering, and a
    troubleshooting table. Written **ReadTheDocs-ready** (the user plans an RTD page
    later; this file slots in as the quick-start page)._
- [x] **own native window** — final UI opens on its own window but keeps mostly-web usage (Discord-like) — M6 Phase 1
  - _✅ **Phase 1 done (window host).** `ownvoicereader/server/window.py` runs uvicorn in a
    **background thread** and shows the running viewer in its **own native window** via
    **pywebview's Qt backend** (QtWebEngine — self-contained, so a binary bundles it
    cleanly; no per-OS system libs to chase like WebKitGTK). A `--window` flag /
    `config.open_window` (default **off** for the pip path; the packaged binary forces
    it). The window's **close** drives shutdown + the temp-dir cleanup (atexit is
    unreliable when a close kills the process on some platforms). The browser is a
    **loud last resort** — only if no window can open — *not* the normal path.
    Verified on this Linux box: the window opened on the display and the **full viewer
    loaded inside it** — `/pdf`, the PDF.js worker, and the `/ws` transcript channel
    were all served, and a `QtWebEngineProcess` child confirms a *real* native window.
    `transport.js` needed **no change** (it keys off `location.host`). The window opens
    at **1440x900** on a large screen and **fits to the screen** when it's smaller
    (`fit_to_screen`: `min(ideal, screen)` per axis, read from `webview.screens`), so it
    never exceeds the display. **250 pass**
    (+11 in `tests/test_window.py`)._
- [x] **bundle the voice** — copy `en_US-lessac-medium` into the user voice dir on first run — M6 Phase 2
  - _✅ **Phase 2 done (voice bundled).** `ensure_default_voice()` in
    `ownvoicereader/voice/tts_engine.py` copies the bundled `en_US-lessac-medium`
    into the user's voice cache the **first run** (idempotent: matched by name +
    size, so a present voice is left alone; best-effort: a bad target is logged,
    never fatal — "degrade, never abort"), and `build_tts_engine` calls it before
    picking an engine, so any build reads out of the box, offline. The model
    (63 MB `.onnx` + its 4.9 KB `.onnx.json`) ships in `voice/models/`, in
    `package-data`, and **via Git LFS** so the git history stays lean — the
    staged `.onnx` is a **133-byte pointer** (`.git/objects` stays ~5 MB; the
    bytes live in the LFS cache and go to the LFS server on push; verified the
    pointer materializes back to the real 63 MB with a matching sha256).
    `OWNVOICEREADER_VOICE_DIR` still overrides the target. **+5 tests** in
    `tests/test_voice.py` (all hermetic, temp-dir), full suite **250 pass**._
- [x] **per-OS native installers + a CI matrix** — M6 Phase 3 (this turn)
  - _**Single native executable** (the user's call): the binary is ONE self-contained,
    offline executable per OS — **not a folder**. The Piper TTS subprocess is a *mode*
    of the same binary (it re-runs itself with a `--__ov_piper` sentinel; see
    `ownvoicereader_entry.py` / `tts_engine.PIPER_SENTINEL`), so the macOS `.app` holds
    exactly one executable and there is no sibling `piper` exe. **Validated on Linux:**
    the onedir builds and the single binary ran Piper in self-exec mode (a 148 KB WAV
    from the bundled voice).
  - _**Per-OS native package** (the user's call — "not a dir that makes installing
    harder"): Linux ships the **AppImage** (run-anywhere, needs FUSE) AND a native
    **`.deb`** (the one-click **Ubuntu/Debian** installer — double-click → *Ubuntu
    Software*/*GDebi*, + a menu entry + a PDF association); macOS a real **`.app`**
    wrapped in a **`.dmg`** (drag-to-install); Windows an **Inno Setup `.exe`**. The
    portable folder-zips are **dropped** — the installers are the deliverable.
  - _**macOS is Apple Silicon (arm64) only** (the user's call): the `.dmg` is an arm64
    `.app` and won't run on an Intel Mac. An Intel Mac uses the **command-line version**
    (`pip install "ownvoicereader[server,ocr,vision]"` then `ownvoicereader [paper.pdf]`,
    browser or `--no-browser`) — documented in the README *Get the native app (M6)* +
    quickstart §2.4 so an Intel user finds the path.
  - _**macOS first-launch (Gatekeeper)** (the user's call): the `.dmg` is a community
    release — **not signed/notarized by a known Apple developer** — so macOS blocks the
    **first** launch. The docs **lead with the no-terminal path** — *System Settings →
    Privacy & Security → "Open Anyway"* (the route for *"cannot be opened… Apple cannot
    check it"*) — and keep `xattr -cr /Applications/OwnVoiceReader.app` as the
    **fallback** (mandatory for the *"is damaged… move to the Trash"* variant, which
    shows **no** "Open Anyway" button; it works for both, so it's the reliable floor on
    any macOS). Since **`v0.2.1`** the CI build also **ad-hoc signs** the `.app`
    (`packaging/sign_macos.py`, the macOS runner, *before* the `.dmg` step, so the
    signature survives `make_dmg.sh`'s `cp -a`). It signs **inside-out** — nested
    `.app`/`.framework`/`.dylib`/`.so` deepest-first, then the main exe, then the outer
    `.app` last — because `codesign --deep` is deprecated and ELOOPs on PySide6's nested
    QML demo bundles; downgrading the "damaged"
    case to the GUI-handled one — so most users never need the terminal. A prompt-free
    first launch would need Developer ID + Apple notarization (a paid program) — out of
    scope for a community release. Documented in the README *Get the native app (M6)* +
    quickstart §2.4._
  - _**CI matrix** (`.github/workflows/build.yml`): `test` (ubuntu, the full suite) →
    `build` (ubuntu/macos/windows, each its native installer + a TTS smoke) → `release`
    (publishes on a `v*` tag; a `workflow_dispatch` builds + uploads without publishing).
    Voice via Git LFS; no build output ever touches git (`.gitignore` guards it)._
  - _Validated here (Linux): the onedir builds, Piper self-exec synthesizes a WAV, the
    `.deb` builds (499 M), full suite exit 0. The `.dmg`/`.exe`/AppImage-extraction are
    unvalidatable in this box (no mac/win runner, no FUSE) — the first CI run validates
    them._
> 📝 comment: A12 (`--auto --no-browser` headless polish) was **scrapped** as a
> planning item — the existing `--auto` / `_run_headless` code + its tests stay;
> the headless path remains functional, it's just no longer an M6 task.

### M7 — Usage improvements for Vision and settings _status: [x] done 2026-12-13 · awaiting your manual check · **not committed**_
- [x] **guarantee full explanation** by using as many cues as required for a given figure or table explanation. specially important when bigger VLMs are used.
- [x] **button to re-generate figure and table explanation** the button should be a large rectangle under the VLM option in the settings bar. it should also show the status of the VLM explanation (i.e. not available (red); running (yellow); and generated (green)). when red or green it can be clicked to trigger a explanation generation with the selected models like on PDF load. when running it can't be retriggered to avoid unfinished VLM calls conflicts.
- [x] **collapse settings anytime** by making the burger menu button that shows when screen is not wide always available to allow more space for the PDF in medium screens.
> 📝 comment: _**M7 done 2026-12-13 — awaiting your manual check; NOT committed.**_
>
> _**1. Full explanation (the cap is gone).** The single truncation point was
> `_VISION_MAX_CHARS = 280` in `reader/timeline.py::_clean_vision` — the
> multi-cue split in `emit_next` was already unbounded (TTS-sized chunks, as
> many as needed), so removing the cap is the whole fix: a description is now
> spoken **in full**, however long the VLM's answer (bigger models write fuller
> ones). The tidying is kept (whitespace collapse, self-reference lead-in strip,
> first-word lower-case); **prompts untouched** (your call — the guarantee is
> about what the model produces, not how much it is asked for)._
>
> _**2. Re-generate button + lifecycle.** `#regen-vision` — a large full-width
> rectangle under the VLM options (below local-only), with a status dot on the
> same --ok/--warn/--err vars as the badges: **red** = not available, **yellow** =
> running, **green** = generated (+ the filled/total count). Clickable when red
> or green (it triggers a run with the **currently selected** model, like a PDF
> load); **disabled while running** — and the guard is server-side too:
> `Orchestrator.regenerate_vision()` is a **no-op while a run is in flight**, so
> two VLM batches can never conflict. The orchestrator now tracks the precompute
> lifecycle (`vision_status()` → {state, filled, total}), which rides on every
> `state`/`hello` frame (a reconnect resyncs it); a new `regenerate_vision` WS
> command replies with a `vision_explain` frame immediately **and again when the
> background run finishes** (thread-safe push via `run_coroutine_threadsafe`), so
> the button turns yellow→green live, no reload. When red, a click re-probes the
> client first (`refresh()`), so *start Ollama → click* turns it green; a failed
> re-run keeps the previous description (precompute only overwrites on a non-empty
> answer). Items already spoken are unaffected (pre-cut chunks) — new descriptions
> apply to upcoming references, the same scope note as M4's model switch._
>
> _**3. Collapse settings anytime.** `#burger` is **always visible** now: on a
> wide window (≥1081px) it collapses/expands the settings card
> (`#reader.settings-collapsed #settings { display: none }` — the PDF expands into
> the freed ~420px, so a medium screen gains paper room); at ≤1080px it drives the
> existing ☰ overlay as before. One mode-aware handler (`matchMedia` on the same
> breakpoint the CSS uses); the two classes are inert outside their own range, so
> resizing across the breakpoint never conflicts._
>
> _**4. VLM thinking off (same session).** Every VLM call now asks Ollama for
> `think=False` (`llm/client.py::_chat_sync`) — a hybrid model (e.g. the
> configured `qwen3.5:9b`) no longer spends inference time reasoning before a
> short spoken answer; the server **ignores** the parameter for models that don't
> think (verified harmless on `lfm3-vl:2b`, 0.40.18 server). It is passed only
> when the installed `ollama` library supports it (a signature inspection — an
> older library would raise `TypeError`, which a failed describe swallows, so it
> would *silently* degrade vision to the A2 base). +3 hermetic tests; the live
> integration tests exercise the path against the running Ollama._
>
> _**Verification:** +12 hermetic tests in `tests/test_m7.py` (no-truncation
> composition; the full description spoken cue-by-cue, word-for-word; the
> lifecycle running→done + counts; the in-flight guard; re-generation with the
> selected model; the notify hook; the WS hello/regenerate/reply+push frames)
> **+3 for the think-off follow-up** → **303 pass**. `transport.js` esprima-clean.
> The M4 `set_ollama_host` WS test was made frame-order-independent (the new push
> frame can interleave — the viewer keys off frame *type*, not order). **Live
> smoke** (real uvicorn + your Ollama): loaded the ACM paper → hello `running
> 0/4` → pushed `done 1/4` (the configured `qwen3.5:9b` is not vision-capable for
> 3 of the 4 — the graceful A2 fallback, by design); the `regenerate_vision`
> reply verified over a real socket._

### M8 - Qwen-TTS as a second option for the TTS engine _status: [x] done · awaiting your manual check · **not committed**_
- [x] add Qwen-TTS as an optional TTS engine, respecting the following:
  - Qwen-TTS is a heavier TTS model so it should have a warning next to it in the menu;
  - package the required pypi library (i.e. qwen-tts) but download the required model on first use;
  - add `Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice` which can accept natural language instructions to customize reading style and `Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice` as a smaller model option that does not change voice behavior after an instruct;
  - the following snippet shows how to use the model, but the plan to integrate it to OwnVoiceReader's pipeline with minimal changes is still pending:
    - ```python
      import torch
      import soundfile as sf
      from qwen_tts import Qwen3TTSModel

      # Load the model
      model = Qwen3TTSModel.from_pretrained(
          "Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice",
      )

      # Custom Voice Generation
      wavs, sr = model.generate_custom_voice(
          text="Abstract. Knowledge Graphs (KGs) enable the integration of data across multiple domains and data types, supporting human interpretability, machine processing, and distributed data access.",
          language="English",
          speaker="Aiden",
          instruct="speak in a calm and clear academic tone",
      )
      sf.write("output.wav", wavs[0], sr)
      ```
    - a `speaker` is required and the options should be given in a drop box containing `Speaker (Native language)` whenever Qwen-TTS is selected:
      - | Speaker | Voice Description  |  Native language |
        | --- | --- | --- |
        | Vivian | Bright, slightly edgy young female voice. | Chinese |
        | Serena | Warm, gentle young female voice. | Chinese |
        | Uncle_Fu | Seasoned male voice with a low, mellow timbre. | Chinese |
        | Dylan | Youthful Beijing male voice with a clear, natural timbre. | Chinese (Beijing Dialect) |
        | Eric | Lively Chengdu male voice with a slightly husky brightness. | Chinese (Sichuan Dialect) |
        | Ryan | Dynamic male voice with strong rhythmic drive. | English |
        | Aiden | Sunny American male voice with a clear midrange. | English |
        | Ono_Anna | Playful Japanese female voice with a light, nimble timbre. | Japanese |
        | Sohee | Warm Korean female voice with rich emotion. | Korean |
    - the `instruct` should then be a short natural language description of the tone and have `speak in a calm and clear academic tone` as default and appearing as such in a rectangular text box in the UI and the remaining descritptions in the docs pointing to the original repo (https://github.com/QwenLM/Qwen3-TTS)
    - `language` should follow the desired one for the text (only english supported for now but multi-lingual coming in the future)

> 📝 comment: _**M8 done 2026-12-13 — awaiting your manual check; NOT committed.**_
>
> _**Engine.** New `voice/qwen_engine.py` — `QwenTtsEngine` honors the same
> `TtsEngine` contract as Piper (WAV bytes out, `available` instead of raising,
> `TtsUnavailable` on failure), so the orchestrator / WS transport / viewer need
> **no branching on the engine**. The `qwen_tts` library is imported **lazily**
> inside methods (the `llm/client.py` ollama pattern) — a bare core install never
> touches it — and the model **weights download on first use** (a one-time fetch
> from Hugging Face); `prefetch()` warms it in a background daemon thread when the
> engine is selected, so the one-time download never stalls playback. Constants:
> `QWEN_MODELS` (1.7B + 0.6B, with a `supports_instruct` flag), `QWEN_SPEAKERS`
> (the 9-timbre table — the single source for the viewer's dropdown), and the
> defaults (Aiden · 1.7B · "speak in a calm and clear academic tone"). The
> **instruct is omitted for the 0.6B model** (it has no instruction control) and
> for an empty one. `language` is pinned to "English" (v1 is english-only)._
>
> _**Selection.** `config.tts_engine` ("piper" default | "qwen3-tts") + the
> `qwen_model` / `qwen_speaker` / `qwen_instruct` settings — each with an
> `OWNVOICEREADER_*` env var, a `--tts-engine` CLI flag, and `PERSIST_FIELDS`
> (💾 Save persists them). `build_tts_engine` picks Qwen only when the preference
> is set **and** the extra is installed; a missing extra **degrades to Piper with
> a warning**, never a crash._
>
> _**Server.** `_voice_info` reports the engine choices + the Qwen option table
> (models / speakers / current settings); new WS commands `set_tts_engine`
> (rebuilds + swaps the shared engine, starts the prefetch, notifies on a
> fallback) and `set_qwen_speaker` / `set_qwen_instruct` / `set_qwen_model` (each
> replies with a `state` frame); `Orchestrator.status()` carries the engine +
> Qwen fields so a reconnect resyncs the UI._
>
> _**Viewer.** A **TTS engine** group in the settings sidebar — `Piper (light ·
> default)` / `Qwen3-TTS ⚠ heavier — one-time download, slower on CPU` (the ⚠ is
> the warning; the option is disabled with an install hint when the extra is
> absent). Selecting Qwen reveals the **model** + **speaker** ("Speaker (Native
> language)") dropdowns and the rectangular **style-instruction** text box
> (pre-filled with the default; a hint points at the Qwen3-TTS repo for more), and
> hides the Piper voice dropdown (Qwen uses speakers). The 0.6B model greys the
> instruct box with a note. `transport.js` is esprima-clean._
>
> _**Packaging.** New `qwen = ["qwen-tts>=0.1.1"]` extra, **included in `[all]`**
> (your call). Docs: quickstart §5.3 + README — the **CUDA-first** install
> (`torch`/`torchaudio` `+cu130`, **flash-attn prioritized** — the engine uses it
> automatically when present) with a **CPU fallback** (`+cpu` builds)._
>
> _**Verified.** +29 hermetic tests in `tests/test_qwen_tts.py` (engine
> contract, selection + Piper fallback, the synthesis call args / instruct
> omission, prefetch + live model switch, the CUDA-first / CPU-fallback load
> kwargs, config layering + persistence, the API + WS surface) → **332 pass**;
> the no-credentials guard still passes. Live server smoke: `/api/info` reports
> both engines + the Qwen table, `/api/save` persists the new fields. The
> `ownvoicereader` conda env has the CUDA stack (`torch 2.14.1+cu130`, RTX 5070
> detected, `_load_kwargs()` → `cuda:0` + bfloat16). **A live listen (real model
> download + synthesis) is the remaining manual step.**_
>
> _**M8 follow-up (same session, before the manual check).** Two refinements you
> asked for after the first pass: **(1) the reader-style mechanism is gone
> entirely** — it never worked and is stale now that Qwen3-TTS carries the style
> control (the `instruct` box). First the viewer stopped showing/saving a `style`
> (and the Piper voice group hides entirely while Qwen is the engine); then, on
> your call, the **whole mechanism** came out: `voice/styles.py` deleted, the
> `style` param dropped from the `TtsEngine` interface (`synthesize` /
> `_synthesize_sync`), and `config.style` / `--style` / the `set_style` WS command
> / `status()["style"]` / `_voice_info()["styles"]` / `save_settings(style=…)` /
> `OWNVOICEREADER_STYLE` all removed, docs cleaned to match. **Piper keeps its
> previous default reading** — the old `academic-calm` params are now fixed
> constants (`PIPER_LENGTH_SCALE=1.05`, `PIPER_NOISE_SCALE=0.55`,
> `PIPER_SENTENCE_SILENCE=0.35`), so its voice is unchanged; espeak just uses its
> own default speed. **(2) the lookahead buffer is raised from 1 to
> `MAX_LOOKAHEAD = 3`** — up to three *upcoming* cues are synthesized and held in
> the background, so the heavier Qwen voice (slower synthesis) can't stall the
> reader between cues; the server's playhead is still the single source of truth
> and only `continue` advances it (M1.5), so a held cue is played exactly once, in
> order. The two style-mechanism tests came out with it → suite **330 pass** (was
> 332), `transport.js` esprima-clean._
>
> _**M8 follow-up 2 (same session, before the manual check).** Four small
> **settings-panel** refinements around the Qwen `instruct` box: **(1) the current
> instruct is shown *outside* the typing box** — a read-only line (`#qwen-instruct-current`,
> "Current: …") under the box, so a pending edit is never confused with what is
> actually being spoken. **(2) the whole instruct block disappears with 0.6B** —
> label + typing box + Apply + the current line are wrapped in `#qwen-instruct-block`
> and simply hidden (not greyed) when the selected model has `supports_instruct:
> false`; the old "0.6B does not use style instructions" note (and its `.warn` CSS)
> came out with it. **(3) an Apply button confirms the typing box** — the textarea no
> longer auto-sends on `change`; it sends `set_qwen_instruct` only when **Apply** is
> clicked, so edits take effect from the *next* cues; a `state` frame overwrites the
> box only when it is not focused, protecting un-applied edits. **(4) consistent top
> padding between each field's box and the next field's title** — every `.set-group`
> label now carries a uniform `margin-top: 12px` (zeroed for a group's first title),
> with `#qwen-group` / `#qwen-instruct-block` adding their own top padding, so the
> stacked Qwen fields (and the vision group's) no longer sit flush. Viewer-only →
> +0 tests; suite still **330 pass**, `transport.js` esprima-clean._

### v0.4.0 - Qwen3-TTS as an in-app add-on (downloaded, not bundled)  _status: [x] done · tagged **v0.4.0** + fixes **v0.4.1**/**v0.4.2**/**v0.4.3**/**v0.4.4**/**v0.4.5**/**v0.4.6** · awaiting your check_
- [x] make Qwen3-TTS available in the **packaged binary** without bundling the ~5 GB ML stack — unpacked it would blow past GitHub's **2 GiB per-release-asset limit**, so it can never ship inside the AppImage / .deb / .exe — as a runtime, machine-detected, checksum-verified add-on:
  - **`voice/qwen_install.py`** — a pure-stdlib in-app installer: the machine probe (an NVIDIA GPU with a CUDA-13-capable driver — ≥ 580.65, Turing+ compute cap ≥ 7.5 — gets the **CUDA** build; everything else the **CPU** build; Apple Silicon the **MPS** build), a free-disk check, sha256-verified wheel downloads, extraction into the user data dir (`~/.local/share/OwnVoiceReader/qwen`, `OWNVOICEREADER_QWEN_DIR` override), the marker as the install's source of truth, idempotence + partial-install repair + removal — every failure a clean `QwenInstallError` ("degrade, never abort");
  - **`packaging/qwen-lockfiles/`** — five committed manifests (`linux-x86_64-cuda/cpu`, `win-x86_64-cuda/cpu`, `mac-arm64`) with the exact wheel URLs + sha256 + sizes, generated by **`packaging/generate_qwen_lockfiles.py`**: the Linux targets resolve against the glibc-2.39 build host (the same floor the artifacts are pinned to); the Windows/macOS targets are *derived* from the Linux base (pip evaluates `platform_system` markers on the build host, so a straight cross-resolution drags in the Linux-only CUDA stack) — the target's own pins win over the base's versions, torch's Linux-only deps are dropped by name, and a pinned version that predates the platform falls back to the nearest one that ships a wheel, printed loudly;
  - **server** — WS `install_qwen` (a worker thread; `qwen_install` progress frames; the finish carries a fresh `voice` payload so the viewer re-gates itself) + `uninstall_qwen` (a *live* Qwen engine is rebuilt → Piper, so the next cue never hits the removed stack); `_voice_info`'s `qwen` table carries the `install` summary;
  - **viewer** — an **"Install Qwen3-TTS…"** card on the landing screen (offered *before* a paper loads; **once installed it never shows again**), the engine picker lists Qwen3-TTS **only when installed** (it used to show greyed-with-hint), and the Qwen group carries a discreet *remove* link;
  - **engine** — `_load_kwargs()` gains the **MPS branch** (the macOS binary is Apple-Silicon-only; the dtype stays at the model default) and `_ensure_model()` **retries on CPU** when a device-specific load fails; `qwen_tts_installed()` routes through the add-on's `sys.path` hook, so a runtime install is seen immediately and on every start;
  - **packaging** — the spec bundles `qwen-lockfiles/` into the binary; the **CI artifact matrix is unchanged** (the binaries stay lean — no separate Qwen editions);
  - the voice **model weights stay a separate first-use download** (~4.5 GB from Hugging Face) — never part of the add-on;
  - **+26 hermetic tests** (the install lifecycle over `file://` wheels — real download/checksum/extract/marker, the CUDA-13 gates, the target matrix, every guard, the WS frames; the MPS kwargs + the CPU retry) → suite **356 pass**; `transport.js` esprima-clean.

> 📝 comment: _**v0.4.0 done 2026-12-13 — committed + tagged `v0.4.0`; awaiting your CI check.**_ Your calls, as made: **(1)** the install stays fully *after* the app is running — offered as an option **before a paper loads** (the landing card), and Qwen is shown **only when available** on every path (binary included); **(2)** macOS targets **MPS** (the binary is Apple-Silicon-only; there is no CUDA on macOS); **(3)** mechanism **B** — committed lockfiles + wheel extraction (no pip inside the binary); **(4)** the model is **never packaged** and stays a first-use download; **(5)** once Qwen is installed the install button **never shows again**. The version bumps `0.3.1` → `0.4.0` (tagged `v0.4.0` to trigger the CI build — this release *is* the version bump, not a new milestone). **Live-verified on this box (2026-12-13):** the real installer ran under the system Python 3.12 against the real lockfile — probe → `linux-x86_64-cuda`, 107 wheels / 3.3 GB downloaded + sha256-verified + extracted (6.4 GB) in **53 s**, then `torch 2.14.1+cu130` + `qwen_tts` imported **from the extracted dir** with `cuda available: True` (RTX 5070) and `_load_kwargs()` → `cuda:0` + bfloat16 (the two warnings it prints — a missing system `sox` binary and no flash-attn — are benign: neither is required). **Remaining manual checks:** the install button + a real listen through the app UI, the MPS path on a Mac, and the Windows path — CI cannot validate any of them (no GPU / no mac / no win runner here)._
>
> _**v0.4.0 follow-up — re-released as `v0.4.1`.**_ Your check (.deb / AppImage / Windows) found the landing card missing: a fresh launch was purely REST — the WS only connected once a paper loaded — so `hello` never arrived to gate the card (and its button had no socket). The landing now connects the transport at boot, with the reader-specific status side-effects (`onopen` "press Play" · the `hello` zero-cue branch · the `notice` frame) landing-guarded; live-smoked (hello-first frame order + the bare-launch install flow + the `/api/info` payload). The v0.4.0 CI race fix (queued pre-handshake vision push) rode along in `97f4bcb`; suite **357 pass**._
>
> _**v0.4.0 follow-up 2 — re-released as `v0.4.2`.**_ Your checks found the real bugs; a **CI-equivalent frozen repro** (clean cp312 venv build + the installed add-on + a cold model cache) pinned them down and verifies the fixes end-to-end — the first cue synthesized to audio (event + a 253 KB WAV frame, zero TTS warnings): **(1) the .deb cue-skips** — `from qwen_tts import …` died on `No module named 'pickletools'`: PyInstaller bundles only the stdlib the *base* app reaches, and the add-on's chain reaches others — the spec now force-includes the add-on's committed **stdlib footprint** (`packaging/qwen_stdlib_imports.txt`, 254 modules, traced end-to-end); **(2) the repro's next layer** — `zipfile.extractall` **drops the wheel entries' exec bits**, so triton's `ptxas` extracted without `+x` (`PermissionError` on every GPU box once the import was fixed) — the installer now **restores each member's unix mode**; **(3) macOS/Windows downloads died on the certificate check** (the frozen app has no system CA store for the bundled OpenSSL — Linux has one, which is why it worked) — `_download` verifies against **certifi** (bundled via the vision extra) and names the exception type in the message; **(4) the source-run broke after the add-on install** — the cp312 add-on dir was prepended unconditionally and its C-extensions cannot import inside a cp313 interpreter — `ensure_qwen_path` now **skips an add-on built for another Python** (the card disables with the pip hint; `install_qwen` refuses); **(5) dev-machine builds shipped 6.6 GB** — PyInstaller *bundled* the whole qwen stack when the build env had `[qwen]` (CI's clean env never did) — the spec now **excludes** it (the add-on is its job at runtime; the lean binary is back to ~1.3 GB); **(6) misleading diagnostics** — `_ensure_model` tells `ModuleNotFoundError("qwen_tts")` ("not installed") apart from a dependency import failure (**the real cause rides the notice** — the fix that made (1) findable). +9 hermetic tests → suite **366 pass**. If you installed the add-on under v0.4.0/v0.4.1, remove + re-install it once (the old extraction lacks the exec bits); v0.4.2 installs are correct._
>
> _**v0.4.0 follow-up 3 — re-released as `v0.4.3`.**_ Your check (.deb: Qwen *found* but every cue still skipped; Windows: installed but the model run failed the same way) + your call — *"if it's a download not finished problem a progress bar should be added on the first run download."* The first-use **voice-model** download (the one-time multi-GB weights fetch, separate from the add-on) used to block the first cue **in silence**, and on failure ended in a bare `skipped (voice unavailable)` with the cause only in the log. Two fixes: **(1) the download is now visible** — the engine tracks the model lifecycle (`idle`→`downloading`→`ready`/`failed`) and reports progress (`model_progress()`: a HF-cache byte scan + a cached, best-effort HF-API total → percent), the stream pushes `qwen_model` frames from a per-connection watcher, and the viewer shows a **progress bar** (percent + MB; an indeterminate sweep when the total is unknown) — so a cold first run *shows* the weights arriving instead of stalling; **(2) a voice failure is now named** — the orchestrator keeps the real `TtsUnavailable` cause (`_tts_last_error`) and the cue's NOTICE carries it (`skipped (voice unavailable: …)` + `meta.tts_error`), so a broken download is diagnosable **from the screen**, not just the log. +5 hermetic tests (the lifecycle, the progress dict, the byte counter, the named NOTICE, the WS `qwen_model` frame) → suite **371 pass**; `model_progress()` live-verified against this box's real 4.3 GB cache (percent resolved `None`→`100.0` as the HF total landed). The underlying download/load failure on your machines is **not yet root-caused** — this release makes it *visible*; your next check's notice will name it._
>
> _**v0.4.0 follow-up 4 — re-released as `v0.4.4`.**_ Your Windows check keeps failing on the add-on's stack and the causes never reached the log — the messages you saw were the viewer's colored lines, and the file had no counterpart. Two fixes: **(1) the log is size-capped** — the windowed log stream trims itself **in place** once it passes **1 MB** (a marker line records the trim; the append-mode fd keeps writing at the new EOF, so it holds on every platform with a live writer) and an oversized file is trimmed at open — it can never grow without bound; **(2) every viewer-visible message is mirrored into the log at its send site** — the NOTICE's **full cause** (the UI string truncates at 160 chars), the `qwen_model` **failed** frame, the add-on install/uninstall outcomes, the engine-fallback notice — so the next Windows/macOS failure names its real cause in `%LOCALAPPDATA%\OwnVoiceReader\logs\OwnVoiceReader.log` / `~/Library/Logs/OwnVoiceReader/logs`. +4 tests (trim-at-open, trim-while-writing, small-file untouched, the NOTICE mirror) → suite **375 pass**; proven on a **locally-built frozen binary** (the CI-equivalent pipeline green: cold-cache weights download → first cue to audio; a simulated `No module named 'cmath'` stack failure put all three mirror lines in the windowed log). The Windows/macOS root cause is still **open** — this release makes it *readable from the file*._
>
> _**v0.4.0 follow-up 5 — re-released as `v0.4.5`.**_ The v0.4.4 log mirrors **caught the Windows cause on the first try**: `[WinError 126] … Error loading "…\torch\lib\shm.dll" or one of its dependencies` — and the PE import tables (dumped from the lockfile's own sha256-verified wheel) + your three machine checks + [pytorch/pytorch#199106] root-caused it: **torch 2.13+'s `torch_cpu.dll` imports `VCRUNTIME140_THREADS.dll`** (C11 `<threads.h>`), which only ships with the **VC++ Redistributable 14.38+** — and torch's own pre-check probes only the older trio (`vcruntime140`/`msvcp140`/`vcruntime140_1`, present in every 14.x redist), so an older machine fails with a bare 126 blaming `shm.dll` (the first in glob order that depends on `torch_cpu.dll`), with no hint. Your box confirmed it (all 9 add-on DLLs present — extraction complete; `VCRUNTIME140_THREADS.dll` absent; Win10 build 26200) and **installing the latest Redist made it work** (download + first run + voice playback). Three fixes so no user meets that 126 again: **(1)** a Windows DLL-load failure (`WinError 126`/`1114`/"Error loading") carries the **remedy on the error itself** — the notice **and** the log name the Redist (<https://aka.ms/vc14/vc_redist.x64.exe>); **(2)** the install card **gates on the CRT component** — a machine that could never run the stack disables the button with that reason instead of offering a 6 GB install; **(3)** the NOTICE's on-screen truncation is raised 160 → 400 so cause **and** remedy are fully visible (the log always had the full string). +5 hermetic tests (the remedy on the real error shape, Windows-only gating, the CRT probe's real failure path, the card gate) → suite **380 pass**._
>
> _**v0.4.0 follow-up 6 — re-released as `v0.4.6`.**_ Your macOS check found two defects; the crash report + windowed log root-caused both. **(1) Qwen never loaded** — the add-on's `torch` died on `No module named 'cmath'`, and the per-cue retries then surfaced as `RpcBackendOptions … already defined` (a half-registered pybind11 type — **one root cause, two symptoms**): the committed **stdlib footprint** (`packaging/qwen_stdlib_imports.txt`) is **Linux-traced** yet feeds the spec's `hiddenimports` on *every* platform, and `cmath` — which the macOS stack reaches — was never in it. (The lockfiles are a separate per-target *wheel* manifest — committed and resolved for mac; never the cause.) Fixed: `cmath` plus the C-extensions the torch/numpy/librosa stack reaches on macOS (`math`, `array`, `binascii`) — 254 → **258** modules — and the file header now records the platform caveat. **(2) a segfault on every ⌘Q** — torch registers a C++ **static destructor** (`unordered_map<type_index, THPPointer<…>>`) that `exit()` runs *after* the interpreter is torn down → `type_dealloc` → SIGSEGV ([pytorch/pytorch#23540], [#101185] — open since 2019; no torch flag/env-var suppresses it). Fixed app-side: the window's close path now flushes the log and leaves through **`os._exit(0)`** — after the temp-dir cleanup + server stop have run — so libc never runs torch's destructors. Suite **380 pass** (the tests never reach the hard-exit tail — they monkeypatch the window or force `start()` to fail)._


---

## 3. File / module layout (create as you go)

```
ownvoicereader/
├─ ingest/
│  ├─ pdf_source.py      [ ]
│  ├─ text_extractor.py  [ ]
│  ├─ ocr.py             [ ]
│  ├─ figure_table.py    [ ]
│  └─ reading_order.py   [ ]
├─ model.py              [ ]   # ReadingDocument, Block, Reference, ReadingEvent
├─ reader/
│  ├─ references.py      [ ]
│  ├─ timeline.py        [ ]   # "right-moment" engine
│  ├─ orchestrator.py    [ ]   # cues + playback + transport
│  └─ sections.py        [x]   # section-aware navigation (M1.5, done)
├─ llm/
│  ├─ client.py          [ ]   # ollama library, streaming, vision
│  ├─ explainer.py       [ ]   # vision figures / grid-summary tables
│  └─ director.py        [ ]   # opt-in LLM timing (--director)
├─ voice/
│  ├─ tts_engine.py      [ ]   # Piper / espeak-ng — local, cloud-free TTS
│  ├─ styles.py          [ ]   # 4 presets + override
│  └─ player.py          [ ]   # browser audio (default) / system audio
├─ server/
│  ├─ app.py             [ ]   # FastAPI/uvicorn, 127.0.0.1, open browser
│  ├─ api.py             [ ]   # REST: start/stop/pause/skip/model/voice/style
│  └─ stream.py          [ ]   # WebSocket/SSE events + audio framing
├─ viewer/
│  ├─ index.html         [ ]   # PDF.js render + controls
│  └─ transport.js       [ ]   # WS/SSE client + audio + controls
├─ config.py             [ ]
└─ cli.py               [ ]   # `ownvoicereader` entry: open viewer / --auto headless

pyproject.toml          [ ]   # console_scripts: ownvoicereader ; extras
tests/                  [ ]
```

> 📝 comment: _(any file you'd add / rename / drop)_

---

## 4. Unified `Block` shape (the "interchangeable" contract)

```
Block(id, kind: Text|Figure|Table, source: text|ocr,
      text: str, image: bytes|None, page: int, bbox,
      caption: str|None, table_grid: 2D list|None)
```
Text and OCR feed this **same** shape, so the reader never branches on origin.

> 📝 comment:

---

## 5. Risks & mitigations
- **Reading-order / columns** in multi-column papers → #1 correctness risk for "right moment." Mitigation: validate on the sample paper from §1.3.
- **Vision availability** → not every LLM sees images → A2 caption+context fallback is **mandatory**.
- **Audio latency / interruptibility** → streamed chunks + HTML5 audio (A9) keep pause/stop instant.
- **Dependency weight** → keep core light; gate heavy deps behind extras.
- **Explanation length** → explainer prompts force *spoken*, short output (no LaTeX/markdown).
- **Server hygiene** → `127.0.0.1` only, fixed default port 6767 (0 = random), local-only default (A13).

> 📝 comment: _(risks you'd add)_

---

## 6. Definition of done (v1 exit = M0–M5)

`ownvoicereader paper.pdf` opens a local viewer where you can read the **whole paper**
(jumping between its sections) aloud in a chosen voice/style + LLM, get figure/table
explanations
at first reference, and control playback — with **zero cloud required** when using
Ollama + local TTS/OCR.

> 📝 comment: _(what else must be true for "done"?)_

---

## 7. Sign-off

- [x] Section 1 decisions reviewed
- [x] §1.3 open questions answered
- [x] Sample paper chosen (§1.3): `test_pdfs/3799682.3840189.pdf` (FranKGraphBench, 6pp, 4-col)
- [x] M0 complete — viewer + server + UI upload (2026-11-24)
- [x] M1 complete — text reader: 2-col extract → reading order → Piper TTS → streamed WAV audio → pause/resume/stop/skip/replay (2026-11-24)
- [~] **M1.5 Checkpoint 1 (playback integrity) done — awaiting your listen** (2026-11-24). Fixed the **chunker sentence-drop** (~40% word loss on the Springer front-matter block, incl. the abstract opening+middle), the **pause/resume lookahead drop**, **cue-granular skip/replay** (now client-side, predictable), and a latent **TTS-failure stall**. 20 tests pass; live read-through confirms the abstract sentence is now spoken. **Checkpoint 2 (section-aware navigation + spoken section names) is planned and awaiting your go-ahead.**
- [ ] Ready to start **M2** (figures & tables + LLM explainer + first-reference `EXPLAIN` timeline)

> 📝 comment: _M1 done (smoke test → M1.5 defects fixed). espeak-ng→Piper pivot. A6: voice+style in M1, LLM model select in M4; A9 in M1; A10 → M2/M4._
