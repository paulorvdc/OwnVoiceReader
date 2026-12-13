"""Tests for M7 — usage improvements for vision and settings.

Hermetic coverage of the M7 checkboxes (no server, no real VLM, no TTS, no PDF):

  * **Guarantee full explanation** — a vision description is *never truncated*:
    it is spoken in full across as many cues as it needs (the old length cap is
    gone), so a bigger VLM's fuller description is not cut off.
  * **Re-generate button** — the orchestrator tracks the precompute lifecycle
    (``unavailable`` / ``running`` / ``done`` + filled/total counts); a run in
    flight is **not** retriggered (no conflicting VLM batches); re-generation
    uses the *currently selected* model; the status rides on ``status()`` and
    the WS ``hello`` frame, a ``regenerate_vision`` command replies with a
    ``vision_explain`` frame, and the completion is pushed when the run ends.

The input is synthetic :class:`Block` objects and fake LLM clients, so this is
deterministic and needs no model.
"""

from __future__ import annotations

import asyncio
import threading
from types import SimpleNamespace

from ownvoicereader.config import Config
from ownvoicereader.llm.client import LlmClient
from ownvoicereader.model import (
    BBox,
    Block,
    BlockKind,
    ReadingDocument,
    ReadingEventType,
)
from ownvoicereader.reader.orchestrator import Orchestrator
from ownvoicereader.reader.timeline import (
    ExplainItem,
    _clean_vision,
    compose_explanation,
)


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
class FakeClient(LlmClient):
    """A deterministic client: returns canned answers in order and records the
    calls. With ``block`` set, each call waits on :attr:`release` (after setting
    :attr:`entered`) so a test can hold a run *in flight* deterministically."""

    name = "fake"

    def __init__(self, responses=("a chart.",)):
        self._responses = list(responses)
        self.calls = 0
        self.last_model = None
        self.block = False
        self.entered = threading.Event()
        self.release = threading.Event()

    @property
    def available(self) -> bool:
        return True

    def _chat_sync(self, model, messages, stream, options):
        self.calls += 1
        self.last_model = model
        if self.block:
            self.entered.set()
            self.release.wait(timeout=10)
        return self._responses[min(self.calls - 1, len(self._responses) - 1)]


def _fig_doc() -> ReadingDocument:
    """A document with one figure: a caption block, the FIGURE block itself, and
    a prose block referencing it (same page, so ``link_media`` pairs them and
    the schedule has exactly one item)."""
    doc = ReadingDocument()
    doc.blocks = [
        Block.text_block("Figure 1: Illustration of the pipeline.", 0,
                         BBox(0, 500, 200, 520)),
        Block.figure_block(b"png-bytes", 0, BBox(0, 300, 200, 490)),
        Block.text_block("See Fig. 1 below.", 0),
    ]
    return doc


# A description well over the old 280-char cap, in several sentences — the shape
# a bigger VLM actually produces.
_LONG_VISION = (
    "A three-stage pipeline that first tokenizes the input and then routes it "
    "through a shared encoder before a lightweight decoder head produces the "
    "final scores. The three stages run in parallel and their outputs are fused "
    "by a small gating network. The gating network weights each stage by its "
    "confidence so that unreliable predictions are down-weighted before the "
    "final answer is returned to the reader."
)


def _drive(orch):
    async def go():
        events = []
        while True:
            r = await orch.emit_next()
            if r is None:
                break
            events.append(r[0])
        return events
    return asyncio.run(go())


def _app(st):
    from fastapi import FastAPI

    from ownvoicereader.server.api import build_api_router
    from ownvoicereader.server.stream import build_stream_router

    app = FastAPI()
    app.include_router(build_stream_router(st))
    app.include_router(build_api_router(st))
    return app


def _stream_state(llm=None, document=None) -> SimpleNamespace:
    """A ServerState stand-in with every engine cache pre-set to None+tried, so
    the WS handshake never builds a real TTS/LLM/OCR engine (hermetic)."""
    return SimpleNamespace(
        config=Config(),
        document=document if document is not None else ReadingDocument(),
        load_error=None, pdf_path=None, temp_dir=None,
        tts=None, _tts_tried=True,
        llm=llm, _llm_tried=True,
        ocr=None, _ocr_tried=True,
    )


