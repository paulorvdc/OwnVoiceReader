"""server/stream.py — M1: the reading transport (WebSocket).

This is how the viewer hears the paper. One WebSocket per browser tab carries
the whole reading:

Server -> browser  (text JSON frames, then a binary WAV frame per cue)
    {type:"hello",  doc, voice, vision, cue_count}
    {type:"event",  event:{ReadingEvent}}     # transcript + highlight/scroll
    {type:"audio",  cue_index, sample_rate, length}   # "a WAV frame follows"
    <BINARY>                                   # the WAV bytes for that cue
    {type:"end"}                               # reading finished
    {type:"state",  ...}                       # after a control action (UI sync)
    {type:"vision_explain", state, filled, total}  # M7: the vision re-generate
         lifecycle — replied to `regenerate_vision` and pushed again (from the
         background thread) when the run finishes, so the button updates live.
    {type:"notice"/"error", text}              # engine-level messages

Browser -> server  (text JSON frames)
    {cmd:"start"}    begin/continue from the current position (state-only)
    {cmd:"resume"}   resume after a pause (state-only — produces nothing)
    {cmd:"continue"} pull the *next* cue — the **sole** forward producer
    {cmd:"pause"}    pause playback (the browser also pauses its <audio>)
    {cmd:"stop"}     stop and reset to the start
    {cmd:"next_section"} jump forward to the start of the next section
    {cmd:"prev_section"} roll back to the start of the current/previous section
    {cmd:"prev_section_skip"} skip back a *whole* section (start of the previous one)
    {cmd:"next_cue"}     skip forward exactly one cue (~paragraph)
    {cmd:"prev_cue"}     roll back exactly one cue (~paragraph)
    (a lossless client-side skip/replay remains as a fallback in transport.js)
    {cmd:"set_voice", voice} / {cmd:"set_model", llm_model}
         / {cmd:"set_local_only", local_only}   live switch of the reading settings
         (M4); a `state` reply carries the new value back so the UI can resync.
     {cmd:"set_ollama_host", host}  point the shared vision client at a different
         Ollama server (M4: the "Refresh models" button); a `vision` reply carries
         the fresh {available, model, models, host} so the picker + badge refresh.
     {cmd:"regenerate_vision"}  M7: re-run the vision precompute for the open
         document (the settings bar's re-generate button) with the currently
         selected model; a `vision_explain` frame replies immediately and again
         when the background run finishes (a run already in flight is not
         retriggered, so two VLM batches never conflict).
    {cmd:"status"}   request the current playback status

    A `state` frame now also carries the current `section` ({index,label,kind,
    cue_start,cue_end,announce}) so the viewer can update its "now reading"
    indicator and its cue counter on a section jump.

The :class:`Orchestrator` is created per connection over the shared document,
so the playhead / playback state is independent per tab while the text (and the
TTS engine) is shared. Audio is streamed as self-describing WAV frames so a
single HTML5 ``<audio>`` element can play them with instant pause/stop (A9).
"""

from __future__ import annotations

import asyncio
import logging
import threading

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from ..model import ReadingEvent
from ..reader.orchestrator import Orchestrator
from .api import get_llm_client, get_tts_engine

log = logging.getLogger("ownvoicereader.stream")


async def _send_event(ws: WebSocket, event: ReadingEvent) -> None:
    """Send a reading event (transcript + highlight info) as JSON."""
    await ws.send_json({"type": "event", "event": event.to_dict()})


async def _produce_and_send(ws: WebSocket, orch: Orchestrator) -> None:
    """Synthesize the next cue and stream its event + WAV (if any)."""
    result = await orch.emit_next()
    if result is None:
        await ws.send_json({"type": "end"})
        await ws.send_json({"type": "state", **orch.status()})
        return

    event, audio = result
    await _send_event(ws, event)
    if audio is not None and orch.tts is not None:
        idx = event.meta.get("index", 0)
        await ws.send_json({
            "type": "audio",
            "cue_index": idx,
            "block_id": event.block_id,
            "page": event.page,
            "sample_rate": getattr(orch.tts, "sample_rate", 22050),
            "length": len(audio),
        })
        await ws.send_bytes(audio)


def _make_orchestrator(state, vision_notify=None) -> Orchestrator:
    """Build a per-connection orchestrator over the shared document + TTS, with
    the shared vision client (M2.5) so figure/table explanations are enhanced in
    the background when a vision model is available. ``vision_notify`` (M7) is
    the hook the orchestrator calls — from its worker thread — when a precompute
    run finishes, so the stream can push the fresh status to the viewer."""
    tts = get_tts_engine(state)
    doc = state.document
    if doc is None:
        # No document loaded yet: a zero-cue orchestrator so the viewer can still
        # connect and get a hello.
        from ..model import ReadingDocument

        doc = ReadingDocument()
    return Orchestrator(doc, tts, state.config, llm=get_llm_client(state),
                        vision_notify=vision_notify)


