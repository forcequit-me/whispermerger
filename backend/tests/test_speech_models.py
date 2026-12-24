"""Speech models beside Whisper (modelstore.ENGINE_MODELS): catalogue, install check, download
plan, removal, the Use refusal, and the list shape Ingest reads. No network, no graphics card."""

import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app import fetch, modelstore as ms, routes
from app.main import create_app

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import actions  # noqa: E402

TRYOUT = Path.home() / "wm-tryout" / "models"     # the try-out's tested files, on the owner's machine


@pytest.fixture
def hf_cache(tmp_path, monkeypatch):
    """An empty Hugging Face cache of the test's own; the fermion folder sits beside it."""
    import huggingface_hub.constants as c
    hub = tmp_path / "huggingface" / "hub"
    hub.mkdir(parents=True)
    monkeypatch.setattr(c, "HF_HUB_CACHE", str(hub))
    return hub


def _snapshot(hub: Path, repo: str, revision: str, name: str) -> Path:
    f = hub / f"models--{repo.replace('/', '--')}" / "snapshots" / revision / name
    f.parent.mkdir(parents=True)
    f.write_bytes(b"x")
    return f


def test_ids_and_catalogue():
    from faster_whisper.tokenizer import _LANGUAGE_CODES
    assert len(ms.ENGINE_MODELS) == 12
    for key, meta in ms.ENGINE_MODELS.items():
        e = ms.get(f"speech:{key}")
        assert (e.id, e.kind, e.name, e.repo, e.file) == (f"speech:{key}", "speech", meta["label"], meta["repo"],
                                                          meta["file"])
        assert len(e.revision) == 40 and e.size_mb > 0
        assert set(meta["languages"]) <= set(_LANGUAGE_CODES), key      # codes the app knows
        for field in ("engine", "needs_language", "accuracy", "speed", "maker", "licence", "licence_url", "credit"):
            assert meta[field] not in (None, ""), (key, field)
        assert meta["licence_url"].startswith("https://")
    assert ms.get("speech:nope") is None and ms.get("speech:") is None
    assert [e.id for e in ms.entries() if e.kind == "speech"] == [f"speech:{k}" for k in ms.ENGINE_MODELS]
    # the owner's decisions 3 and 7
    assert "pt" not in ms.ENGINE_MODELS["granite-4.1-2b"]["languages"]
    assert ms.ENGINE_MODELS["canary-180m-flash"]["languages"] == ["de", "en", "es", "fr"]
    assert "overlapping meeting speech" in ms.ENGINE_MODELS["canary-180m-flash"]["accuracy"]
    assert {k for k, m in ms.ENGINE_MODELS.items() if m["english_only"]} == {"canary-qwen-2.5b",
                                                                             "parakeet-unified-en-0.6b"}
    assert {k for k, m in ms.ENGINE_MODELS.items() if m["needs_language"]} == {
        "cohere-transcribe", "canary-1b-v2", "canary-180m-flash"}
    assert ms.ENGINE_MODELS["phonon-2.5"]["engine"] == "phonon"
    assert ms.ENGINE_MODELS["phonon-2.5"]["device"] == "processor"


@pytest.mark.skipif(not TRYOUT.is_dir(), reason="the try-out's model folder is on the owner's machine only")
def test_pinned_revisions_are_the_tested_ones():
    for key, meta in ms.ENGINE_MODELS.items():
        if meta["engine"] == "phonon":
            ref = TRYOUT / "phonon" / "models--FermionResearch--Phonon-2.5" / "refs" / "main"
            assert ref.read_text().strip() == meta["revision"]
            continue
        v = json.loads((TRYOUT / key / "verified.json").read_text("utf-8"))
        assert (v["repo"], v["file"], v["revision"]) == (meta["repo"], meta["file"], meta["revision"]), key
        assert round(v["size"] / 1e6) == meta["size_mb"], key


