/* OwnVoiceReader viewer transport (M1).
 *
 * M0 responsibilities:
 *   - talk to the server's /api endpoints
 *   - render the loaded PDF with the vendored PDF.js
 *   - page navigation + zoom
 *   - drag-drop / file-open to load a PDF
 *
 * M1 adds the reading transport:
 *   - a WebSocket to /ws that streams reading events + WAV audio
 *   - an HTML5 <audio> element that plays the streamed audio (A9)
 *   - play / pause / stop + section & paragraph navigation controls
 *   - a "now reading" follow-along panel (a lyrics-style transcript — Apple-Music
 *     style: the cue being heard enlarged + high-contrast in the middle, with the
 *     neighbouring cues dimmed around it) + auto page-scroll that follows the
 *     text being spoken (the cue's page). M5 C1 scrapped the PDF overlay
 *     highlight; C3/C4 replaced the old bar + toggleable block with this lyrics
 *     panel, which sits to the right of the paper when the window is wide and
 *     collapses to a single bottom line when it is not.
 */
(function () {
  "use strict";

  // --- DOM refs ----------------------------------------------------------
  const $ = (id) => document.getElementById(id);
  const el = {
    landing: $("landing"),
    reader: $("reader"),
    controls: $("controls"),
    drop: $("drop"),
    openBtn: $("open-btn"),
    fileInput: $("file-input"),
    docInfo: $("doc-info"),
    status: $("status"),
    canvas: $("pdf-canvas"),
    pageInput: $("page-input"),
    pageCount: $("page-count"),
    zoomLabel: $("zoom-label"),
    // M1 UI
    voiceControls: $("voice-controls"),
    btnPlay: $("btn-play"),
    btnStop: $("btn-stop"),
    btnPrevCue: $("btn-prev-cue"),
    btnNextCue: $("btn-next-cue"),
    btnNext: $("btn-next"),
    btnReplay: $("btn-replay"),
    progress: $("progress"),
    voiceSelect: $("voice-select"),
    // M4: live model picker + local-only toggle + "Save settings" button.
    modelSelect: $("model-select"),
    localOnlyChk: $("local-only-chk"),
    saveSettings: $("save-settings"),
    // M4: the Ollama host input + the "Refresh models" button (re-point + re-probe).
    ollamaHost: $("ollama-host"),
    refreshModels: $("refresh-models"),
    // M7: the re-generate explanations button + its filled/total count.
    regenVision: $("regen-vision"),
    regenCount: $("regen-count"),
    // M8: the TTS engine picker + the Qwen3-TTS options (model / speaker /
    // style instruction) shown only when Qwen3-TTS is selected.
    engineSelect: $("engine-select"),
    qwenGroup: $("qwen-group"),
    qwenModelSelect: $("qwen-model-select"),
    qwenSpeakerSelect: $("qwen-speaker-select"),
    qwenInstructBlock: $("qwen-instruct-block"),
    qwenInstruct: $("qwen-instruct"),
    qwenInstructApply: $("qwen-instruct-apply"),
    qwenInstructCurrent: $("qwen-instruct-current"),
    // v0.4.0: the landing's Qwen3-TTS add-on install card (shown only before a
    // paper loads, only while Qwen is NOT installed) + the settings add-on
    // line (where the stack lives + the remove link).
    qwenInstallCard: $("qwen-install-card"),
    qwenInstallBtn: $("qwen-install-btn"),
    qwenInstallStatus: $("qwen-install-status"),
    qwenInstallHint: $("qwen-install-hint"),
    qwenAddonDir: $("qwen-addon-dir"),
    qwenUninstallLink: $("qwen-uninstall-link"),
    // v0.4.3: the first-run voice-model download progress bar (the one-time
    // multi-GB weights fetch that used to block the first cue in silence).
    qwenModelProgress: $("qwen-model-progress"),
    qqmText: $("qqm-text"),
    qqmPct: $("qqm-pct"),
    qqmFill: $("qqm-fill"),
    voiceGroup: $("voice-group"),
    // M5 C5: the settings side bar + its header toggles (☰ settings overlay + the
    // single 📄/📖 panel cycler that swaps PDF ↔ 'now reading' on narrow windows) +
    // the in-card drag-drop + open button (which reuse the landing's hidden input).
    settings: $("settings"),
    burger: $("burger"),
    panelToggle: $("panel-toggle"),
    setDrop: $("set-drop"),
    setOpenBtn: $("set-open-btn"),
    nowSection: $("now-section"),
    lyricsList: $("lyrics-list"),
    lyricsNow: $("lyrics-now"),
    // M5 C6: the figure/table being explained (its cropped image / cell grid),
    // shown in the now-reading panel below the head while an explanation plays.
    lyricsMedia: $("lyrics-media"),
    themeBtn: $("theme-btn"),
    audioOut: $("audio-out"),
  };

  // --- state -------------------------------------------------------------
  let pdfDoc = null;       // pdf.js document
  let pageNum = 1;
  let scale = 1.1;
  let baseScale = 1.1;     // scale used before the user zoomed
  let renderVersion = 0;
  let currentDoc = null;   // the /api/info document object
  let info = null;         // last /api/info payload
  // M4: the user may have typed a host into the input — once they do, a `hello`
  // pre-fill must NOT clobber it (e.g. after a "Change PDF" opens a new connection).
  let hostEdited = false;

  const ctx = el.canvas.getContext("2d");

  // --- helpers -----------------------------------------------------------
  function setStatus(msg, kind) {
    el.status.textContent = msg || "";
    el.status.className = "status" + (kind ? " " + kind : "");
  }

  async function getJSON(url, opts) {
    const resp = await fetch(url, opts);
    if (!resp.ok) {
      const detail = await resp.text().catch(() => "");
      throw new Error(detail || ("HTTP " + resp.status));
    }
    return resp.json();
  }

  // Retry a few times: the browser may open before the server is fully up.
  async function fetchInfo(retries = 6) {
    for (let i = 0; i < retries; i++) {
      try {
        const data = await getJSON("/api/info");
        return data;
      } catch (e) {
        if (i === retries - 1) throw e;
        setStatus("connecting to OwnVoiceReader server…", "");
        await new Promise((r) => setTimeout(r, 400));
      }
    }
  }

  function showLanding() {
    el.landing.classList.remove("hidden");
    el.reader.classList.add("hidden");
    el.controls.classList.add("hidden");
  }

  function showReader() {
    el.landing.classList.add("hidden");
    el.reader.classList.remove("hidden");
    el.controls.classList.remove("hidden");
  }

  function renderDocInfo(info) {
    const doc = info.document || {};
    let html = "";
    if (doc.title) html += '<div class="title">' + escapeHtml(doc.title) + "</div>";
    html += '<div>' + (doc.page_count || "?") + " pages · " +
            (doc.block_count || 0) + " blocks";
    if (info.providers && info.providers.length) {
      info.providers.forEach((p) => {
        html += ' <span class="badge env" title="detected in your OS environment">' +
                escapeHtml(p) + "</span>";
      });
    }
    el.docInfo.innerHTML = html;
  }

  function escapeHtml(s) {
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/\u0022/g, "&quot;");
  }

  // --- PDF.js rendering --------------------------------------------------
  async function loadPdf() {
    if (typeof window.pdfjsLib === "undefined") {
      setStatus("PDF.js failed to load", "err");
      return;
    }
    setStatus("loading PDF…");
    try {
      window.pdfjsLib.GlobalWorkerOptions.workerSrc =
        "/viewer/vendor/pdfjs/pdf.worker.min.js";
      const resp = await fetch("/pdf", { headers: { Accept: "application/pdf" } });
      if (!resp.ok) throw new Error("no PDF served (HTTP " + resp.status + ")");
      const buf = await resp.arrayBuffer();
      pdfDoc = await window.pdfjsLib.getDocument({ data: new Uint8Array(buf) }).promise;

      pageNum = 1;
      el.pageCount.textContent = String(pdfDoc.numPages);
      el.pageInput.max = pdfDoc.numPages;
      el.pageInput.value = "1";

      showReader();
      // M5 C7: open fitted to the screen width by default (instead of a fixed
      // 110%) — the user picked "fit to screen" as the default zoom on open.
      await fitToContainer();
      setStatus("ready — " + pdfDoc.numPages + " pages", "ok");
    } catch (e) {
      setStatus("could not render PDF: " + e.message, "err");
    }
  }

  async function renderPage() {
    if (!pdfDoc) return;
    const my = ++renderVersion;
    try {
      const page = await pdfDoc.getPage(pageNum);
      if (my !== renderVersion) return; // a newer render superseded this one

      const viewport = page.getViewport({ scale });
      const dpr = window.devicePixelRatio || 1;
      el.canvas.width = Math.floor(viewport.width * dpr);
      el.canvas.height = Math.floor(viewport.height * dpr);
      el.canvas.style.width = Math.floor(viewport.width) + "px";
      el.canvas.style.height = Math.floor(viewport.height) + "px";
      const transform = dpr !== 1 ? [dpr, 0, 0, dpr, 0, 0] : undefined;

      const task = page.render({ canvasContext: ctx, viewport, transform });
      await (task.promise ? task.promise : task);
      if (my !== renderVersion) return;

      el.pageInput.value = String(pageNum);
      el.zoomLabel.textContent = Math.round(scale * 100) + "%";
    } catch (e) {
      setStatus("render error: " + e.message, "err");
    }
  }

  function gotoPage(n) {
    if (!pdfDoc) return;
    pageNum = Math.min(Math.max(1, n), pdfDoc.numPages);
    renderPage();
  }

  function setScale(s) {
    scale = Math.min(4, Math.max(0.3, s));
    renderPage();
  }

  function fitToContainer() {
    if (!pdfDoc) return;
    pdfDoc.getPage(pageNum).then((page) => {
      const base = page.getViewport({ scale: 1 });
      const wrap = document.getElementById("pdf-wrap");
      const avail = wrap.clientWidth - 32; // padding
      scale = Math.max(0.3, Math.min(4, avail / base.width));
      renderPage();
    });
  }

  // --- drop zone / file open --------------------------------------------
  async function uploadFile(file) {
    if (!file) return;
    setStatus("uploading " + file.name + "…");
    const form = new FormData();
    form.append("file", file);
    try {
      const data = await getJSON("/api/load", { method: "POST", body: form });
      await onDocument(data);
    } catch (e) {
      setStatus("upload failed: " + e.message, "err");
    }
  }

  function wireDropZone() {
    el.openBtn.addEventListener("click", () => el.fileInput.click());
    // M5 C5: the in-card "Open a PDF…" button reuses the same hidden file input.
    if (el.setOpenBtn) el.setOpenBtn.addEventListener("click", () => el.fileInput.click());
    el.fileInput.addEventListener("change", (e) => {
      const f = e.target.files && e.target.files[0];
      if (f) uploadFile(f);
      e.target.value = ""; // allow re-selecting the same file
    });

    // Both the landing drop zone and the in-card drop zone accept a dropped PDF.
    const dropTargets = [el.drop, el.setDrop].filter(Boolean);
    ["dragenter", "dragover"].forEach((ev) =>
      dropTargets.forEach((t) => t.addEventListener(ev, (e) => {
        e.preventDefault();
        t.classList.add("dragover");
      })));
    ["dragleave", "drop"].forEach((ev) =>
      dropTargets.forEach((t) => t.addEventListener(ev, (e) => {
        e.preventDefault();
        t.classList.remove("dragover");
      })));
    dropTargets.forEach((t) => t.addEventListener("drop", (e) => {
      const f = e.dataTransfer.files && e.dataTransfer.files[0];
      if (f) uploadFile(f);
    }));
  }

  // =====================================================================
  // M1: the reading transport (WebSocket + audio + controls)
  // =====================================================================
  let reader = null;

  // M8: the lookahead buffer — up to this many *upcoming* cues are synthesized
  // and held in the background, so a slower engine (Qwen3-TTS) can't stall the
  // reader between cues. The server's playhead is the single source of truth and
  // only `continue` advances it (M1.5), so a held cue is still played exactly
  // once, in order.
  const MAX_LOOKAHEAD = 3;

  class Reader {
    constructor() {
      this.ws = null;
      this.state = "idle";       // idle | playing | paused | stopped | done
      this.playing = false;
      this.queue = [];           // pending Audio objects (lookahead buffer)
      this.current = null;       // the Audio currently playing
      // M5 C1: each queued Audio carries the event + transcript line that
      // produced it, so "now reading" can be keyed to *playback start* rather
      // than to when the event arrived — the lookahead can make the server
      // *produce* the next cue a beat before it is actually heard.
      this._pendingAudioEvent = null;
      this._pendingLine = null;
      // M5 C6: the figure/table currently shown below the transcript; its target
      // dedupes re-renders so the many body chunks of one long description
      // rebuild the media once, not per chunk.
      this._mediaTarget = null;
      this.waitingForCue = false;
      this.expectingAudio = false;
      this.audioMeta = null;
      this._jumping = false;   // a section jump is in flight (hold stale cues)
      this.cueCount = 0;
      this.pos = 0;
      this.voice = null;
      this.vision = null;
      // M4: live settings (mirrored onto the UI; sent back on a `state` frame).
      this.model = null;
      this.localOnly = true;
      // M8: the TTS engine + its Qwen3-TTS settings (mirrored from the state
      // frame; the engine's option tables ride on the `voice` payload).
      this.ttsEngine = "piper";
      this.qwenModel = null;
      this.qwenSpeaker = null;
      this.qwenInstruct = null;
      this._qwenModels = [];
      // v0.4.0: a Qwen3-TTS add-on install is in flight (the landing card disables
      // while it runs; the `qwen_install` frames re-gate it).
      this._qwenInstalling = false;
      this.onStatus = null;
      this.reconnectAttempts = 0;
      this._reconnectGaveUp = false;
    }

    connect() {
      const proto = location.protocol === "https:" ? "wss" : "ws";
      const wsUrl = proto + "://" + location.host + "/ws";
      this.ws = new WebSocket(wsUrl);
      this.ws.onmessage = (e) => this.onMessage(e);
      this.ws.onopen = () => {
        this.reconnectAttempts = 0;
        this._reconnectGaveUp = false;
        // v0.4.0: a landing connection (no document yet) stays silent — boot's
        // "no document loaded" message owns the status line there.
        if (currentDoc) {
          setStatus("connected — press Play (Space) to read the paper aloud", "ok");
        }
      };
      // A closed socket is common (a brief blip, or the user reloading the
      // page after a server restart). Retry in place a few times with
      // backoff instead of nuking the whole page — that previously produced an
      // infinite reload loop. We give up after a handful of tries so a truly
      // dead server surfaces an error the user can act on.
      this.ws.onclose = () => {
        if (this._reconnectGaveUp) return;
        this.reconnectAttempts = (this.reconnectAttempts || 0) + 1;
        if (this.reconnectAttempts >= 5) {
          this._reconnectGaveUp = true;
          setStatus("connection lost — press Play or reload to retry", "err");
          return;
        }
        const delay = 500 * this.reconnectAttempts;
        setStatus(`connection closed — retrying in ${delay / 1000}s…`, "");
        setTimeout(() => this.connect(), delay);
      };
      this.ws.onerror = () => setStatus("connection error", "err");
    }

    send(obj) {
      if (this.ws && this.ws.readyState === WebSocket.OPEN) {
        this.ws.send(JSON.stringify(obj));
      }
    }

    onMessage(e) {
      if (typeof e.data !== "string") {
        this.onBinary(e.data);
        return;
      }
      let msg;
      try { msg = JSON.parse(e.data); } catch (_) { return; }
      switch (msg.type) {
        case "hello":
          this.onHello(msg);
          break;
        case "event":
          this.onEvent(msg.event);
          break;
        case "audio":
          this.expectingAudio = true;
          this.audioMeta = msg;
          break;
        case "end":
          this.onEnd();
          break;
        case "state":
          this.onState(msg);
          break;
        case "vision":
          // M4: a `set_ollama_host` reply — the fresh probe repopulates the picker
          // + badge and reflects the host the reader now points at.
          this.onVisionRefresh(msg);
          break;
        case "vision_explain":
          // M7: the re-generate button's lifecycle — replied to a click and
          // pushed again when the background run finishes (no reload needed).
          this.onVisionExplain(msg);
          break;
        case "qwen_install":
          // v0.4.0: the Qwen3-TTS add-on install progress / result.
          this.onQwenInstall(msg);
          break;
        case "qwen_model":
          // v0.4.3: the first-run voice-model download / load progress (and its
          // failure) — drives the progress bar so the multi-GB weights fetch is
          // never a silent stall.
          this.onQwenModel(msg);
          break;
        case "notice":
          this.addTranscript(msg.text, "notice");
          // v0.4.0: on a fresh launch (no document) the landing owns the
          // status line — the server's "no document loaded" notice would only
          // restate it (with a "press play" hint that has no button there).
          if (currentDoc) setStatus(msg.text, "ok");
          break;
        case "error":
          setStatus("error: " + msg.text, "err");
          break;
      }
    }

    onHello(msg) {
      this.cueCount = msg.cue_count || 0;
      this.voice = msg.voice || { available: false };
      this.vision = msg.vision || { available: false, installed: false, model: null, models: [] };
      // M4: the current live settings come from the orchestrator's status frame.
      const st = msg.state || {};
      this.model = st.llm_model || this.vision.model || null;
      this.localOnly = st.local_only !== undefined ? st.local_only : true;
      if (el.localOnlyChk) el.localOnlyChk.checked = this.localOnly;
      // M8: the TTS engine + its Qwen3-TTS settings ride on the state frame
      // too (defaults resolved server-side), so a reconnect resyncs them.
      this.ttsEngine = st.tts_engine || "piper";
      this.qwenModel = st.qwen_model || null;
      this.qwenSpeaker = st.qwen_speaker || null;
      this.qwenInstruct = st.qwen_instruct;
      this.updateVoiceUI();
      this.updateEngineUI();
      // v0.4.0: the landing's install card — shown only while Qwen is NOT installed.
      this.updateQwenInstallUI();
      this.updateModelUI();
      this.updateVisionUI();
      // M7: the re-generate button's status rides on the hello `state` frame
      // (the orchestrator's status()), so a reconnect resyncs it — a run left
      // in flight by the previous connection shows as running, not stale green.
      this.setVisionExplain(st.vision_explain);
      if (el.saveSettings) el.saveSettings.disabled = false;
      // M4: pre-fill the Ollama host from where the client actually points (the
      // vision info carries the effective host); enable the input + "Refresh".
      // Don't clobber a host the user has typed — a "Change PDF" reconnection would
      // otherwise wipe it.
      if (el.ollamaHost) {
        el.ollamaHost.disabled = false;
        if (!hostEdited) {
          el.ollamaHost.value = this.vision.host || el.ollamaHost.placeholder;
        }
      }
      if (el.refreshModels) el.refreshModels.disabled = false;
      if (!msg.doc) {
        // v0.4.0: a fresh launch (no document) — the landing owns the status
        // line; hello only syncs the voice/vision/settings underneath and
        // gates the Qwen install card.
        this.enableControls(false);
      } else if (this.cueCount === 0) {
        this.enableControls(false);
        setStatus("no readable text found in this PDF", "err");
      } else {
        this.enableControls(true);
        setStatus(`${this.cueCount} segments ready · voice: ${
          this.voice.available ? this.voice.engine : "unavailable"}`,
          this.voice.available ? "ok" : "");
      }
    }

    onEvent(ev) {
      // Hold stale cues produced by a `continue` that was in flight *before* a
      // section jump — the jump's `state` frame resyncs the counter + section.
      if (this._jumping) return;
      // Append the cue's transcript line now, but DO NOT mark it "current" or move
      // "now reading" yet. With the lookahead buffer the server can *produce* the
      // next cue a beat before it is actually heard, so keying "now reading" off the
      // event is what made it jump to the next cue too soon (M5 C1). Instead the line
      // becomes "current" — and "now reading" (text / section chip / counter /
      // PDF page) follows it — when its audio *starts playing* (pump), or
      // immediately for cues that produce no audio (a notice, or voice-off mode).
      const line = this.addTranscript(ev.text, this._lineClass(ev));
      const hasAudio = ev.type !== "notice" && this.voice && this.voice.available;
      if (hasAudio) {
        // Stash the event + its transcript line for the audio that's coming; pump()
        // keys "now reading" to it when that audio actually starts to play.
        this._pendingAudioEvent = ev;
        this._pendingLine = line;
      } else if (ev.type === "notice") {
        // A TTS failure: the cue produced no sound, so keep "now reading" on the
        // last *heard* cue — but its position did advance, so update the counter,
        // section chip, and PDF page (not the now-reading text), then pull the next
        // cue so the stream doesn't stall on a cue that produced no sound.
        this._setNowReading(ev, null, false);
        this.waitingForCue = false;
        this.maybeFetchMore();
      } else {
        // No TTS (voice-off mode): nothing will be *heard*, so show this cue as
        // "now reading" the moment it arrives, the way the reader advanced before.
        this._setNowReading(ev, line);
      }
    }

    // A transcript line class (M2.5). Explanation units are tagged with
    // `meta.phase` ("start"/"body"/"end"); we style them distinctly so the
    // listener can see where the reader diverts to explain a figure/table and
    // when it returns. Markers ("Now, a closer look…" / "Back to the text.") are
    // bolder than the body they bracket.
    _lineClass(ev) {
      if (ev.type === "notice") return "notice";
      const phase = ev.meta && ev.meta.phase;
      if (phase === "start" || phase === "end") return "explain-marker";
      if (phase === "body") return "explain";
      return "";
    }

    onBinary(data) {
      if (this._jumping || !this.expectingAudio) return;
      this.expectingAudio = false;
      const blob = new Blob([data], { type: "audio/wav" });
      const url = URL.createObjectURL(blob);
      const audio = new Audio(url);
      // M5 C1: bind this Audio to the event + transcript line that produced it, so
      // pump() can key "now reading" to *this* audio starting to play.
      audio._event = this._pendingAudioEvent;
      audio._line = this._pendingLine;
      this._pendingAudioEvent = null;
      this._pendingLine = null;
      this.queue.push(audio);
      // A cue fully arrived: we may fetch the next one (lookahead).
      this.waitingForCue = false;
      this.pump();
      this.maybeFetchMore();
    }

    // Play from the queue; when it empties, fetch the next cue (lookahead).
    pump() {
      if (!this.playing) return;
      if (this.current) return;
      if (this.queue.length) {
        const cue = this.queue.shift();
        // M5 C1: wire the *critical* audio path FIRST — the onended callback that
        // advances to the next cue, then play() — so a failure in the purely
        // cosmetic "now reading" update below can never stall the reader. That
        // coupling was the C1 regression: an update that threw or hung left
        // this.current set-but-unplayed, so onended never fired, the next cue
        // never came up, and cues were dropped.
        cue.onended = () => {
          this.current = null;
          this.pump();
          this.maybeFetchMore();
        };
        this.current = cue;
        try { cue.play(); } catch (_) { /* autoplay may be blocked */ }
        // M5 C1: key "now reading" (text / section chip / counter / PDF page /
        // transcript current line) to the cue that is now being heard.
        // It is guarded because it is cosmetic and must not be able to break the
        // audio pump — a throw here must not drop the next cue.
        try {
          this._setNowReading(cue._event, cue._line);
        } catch (err) {
          console.warn("OwnVoiceReader: 'now reading' update failed", err);
        }
        return;
      }
      this.maybeFetchMore();
    }

    maybeFetchMore() {
      if (!this.playing) return;
      if (this.queue.length >= MAX_LOOKAHEAD) return;   // the buffer is full (up to 3 next)
      if (this.waitingForCue) return;
      this.waitingForCue = true;
      this.send({ cmd: "continue" });
    }

    onEnd() {
      this.playing = false;
      this.state = "done";
      this.waitingForCue = false;
      this.enableControls(true); // allow replay/restart
      el.btnPlay.innerHTML = '<i class="ph ph-play"></i>';
      this.setProgress(this.cueCount, this.cueCount);
      setStatus("finished reading", "ok");
      el.lyricsNow.textContent = "— end of reading —";
      this.hideMedia();
    }

    onState(s) {
      if (s.pos != null) this.pos = s.pos;
      if (s.n != null) this.cueCount = s.n;
      if (s.state) this.state = s.state;
      this.setProgress(s.pos, s.n);
      if (s.voice) { this.voice.voice = s.voice; }
      // M4: a `set_model` / `set_local_only` reply carries the new value back so
      // the picker + toggle resync (and so another tab's choice is reflected).
      if (s.llm_model != null && el.modelSelect) {
        this.model = s.llm_model;
        if (el.modelSelect.value !== s.llm_model) el.modelSelect.value = s.llm_model;
      }
      if (s.local_only != null && el.localOnlyChk) {
        this.localOnly = s.local_only;
        el.localOnlyChk.checked = s.local_only;
      }
      // M8: an engine / Qwen-settings reply carries the new value back so the
      // engine group resyncs (and another tab's choice is reflected). v0.4.0: only
      // mirror an engine the picker actually offers — a saved qwen3-tts
      // preference with the add-on removed already fell back to Piper
      // server-side, and its option is gone from the picker.
      if (s.tts_engine != null && s.tts_engine !== this.ttsEngine) {
        const opt = el.engineSelect
          ? el.engineSelect.querySelector('option[value="' + s.tts_engine + '"]')
          : null;
        if (opt) {
          this.ttsEngine = s.tts_engine;
          el.engineSelect.value = this.ttsEngine;
          this._syncEngineUI();
        }
      }
      if (s.qwen_model != null && el.qwenModelSelect
          && el.qwenModelSelect.value !== s.qwen_model) {
        this.qwenModel = s.qwen_model;
        el.qwenModelSelect.value = s.qwen_model;
        this._syncEngineUI();
      }
      if (s.qwen_speaker != null && el.qwenSpeakerSelect
          && el.qwenSpeakerSelect.value !== s.qwen_speaker) {
        this.qwenSpeaker = s.qwen_speaker;
        el.qwenSpeakerSelect.value = s.qwen_speaker;
      }
      if (s.qwen_instruct != null) {
        this.qwenInstruct = s.qwen_instruct;
        this._renderInstructCurrent();
        // Only overwrite the typing box when it is *not* focused, so a pending
        // (un-applied) edit is never clobbered by a state frame.
        if (el.qwenInstruct && document.activeElement !== el.qwenInstruct
            && el.qwenInstruct.value !== s.qwen_instruct) {
          el.qwenInstruct.value = s.qwen_instruct;
        }
      }
      if (s.section) this.updateSection(s.section);
      // A `next_section`/`prev_section` reply: the server moved the playhead and
      // this `state` frame carries the new section + position. Resync the UI,
      // then resume pulling cues from the new position (the section-start cue
      // speaks its lead-in). Any stale cue still in flight is ignored because we
      // set `_jumping` when the jump started.
      if (this._jumping) {
        this._jumping = false;
        this.updateSection(s.section);
        this.setProgress(s.pos, s.n);
        if (s.n && s.pos >= s.n) {
          this.onEnd();
        } else {
          this.playing = true;
          el.btnPlay.innerHTML = '<i class="ph ph-pause"></i>';
          this.send({ cmd: "resume" });
          this.pump();
          this.maybeFetchMore();
        }
        return;
      }
      // React to explicit state changes coming from the server.
      if (s.state === "stopped") {
        this.playing = false;
        this.current = null;
        this.queue.length = 0;
        this.waitingForCue = false;
        el.btnPlay.innerHTML = '<i class="ph ph-play"></i>';
        el.lyricsNow.textContent = "stopped — ready to play from the start";
        this.setProgress(0, this.cueCount);
      } else if (s.state === "paused") {
        this.playing = false;
        el.btnPlay.innerHTML = '<i class="ph ph-play"></i>';
      } else if (s.state === "playing") {
        el.btnPlay.innerHTML = '<i class="ph ph-pause"></i>';
      }
    }

    // --- controls ------------------------------------------------------
    async play() {
      if (this.state === "done") { this.restart(); return; }
      this.playing = true;
      el.btnPlay.innerHTML = '<i class="ph ph-pause"></i>';
      // `resume` is state-only on the server; we pull each cue with `continue`
      // (via maybeFetchMore), so a resume never produces a cue we already hold.
      this.send({ cmd: "resume" });
      if (this.current && this.current.paused) {
        try { await this.current.play(); } catch (_) {}
      }
      this.pump();
      this.maybeFetchMore();
    }

    pause() {
      this.playing = false;
      if (this.current && !this.current.paused) this.current.pause();
      // KEEP the lookahead: the server's playhead already advanced past it, so
      // discarding it here would skip that cue when we resume. We resume it from
      // the queue instead.
      this.send({ cmd: "pause" });
      el.btnPlay.innerHTML = '<i class="ph ph-play"></i>';
      setStatus("paused", "");
    }

    togglePlay() {
      if (this.playing) this.pause(); else this.play();
    }

    stop() {
      this.playing = false;
      if (this.current) { this.current.pause(); this.current = null; }
      this.queue.length = 0;
      this.waitingForCue = false;
      this._pendingAudioEvent = null;
      this._pendingLine = null;
      this.pos = 0;
      el.btnPlay.innerHTML = '<i class="ph ph-play"></i>';
      this.send({ cmd: "stop" });
      this.setProgress(0, this.cueCount);
      setStatus("stopped — at the start", "");
    }

    restart() {
      this.stop();
      // Small delay so the server resets before we resume.
      setTimeout(() => this.play(), 150);
    }

    // `waitingForCue` is set when a `continue` goes out and cleared when its
    // audio (or end) arrives, in onBinary / onEnd.

    // --- navigation jumps (M1.5 checkpoint 2 + fine-cue jump/rollback) -----
    // Two granularities share one server-side mechanism (`_jump` + a `state`
    // reply): the coarse ⏭ / ⏮ snap to section starts (the user thinks in
    // sections, not ~200-char cues), and the fine ⏩ / ⏪ move exactly one cue
    // (a ~paragraph). Every jump moves the server's playhead — the single
    // source of truth — and the reply's `state` frame resyncs the counter +
    // "now reading" chip (see onState's `_jumping` branch). A *double-click* on
    // ⏮ skips a *whole* section back (`prevSectionSkip` → the section *before* the
    // current one); a single click just re-hears the current section.
    _jump(cmd, statusText) {
      // Stop whatever is playing and clear the stale lookahead queue so a cue
      // produced *before* the jump can't be re-heard. The server moves the
      // playhead and replies with a `state` frame; we hold until it arrives.
      if (this.current) { this.current.pause(); this.current = null; }
      this.queue.length = 0;
      this.waitingForCue = false;
      this.expectingAudio = false;
      this._pendingAudioEvent = null;
      this._pendingLine = null;
      this._jumping = true;
      el.btnPlay.innerHTML = '<i class="ph ph-pause"></i>';
      setStatus(statusText, "");
      this.send({ cmd });
    }

    nextSection() { this._jump("next_section", "jumping to next section…"); }
    prevSection() { this._jump("prev_section", "rolling back to section…"); }
    // Double-click on ⏮: skip back a *whole* section (the section *before* the
    // current one), not a re-hear of the current section's start.
    prevSectionSkip() { this._jump("prev_section_skip", "skipping back a section…"); }
    nextCue() { this._jump("next_cue", "skip to next paragraph…"); }
    prevCue() { this._jump("prev_cue", "back to previous paragraph…"); }

    // Update the "now reading" section chip from a section object
    // ({index, label, kind}). Front-matter kinds (title/abstract/…) show their
    // label as-is; numbered sections get a "§ " prefix.
    updateSection(sec) {
      if (!el.nowSection) return;
      if (!sec || sec.index == null || sec.index < 0) {
        el.nowSection.textContent = "";
        return;
      }
      const kind = sec.kind;
      const prefix = (kind === "section" || kind === "subsection") ? "§ " : "";
      el.nowSection.textContent = prefix + (sec.label || "");
    }

    // --- UI wiring -----------------------------------------------------
    enableControls(enabled) {
      el.voiceControls.classList.toggle("disabled", !enabled);
      [el.btnPlay, el.btnStop, el.btnNext, el.btnReplay,
       el.btnNextCue, el.btnPrevCue].forEach((b) => (b.disabled = !enabled));
    }

    updateVoiceUI() {
      const voices = (this.voice && this.voice.voices) || [];
      if (voices.length) {
        el.voiceSelect.innerHTML = voices.map((v) => `<option value="${v}">${v}</option>`).join("");
        if (this.voice.default_voice) el.voiceSelect.value = this.voice.default_voice;
        el.voiceSelect.disabled = false;
        el.voiceSelect.onchange = () => this.send({ cmd: "set_voice", voice: el.voiceSelect.value });
      } else {
        el.voiceSelect.innerHTML = '<option value="">(local voice)</option>';
        el.voiceSelect.disabled = true;
      }
      // Reflect voice availability in the badge.
      if (!this.voice || !this.voice.available) {
        el.docInfo.insertAdjacentHTML(
          "beforeend",
          ' <span class="badge off" title="No local TTS engine — text only">voice: off</span>');
      } else {
        el.docInfo.insertAdjacentHTML(
          "beforeend",
          ` <span class="badge voice" title="Local voice: ${this.voice.engine}">voice: ${this.voice.engine}</span>`);
      }
    }

    // M8: the TTS engine picker + the Qwen3-TTS options. Piper (core) is
    // always an option; Qwen3-TTS (heavier — a one-time multi-GB model
    // download on first use, slower on CPU) is listed only when its [qwen]
    // extra is installed (`voice.qwen.installed`). When Qwen3-TTS is
    // selected, its model / speaker dropdowns + the style-instruction box
    // appear and the whole Piper voice group hides (Qwen uses *speakers*, not
    // Piper voices). Every change is sent live (a `state` reply resyncs it);
    // "Save" persists it to config.yaml.
    updateEngineUI() {
      if (!el.engineSelect) return;
      const q = (this.voice && this.voice.qwen) || {};
      this._qwenModels = q.models || [];
      if (!this.voice || !this.voice.available) {
        el.engineSelect.disabled = true;
        return;
      }
      // v0.4.0: the Qwen option exists only while the stack is installed — when
      // it is not, the option is *removed* from the picker (never greyed);
      // the landing card offers the install instead. Once installed it stays
      // for good ("never show the button again").
      let qwenOpt = el.engineSelect.querySelector('option[value="qwen3-tts"]');
      if (q.installed) {
        if (!qwenOpt) {
          qwenOpt = document.createElement("option");
          qwenOpt.value = "qwen3-tts";
          qwenOpt.textContent =
            "Qwen3-TTS ⚠ heavier — one-time download, slower on CPU";
          el.engineSelect.appendChild(qwenOpt);
        }
        qwenOpt.disabled = false;
        qwenOpt.title = "Heavier: a one-time multi-GB model download on first use; slower on CPU.";
      } else if (qwenOpt) {
        qwenOpt.remove();
        // A saved qwen3-tts preference with the stack gone: the server already
        // fell back to Piper — mirror that in the picker.
        if (this.ttsEngine === "qwen3-tts") this.ttsEngine = "piper";
      }
      el.engineSelect.disabled = false;
      if (this.ttsEngine) el.engineSelect.value = this.ttsEngine;
      el.engineSelect.onchange = () => {
        this.ttsEngine = el.engineSelect.value;
        this.send({ cmd: "set_tts_engine", engine: this.ttsEngine });
        this._syncEngineUI();   // optimistic: show/hide the Qwen options at once
      };
      // The Qwen model options (the server's table: id + label + whether it
      // supports style instructions).
      if (el.qwenModelSelect) {
        el.qwenModelSelect.innerHTML = this._qwenModels.map((m) =>
          `<option value="${escapeHtml(m.id)}">${escapeHtml(m.label || m.id)}</option>`).join("");
        el.qwenModelSelect.disabled = false;
        if (this.qwenModel) el.qwenModelSelect.value = this.qwenModel;
        el.qwenModelSelect.onchange = () => {
          this.qwenModel = el.qwenModelSelect.value;
          this.send({ cmd: "set_qwen_model", model: this.qwenModel });
          this._syncEngineUI();
        };
      }
      // The Qwen speaker options — "Speaker (Native language)", the voice
      // description as the tooltip (the server's speaker table).
      if (el.qwenSpeakerSelect) {
        const speakers = q.speakers || [];
        el.qwenSpeakerSelect.innerHTML = speakers.map((s) =>
          `<option value="${escapeHtml(s.name)}" title="${escapeHtml(s.description || "")}">` +
          `${escapeHtml(s.name)} (${escapeHtml(s.native || "")})</option>`).join("");
        el.qwenSpeakerSelect.disabled = false;
        if (this.qwenSpeaker) el.qwenSpeakerSelect.value = this.qwenSpeaker;
        el.qwenSpeakerSelect.onchange = () => {
          this.qwenSpeaker = el.qwenSpeakerSelect.value;
          this.send({ cmd: "set_qwen_speaker", speaker: this.qwenSpeaker });
        };
      }
      // The style-instruction box (a short natural-language description of the
      // tone). It is *not* sent live any more: the user types, then clicks
      // **Apply** to confirm it for the next cues. The read-only line under the
      // box shows the *current* (active) instruct, so a pending edit is never
      // confused with what is actually being spoken.
      if (el.qwenInstruct) {
        el.qwenInstruct.disabled = false;
        if (this.qwenInstruct != null) el.qwenInstruct.value = this.qwenInstruct;
      }
      if (el.qwenInstructApply) {
        el.qwenInstructApply.onclick = () => {
          if (!el.qwenInstruct) return;
          this.qwenInstruct = el.qwenInstruct.value;
          this.send({ cmd: "set_qwen_instruct", instruct: this.qwenInstruct });
          this._renderInstructCurrent();   // optimistic: show it at once
        };
      }
      // v0.4.0: the add-on line — where the stack lives + the remove link. The
      // install itself lives on the landing card and never shows again once
      // Qwen is installed.
      if (el.qwenAddonDir) {
        el.qwenAddonDir.textContent = (q.install && q.install.dir) || "";
      }
      if (el.qwenUninstallLink) {
        el.qwenUninstallLink.onclick = (ev) => {
          ev.preventDefault();
          if (!window.confirm(
                "Remove the Qwen3-TTS add-on?\n\n" +
                "The engine falls back to Piper; the downloaded voice-model " +
                "cache stays.")) {
            return;
          }
          this.send({ cmd: "uninstall_qwen" });
        };
      }
      this._renderInstructCurrent();
      this._syncEngineUI();
    }

    // M8: show the Qwen options only while Qwen3-TTS is the selected engine;
    // hide the whole Piper voice group then (Qwen uses speakers, not Piper
    // voices). The 0.6B model has no instruction control, so its *whole*
    // instruct block (label + typing box + Apply + the current line) simply
    // disappears — it is not merely greyed.
    _syncEngineUI() {
      const qwen = this.ttsEngine === "qwen3-tts";
      if (el.qwenGroup) el.qwenGroup.classList.toggle("hidden", !qwen);
      if (el.voiceGroup) el.voiceGroup.classList.toggle("hidden", qwen);
      const modelId = el.qwenModelSelect ? el.qwenModelSelect.value : this.qwenModel;
      const model = this._qwenModels.find((m) => m.id === modelId);
      const noInstruct = !!(model && model.supports_instruct === false);
      const showInstruct = qwen && !noInstruct;
      if (el.qwenInstructBlock) el.qwenInstructBlock.classList.toggle("hidden", !showInstruct);
      if (el.qwenInstruct) el.qwenInstruct.disabled = !showInstruct;
      if (el.qwenInstructApply) el.qwenInstructApply.disabled = !showInstruct;
    }

    // M8: the read-only line under the instruct box showing the *current*
    // (active) instruction — distinct from the editable box, so a pending
    // (un-applied) edit is never confused with what is actually spoken.
    _renderInstructCurrent() {
      if (!el.qwenInstructCurrent) return;
      el.qwenInstructCurrent.textContent = this.qwenInstruct
        ? "Current: " + this.qwenInstruct : "";
    }

    // v0.4.0: the Qwen3-TTS add-on install card (landing). Shown only while Qwen
    // is NOT installed — the moment the install finishes it is hidden for
    // good and the engine option appears in the settings instead. The machine
    // is probed server-side (CUDA when an NVIDIA GPU + a CUDA-13-capable
    // driver are present, else CPU; Apple Silicon: MPS); an unsupported
    // machine gets the pip hint instead of the button.
    updateQwenInstallUI() {
      if (!el.qwenInstallCard) return;
      const q = (this.voice && this.voice.qwen) || {};
      const inst = q.install || {};
      if (q.installed) {
        el.qwenInstallCard.classList.add("hidden");   // never show again
        return;
      }
      el.qwenInstallCard.classList.remove("hidden");
      if (el.qwenInstallBtn) {
        el.qwenInstallBtn.disabled =
          this._qwenInstalling || inst.supported === false;
        el.qwenInstallBtn.textContent =
          this._qwenInstalling ? "Installing…" : "Install Qwen3-TTS…";
        el.qwenInstallBtn.onclick = () => {
          this._qwenInstalling = true;
          this._setQwenInstallStatus("starting…");
          this.send({ cmd: "install_qwen" });
          this.updateQwenInstallUI();
        };
      }
      if (el.qwenInstallHint) {
        el.qwenInstallHint.textContent = inst.supported === false
          ? (inst.reason ||
             "This machine is not supported — use: pip install 'ownvoicereader[qwen]'")
          : "";
      }
    }

    _setQwenInstallStatus(text, isErr) {
      if (!el.qwenInstallStatus) return;
      el.qwenInstallStatus.textContent = text || "";
      el.qwenInstallStatus.classList.toggle("err", !!isErr);
    }

    // v0.4.0: an install progress / result frame. `running` carries the phase +
    // message (throttled server-side); `done` may carry a fresh `voice`
    // payload — re-gate everything (the install card hides for good, the
    // engine option appears); `error` keeps the card with the message.
    onQwenInstall(msg) {
      if (msg.state === "running") {
        this._qwenInstalling = true;
        const pct = msg.percent != null
          ? " · " + Math.round(msg.percent) + "%" : "";
        this._setQwenInstallStatus(((msg.message || "") + pct).trim());
        this.updateQwenInstallUI();
        return;
      }
      this._qwenInstalling = false;
      if (msg.voice) this.voice = msg.voice;
      if (msg.state === "done") {
        this._setQwenInstallStatus("");
        this.updateQwenInstallUI();
        this.updateEngineUI();
      } else {
        this._setQwenInstallStatus(msg.message || "install failed", true);
        this.updateQwenInstallUI();
      }
    }

    // v0.4.3: the first-run voice-model download / load progress. The weights
    // are a one-time, multi-GB fetch that used to block the first cue in
    // silence (and end in a bare "voice unavailable" on failure). This drives
    // the progress bar: a determinate fill + percent when the total size is
    // known, an indeterminate fill + the downloaded MB when it is not, and the
    // real error when the download / load fails.
    onQwenModel(msg) {
      const box = el.qwenModelProgress;
      if (!box) return;
      const st = msg.state;
      if (st === "ready" || st === "idle") {
        box.classList.add("hidden");     // done (or nothing in flight) — hide
        return;
      }
      box.classList.remove("hidden");
      const fill = el.qqmFill;
      const pct = el.qqmPct;
      const text = el.qqmText;
      if (st === "failed") {
        box.classList.remove("indet");
        if (fill) { fill.style.width = "100%"; fill.classList.add("err"); }
        if (pct) pct.textContent = "";
        if (text) {
          text.textContent = "voice model failed — "
            + (msg.error || msg.message || "see the log");
        }
        return;
      }
      // downloading / loading
      if (fill) fill.classList.remove("err");
      if (msg.percent != null) {
        box.classList.remove("indet");
        if (fill) fill.style.width = msg.percent + "%";
        if (pct) pct.textContent = Math.round(msg.percent) + "%";
        if (text) {
          const mb = (msg.downloaded_mb != null && msg.total_mb != null)
            ? ` (${msg.downloaded_mb} / ${msg.total_mb} MB)` : "";
          text.textContent = (msg.message || "Downloading voice model…") + mb;
        }
      } else {
        // total unknown (offline) — an indeterminate bar + the downloaded MB
        box.classList.add("indet");
        if (fill) fill.style.width = "";
        if (pct) {
          pct.textContent = msg.downloaded_mb != null
            ? msg.downloaded_mb + " MB" : "";
        }
        if (text) {
          text.textContent = msg.message || "Downloading voice model…";
        }
      }
    }

    // A read-only status badge for the vision LLM (M2.5): green + the model in
    // use when it is reachable, red ("off") when it is not — so the user knows to
    // start Ollama / pull the model. The badge shows *status*; the model *picker*
    // in the settings group (updateModelUI) is the M4 control for switching it.
    // Idempotent: clear any prior vision badge first so a reconnect does not
    // stack duplicates.
    updateVisionUI() {
      el.docInfo.querySelectorAll(".badge.vision, .badge.vision-off")
        .forEach((n) => n.remove());
      const v = this.vision || { available: false, installed: false, model: null };
      const model = v.model || "vision";
      if (v.available) {
        el.docInfo.insertAdjacentHTML(
          "beforeend",
          ` <span class="badge vision" title="Vision LLM ready: ${model} (local Ollama)">vision: ${model}</span>`);
      } else if (v.installed) {
        // Extra is present but the server/model is not reachable -> "set it up".
        el.docInfo.insertAdjacentHTML(
          "beforeend",
          ` <span class="badge vision-off" title="Vision off — start Ollama and pull ${model} (set OLLAMA_HOST to point at another server)">vision: ${model} · off</span>`);
      } else {
        // The [vision] extra is not installed.
        el.docInfo.insertAdjacentHTML(
          "beforeend",
          ' <span class="badge vision-off" title="Install the vision extra:  pip install &quot;ownvoicereader[vision]&quot;">vision: off</span>');
      }
    }

    // M4: the model picker. Options are the model ids the local Ollama server
    // reports (`vision.models`, cache-only from the last probe); the current model
    // is always present so a value outside the server's list is still selectable.
    // Switching the model is live (a `state` frame resyncs it) and persists on a
    // "Save" click. When the [vision] extra is absent there are no models, so the
    // picker just shows the configured value (setting it has no live effect until
    // vision is installed, but it is saved for next time).
    updateModelUI() {
      const v = this.vision || { installed: false, model: null, models: [] };
      const models = Array.from(new Set(
        (v.models || []).concat(v.model ? [v.model] : []).filter(Boolean)
      ));
      if (models.length) {
        el.modelSelect.innerHTML = models.map((m) =>
          `<option value="${escapeHtml(m)}">${m}</option>`).join("");
        el.modelSelect.disabled = false;
        if (this.model) el.modelSelect.value = this.model;
      } else {
        el.modelSelect.innerHTML =
          `<option value="${escapeHtml(v.model || "")}">${v.model || "(no vision model)"}</option>`;
        el.modelSelect.disabled = false;
      }
      el.modelSelect.title = v.installed
        ? "Vision / LLM model (local Ollama)"
        : "Vision extra not installed — set your preferred model for next time";
      el.modelSelect.onchange = () => this.send({ cmd: "set_model", llm_model: el.modelSelect.value });
    }

    // M4: the "Refresh models" button. Points the vision client at the host typed in
    // the input and asks the server to re-probe; the `vision` reply (onVisionRefresh)
    // repopulates the picker + badge — no page reload. An empty input means "default
    // Ollama host" (the OLLAMA_HOST env var or http://localhost:11434).
    refreshModels() {
      const host = el.ollamaHost ? el.ollamaHost.value.trim() : null;
      this.send({ cmd: "set_ollama_host", host: host || null });
      setStatus("pointing vision at " + (host || "default Ollama host") +
        " — refreshing models…", "");
    }

    // M4: a `set_ollama_host` reply. Repopulate the picker + badge from the fresh
    // probe and reflect the host the reader is now pointing at in the input.
    onVisionRefresh(msg) {
      this.vision = msg.vision || this.vision;
      if (el.ollamaHost) {
        el.ollamaHost.value = msg.host || this.vision.host || el.ollamaHost.value;
      }
      this.updateVisionUI();
      this.updateModelUI();
      const v = this.vision || {};
      if (v.available) {
        setStatus("vision ready: " + (v.model || "?") + " at " + (v.host || "?") +
          " · " + (v.models || []).length + " model(s)", "ok");
      } else if (v.installed) {
        setStatus("no reachable vision model at " + (v.host || "?") +
          " — start Ollama / pull a model", "");
      } else {
        setStatus("vision extra not installed — set a host for next time", "");
      }
    }

    // M7: the re-generate button's status — a red dot (not available) / yellow
    // (running) / green (generated, with the filled/total count). The button is
    // enabled when red or green (a click triggers a run with the selected
    // model, like a PDF load) and **disabled while running**, so two VLM batches
    // never conflict.
    setVisionExplain(st) {
      if (!el.regenVision || !st) return;
      const state = st.state || "unavailable";
      const dot = el.regenVision.querySelector(".st-dot");
      if (dot) {
        dot.className = "st-dot " + (state === "running" ? "st-run"
          : state === "done" ? "st-done" : "st-off");
      }
      el.regenVision.disabled = state === "running";
      if (el.regenCount) {
        el.regenCount.textContent = st.total ? `${st.filled || 0}/${st.total}` : "";
      }
    }

    // M7: a `vision_explain` frame (the reply to a re-generate click, and the
    // push when the background run finishes). Resyncs the button and reports the
    // lifecycle in the status line.
    onVisionExplain(msg) {
      this.setVisionExplain(msg);
      if (msg.state === "running") {
        setStatus("re-generating figure/table explanations…", "");
      } else if (msg.state === "done") {
        setStatus(`explanations ready — ${msg.filled || 0}/${msg.total || 0} enhanced`, "ok");
      } else {
        setStatus("vision not available — start Ollama / pull a model, then re-generate", "err");
      }
    }

    // M7: the re-generate click. The server replies immediately with the new
    // status (and pushes again when the run finishes); the button is disabled
    // optimistically here so a fast double-click can't queue a second run.
    regenerateVision() {
      if (!el.regenVision || el.regenVision.disabled) return;
      if (!this.ws || this.ws.readyState !== WebSocket.OPEN) return;
      el.regenVision.disabled = true;
      this.send({ cmd: "regenerate_vision" });
    }

    // M4: the "Save" button. Persists the *current* UI settings to config.yaml via
    // POST /api/save (a durable, deliberate action — settings are NOT auto-saved on
    // every change). Empty picker values (e.g. the voice-off placeholder) send null
    // so the server leaves them at their current value rather than blanking them.
    // The Ollama host is persisted too (a non-secret endpoint the user can point at).
    async saveSettings() {
      const body = {
        voice: el.voiceSelect.value || null,
        llm_model: el.modelSelect.value || null,
        ollama_host: el.ollamaHost ? el.ollamaHost.value.trim() || null : null,
        local_only: el.localOnlyChk ? el.localOnlyChk.checked : null,
        // M8: the TTS engine + its Qwen3-TTS settings. An *empty* instruct is
        // meaningful ("speak without an instruction"), so it is sent as-is.
        tts_engine: el.engineSelect ? el.engineSelect.value || null : null,
        qwen_model: el.qwenModelSelect ? el.qwenModelSelect.value || null : null,
        qwen_speaker: el.qwenSpeakerSelect ? el.qwenSpeakerSelect.value || null : null,
        qwen_instruct: el.qwenInstruct ? el.qwenInstruct.value : null,
      };
      try {
        const data = await getJSON("/api/save", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        });
        setStatus("settings saved to " + (data.path || "config"), "ok");
      } catch (e) {
        setStatus("could not save settings: " + e.message, "err");
      }
    }

    setProgress(pos, n) {
      el.progress.textContent = `${pos || 0}/${n || 0}`;
    }

    // Append a transcript line. M5 C1: it no longer marks itself "current" or
    // auto-scrolls — that is deferred to when the cue is actually *heard*
    // (_setNowReading / _markCurrentLine), so the lookahead can't pull the
    // "current" marker ahead of the audio. Returns the created element so the
    // caller can bind it to the cue's audio.
    addTranscript(text, cls) {
      const line = document.createElement("div");
      line.className = "line" + (cls ? " " + cls : "");
      line.textContent = text;
      el.lyricsList.appendChild(line);
      // keep the transcript from growing unbounded
      while (el.lyricsList.children.length > 400) el.lyricsList.removeChild(el.lyricsList.firstChild);
      return line;
    }

    // M5 C1/C3: the single place "now reading" is driven — the current-cue text
    // (shown large + high-contrast in the lyrics list, and as the single bottom
    // line when the window is narrow), the section chip, the cue counter, the auto
    // page-scroll, and the lyrics current line — all keyed to the cue that is being
    // *heard*. Called at playback start (pump) for cues with audio, and at event
    // arrival for cues that produce no sound. `updateText` is false for a notice
    // (keep "now reading" on the last *spoken* cue while its position still advances).
    _setNowReading(ev, lineEl, updateText = true) {
      if (!ev) return;
      if (updateText) el.lyricsNow.textContent = ev.text || "…";
      if (ev.meta) {
        // Live cue counter + "now reading" section chip (M1.5 checkpoint 2): the
        // counter advances as each cue is *spoken*, not only on a pause.
        if (ev.meta.index != null) this.setProgress(ev.meta.index + 1, this.cueCount);
        if (ev.meta.section) this.updateSection(ev.meta.section);
      }
      if (ev.page != null) {
        // Auto-scroll the PDF to the cue's page so the reader stays on the page
        // being heard. (The PDF overlay highlight was scrapped in M5 C1 — C3/C4
        // add a transcript-based follow-along instead; this keeps the page jump
        // that predates it, which the user wants retained.)
        const targetPage = ev.page + 1; // PDF.js pages are 1-based
        if (targetPage !== pageNum) gotoPage(targetPage);
      }
      if (lineEl) this._markCurrentLine(lineEl);
      // M5 C6: show the figure/table being explained (its cropped image / cell
      // grid) below the head while the explanation is heard; hide it once the next
      // unit carries no media (the "Back to the text." marker or the next prose
      // cue resumes prose).
      if (ev.meta && ev.meta.media) this.showMedia(ev.meta);
      else this.hideMedia();
    }

    _markCurrentLine(lineEl) {
      const prev = el.lyricsList.querySelector(".line.current");
      if (prev && prev !== lineEl) prev.classList.remove("current");
      lineEl.classList.add("current");
      // M5 C3: keep at most 3 previous cues above the current — once a 4th would
      // appear, the cue said *first* drops out of the UI (removed from the DOM), so
      // the follow-along stays a tight window (≈3 prev · current · a few next)
      // rather than a growing transcript. `kids` is a live collection, so removing
      // from the front always drops the oldest; the current + forward cues (after it)
      // are never touched.
      const kids = el.lyricsList.children;
      const drop = Array.prototype.indexOf.call(kids, lineEl) - 3;
      for (let i = 0; i < drop; i++) el.lyricsList.removeChild(kids[0]);
      // Center the current cue in the scrolling lyrics list (the wide layout).
      // In the narrow bottom-line layout the list is display:none (clientHeight 0),
      // so this is a no-op there and only the single #lyrics-now line shows.
      if (el.lyricsList.clientHeight > 0) {
        const listRect = el.lyricsList.getBoundingClientRect();
        const lineRect = lineEl.getBoundingClientRect();
        el.lyricsList.scrollTop +=
          (lineRect.top - listRect.top) - (el.lyricsList.clientHeight - lineEl.clientHeight) / 2;
      }
    }

    // M5 C6: render the figure/table being explained below the now-reading head —
    // a figure's cropped image, or a table's cell grid as a markdown-style table.
    // Deduped by target so the many body chunks of one long description rebuild
    // the media once, not per chunk.
    showMedia(meta) {
      const m = meta.media;
      if (!el.lyricsMedia || !m) return;
      // The body chunks of one explanation share a target, so re-render only when
      // the explained figure/table changes (a new target).
      const target = meta.target || m.target || null;
      if (this._mediaTarget === target && el.lyricsMedia.childElementCount > 0) return;
      this._mediaTarget = target;
      el.lyricsMedia.innerHTML = "";
      // Title: "Figure 3" / "Table 2" (+ the caption, if any) under the head.
      const labelWord = meta.label_word || "";
      const label = meta.label || "";
      const title = document.createElement("div");
      title.className = "media-title";
      title.textContent = (labelWord + " " + label).trim() +
        (m.caption ? " — " + m.caption : "");
      el.lyricsMedia.appendChild(title);
      if (m.kind === "table") {
        el.lyricsMedia.appendChild(this._renderTable(m.grid || []));
      } else if (m.kind === "figure" && m.image) {
        const img = document.createElement("img");
        img.className = "media-figure";
        img.alt = title.textContent;
        img.src = m.image;            // a base64 data URI from the event
        el.lyricsMedia.appendChild(img);
      }
      el.lyricsMedia.classList.remove("hidden");
    }

    // Build a markdown-style HTML table from a table's cell grid. Cells are set
    // via textContent (never innerHTML) so PDF text can't inject markup.
    _renderTable(grid) {
      const table = document.createElement("table");
      table.className = "media-table";
      grid.forEach((row, i) => {
        const tr = document.createElement("tr");
        (row || []).forEach((cell) => {
          const th = document.createElement(i === 0 ? "th" : "td");
          th.textContent = cell == null ? "" : String(cell);
          tr.appendChild(th);
        });
        table.appendChild(tr);
      });
      return table;
    }

    hideMedia() {
      if (!el.lyricsMedia) return;
      this._mediaTarget = null;
      el.lyricsMedia.innerHTML = "";
      el.lyricsMedia.classList.add("hidden");
    }
  }

  function setupReader() {
    // Tear down any previous reader (a new upload) to avoid leaking sockets
    // and stacking listeners.
    if (reader) {
      try {
        reader.ws.onclose = null;   // don't trigger the auto-reload
        reader.ws.onmessage = null;
        if (reader.ws) reader.ws.close();
      } catch (_) {}
      reader = null;
    }
    // Reset the lyrics panel for the new document.
    el.lyricsList.innerHTML = "";
    el.lyricsNow.textContent = "…";
    if (el.nowSection) el.nowSection.textContent = "";
    // M5 C6: clear any figure/table shown for the previous document.
    if (el.lyricsMedia) { el.lyricsMedia.innerHTML = ""; el.lyricsMedia.classList.add("hidden"); }
    reader = new Reader();
    reader.connect();
  }

  // --- theme (M5 C2) -----------------------------------------------------
  // One header button cycles the colour scheme: light (high-contrast — the
  // default, the low-vision primary target) → dark (high-contrast) → Dracula.
  // The active scheme lives on <html data-theme> (the CSS variable blocks in
  // index.html key off it) and is persisted to localStorage under THEME_KEY so it
  // survives a reload. A tiny inline script in <head> applies the saved value
  // before first paint (so a saved Dracula doesn't flash as light); here we sync
  // the button icon/label to whatever is already on <html> and wire the cycle.
  // M5 C7: each theme shows its Phosphor glyph on the header toggle — sun (light),
  // moon (dark), palette (Dracula, the "custom / painted" look).
  const THEMES = [
    { name: "light",   icon: "ph-sun",     label: "Light (high-contrast)" },
    { name: "dark",    icon: "ph-moon",    label: "Dark (high-contrast)" },
    { name: "dracula", icon: "ph-palette", label: "Dracula" },
  ];
  const THEME_KEY = "ownvoicereader.theme";

  function applyTheme(name, persist) {
    const t = THEMES.find((x) => x.name === name) || THEMES[0];
    document.documentElement.setAttribute("data-theme", t.name);
    if (el.themeBtn) {
      el.themeBtn.innerHTML = '<i class="ph ' + t.icon + '"></i>';
      el.themeBtn.title = "Theme: " + t.label + " — click to cycle";
      el.themeBtn.setAttribute("aria-label", "Cycle theme; current: " + t.label);
    }
    if (persist) {
      try { localStorage.setItem(THEME_KEY, t.name); } catch (_) { /* private mode */ }
    }
  }

  function cycleTheme() {
    const cur = document.documentElement.getAttribute("data-theme") || "light";
    const i = THEMES.findIndex((x) => x.name === cur);
    applyTheme(THEMES[(i + 1) % THEMES.length].name, true);
  }

  // --- controls ----------------------------------------------------------
  function wireControls() {
    $("prev-page").addEventListener("click", () => gotoPage(pageNum - 1));
    $("next-page").addEventListener("click", () => gotoPage(pageNum + 1));
    $("page-input").addEventListener("change", (e) => gotoPage(parseInt(e.target.value, 10) || 1));
    $("zoom-in").addEventListener("click", () => setScale(scale + 0.15));
    $("zoom-out").addEventListener("click", () => setScale(scale - 0.15));
    $("zoom-fit").addEventListener("click", fitToContainer);

    // Voice controls (wired once; they reference the current module-level `reader`).
    el.btnPlay.addEventListener("click", () => { if (reader) reader.togglePlay(); });
    el.btnStop.addEventListener("click", () => { if (reader) reader.stop(); });
    // Coarse section jumps: ⏭ snaps to the *next* section; ⏮ single-click rolls
    // back to the current/previous section's start (re-hear it), but a *double-click*
    // on ⏮ skips a *whole* section — to the start of the section *before* the
    // current one (a real "skip a chapter", not a re-hear). A short timer detects
    // the double so the two `click` events that precede a native `dblclick` don't
    // each fire a section jump.
    el.btnNext.addEventListener("click", () => { if (reader) reader.nextSection(); });
    let prevSectionClickTimer = null;
    el.btnReplay.addEventListener("click", () => {
      if (!reader) return;
      if (prevSectionClickTimer !== null) {
        clearTimeout(prevSectionClickTimer);
        prevSectionClickTimer = null;
        reader.prevSectionSkip();            // 2nd click in window → skip a whole section
      } else {
        prevSectionClickTimer = setTimeout(() => {
          prevSectionClickTimer = null;
          reader.prevSection();              // single click → back to current/prev section
        }, 250);
      }
    });
    // Fine jumps (M1.5 C3): ⏩ / ⏪ move exactly one cue (~paragraph). ⏪ always
    // rolls back one cue rather than to the current section's start.
    el.btnNextCue.addEventListener("click", () => { if (reader) reader.nextCue(); });
    el.btnPrevCue.addEventListener("click", () => { if (reader) reader.prevCue(); });
    // M4: the "Save settings" button persists the current pickers to config.yaml.
    el.saveSettings.addEventListener("click", () => { if (reader) reader.saveSettings(); });
    // M4: the "Refresh models" button re-points the vision client at the host typed in
    // the input and re-probes it (a `vision` reply repopulates the picker + badge).
    el.refreshModels.addEventListener("click", () => { if (reader) reader.refreshModels(); });
    // M4: the host input is typeable from the start (not gated on a document load);
    // once the user types, flag it so a later `hello` pre-fill won't clobber it.
    if (el.ollamaHost) {
      el.ollamaHost.disabled = false;
      el.ollamaHost.addEventListener("input", () => { hostEdited = true; });
    }
    // The local-only toggle is live (a `set_local_only` frame resyncs it); the
    // model + voice pickers wire their `change` handlers in updateModelUI /
    // updateVoiceUI so they reference the current reader.
    el.localOnlyChk.addEventListener("change", () => {
      if (reader) reader.send({ cmd: "set_local_only", local_only: el.localOnlyChk.checked });
    });
    // M5 C5: the in-card "Open a PDF…" button (set-open-btn, wired in wireDropZone)
    // loads a different document on the fly; the old "Change PDF" footer button is
    // gone. The ☰ / 📄 header toggles drive the responsive collapse.
    // M7: the ☰ is ALWAYS available — on a wide window it collapses/expands the
    // settings card (the PDF expands into the freed space, so a medium screen
    // gains paper room); at ≤1080px it drives the settings overlay as before.
    // One handler, mode-aware on the same breakpoint the CSS uses; the two
    // classes are inert outside their own range, so a resize never conflicts.
    if (el.burger) {
      el.burger.addEventListener("click", () => {
        if (window.matchMedia("(max-width: 1080px)").matches) {
          el.reader.classList.toggle("settings-open");
        } else {
          el.reader.classList.toggle("settings-collapsed");
        }
      });
    }
    // M7: the re-generate explanations button (a `vision_explain` reply — and
    // the push when the run finishes — drives its dot + enabled state).
    if (el.regenVision) {
      el.regenVision.addEventListener("click", () => {
        if (reader) reader.regenerateVision();
      });
    }
    // M5 C5: on a narrow window the PDF and the "now reading" panel are mutually
    // exclusive — a single centered cycler button (like the theme toggle) swaps
    // between them: its icon shows the panel that's up, and a click switches to the
    // other (so the page fills the space instead of being squeezed by the panel).
    function showPanel(reading) {
      el.reader.classList.toggle("pdf-shown", !reading);
      if (el.panelToggle) {
        el.panelToggle.innerHTML =
          '<i class="ph ' + (reading ? "ph-book-open" : "ph-file-text") + '"></i>';
        el.panelToggle.title = reading
          ? "Switch to the PDF page (the 'now reading' panel is up)"
          : "Switch to the 'now reading' panel (the PDF is up)";
      }
    }
    if (el.panelToggle) {
      // a click swaps to the other panel (true = reading up, false = PDF up)
      el.panelToggle.addEventListener("click", () =>
        showPanel(el.reader.classList.contains("pdf-shown")));
    }
    // default at a narrow window: the "now reading" panel is up, the PDF hidden.
    showPanel(true);
    // M5 C3/C5: the follow-along is an always-on lyrics side panel; on a narrow
    // window it and the PDF share the space only when one of them is hidden.
    // M5 C2: sync the button to whatever scheme the inline head script already
    // applied to <html>, then cycle light → dark → Dracula on click (persisted).
    if (el.themeBtn) {
      applyTheme(document.documentElement.getAttribute("data-theme") || "light", false);
      el.themeBtn.addEventListener("click", cycleTheme);
    }

    // Keyboard: space toggles play/pause; arrows navigate pages; +/- zoom; f fit.
    window.addEventListener("keydown", (e) => {
      if (e.target.tagName === "INPUT" || e.target.tagName === "SELECT") return;
      if (e.code === "Space" && reader) { e.preventDefault(); reader.togglePlay(); return; }
      if (e.key === "ArrowLeft" || e.key === "PageUp") { e.preventDefault(); gotoPage(pageNum - 1); }
      if (e.key === "ArrowRight" || e.key === "PageDown") { e.preventDefault(); gotoPage(pageNum + 1); }
      if (e.key === "+" || e.key === "=") { e.preventDefault(); setScale(scale + 0.15); }
      if (e.key === "-") { e.preventDefault(); setScale(scale - 0.15); }
      if (e.key === "f") { e.preventDefault(); fitToContainer(); }
    });
  }

  // --- boot --------------------------------------------------------------
  async function onDocument(data) {
    info = data;
    currentDoc = data.document;
    renderDocInfo(data);
    if (data.loaded) {
      await loadPdf();
      setupReader();
    } else {
      showLanding();
      // v0.4.0: the landing owns the Qwen3-TTS install card — it needs the WS
      // (hello gates the card; the install command + its progress frames ride
      // the same socket). A fresh launch used to be purely REST, so connect
      // the transport here; the reader-specific status side-effects of
      // hello/onopen/notice are landing-guarded (no document → the landing
      // owns the status line).
      if (!reader) {
        reader = new Reader();
        reader.connect();
      }
    }
  }

  async function boot() {
    setStatus("connecting…");
    wireDropZone();
    wireControls();
    try {
      const data = await fetchInfo();
      await onDocument(data);
      if (!data.loaded) {
        setStatus("no document loaded — drop a PDF or run `ownvoicereader paper.pdf`");
      }
    } catch (e) {
      setStatus("could not reach the server: " + e.message +
        " (is OwnVoiceReader running? the URL should open it.)", "err");
    }
  }

  window.addEventListener("load", boot);
  // Re-fit on window resize so a zoomed page doesn't overflow.
  window.addEventListener("resize", () => { if (pdfDoc) renderPage(); });
})();
