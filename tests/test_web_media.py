from jarvis.engine import web_media as w


def test_tiktok_cache_exact_and_word_match(tmp_path, monkeypatch):
    monkeypatch.setattr(w, "_cache_file", lambda: tmp_path / "c.json")
    assert w._from_cache("vr headsets") is None
    w._cache_save("VR headsets 2026", {"id": "1", "url": "u1"})
    w._cache_save("cooking pasta", {"id": "2", "url": "u2"})
    assert w._from_cache("vr headsets 2026")["id"] == "1"
    assert w._from_cache("best vr headsets")["id"] == "1"
    assert "at" not in w._from_cache("best vr headsets")
    assert w._from_cache("pasta recipes") is None  # one shared word is a different topic
    w._cache_save("Jensen Huang recent news", {"id": "3", "url": "u3"})
    assert w._from_cache("recent Meta smart glasses") is None
    assert w._from_cache("Jensen Huang latest")["id"] == "3"


def test_local_images_skips_failures(tmp_path, monkeypatch):
    monkeypatch.setattr(w, "_cache_file", lambda: tmp_path / "c.json")
    monkeypatch.setattr(w, "_fetch_image", lambda im, f, t: None if "bad" in im["image"] else {**im, "file": "x"})
    ims = [{"image": "https://a/bad"}, {"image": "https://a/1"}, {"image": "https://a/bad"}, {"image": "https://a/2"},
           {"image": "https://a/3"}]
    assert [i["image"] for i in w.local_images(ims)] == ["https://a/1", "https://a/2"]


def test_off_topic_pictures_are_dropped():
    q = "recent Meta smart glasses"
    assert not w.on_topic(q, {"title": "AWS Developer Day", "url": "https://youtube.com/watch?v=1"})
    assert not w.on_topic(q, {"title": "DEVELOPER", "url": "https://backloggd.com/games/developer"})
    assert w.on_topic(q, {"title": "Ray-Ban Meta Gen 3", "url": "https://bestbuy.com/x"})
    assert w.on_topic(q, {"title": "", "url": "https://example.com/smart-glasses-review.jpg"})
