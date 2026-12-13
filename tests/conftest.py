"""Shared test fixtures — hermeticity guards for the whole suite."""

from __future__ import annotations

import sys

import pytest

from ownvoicereader.voice import qwen_install as _qi


@pytest.fixture(autouse=True)
def _hermetic_qwen_addon(tmp_path, monkeypatch):
    """Keep the v0.4.0 in-app add-on out of the suite.

    Every test sees an empty temp add-on dir (never the real user dir — a dev
    machine may have the Qwen3-TTS stack installed there), the machine-profile
    cache is reset around it, and any ``sys.path`` entry the installer added
    is removed afterwards (no test relies on a path surviving its own test).
    """
    monkeypatch.setenv(_qi.QWEN_DIR_ENV, str(tmp_path / "qwen-addon"))
    _qi.reset_profile_cache()
    _qi.reset_lockfile_cache()
    before = list(sys.path)
    yield
    sys.path[:] = before
    _qi.reset_profile_cache()
    _qi.reset_lockfile_cache()