def test_phonon_names_match_its_package(tmp_path, monkeypatch, hf_cache):
    from fermion import cli
    from fermion._catalog import SPEECH_PROFILES
    from fermion._speech import fetch as ff
    meta = ms.ENGINE_MODELS["phonon-2.5"]
    pin = SPEECH_PROFILES[meta["profile"]]
    assert (pin["repo"], pin["filename"], pin["unpack_dir"]) == (meta["repo"], meta["file"], meta["unpack_dir"])
    assert round(pin["download_bytes"] / 1e6) == meta["size_mb"]
    assert pin["unpacked_bytes"] + cli._SPACE_MARGIN == meta["unpack_bytes"]
    monkeypatch.setenv("FERMION_CACHE_DIR", str(ms.fermion_dir()))
    assert ff.profile_dir(pin["repo"], pin["unpack_dir"]) == ms._phonon_dir(ms.get("speech:phonon-2.5"))


def test_phonon_and_transformers_both_import():
    """Phonon refuses to load without transformers; its package asks for transformers 5, the app keeps 4."""
    import fermion._speech.fetch  # noqa: F401
    import transformers
    assert transformers.__version__.startswith("4.")


def test_install_check_needs_the_pinned_revision(hf_cache):
    e = ms.get("speech:canary-180m-flash")
    assert not ms.is_installed(e) and not ms.has_partial(e)
    _snapshot(hf_cache, e.repo, "0" * 40, e.file)                   # another revision: not ours
    assert not ms.is_installed(e)
    _snapshot(hf_cache, e.repo, e.revision, e.file)
    assert ms.is_installed(e)


def test_phonon_install_check_wants_a_complete_unpack(hf_cache):
    e = ms.get("speech:phonon-2.5")
    d = ms._phonon_dir(e)
    assert d == hf_cache.parent / "fermion" / "speech" / "FermionResearch__Phonon-2.5" / e.info["unpack_dir"]
    d.mkdir(parents=True)
    (d / "config.json").write_text("{}")
    assert not ms.is_installed(e)                                   # half unpacked
    (d / "packed_manifest.json").write_text("{}")
    assert ms.is_installed(e)


REV = "c" * 40                               # the commit the stand-in Hub gives


def _siblings(*files):
    return SimpleNamespace(sha=REV, siblings=[SimpleNamespace(rfilename=n, size=s, lfs={"sha256": sha}, blob_id="b")
                                              for n, s, sha in files])


def test_plan_pins_the_revision_and_takes_one_file(hf_cache, monkeypatch):
    import huggingface_hub
    asked = []

    def model_info(self, repo, revision=None, files_metadata=False, timeout=None):
        asked.append((repo, revision))
        return _siblings(("canary-180m-flash-Q8_0.gguf", 218_447_648, "aa"), ("README.md", 10, "bb"),
                         ("canary-180m-flash-F16.gguf", 400_000_000, "cc"))

    monkeypatch.setattr(huggingface_hub.HfApi, "model_info", model_info)
    e = ms.get("speech:canary-180m-flash")
    spec, measure, total = ms._plan(e)
    assert spec == {"kind": "hf", "repo": e.repo, "files": [e.file], "revision": e.revision}
    assert asked == [(e.repo, e.revision)] and total == 218_447_648 and measure() == 0
    blob = hf_cache / f"models--{e.repo.replace('/', '--')}" / "blobs" / "aa.incomplete"
    blob.parent.mkdir(parents=True)
    blob.write_bytes(b"x" * 1000)
    assert measure() == 1000 and ms.has_partial(e)


def test_whisper_plan_fetches_the_model_file_last(hf_cache, monkeypatch):
    import huggingface_hub
    monkeypatch.setattr(huggingface_hub.HfApi, "model_info", lambda self, repo, revision=None, files_metadata=False, timeout=None:
                        _siblings(("config.json", 1, "a"), ("model.bin", 2, "b"), ("vocabulary.txt", 4, "d"),
                                   ("x.txt", 3, "c")))
    spec, _, total = ms._plan(ms.get("whisper:tiny"))
    assert spec == {"kind": "hf", "repo": ms.get("whisper:tiny").repo, "files": ["config.json", "vocabulary.txt", "model.bin"]}
    assert total == 7