# --------------------------------------------------------------------------- #
# Checkbox 1 — the explanation is never truncated
# --------------------------------------------------------------------------- #
def test_clean_vision_keeps_full_length():
    # M7: no length cap — the whole description survives (only the first word's
    # case is tidied), with no "…" cut.
    norm = " ".join(_LONG_VISION.split())
    out = _clean_vision(_LONG_VISION)
    assert out == norm[0].lower() + norm[1:]
    assert len(out) == len(norm)   # nothing was truncated
    assert "…" not in out


def test_clean_vision_still_tidies():
    # The tidying is kept: a self-reference lead-in is stripped and the first
    # word is lower-cased so it follows "Figure 1, …".
    out = _clean_vision("This figure shows a pipeline of three stages.")
    assert out.startswith("a pipeline")


def test_compose_explanation_not_truncated():
    item = ExplainItem(target="fig:1", kind=BlockKind.FIGURE, label="1",
                       label_word="Figure", vision=_LONG_VISION)
    text = compose_explanation(item)
    assert len(text) > 280          # the old cap would have cut here
    assert text.endswith("returned to the reader.")
    assert "…" not in text


def test_orchestrator_speaks_long_vision_in_full():
    # End-to-end: a long vision description is spoken across as many cues as it
    # needs — every word survives, in order, none is cut off.
    orch = Orchestrator(_fig_doc(), None)   # no llm -> no vision thread
    item = None
    for items in orch.explain_schedule.values():
        for it in items:
            it.vision = _LONG_VISION
            it.text = compose_explanation(it)
            item = it
    assert item is not None
    expected = " ".join(item.text.split())
    events = _drive(orch)
    body = [e for e in events
            if e.type == ReadingEventType.EXPLAIN and e.meta.get("phase") == "body"]
    assert len(body) >= 2, [e.text for e in body]
    joined = " ".join(" ".join(e.text.split()) for e in body)
    assert joined == expected       # the full description, cue by cue
    assert "…" not in joined


# --------------------------------------------------------------------------- #
# Checkbox 2 — the precompute lifecycle + the re-generate button
# --------------------------------------------------------------------------- #
def test_vision_status_unavailable_without_llm():
    orch = Orchestrator(_fig_doc(), None)
    st = orch.vision_status()
    assert st == {"state": "unavailable", "filled": 0, "total": 1}
    # A click with no vision client at all stays red — no thread is started.
    again = orch.regenerate_vision()
    assert again["state"] == "unavailable"
    assert orch._vision_thread is None


def test_vision_status_running_then_done():
    client = FakeClient()
    client.block = True   # hold the load-time run in flight, deterministically
    orch = Orchestrator(_fig_doc(), None, llm=client)
    assert client.entered.wait(timeout=10)
    # The load-time precompute is in flight while the run is held.
    assert orch.vision_status()["state"] == "running"
    client.release.set()
    orch._vision_thread.join(timeout=10)
    st = orch.vision_status()
    assert st["state"] == "done"
    assert st["filled"] == 1 and st["total"] == 1
    assert client.calls == 1


def test_regenerate_while_running_is_not_retriggered():
    # The guard: a run in flight cannot be retriggered, so two VLM batches
    # never conflict.
    client = FakeClient()
    client.block = True
    orch = Orchestrator(_fig_doc(), None, llm=client)
    assert client.entered.wait(timeout=10)   # the load-time batch is in flight
    st = orch.regenerate_vision()
    assert st["state"] == "running"          # ...the click is a no-op
    assert client.calls == 1                 # ...the VLM was not called again
    client.release.set()
    orch._vision_thread.join(timeout=10)
    assert orch.vision_status()["state"] == "done"


