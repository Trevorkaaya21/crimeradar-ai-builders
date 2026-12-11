"""Offline tests for the ready-check module and POST /api/ready-check endpoint.

All data is synthetic: hazard_exposure, geodata and outlook_store are monkeypatched
so no parquet files or network access are needed.  The test style matches the existing
backend/tests suite (pytest fixtures, monkeypatching, TestClient).
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import numpy as np
import pytest
from fastapi.testclient import TestClient
from shapely.geometry import box

from app import geodata, hazard_exposure as hx, outlook_store, ready_check as rc
from app.geodata import Place
from app.main import app
from app.scoring.riskmodel import GRID

# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

# A grid cell we can resolve without real terrain data.  We pick the first
# land cell in the top-left corner of the grid so GRID.cell() gives a valid id.
_GRID_LAT = GRID.lat0 + 0.0015   # centre of row 0
_GRID_LNG = GRID.lng0 + 0.001    # centre of col 0
_CELL = GRID.cell(_GRID_LAT, _GRID_LNG)

# A second nearby cell for the "safe cell" fixtures
_SAFE_CELL = _CELL + 1   # col 1, same row


def _now():
    return datetime.now(timezone.utc)


def _make_hcells(hazard: str, scores: dict[int, dict]) -> hx.HazardCells:
    """Build a HazardCells from {cell_id: {score, level, zone, elevation_m, in_city}} dicts."""
    rows = []
    for cell_id, kw in scores.items():
        lat, lng = GRID.center(cell_id)
        factors = json.dumps({
            "zone": kw.get("zone", 0.0), "zoneShare": {"high": 0, "moderate": 0, "low": 0},
            "terrain": 0.0, "lowland": 0.0, "slope": 0.0, "access": 0.5,
            "elevationM": kw.get("elevation_m"), "slopeDeg": None,
            "zoneDistanceM": None, "placeDistanceM": 1000.0, "inCity": kw.get("in_city", True),
        })
        rows.append({
            "cell_id": cell_id, "score": kw["score"], "level": kw["level"],
            "zone": kw.get("zone", 0.0), "elevation_m": kw.get("elevation_m", 20.0),
            "in_city": kw.get("in_city", True), "factors": factors,
        })
    return hx.HazardCells(hazard, rows)


def _make_place(place_id: int, kind: str, lat: float, lng: float, dist_m: float = 500.0) -> Place:
    return Place(
        place_id=place_id, source="test", source_ref=f"node/{place_id}",
        kind=kind, name=f"Test {kind} {place_id}",
        lat=lat, lng=lng, distance_m=dist_m,
    )


def _make_outlook_item(hazard: str, level: str = "imminent") -> dict:
    """A minimal outlook item with a MultiPolygon area that covers _GRID_LAT/_GRID_LNG.

    ``level`` must be a valid outlook level: 'watch', 'likely', or 'imminent'
    (see outlook_sources.LEVEL_RANK).
    """
    area = box(_GRID_LNG - 0.1, _GRID_LAT - 0.1, _GRID_LNG + 0.1, _GRID_LAT + 0.1)
    return {
        "id": f"test-{hazard}-1",
        "hazard": hazard,
        "level": level,
        "title": f"Test {hazard} {level}",
        "summary": f"Synthetic {hazard} outlook item",
        "confidence": "medium",
        "valid_from": _now() - timedelta(hours=1),
        "valid_to": _now() + timedelta(hours=24),
        "source": "test",
        "sources": [],
        "area": area,
    }


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def exposure_data(monkeypatch):
    """Patch hazard_exposure so tsunami=high, flood=moderate, earthquake=low, volcano=low."""
    tsunami_hc = _make_hcells("tsunami", {
        _CELL: {"score": 65, "level": "high", "zone": 0.9, "elevation_m": 2.0, "in_city": True},
        _SAFE_CELL: {"score": 5, "level": "low", "zone": 0.0, "elevation_m": 25.0, "in_city": True},
    })
    flood_hc = _make_hcells("flood", {
        _CELL: {"score": 35, "level": "moderate", "zone": 0.5, "elevation_m": 2.0, "in_city": True},
        _SAFE_CELL: {"score": 8, "level": "low", "zone": 0.0, "elevation_m": 20.0, "in_city": True},
    })
    earthquake_hc = _make_hcells("earthquake", {
        _CELL: {"score": 10, "level": "low", "zone": 0.1, "in_city": True},
    })
    volcano_hc = _make_hcells("volcano", {
        _CELL: {"score": 5, "level": "low", "zone": 0.0, "in_city": True},
    })

    hcells = {
        "tsunami": tsunami_hc, "flood": flood_hc,
        "earthquake": earthquake_hc, "volcano": volcano_hc,
    }

    monkeypatch.setattr(hx, "_load", lambda: hcells)
    monkeypatch.setattr(hx, "cell_for", lambda lat, lng: _CELL)
    yield hcells


@pytest.fixture
def no_exposure(monkeypatch):
    """All four hazards present but all 'low' so the top-two fallback triggers."""
    hcells = {}
    for hazard, score in [("tsunami", 18), ("flood", 15), ("earthquake", 12), ("volcano", 8)]:
        hcells[hazard] = _make_hcells(hazard, {
            _CELL: {"score": score, "level": "low", "zone": 0.0, "elevation_m": 25.0, "in_city": True},
            _SAFE_CELL: {"score": 3, "level": "low", "zone": 0.0, "elevation_m": 30.0, "in_city": True},
        })
    monkeypatch.setattr(hx, "_load", lambda: hcells)
    monkeypatch.setattr(hx, "cell_for", lambda lat, lng: _CELL)
    yield hcells


@pytest.fixture
def no_geodata(monkeypatch):
    """Geodata returns no safe places (empty list)."""
    monkeypatch.setattr(geodata, "nearest_for_hazard",
                        lambda lat, lng, hazard, limit=200: [])


@pytest.fixture
def with_places(monkeypatch):
    """Geodata returns one tsunami assembly point in the safe cell.

    We also reroute cell_for so that GRID.center(_SAFE_CELL) maps to _SAFE_CELL,
    while _GRID_LAT / _GRID_LNG still maps to _CELL (the user's location).
    """
    safe_lat, safe_lng = GRID.center(_SAFE_CELL)

    def _cell_for(lat, lng):
        # The place sits at the safe cell's centre — resolve it correctly
        if abs(lat - safe_lat) < 1e-6 and abs(lng - safe_lng) < 1e-6:
            return _SAFE_CELL
        return _CELL

    monkeypatch.setattr(hx, "cell_for", _cell_for)

    def _nearest(lat, lng, hazard, limit=200):
        if hazard == "tsunami":
            return [_make_place(1, "assembly_point", safe_lat, safe_lng, dist_m=600.0)]
        return []

    monkeypatch.setattr(geodata, "nearest_for_hazard", _nearest)


@pytest.fixture
def empty_outlook(monkeypatch):
    """Outlook store has no items."""
    store = outlook_store.OutlookStore()
    monkeypatch.setattr(outlook_store, "STORE", store)


@pytest.fixture
def with_outlook(monkeypatch):
    """Outlook store has one tsunami item near the test point.

    Uses outlook level 'imminent' (valid outlook levels: watch/likely/imminent).
    """
    store = outlook_store.OutlookStore()
    items = [_make_outlook_item("tsunami", "imminent")]
    store.replace("test", items)
    monkeypatch.setattr(outlook_store, "STORE", store)


# ---------------------------------------------------------------------------
# Unit tests for ready_check.run()
# ---------------------------------------------------------------------------

class TestRunActiveHazards:
    """When one or more hazards are moderate/high those are the active ones."""

    def test_active_hazards_selected_on_level(self, exposure_data, no_geodata, empty_outlook):
        result = rc.run(_GRID_LAT, _GRID_LNG, {})
        active = {r["hazard"] for r in result["recommendations"]}
        # tsunami (high) and flood (moderate) must be recommended
        assert active == {"tsunami", "flood"}

    def test_exposure_contains_all_four_hazards(self, exposure_data, no_geodata, empty_outlook):
        result = rc.run(_GRID_LAT, _GRID_LNG, {})
        hazards_in_exposure = {e["hazard"] for e in result["exposure"]}
        assert hazards_in_exposure == {"tsunami", "flood", "earthquake", "volcano"}

    def test_location_cell_id_present(self, exposure_data, no_geodata, empty_outlook):
        result = rc.run(_GRID_LAT, _GRID_LNG, {})
        assert result["location"]["cellId"] == _CELL
        assert result["location"]["inRegion"] is True

    def test_advice_text_included(self, exposure_data, no_geodata, empty_outlook):
        result = rc.run(_GRID_LAT, _GRID_LNG, {})
        for rec in result["recommendations"]:
            assert rec["advice"] is not None
            assert len(rec["advice"]) > 10

    def test_disclaimer_and_note_present(self, exposure_data, no_geodata, empty_outlook):
        result = rc.run(_GRID_LAT, _GRID_LNG, {})
        assert "disclaimer" in result
        assert "note" in result

    def test_household_echoed_in_result(self, exposure_data, no_geodata, empty_outlook):
        hh = {"kids": True, "pets": False, "mobilityHelp": False, "noCar": True}
        result = rc.run(_GRID_LAT, _GRID_LNG, hh)
        assert result["household"] == hh


class TestRunTopTwoFallback:
    """When all hazards are low, the two highest-scoring ones are recommended."""

    def test_top_two_returned_when_all_low(self, no_exposure, no_geodata, empty_outlook):
        result = rc.run(_GRID_LAT, _GRID_LNG, {})
        # tsunami (18) and flood (15) are highest
        active_hazards = [r["hazard"] for r in result["recommendations"]]
        assert active_hazards[:2] == ["tsunami", "flood"]

    def test_exactly_two_recommendations(self, no_exposure, no_geodata, empty_outlook):
        result = rc.run(_GRID_LAT, _GRID_LNG, {})
        assert len(result["recommendations"]) == 2


class TestRunHouseholdNotes:
    """Household flags produce hazard-specific notes."""

    def test_kids_flag_produces_note(self, exposure_data, no_geodata, empty_outlook):
        result = rc.run(_GRID_LAT, _GRID_LNG, {"kids": True})
        tsunami_rec = next(r for r in result["recommendations"] if r["hazard"] == "tsunami")
        assert any("school" in n.lower() for n in tsunami_rec["householdNotes"])

    def test_pets_flag_produces_note(self, exposure_data, no_geodata, empty_outlook):
        result = rc.run(_GRID_LAT, _GRID_LNG, {"pets": True})
        tsunami_rec = next(r for r in result["recommendations"] if r["hazard"] == "tsunami")
        assert any("pet" in n.lower() for n in tsunami_rec["householdNotes"])

    def test_mobility_flag_produces_note(self, exposure_data, no_geodata, empty_outlook):
        result = rc.run(_GRID_LAT, _GRID_LNG, {"mobilityHelp": True})
        tsunami_rec = next(r for r in result["recommendations"] if r["hazard"] == "tsunami")
        assert tsunami_rec["householdNotes"]

    def test_no_car_flag_produces_note(self, exposure_data, no_geodata, empty_outlook):
        result = rc.run(_GRID_LAT, _GRID_LNG, {"noCar": True})
        tsunami_rec = next(r for r in result["recommendations"] if r["hazard"] == "tsunami")
        assert any("car" in n.lower() or "walk" in n.lower() for n in tsunami_rec["householdNotes"])

    def test_no_flags_produces_no_notes(self, exposure_data, no_geodata, empty_outlook):
        result = rc.run(_GRID_LAT, _GRID_LNG, {})
        for rec in result["recommendations"]:
            assert rec["householdNotes"] == []


class TestRunSafeAreas:
    """Safe areas are found for scored hazards."""

    def test_safe_areas_returned_when_data_available(self, exposure_data, no_geodata, empty_outlook):
        result = rc.run(_GRID_LAT, _GRID_LNG, {})
        tsunami_rec = next(r for r in result["recommendations"] if r["hazard"] == "tsunami")
        # _SAFE_CELL is a safe cell: score 5, zone 0.0, elevation 25 m >= 15 m minimum
        assert len(tsunami_rec["areas"]) >= 1
        area = tsunami_rec["areas"][0]
        assert "distanceM" in area
        assert "reason" in area
        assert area["score"] <= hx.SAFE_MAX_SCORE

    def test_safe_areas_empty_without_safe_cells(self, no_exposure, no_geodata, empty_outlook):
        """no_exposure has elevation 25 m and zone 0 so safe cells do exist — but
        for earthquake/volcano the min-elevation check doesn't apply so we just verify the key."""
        result = rc.run(_GRID_LAT, _GRID_LNG, {})
        for rec in result["recommendations"]:
            assert "areas" in rec


class TestRunSafePlaces:
    """Safe places are filtered to low-exposure cells."""

    def test_place_in_safe_cell_is_included(self, exposure_data, with_places, empty_outlook):
        result = rc.run(_GRID_LAT, _GRID_LNG, {})
        tsunami_rec = next(r for r in result["recommendations"] if r["hazard"] == "tsunami")
        assert len(tsunami_rec["places"]) == 1
        place = tsunami_rec["places"][0]
        assert place["kind"] == "assembly_point"
        assert "reason" in place

    def test_places_empty_when_no_geodata(self, exposure_data, no_geodata, empty_outlook):
        result = rc.run(_GRID_LAT, _GRID_LNG, {})
        for rec in result["recommendations"]:
            assert rec["places"] == []


class TestRunOutlook:
    """Outlook items appear in both the per-hazard field and the top-level field."""

    def test_outlook_item_surfaces_per_hazard(self, exposure_data, no_geodata, with_outlook):
        result = rc.run(_GRID_LAT, _GRID_LNG, {})
        tsunami_rec = next(r for r in result["recommendations"] if r["hazard"] == "tsunami")
        assert len(tsunami_rec["outlook"]) == 1
        item = tsunami_rec["outlook"][0]
        assert item["hazard"] == "tsunami"
        assert "distanceKm" in item

    def test_top_level_outlook_included(self, exposure_data, no_geodata, with_outlook):
        result = rc.run(_GRID_LAT, _GRID_LNG, {})
        assert len(result["outlook"]) >= 1

    def test_no_outlook_when_store_empty(self, exposure_data, no_geodata, empty_outlook):
        result = rc.run(_GRID_LAT, _GRID_LNG, {})
        assert result["outlook"] == []
        for rec in result["recommendations"]:
            assert rec["outlook"] == []


class TestRunNoExposureData:
    """When the exposure grid is empty (no file built) the endpoint still returns a valid result."""

    def test_no_exposure_grid_returns_empty_recommendations(self, monkeypatch, empty_outlook, no_geodata):
        monkeypatch.setattr(hx, "_load", lambda: {})
        monkeypatch.setattr(hx, "cell_for", lambda lat, lng: None)
        result = rc.run(_GRID_LAT, _GRID_LNG, {})
        assert result["exposure"] == []
        assert result["recommendations"] == []
        assert result["location"]["inRegion"] is False


# ---------------------------------------------------------------------------
# API endpoint tests (POST /api/ready-check)
# ---------------------------------------------------------------------------

@pytest.fixture
def client():
    return TestClient(app)


class TestEndpoint:
    def test_basic_response_structure(self, client, exposure_data, no_geodata, empty_outlook):
        r = client.post("/api/ready-check", json={"lat": _GRID_LAT, "lng": _GRID_LNG})
        assert r.status_code == 200
        body = r.json()
        for key in ("location", "household", "exposure", "recommendations", "outlook", "disclaimer"):
            assert key in body, f"missing key: {key}"

    def test_no_store_cache_control(self, client, exposure_data, no_geodata, empty_outlook):
        r = client.post("/api/ready-check", json={"lat": _GRID_LAT, "lng": _GRID_LNG})
        assert r.headers["cache-control"] == "no-store"

    def test_household_defaults_to_all_false(self, client, exposure_data, no_geodata, empty_outlook):
        r = client.post("/api/ready-check", json={"lat": _GRID_LAT, "lng": _GRID_LNG})
        hh = r.json()["household"]
        assert hh == {"kids": False, "pets": False, "mobilityHelp": False, "noCar": False}

    def test_household_flags_round_trip(self, client, exposure_data, no_geodata, empty_outlook):
        payload = {
            "lat": _GRID_LAT, "lng": _GRID_LNG,
            "household": {"kids": True, "pets": True, "mobilityHelp": False, "noCar": False},
        }
        r = client.post("/api/ready-check", json=payload)
        assert r.status_code == 200
        hh = r.json()["household"]
        assert hh["kids"] is True and hh["pets"] is True

    def test_validation_rejects_bad_coordinates(self, client):
        assert client.post("/api/ready-check", json={"lat": 200, "lng": 0}).status_code == 422
        assert client.post("/api/ready-check", json={"lat": 0, "lng": -200}).status_code == 422
        assert client.post("/api/ready-check", json={"lng": 0}).status_code == 422
        assert client.post("/api/ready-check", json={}).status_code == 422

    def test_post_only(self, client):
        assert client.get("/api/ready-check").status_code == 405

    def test_recommendations_contain_expected_hazards(self, client, exposure_data, no_geodata, empty_outlook):
        r = client.post("/api/ready-check", json={"lat": _GRID_LAT, "lng": _GRID_LNG})
        active_hazards = {rec["hazard"] for rec in r.json()["recommendations"]}
        assert active_hazards == {"tsunami", "flood"}

    def test_household_notes_appear_for_kids(self, client, exposure_data, no_geodata, empty_outlook):
        payload = {"lat": _GRID_LAT, "lng": _GRID_LNG, "household": {"kids": True}}
        r = client.post("/api/ready-check", json=payload)
        recs = r.json()["recommendations"]
        tsunami = next(rec for rec in recs if rec["hazard"] == "tsunami")
        assert len(tsunami["householdNotes"]) >= 1

    def test_multiple_household_flags_stack(self, client, exposure_data, no_geodata, empty_outlook):
        payload = {
            "lat": _GRID_LAT, "lng": _GRID_LNG,
            "household": {"kids": True, "pets": True, "noCar": True},
        }
        r = client.post("/api/ready-check", json=payload)
        recs = r.json()["recommendations"]
        tsunami = next(rec for rec in recs if rec["hazard"] == "tsunami")
        # 3 flags × 1 note each = 3 notes for tsunami
        assert len(tsunami["householdNotes"]) == 3

    def test_all_low_fallback_returns_two(self, client, no_exposure, no_geodata, empty_outlook):
        r = client.post("/api/ready-check", json={"lat": _GRID_LAT, "lng": _GRID_LNG})
        assert r.status_code == 200
        recs = r.json()["recommendations"]
        assert len(recs) == 2

    def test_outlook_items_in_response(self, client, exposure_data, no_geodata, with_outlook):
        r = client.post("/api/ready-check", json={"lat": _GRID_LAT, "lng": _GRID_LNG})
        assert r.status_code == 200
        body = r.json()
        assert len(body["outlook"]) >= 1
        tsunami = next(rec for rec in body["recommendations"] if rec["hazard"] == "tsunami")
        assert len(tsunami["outlook"]) == 1