def test_phonon_plan_runs_the_package_in_the_fermion_folder(hf_cache, monkeypatch):
    import huggingface_hub
    monkeypatch.setattr(huggingface_hub.HfApi, "model_info", lambda self, repo, revision=None, files_metadata=False, timeout=None:
                        _siblings(("phonon-2.5.fsq", 156_181_652, "f"), ("phonon-2.5.bps.tar.zst", 162_587_031, "z")))
    e = ms.get("speech:phonon-2.5")
    spec, measure, total = ms._plan(e)
    assert spec == {"kind": "phonon", "cache": str(hf_cache.parent / "fermion"), "profile": "five-value-25"}
    assert total == 156_181_652 and measure() == 0
    blobs = ms._download_dir(e) / "blobs"
    blobs.mkdir(parents=True)
    (blobs / "readme").write_bytes(b"x" * 100)
    (blobs / "f.incomplete").write_bytes(b"x" * 5000)
    assert measure() == 5100 and ms.has_partial(e)


def _moved(blob, to):
    """A finished file where Windows allows no links: moved out of blobs into snapshots."""
    to.parent.mkdir(parents=True, exist_ok=True)
    blob.replace(to)


def test_a_finished_file_still_counts_where_windows_allows_no_links(hf_cache, monkeypatch):
    """The figure fell to 0% near the end of a download: the finished file had left the blobs folder."""
    import huggingface_hub
    monkeypatch.setattr(huggingface_hub.HfApi, "model_info", lambda self, repo, revision=None, files_metadata=False, timeout=None:
                        _siblings(("config.json", 10, "a"), ("model.bin", 1000, "b"), ("vocabulary.txt", 5, "d")))
    e = ms.get("whisper:tiny")
    _, measure, total = ms._plan(e)
    blobs, snap = ms._download_dir(e) / "blobs", ms._download_dir(e) / "snapshots"
    blobs.mkdir(parents=True)
    old = snap / ("0" * 40) / "model.bin"                            # an older version's file is not part of this download
    old.parent.mkdir(parents=True)
    old.write_bytes(b"x" * 900)
    assert measure() == 0
    for name, sha, size in (("config.json", "a", 10), ("vocabulary.txt", "d", 5), ("model.bin", "b", 1000)):
        (blobs / f"{sha}.incomplete").write_bytes(b"x" * size)
        before = measure()
        (blobs / f"{sha}.incomplete").replace(blobs / sha)
        assert measure() == before
        _moved(blobs / sha, snap / REV / name)
        assert measure() == before
    assert before == total == 1015
    (blobs / "b").write_bytes(b"x" * 1000)                           # in both places, as with a link: counted once
    assert measure() == total


def test_phonons_finished_file_still_counts_where_windows_allows_no_links(hf_cache, monkeypatch):
    import huggingface_hub
    monkeypatch.setattr(huggingface_hub.HfApi, "model_info", lambda self, repo, revision=None, files_metadata=False, timeout=None:
                        _siblings(("phonon-2.5.fsq", 156_181_652, "f")))
    e = ms.get("speech:phonon-2.5")
    _, measure, _ = ms._plan(e)
    blobs, snap = ms._download_dir(e) / "blobs", ms._download_dir(e) / "snapshots" / REV
    blobs.mkdir(parents=True)
    (blobs / "f").write_bytes(b"x" * 5000)
    assert measure() == 5000
    _moved(blobs / "f", snap / "phonon-2.5.fsq")
    assert measure() == 5000
    real = Path.is_symlink                                           # with links: the file in blobs, its link in snapshots
    (blobs / "f").write_bytes(b"x" * 5000)
    monkeypatch.setattr(Path, "is_symlink", lambda p: p.name == "phonon-2.5.fsq" or real(p))
    assert measure() == 5000


def test_fetch_passes_the_revision(monkeypatch):
    import huggingface_hub
    got = []
    monkeypatch.setattr(huggingface_hub, "hf_hub_download", lambda repo, name, revision=None: got.append(
        (repo, name, revision)))
    fetch.fetch_hf("r/x", ["a.gguf"], "abc")
    fetch.fetch_hf("r/y", ["config.json"])
    assert got == [("r/x", "a.gguf", "abc"), ("r/y", "config.json", None)]