async def _qwen_model_progress_task(ws: WebSocket, state) -> None:
    """v0.4.3: push ``qwen_model`` frames while the Qwen voice model is being
    downloaded / loaded on first use, so the viewer can show a progress bar.

    The one-time weights download (a multi-GB fetch) used to block the first cue
    *in silence* and — on failure — end in a bare "skipped (voice unavailable)",
    with the real cause only in the log. This watcher runs for the connection's
    lifetime: it polls the shared engine's
    :meth:`~ownvoicereader.voice.qwen_engine.QwenTtsEngine.model_progress` and
    pushes on change, so a download started by *any* path (the engine prefetch,
    or the first cue itself) is reported. A non-Qwen engine, or a model already
    on disk, simply pushes nothing (the task idles cheaply); it returns when the
    socket closes."""
    last = None
    while True:
        engine = getattr(state, "tts", None)
        if (engine is not None
                and getattr(engine, "name", None) == "qwen3-tts"
                and hasattr(engine, "model_progress")):
            try:
                prog = await asyncio.get_running_loop().run_in_executor(
                    None, engine.model_progress)
            except Exception:  # noqa: BLE001 - a watcher must never kill the ws
                prog = None
            if prog is not None and prog != last:
                if (prog.get("state") == "failed"
                        and (last or {}).get("state") != "failed"):
                    # v0.4.4: the failure the viewer shows ("voice model
                    # failed — …") gets a log counterpart with the real cause.
                    log.error("voice model failed: %s",
                              prog.get("error") or prog.get("message")
                              or "unknown")
                try:
                    await ws.send_json({"type": "qwen_model", **prog})
                except Exception:  # the socket may be gone
                    return
                last = prog
        await asyncio.sleep(1.5)


