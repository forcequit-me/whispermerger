"""The card engine's worker turns off NVIDIA's cooperative matrix 2 (GGML_VK_DISABLE_COOPMAT2=1) before
transcribe.cpp finds the Vulkan device, unless the variable is set outside; Phonon's worker doesn't set
it. Stand-in modules for transcribe_cpp and fermion: no graphics card, no native library."""

import os
import sys
import types

import pytest

from app import engine_worker

VAR = "GGML_VK_DISABLE_COOPMAT2"


@pytest.fixture
def fake_tc(monkeypatch):
    """A transcribe_cpp stand-in that records the variable when the device is looked up."""
    seen = {}

    def backends():
        seen["value"] = os.environ.get(VAR)
        return [types.SimpleNamespace(kind="vulkan", device_type="gpu")]

    monkeypatch.setitem(sys.modules, "transcribe_cpp", types.SimpleNamespace(backends=backends))
    return seen


def test_card_engine_turns_it_off_before_finding_the_device(fake_tc, monkeypatch):
    monkeypatch.delenv(VAR, raising=False)
    engine_worker.TranscribeCpp()
    assert fake_tc["value"] == "1"


def test_zero_set_outside_turns_it_back_on(fake_tc, monkeypatch):
    # ggml turns the feature off for any value of the variable, 0 too: the worker removes a 0
    monkeypatch.setenv(VAR, "0")
    engine_worker.TranscribeCpp()
    assert fake_tc["value"] is None


def test_another_value_set_outside_is_kept(fake_tc, monkeypatch):
    monkeypatch.setenv(VAR, "yes")
    engine_worker.TranscribeCpp()
    assert fake_tc["value"] == "yes"


def test_phonon_leaves_it_unset(monkeypatch, tmp_path):
    for name in (VAR, "FERMION_CACHE_DIR", "FERMION_DEVICE", "HF_HUB_OFFLINE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setitem(sys.modules, "fermion", types.SimpleNamespace(load_speech=lambda f, quiet: object()))
    engine = engine_worker.Phonon()
    engine.load(str(tmp_path), str(tmp_path))
    assert VAR not in os.environ