def test_fetch_phonon_uses_the_package_then_drops_the_download(tmp_path, monkeypatch):
    from fermion._speech import fetch as ff
    monkeypatch.delenv("FERMION_CACHE_DIR", raising=False)
    monkeypatch.delenv("FERMION_SPEECH_FETCH_ANYWAY", raising=False)
    download = tmp_path / "models--FermionResearch--Phonon-2.5" / "blobs"
    calls = []

    def ensure(repo, key, pin, quiet=False):
        calls.append((repo, key, pin["unpack_dir"], os.environ["FERMION_CACHE_DIR"],
                      os.environ["FERMION_SPEECH_FETCH_ANYWAY"]))
        download.mkdir(parents=True)

    monkeypatch.setattr(ff, "ensure", ensure)
    fetch.fetch_phonon(str(tmp_path), "five-value-25")
    assert calls == [("FermionResearch/Phonon-2.5", "five-value-25", "model_phonon25_f25x1_48k_int6",
                      str(tmp_path), "1")]
    assert not download.parent.exists()


def test_remove_deletes_the_download_and_phonons_unpacked_folder(hf_cache):
    e = ms.get("speech:qwen3-asr-0.6b")
    _snapshot(hf_cache, e.repo, e.revision, e.file)
    ms.remove(e)
    assert not ms.is_installed(e) and not ms._repo_dir(e.repo).exists()

    p = ms.get("speech:phonon-2.5")
    d = ms._phonon_dir(p)
    d.mkdir(parents=True)
    (d / "config.json").write_text("{}")
    (d / "packed_manifest.json").write_text("{}")
    (d.parent / f"{d.name}.lock").write_text("")
    (ms._download_dir(p) / "blobs").mkdir(parents=True)
    other = hf_cache.parent / "fermion" / "speech" / "Someone__Else"
    other.mkdir(parents=True)
    ms.remove(p)
    assert not ms.is_installed(p) and not d.parent.exists() and not ms._download_dir(p).exists()
    assert other.exists()                                           # only Phonon-2.5's folders go


def test_speech_model_setting():
    assert ms.active_speech() == "whisper:large-v3"
    ms.set_active_speech("speech:parakeet-ultra")
    assert ms.active_speech() == "speech:parakeet-ultra" and ms.active_whisper() == "large-v3"
    ms.set_active_whisper("small")                                  # choosing Whisper clears it
    assert ms.active_speech() == "whisper:small"
    with pytest.raises(ValueError):
        ms.set_active_speech("whisper:small")
    with pytest.raises(ValueError):
        ms.set_active_speech("speech:nope")
    ms.SETTINGS_FILE.write_text(json.dumps({"speech_model": "speech:gone", "whisper_model": "base"}))
    assert ms.active_speech() == "whisper:base"                     # an unknown id falls back to Whisper


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(routes.api, "unload_models", lambda: None)
    return TestClient(create_app())


def test_use_accepts_a_downloaded_model_beside_whisper(monkeypatch):
    unloaded = []
    monkeypatch.setattr(routes.api, "unload_models", lambda: unloaded.append(1))
    client = TestClient(create_app())
    installed = {"speech:canary-180m-flash"}
    monkeypatch.setattr(ms, "is_installed", lambda e: e.id in installed or e.id == "whisper:large-v3")
    r = client.post("/api/models/speech:canary-180m-flash/use")
    assert r.status_code == 200 and r.json() == {"active": "speech:canary-180m-flash"}
    assert unloaded == [1]                                          # the old model's memory freed
    assert client.get("/api/models").json()["active"] == "speech:canary-180m-flash"
    assert ms.active_speech() == "speech:canary-180m-flash" and ms.active_whisper() == "large-v3"
    assert client.post("/api/models/speech:parakeet-ultra/use").status_code == 409   # not downloaded
    assert client.post("/api/models/speech:nope/use").status_code == 404
    assert client.post("/api/models/whisper:large-v3/use").json() == {"active": "whisper:large-v3"}
    assert ms.active_speech() == "whisper:large-v3"                 # choosing Whisper again clears it


