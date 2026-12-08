from jarvis.engine import cards

NEWS = """<<<UNTRUSTED source=web>>>
Latest news: world news today

1. Storm hits coast  [Reuters]
   Thousands without power after the storm.
   https://example.com/a

2. Markets rally  [BBC]
   Stocks rose for a third day.
   https://example.com/b
<<<END UNTRUSTED>>>"""

WEATHER = """Weather for Singapore, from MET Norway.
NOW: cloudy, 26.1°C (feels 30.0°C), humidity 91.7%, wind 6 km/h
TODAY: heavyrain, 24.1..32.1°C, 7.8 mm rain
NEXT DAYS: 2026-12-10: heavyrain, 23.9..30.3°C, 18.6 mm rain; 2026-12-11: partlycloudy, 24.0..31.0°C"""


def test_news_one_card_per_story():
    cs = cards.news_cards("NEWS", NEWS)
    assert [c["title"] for c in cs] == ["Storm hits coast", "Markets rally"]
    assert cs[0]["label"] == "NEWS // 01 · REUTERS"
    assert cs[1]["body"] == "Stocks rose for a third day."
    assert len({c["id"] for c in cs}) == 2


def test_weather_card():
    c = cards.weather_card(WEATHER)
    assert c["value"] == "26°" and c["title"] == "CLOUDY"
    assert c["body"] == "FEELS 30° · HUMIDITY 92% · WIND 6 KM/H"
    assert c["lines"] == ["TODAY 24°–32° · HEAVY RAIN · 7.8 MM RAIN"]
    assert [d["label"] for d in c["days"]] == ["THU", "FRI"]
    assert cards.weather_card("Could not fetch the weather.") is None


def test_search_cards_mix():
    pages = [{"title": "What is VR", "snippet": "Virtual reality is...", "url": "https://www.example.com/vr"},
             {"title": "A TikTok", "url": "https://www.tiktok.com/@a/video/1"}]
    images = [{"title": "Headset", "image": "https://img.example/1.jpg", "source": "Bing"}]
    video = {"id": "7300000000000000000", "author": "vrguy", "title": "VR in 30s", "url": "u"}
    cs = cards.search_cards("VR", "**VR** is a simulated experience.", pages, images, video)
    kinds = [c["kind"] for c in cs]
    assert kinds == ["text", "video", "image", "news"]
    assert cs[0]["body"] == "VR is a simulated experience."
    assert cs[1]["src"].startswith("https://www.tiktok.com/player/v1/7300000000000000000")
    assert cs[3]["label"].endswith("EXAMPLE.COM")
    assert len(cards.search_cards("VR", "x", pages * 10, images, video)) <= cards.MAX_CARDS


def test_tiktok_id():
    assert cards.tiktok_id("https://www.tiktok.com/@vr.guy/video/123?lang=en") == ("vr.guy", "123")
    assert cards.tiktok_id("https://www.tiktok.com/tag/vr") is None


def test_tiktok_link_found_in_encoded_results_page():
    from jarvis.engine import web_media
    page = '<a href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fwww.tiktok.com%2F%40vr.daily%2Fvideo%2F7301%3Flang%3Den">'
    assert web_media._first_video(page) == ("vr.daily", "7301")


def test_search_cards_without_pages_use_the_answer():
    from jarvis.engine import cards as C
    listed = ("Search results for: vr\n\n1. VR guide\n   What VR is.\n   Source: https://a.com/vr\n\n"
              "2. Best headsets\n   Source: https://b.com/x")
    got = C.search_cards("vr", listed, [], [], None)
    assert [c["title"] for c in got if c["kind"] == "news"] == ["VR guide", "Best headsets"]
    long = " ".join(f"Sentence number {i} says something useful about VR headsets." for i in range(30))
    got = C.search_cards("vr", long, [], [], None)
    kinds = [c["kind"] for c in got]
    assert kinds[0] == "text" and kinds.count("news") >= 2