def build_stream_router(state) -> APIRouter:
    router = APIRouter(tags=["stream"])

    @router.websocket("/ws")
    async def ws(websocket: WebSocket) -> None:
        await websocket.accept()
        log.info("viewer connected over /ws")
        orch: Orchestrator | None = None
        loop = asyncio.get_running_loop()
        # v0.4.0 CI fix: the load-time vision run can finish *during* the
        # handshake (an empty document finishes in microseconds) and push its
        # status from the worker thread — a frame that beat `hello` would break
        # the frame-order invariant the viewer resyncs from (the CI scheduler
        # made it happen). Pre-handshake pushes are *queued* and flushed right
        # after `hello`; later ones marshal straight through.
        handshake_done = {"v": False}
        pending_vision: list[dict] = []
        # v0.4.3: the Qwen first-run model-download watcher (pushed `qwen_model`
        # frames); cancelled when this connection ends.
        _qwen_progress_task: asyncio.Task | None = None

        def _marshal_vision(st: dict) -> None:
            """Send one `vision_explain` frame (thread-safe)."""
            async def _send() -> None:
                try:
                    await websocket.send_json({"type": "vision_explain", **st})
                except Exception:  # the socket may already be gone  # noqa: BLE001, S110
                    pass
            try:
                asyncio.run_coroutine_threadsafe(_send(), loop)
            except RuntimeError:  # the loop is already closing
                pass

        def _push_vision(st: dict) -> None:
            """M7: the background precompute finished — push its status to this
            viewer without a reload. Runs on the *worker* thread, so it only
            marshals the send onto the event loop; a run that finishes before
            the handshake is queued (flushed after `hello`), and a socket that
            closed in the race simply drops the frame."""
            if not handshake_done["v"]:
                pending_vision.append(st)
                return
            _marshal_vision(st)

        try:
            # Handshake: what document / voice / vision / how many cues we have.
            orch = _make_orchestrator(state, vision_notify=_push_vision)
            from .api import _vision_info, _voice_info

            # The vision badge is *probed* (a fresh reachability check, run in a
            # thread so the event loop never blocks on a slow/absent Ollama); the
            # REST path stays cache-only. One cached round-trip, shared with the
            # orchestrator's background thread.
            vision = await asyncio.get_running_loop().run_in_executor(
                None, lambda: _vision_info(state, probe=True))

            await websocket.send_json({
                "type": "hello",
                "doc": state.document.to_dict() if state.document else None,
                "voice": _voice_info(state),
                "vision": vision,
                "cue_count": orch.n,
                "state": orch.status(),
            })
            # Flush the pre-handshake vision pushes (queued above) — `hello`
            # stays first and the frames keep their order.
            handshake_done["v"] = True
            for st in pending_vision:
                await websocket.send_json({"type": "vision_explain", **st})
            if state.document is None:
                # v0.4.4: benign, but logged like every other viewer message.
                log.info("notice: no document loaded")
                await websocket.send_json({
                    "type": "notice",
                    "text": "no document loaded — load a PDF, then press play",
                })
            # v0.4.3: watch the Qwen first-run model download — push `qwen_model`
            # progress frames so the viewer shows a bar instead of the multi-GB
            # weights fetch blocking the first cue in silence. The task is held
            # (asyncio keeps only weak refs) and cancelled in the `finally`.
            _qwen_progress_task = asyncio.create_task(
                _qwen_model_progress_task(websocket, state))

            while True:
                data = await websocket.receive_text()
                msg = _parse(data)
                if msg is None:
                    continue
                cmd = msg.get("cmd", "")
                if orch is None:
                    orch = _make_orchestrator(state, vision_notify=_push_vision)

                if cmd == "start" or cmd == "resume":
                    # State-only: the viewer pulls each cue with `continue`, so a
                    # resume never synthesizes a cue the client may already hold as
                    # its lookahead. This is what makes pause/resume *lossless* —
                    # the server's playhead is the single source of truth, and only
                    # `continue` advances it.
                    orch.resume()
                    await websocket.send_json({"type": "state", **orch.status()})
                elif cmd == "continue":
                    # The sole forward producer: synthesize the cue at the current
                    # playhead and advance past it. Returns `end` when finished.
                    if orch.done:
                        await websocket.send_json({"type": "end"})
                    else:
                        await _produce_and_send(websocket, orch)
                elif cmd == "pause":
                    orch.pause()
                    await websocket.send_json({"type": "state", **orch.status()})
                elif cmd == "stop":
                    orch.stop()
                    await websocket.send_json({"type": "state", **orch.status()})
                elif cmd == "next_section":
                    # M1.5 checkpoint 2: jump forward to the start of the next
                    # section (announces its name on the next cue). The playhead
                    # is moved server-side; the state frame carries the new
                    # section so the viewer can resync its counter + indicator.
                    orch.next_section()
                    await websocket.send_json({"type": "state", **orch.status()})
                elif cmd == "prev_section":
                    # Roll back to the start of the current / previous section.
                    orch.prev_section()
                    await websocket.send_json({"type": "state", **orch.status()})
                elif cmd == "prev_section_skip":
                    # Double-click on ⏮: skip back a *whole* section — land at the
                    # start of the section *before* the current one, instead of
                    # re-hearing the current section's start. Announces the section
                    # name on landing (the state frame carries it for the chip).
                    orch.prev_section_skip()
                    await websocket.send_json({"type": "state", **orch.status()})
                elif cmd == "next_cue":
                    # M1.5: fine forward jump — advance exactly one cue (a
                    # ~paragraph). Announces a section name if it lands on a
                    # section start. The playhead moves server-side; the state
                    # frame resyncs the viewer's counter + section chip.
                    orch.next_cue()
                    await websocket.send_json({"type": "state", **orch.status()})
                elif cmd == "prev_cue":
                    # M1.5: fine rollback — go back exactly one cue instead of
                    # snapping to the current section's start.
                    orch.prev_cue()
                    await websocket.send_json({"type": "state", **orch.status()})
                # `skip` and `replay` remain available as lossless client-side
                # per-cue helpers in transport.js, but the buttons now use the
                # server-side fine/coarse commands above so the counter + section
                # chip resync from a single `state` frame.
                elif cmd == "set_voice":
                    v = orch.set_voice(msg.get("voice"))
                    st = orch.status()
                    st["voice"] = v
                    await websocket.send_json({"type": "state", **st})
                elif cmd == "set_tts_engine":
                    # M8: switch the TTS engine live (Piper <-> Qwen3-TTS).
                    # Updates the saved preference, rebuilds the shared engine
                    # and swaps it onto the orchestrator — the *next* cue is
                    # synthesized by the new engine (a cue already in the
                    # viewer's lookahead keeps playing: every WAV frame is
                    # self-describing). Selecting Qwen3-TTS prefetches its
                    # model in the background, so the one-time first-use
                    # download never stalls playback; a missing extra degrades
                    # to the fallback with a notice, never a crash.
                    name = (msg.get("engine") or "").strip()
                    if name in ("piper", "qwen3-tts"):
                        state.config.tts_engine = name
                        state.tts = None
                        state._tts_tried = False
                        engine = get_tts_engine(state)
                        orch.tts = engine
                        if engine is not None and engine.name == "qwen3-tts":
                            engine.prefetch()
                            if not engine.model_ready:
                                log.info("Qwen3-TTS selected — the model "
                                         "downloads on first use")
                                await websocket.send_json({
                                    "type": "notice",
                                    "text": "Qwen3-TTS selected — the model "
                                            "downloads on first use (one-time); "
                                            "the first cue may take a moment",
                                })
                        elif engine is None or engine.name != name:
                            # v0.4.4: a degradation the viewer shows gets a log
                            # counterpart (the reason is already on the engine
                            # build; this names the *user-visible* message).
                            log.warning("engine fallback requested for '%s'",
                                        name)
                            await websocket.send_json({
                                "type": "notice",
                                "text": f"the '{name}' engine is not available "
                                        "here — using the fallback (install the "
                                        "[qwen] extra for Qwen3-TTS: "
                                        "pip install 'ownvoicereader[qwen]')",
                            })
                    st = orch.status()
                    await websocket.send_json({"type": "state", **st})
                elif cmd in ("set_qwen_speaker", "set_qwen_instruct",
                             "set_qwen_model"):
                    # M8: the Qwen3-TTS settings — recorded on the live config
                    # ("Save" persists them) and applied to the shared engine
                    # when it *is* Qwen3-TTS, so a change takes effect on the
                    # next cue (no reload). An empty instruct is meaningful
                    # ("speak without an instruction"), so it is kept as "".
                    from .api import apply_qwen_settings

                    if cmd == "set_qwen_speaker":
                        v = (msg.get("speaker") or "").strip()
                        apply_qwen_settings(state, speaker=v or None)
                    elif cmd == "set_qwen_instruct":
                        raw = msg.get("instruct")
                        apply_qwen_settings(
                            state, instruct=raw if isinstance(raw, str) else None)
                    else:
                        v = (msg.get("model") or msg.get("qwen_model") or "").strip()
                        apply_qwen_settings(state, model=v or None)
                    st = orch.status()
                    await websocket.send_json({"type": "state", **st})
                elif cmd == "install_qwen":
                    # v0.4.0: the in-app Qwen3-TTS add-on install. The ML stack is
                    # far too heavy to bundle in the release binary (it would
                    # blow past GitHub's 2 GiB per-asset release limit), so the
                    # app downloads it once, for THIS machine — an NVIDIA GPU
                    # with a CUDA-13-capable driver gets the CUDA build,
                    # everything else CPU (Apple Silicon: MPS). It runs on a
                    # worker thread; progress rides `qwen_install` frames and
                    # the finish carries a fresh `voice` payload so the viewer
                    # re-gates itself: the install option (shown only before a
                    # paper loads, only while Qwen is NOT installed) never
                    # shows again once the stack is in.
                    from ..voice import qwen_install as qi

                    if getattr(state, "_qwen_installing", False):
                        await websocket.send_json({
                            "type": "qwen_install",
                            "state": "running",
                            "message": "an install is already running",
                        })
                    else:
                        state._qwen_installing = True

                        def _push(event: dict) -> None:
                            """Marshal an installer progress event onto the
                            loop (the install runs on a worker thread — the
                            same pattern as the M7 vision precompute)."""
                            async def _send() -> None:
                                try:
                                    await websocket.send_json(
                                        {"type": "qwen_install",
                                         "state": "running", **event})
                                except Exception:  # the socket may be gone  # noqa: BLE001, S110
                                    pass
                            try:
                                asyncio.run_coroutine_threadsafe(_send(), loop)
                            except RuntimeError:  # the loop is closing
                                pass

                        def _run() -> None:
                            try:
                                qi.install_qwen(progress=_push)
                                # v0.4.4: the install's outcome is logged like
                                # every other viewer-visible message.
                                log.info("Qwen3-TTS add-on installed")
                                result = {"state": "done",
                                          "message": "Qwen3-TTS installed"}
                            except qi.QwenInstallError as exc:
                                log.error("Qwen3-TTS add-on install failed: %s",
                                          exc)
                                result = {"state": "error", "message": str(exc)}
                            except Exception as exc:  # pragma: no cover  # noqa: BLE001
                                log.exception("Qwen3-TTS add-on install crashed")
                                result = {"state": "error",
                                          "message": f"install failed: {exc}"}
                            finally:
                                state._qwen_installing = False
                            final = {"type": "qwen_install", **result}
                            if result["state"] == "done":
                                try:
                                    final["voice"] = _voice_info(state)
                                except Exception:  # pragma: no cover  # noqa: BLE001, S110
                                    pass
                            async def _send_final() -> None:
                                try:
                                    await websocket.send_json(final)
                                except Exception:  # the socket may be gone  # noqa: BLE001, S110
                                    pass
                            try:
                                asyncio.run_coroutine_threadsafe(
                                    _send_final(), loop)
                            except RuntimeError:  # the loop is closing
                                pass

                        threading.Thread(
                            target=_run, name="qwen-install", daemon=True
                        ).start()
                        await websocket.send_json({
                            "type": "qwen_install",
                            "state": "running",
                            "message": "starting the Qwen3-TTS install…",
                        })
                elif cmd == "uninstall_qwen":
                    # v0.4.0: remove the add-on (the dir + its sys.path entry). The
                    # engine preference is left alone — the next engine build
                    # falls back to Piper with a warning ("degrade, never
                    # abort"); a *live* Qwen engine is rebuilt now so the next
                    # cue never hits the removed stack. The model-weight cache
                    # (HF) stays — it is not part of the add-on.
                    from ..voice import qwen_install as qi

                    try:
                        info = qi.uninstall_qwen()
                        engine = getattr(state, "tts", None)
                        if engine is not None and \
                                getattr(engine, "name", None) == "qwen3-tts":
                            state.tts = None
                            state._tts_tried = False
                            orch.tts = get_tts_engine(state)
                        # v0.4.4: logged like every other viewer message.
                        log.info("Qwen3-TTS add-on removed (%s)",
                                 info.get("removed"))
                        await websocket.send_json({
                            "type": "qwen_install",
                            "state": "done",
                            "message": "Qwen3-TTS add-on removed",
                            "removed": info.get("removed"),
                            "voice": _voice_info(state),
                        })
                    except qi.QwenInstallError as exc:
                        log.error("Qwen3-TTS add-on removal failed: %s", exc)
                        await websocket.send_json({
                            "type": "qwen_install",
                            "state": "error",
                            "message": str(exc),
                        })
                elif cmd == "set_model":
                    # M4: switch the vision/LLM model live. `orch.set_model`
                    # updates the *shared* client + config, so the choice applies to
                    # the next document load and is persisted by "Save". (Vision for
                    # the document already open is pre-computed in the background, so
                    # the new model fully takes effect on the next load.)
                    m = orch.set_model(msg.get("llm_model") or msg.get("model"))
                    st = orch.status()
                    st["llm_model"] = m
                    await websocket.send_json({"type": "state", **st})
                elif cmd == "set_local_only":
                    # M4: toggle the no-cloud-egress setting live; "Save" persists it.
                    lo = orch.set_local_only(msg.get("local_only", True))
                    st = orch.status()
                    st["local_only"] = lo
                    await websocket.send_json({"type": "state", **st})
                elif cmd == "set_ollama_host":
                    # M4: point the shared vision client at a *different* Ollama server
                    # (the "Refresh models" button). Updates the client + config, then
                    # re-probes so the model picker + badge refresh *now* — no page
                    # reload. The reply carries the fresh vision info + the host the
                    # reader is now pointing at, for the UI.
                    orch.set_ollama_host(msg.get("host"))
                    from .api import _vision_info
                    vision = _vision_info(state, probe=True)
                    await websocket.send_json({
                        "type": "vision",
                        "vision": vision,
                        "host": vision.get("host"),
                    })
                elif cmd == "regenerate_vision":
                    # M7: the re-generate button — re-run the vision precompute
                    # for the open document with the *currently selected* model.
                    # A run already in flight is not retriggered (the reply
                    # carries its status instead), so two VLM batches never
                    # conflict; the completion is pushed as another
                    # `vision_explain` frame when the background run finishes.
                    st = orch.regenerate_vision()
                    await websocket.send_json({"type": "vision_explain", **st})
                elif cmd == "status":
                    await websocket.send_json({"type": "state", **orch.status()})
                else:
                    log.debug("unknown ws command: %s", cmd)
        except WebSocketDisconnect:
            log.info("viewer disconnected")
        except Exception:  # pragma: no cover
            log.exception("ws loop error")
            try:
                await websocket.send_json({"type": "error", "text": "stream error"})
            except Exception:  # noqa: BLE001, S110
                pass
        finally:
            # v0.4.3: stop the model-download watcher with the connection.
            if _qwen_progress_task is not None:
                _qwen_progress_task.cancel()

    return router


def _parse(data: str):
    """Best-effort JSON parse of an inbound control frame."""
    import json

    try:
        return json.loads(data)
    except Exception:  # noqa: BLE001
        log.debug("could not parse ws frame: %r", data[:120])
        return None