def test_remove_guards_the_speech_model_in_use(client, monkeypatch):
    removed = []
    monkeypatch.setattr(ms, "remove", removed.append)
    ms.set_active_speech("speech:parakeet-ultra")
    assert client.get("/api/models").json()["active"] == "speech:parakeet-ultra"
    assert client.delete("/api/models/speech:parakeet-ultra").status_code == 409
    assert client.delete("/api/models/whisper:large-v3").status_code == 409   # still whisper_model
    assert client.delete("/api/models/speech:qwen3-asr-0.6b").json() == {"removed": True}
    assert [e.id for e in removed] == ["speech:qwen3-asr-0.6b"]


@pytest.fixture
def api(client, monkeypatch):
    def request(method, path, body=None, timeout=120, raw=False):
        r = client.request(method, path, json=body)
        if r.status_code >= 400:
            raise actions.ActionError(f"{r.status_code}: {r.json().get('detail')}")
        return r.content if raw else r.json()

    monkeypatch.setattr(actions, "_request", request)
    monkeypatch.setattr(actions, "_listening", lambda: True)
    monkeypatch.setattr(actions, "ensure_server", lambda: None)
    return client


def test_list_models_shape_keeps_ingests_fields(api, monkeypatch):
    monkeypatch.setattr(ms, "is_installed", lambda e: e.id in ("whisper:large-v3", "speech:phonon-2.5"))
    monkeypatch.setattr(ms, "has_partial", lambda e: e.id == "speech:canary-1b-v2")
    monkeypatch.setattr(ms, "disk_free", lambda: 1_000_000_000)
    m = actions.list_models()
    assert set(m) == {"active", "my_languages", "auto_portuguese", "pt_model", "pt_punctuation", "disk_free_mb",
                      "downloaded", "models", "working_folder", "working_folder_problem"}   # earlier fields unchanged
    assert m["my_languages"] == [] and m["auto_portuguese"] is None and m["active"] == "whisper:large-v3"
    assert m["pt_model"] == "large-v3"                                                     # the default
    n = len(ms.WHISPER_MODELS) + 12
    assert len(m["models"]) == n and m["downloaded"] == f"2 of {n}"
    old = {"id", "name", "size_mb", "installed", "partial", "download", "download_error"}
    new = {"engine", "languages", "english_only", "needs_language", "credit"}
    assert all(set(x) == old | new for x in m["models"])
    by_id = {x["id"]: x for x in m["models"]}
    assert by_id["speech:canary-1b-v2"]["partial"] and by_id["speech:phonon-2.5"]["installed"]
    assert by_id["speech:granite-4.1-2b"]["languages"] == ["de", "en", "es", "fr", "ja"]
    assert by_id["speech:canary-qwen-2.5b"]["english_only"] and by_id["speech:cohere-transcribe"]["needs_language"]
    assert by_id["speech:parakeet-ultra"]["credit"].endswith("8-bit conversion by handy-computer")
    assert by_id["speech:phonon-2.5"]["credit"].endswith("re-trained for 25 languages and compressed by Fermion Research")
    assert by_id["whisper:large-v3"]["engine"] == "faster-whisper" and by_id["whisper:large-v3"]["languages"] is None
    assert by_id["whisper:small.en"]["english_only"] and not by_id["whisper:small"]["english_only"]
    assert [x["id"] for x in actions.list_models(installed_only=True)["models"]] == ["whisper:large-v3",
                                                                                      "speech:phonon-2.5"]
    timing = actions.list_models(kind="word-timing")["models"]
    assert timing and all(set(x) == old and x["id"].startswith("align:") for x in timing)


def test_actions_take_speech_ids(api, monkeypatch):
    started = []
    monkeypatch.setattr(ms.downloads, "start", lambda e: started.append(e.id) or ms.Download(e.id))
    actions.download_model("speech:canary-180m-flash")
    assert started == ["speech:canary-180m-flash"]
    assert actions.cancel_download("speech:canary-180m-flash") == {"canceling": False}   # none running
    monkeypatch.setattr(ms, "is_installed", lambda e: True)
    assert actions.use_model("speech:phonon-2.5") == {"active": "speech:phonon-2.5"}
    assert actions.list_models()["active"] == "speech:phonon-2.5"
    with pytest.raises(actions.ActionError, match="404"):
        actions.download_model("speech:nope")
