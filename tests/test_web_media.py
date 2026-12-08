from jarvis.engine import web_media as w


def test_tiktok_cache_exact_and_word_match(tmp_path, monkeypatch):
    monkeypatch.setattr(w, "_cache_file", lambda: tmp_path / "c.json")
    assert w._from_cache("vr headsets") is None
    w._cache_save("VR headsets 2026", {"id": "1", "url": "u1"})
    w._cache_save("cooking pasta", {"id": "2", "url": "u2"})
    assert w._from_cache("vr headsets 2026")["id"] == "1"
    assert w._from_cache("best vr headsets")["id"] == "1"
    assert "at" not in w._from_cache("pasta recipes")