def test_regenerate_reruns_with_the_selected_model():
    client = FakeClient(responses=("first pass.", "second pass."))
    orch = Orchestrator(_fig_doc(), None, llm=client)
    orch._vision_thread.join(timeout=10)
    items = [it for lst in orch.explain_schedule.values() for it in lst]
    assert len(items) == 1
    item = items[0]
    assert item.vision == "first pass."
    # The user picks a different model, then re-generates: the batch runs again
    # with the *currently selected* model and overwrites the description.
    orch.set_model("qwen3-vl:8b")
    client.block = True   # hold the re-run in flight, deterministically
    st = orch.regenerate_vision()
    assert st["state"] == "running"
    assert client.entered.wait(timeout=10)
    client.release.set()
    orch._vision_thread.join(timeout=10)
    st = orch.vision_status()
    assert st["state"] == "done" and st["filled"] == 1
    assert client.calls == 2
    assert item.vision == "second pass."
    assert client.last_model == "qwen3-vl:8b"


def test_vision_notify_hook_receives_final_status():
    # The stream's push hook is called (from the worker thread) with the final
    # status when a run finishes — the viewer updates without a reload.
    seen = []
    client = FakeClient()
    orch = Orchestrator(_fig_doc(), None, llm=client, vision_notify=seen.append)
    orch._vision_thread.join(timeout=10)
    assert seen == [{"state": "done", "filled": 1, "total": 1}]


def test_status_carries_vision_explain():
    orch = Orchestrator(_fig_doc(), None)
    assert orch.status()["vision_explain"] == orch.vision_status()


# --------------------------------------------------------------------------- #
# Checkbox 2 — the WS surface (real stream.py handler)
# --------------------------------------------------------------------------- #
def test_ws_hello_carries_vision_explain():
    from starlette.testclient import TestClient

    st = _stream_state(llm=None, document=_fig_doc())
    client = TestClient(_app(st))
    with client.websocket_connect("/ws") as ws:
        hello = ws.receive_json()
        assert hello["type"] == "hello"
        ve = hello["state"]["vision_explain"]
        assert ve["state"] == "unavailable"   # no vision client
        assert ve["total"] == 1


def test_ws_hello_stays_first_when_the_run_finishes_during_handshake():
    """Regression (v0.4.0 CI): the load-time vision run can finish *during*
    the handshake — the handler's probe await is the window where a
    worker-thread push used to beat `hello` outright (the CI scheduler made
    it happen, breaking the frame-order invariant the viewer resyncs from).
    The pre-handshake push is now queued and flushed right after `hello`."""
    import time

    from starlette.testclient import TestClient

    class GatedProbe(FakeClient):
        """The re-probe blocks until released — the handshake stalls inside
        the probe while the (fast, unblocked) vision run finishes and pushes
        its status from the worker thread."""

        def refresh(self):
            self.entered.set()
            self.release.wait(timeout=10)

    client = GatedProbe()
    st = _stream_state(llm=client, document=_fig_doc())
    with TestClient(_app(st)) as tc:
        with tc.websocket_connect("/ws") as ws:
            # The handler is stalled in the probe; give the vision run time
            # to finish and push — with the fix the push is *queued* (the
            # frame cannot beat hello); without it, this is the race.
            assert client.entered.wait(timeout=10)
            time.sleep(0.2)
            client.release.set()
            hello = ws.receive_json()
            assert hello["type"] == "hello"
            nxt = ws.receive_json()
            assert nxt["type"] == "vision_explain"
            assert nxt["state"] == "done"
            assert nxt["filled"] == 1 and nxt["total"] == 1


def test_ws_regenerate_vision_reply_and_push():
    from starlette.testclient import TestClient

    client = FakeClient()
    client.block = True
    st = _stream_state(llm=client, document=_fig_doc())
    ws_client = TestClient(_app(st))
    with ws_client.websocket_connect("/ws") as ws:
        hello = ws.receive_json()
        assert hello["state"]["vision_explain"]["state"] == "running"
        assert client.entered.wait(timeout=10)
        # A click while a run is in flight is NOT retriggered (the guard).
        ws.send_json({"cmd": "regenerate_vision"})
        reply = ws.receive_json()
        assert reply["type"] == "vision_explain"
        assert reply["state"] == "running"
        assert client.calls == 1
        # When the run finishes, the completion is pushed without a reload.
        client.release.set()
        done = None
        for _ in range(5):
            frame = ws.receive_json()
            if frame["type"] == "vision_explain" and frame["state"] == "done":
                done = frame
                break
        assert done is not None
        assert done["filled"] == 1 and done["total"] == 1