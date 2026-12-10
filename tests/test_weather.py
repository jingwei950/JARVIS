"""Weather: Open-Meteo answers when MET Norway or OpenStreetMap does not, and the city is not asked for
when one is already known."""

from __future__ import annotations

import importlib
import json
from datetime import UTC, datetime, timedelta

import pytest

from jarvis import compat


@pytest.fixture
def wm(monkeypatch: pytest.MonkeyPatch, tmp_path):
    compat.activate()
    mod = importlib.import_module("core.weather_met")
    monkeypatch.setattr(mod, "WEATHER_CACHE", tmp_path / "weather_cache.json")
    monkeypatch.setattr(mod, "_GEO_GAP", 0)
    return mod


def om_forecast_body() -> bytes:
    start = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
    times = [(start + timedelta(hours=h)).strftime("%Y-%m-%dT%H:%M") for h in range(48)]
    n = len(times)
    return json.dumps({"hourly": {
        "time": times, "temperature_2m": [30.0] * n, "apparent_temperature": [34.0] * n,
        "relative_humidity_2m": [80] * n, "wind_speed_10m": [3.0] * n, "wind_direction_10m": [90] * n,
        "pressure_msl": [1009] * n, "precipitation": [0.5] * n, "precipitation_probability": [60] * n,
        "weather_code": [81] * n, "uv_index_clear_sky": [5] * n, "is_day": [1] * n}}).encode()


def test_open_meteo_answers_when_met_and_osm_time_out(wm, monkeypatch) -> None:
    asked: list[str] = []

    def fetch(url, headers):
        asked.append(url.split("?")[0])
        if "open-meteo" not in url:
            raise TimeoutError("The read operation timed out")
        if "geocoding" in url:
            return 200, {}, json.dumps({"results": [{"name": "Singapore", "country": "Singapore",
                                                     "latitude": 1.28967, "longitude": 103.85007}]}).encode()
        return 200, {}, om_forecast_body()

    monkeypatch.setattr(wm, "_weather_fetch", fetch)
    fc = wm.forecast_days("Singapore", days=2)
    assert fc["place"] == "Singapore, Singapore" and fc["lat"] == 1.2897
    assert fc["now"]["temp_c"] == 30.0 and fc["now"]["wind_kmh"] == 11 and fc["now"]["symbol"] == "rainshowers"
    assert fc["daily"] and "Open-Meteo" in fc["source"]
    assert asked == [wm.GEOCODER, wm._OM_GEO, wm.MET_FORECAST, wm._OM_FORECAST]


def test_the_last_forecast_kept_beats_no_answer(wm, monkeypatch) -> None:
    monkeypatch.setattr(wm, "_weather_fetch", lambda url, headers: (200, {}, om_forecast_body()))
    first = wm._om_forecast(1.29, 103.85)
    wm._weather_save({"forecasts": {"1.2900,103.8500": {"data": first, "expires": 0, "last_modified": ""}}})

    def down(url, headers):
        raise TimeoutError("timed out")

    monkeypatch.setattr(wm, "_weather_fetch", down)
    assert wm._forecast(1.29, 103.85) == first


def test_a_known_city_is_used_instead_of_asking(monkeypatch) -> None:
    compat.activate()
    wr = importlib.import_module("actions.weather_report")
    asked: list[str] = []
    saved: list[str] = []
    monkeypatch.setattr(wr, "_remembered_city", lambda: "")
    monkeypatch.setattr(wr, "remember_asked", saved.append)
    monkeypatch.setattr(wr, "facts_for", lambda city, when="": asked.append(city) or f"weather in {city}")
    monkeypatch.setattr(wr, "last_city", lambda: "Singapore")
    assert wr.weather_action({}) == "weather in Singapore" and asked == ["Singapore"]
    monkeypatch.setattr(wr, "facts_for", lambda city, when="": (_ for _ in ()).throw(RuntimeError("timed out")))
    wr.weather_action({"city": "Tokyo"})
    assert saved[-1] == "Tokyo"  # kept even though the fetch failed, so a retry needs no city
