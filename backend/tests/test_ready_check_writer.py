"""Offline tests for ready_check_writer.py and the plan/checklist fields in the endpoint.

All LLM calls are monkeypatched so the tests run fully offline.  The test style
matches the existing backend/tests suite.
"""

from __future__ import annotations

import pytest

from app import ready_check_writer as rcw
from app.assistant import llm
from app.assistant.checker import Facts

# ---------------------------------------------------------------------------
# helpers / fixtures
# ---------------------------------------------------------------------------

def _rec(hazard: str, score: int, level: str, dist_m: int | None = 800,
         place_dist_m: int | None = 600, advice: str | None = None,
         notes: list[str] | None = None, outlook: list | None = None) -> dict:
    """Build a minimal recommendation dict as produced by ready_check.run()."""
    areas = []
    if dist_m is not None:
        areas = [{"cellId": 1, "lat": 47.61, "lng": -122.33,
                  "distanceM": dist_m, "score": 5, "level": "low",
                  "reason": "High ground outside the mapped tsunami inundation zones, ground about 25 m above sea level"}]
    places = []
    if place_dist_m is not None:
        places = [{"id": 1, "name": "Westlake Assembly Point", "kind": "assembly_point",
                   "kindLabel": "Assembly point", "lat": 47.6105, "lng": -122.3335,
                   "distanceM": place_dist_m, "score": 5, "level": "low",
                   "reason": "Assembly point in a low-exposure area", "address": None,
                   "phone": None, "openingHours": None, "source": "osm"}]
    return {
        "hazard": hazard,
        "hazardLabel": {"tsunami": "Tsunami", "flood": "Flood",
                        "earthquake": "Earthquake", "volcano": "Volcano"}.get(hazard, hazard),
        "score": score,
        "level": level,
        "advice": advice or {
            "tsunami": "If you feel a strong earthquake near the coast, go on foot to high ground right away.",
            "flood": "Move to higher ground before water rises.",
            "earthquake": "Drop, cover and hold on during shaking.",
            "volcano": "For lahars, get out of river valleys that drain the volcano.",
        }.get(hazard, "Follow local emergency guidance."),
        "householdNotes": notes or [],
        "areas": areas,
        "places": places,
        "outlook": outlook or [],
    }


RECS_HIGH = [_rec("tsunami", 65, "high"), _rec("flood", 35, "moderate")]
RECS_LOW  = [_rec("tsunami", 18, "low"),  _rec("flood", 15, "low")]
HH_EMPTY  = {}
HH_FULL   = {"kids": True, "pets": True, "mobilityHelp": True, "noCar": True}


@pytest.fixture
def llm_off(monkeypatch):
    """Force LLM unavailable so template path is always used."""
    monkeypatch.setattr(llm, "available", lambda: False)


@pytest.fixture
def llm_good(monkeypatch):
    """LLM returns a plan that uses only numbers from FACTS.

    Only numbers registered in the Facts object may appear:
    - score 65 (from tsunami recommendation)
    - score 35 (from flood recommendation)
    - 10 minutes walking (800 m / 83 m-per-min ≈ 10)
    Numbers like 72 (72-hour kit) are NOT in facts so we avoid them here.
    """
    def _chat_json(messages, schema, **kw):
        return {"plan": "This location has tsunami exposure (score 65 out of 100) "
                        "and flood exposure (score 35 out of 100). "
                        "Keep an emergency kit and prepare your evacuation route. "
                        "If you feel shaking, go to high ground about 10 minutes on foot. "
                        "Head to the nearest low-exposure area."}
    monkeypatch.setattr(llm, "available", lambda: True)
    monkeypatch.setattr(llm, "chat_json", _chat_json)


@pytest.fixture
def llm_invents_then_good(monkeypatch):
    """First draft invents a number; second draft is clean."""
    calls = []
    def _chat_json(messages, schema, **kw):
        calls.append(len(messages))
        if len(calls) == 1:
            # First draft: invented number 999 not in facts
            return {"plan": "Head to high ground in 999 minutes."}
        # Second draft: uses only facts
        return {"plan": "Head to high ground about 10 minutes on foot (score 65 out of 100)."}
    monkeypatch.setattr(llm, "available", lambda: True)
    monkeypatch.setattr(llm, "chat_json", _chat_json)
    return calls


@pytest.fixture
def llm_always_bad(monkeypatch):
    """Both drafts invent numbers → template fallback."""
    def _chat_json(messages, schema, **kw):
        return {"plan": "Head to high ground in 999 minutes."}
    monkeypatch.setattr(llm, "available", lambda: True)
    monkeypatch.setattr(llm, "chat_json", _chat_json)


# ---------------------------------------------------------------------------
# build_facts
# ---------------------------------------------------------------------------

class TestBuildFacts:
    def test_scores_registered(self):
        _, compact = rcw.build_facts(RECS_HIGH)
        # The compact dict should contain hazard entries
        hazards = {h["hazard"] for h in compact["hazards"]}
        assert hazards == {"tsunami", "flood"}

    def test_facts_accepts_score(self):
        facts, _ = rcw.build_facts(RECS_HIGH)
        assert facts.allows("score", 65)
        assert facts.allows("score", 35)

    def test_facts_accepts_walk_minutes(self):
        facts, _ = rcw.build_facts(RECS_HIGH)
        # 800 m at 83 m/min ≈ 10 minutes
        expected = max(1, round(800 / rcw._WALK_PACE_M_PER_MIN))
        assert facts.allows("minutes", expected)

    def test_facts_accepts_distance_metres(self):
        facts, _ = rcw.build_facts(RECS_HIGH)
        assert facts.allows("meters", 800)

    def test_no_recommendations_produces_empty_facts(self):
        facts, compact = rcw.build_facts([])
        assert compact["hazards"] == []
        assert not facts.values  # no registered values

    def test_compact_contains_nearest_safe_area(self):
        _, compact = rcw.build_facts(RECS_HIGH)
        tsunami = next(h for h in compact["hazards"] if h["hazard"] == "tsunami")
        assert "nearestSafeArea" in tsunami
        assert tsunami["nearestSafeArea"]["distanceM"] == 800

    def test_compact_contains_nearest_place(self):
        _, compact = rcw.build_facts(RECS_HIGH)
        tsunami = next(h for h in compact["hazards"] if h["hazard"] == "tsunami")
        assert "nearestPlace" in tsunami
        assert tsunami["nearestPlace"]["name"] == "Westlake Assembly Point"

    def test_no_areas_or_places_still_works(self):
        recs = [_rec("tsunami", 65, "high", dist_m=None, place_dist_m=None)]
        facts, compact = rcw.build_facts(recs)
        h = compact["hazards"][0]
        assert "nearestSafeArea" not in h
        assert "nearestPlace" not in h

    def test_outlook_warning_in_compact(self):
        recs = [_rec("tsunami", 65, "high",
                     outlook=[{"title": "Tsunami Watch for the Pacific Coast",
                               "hazard": "tsunami", "distanceKm": 1.2}])]
        _, compact = rcw.build_facts(recs)
        h = compact["hazards"][0]
        assert h.get("activeWarning") == "Tsunami Watch for the Pacific Coast"


# ---------------------------------------------------------------------------
# template_plan
# ---------------------------------------------------------------------------

class TestTemplatePlan:
    def test_contains_hazard_label(self, llm_off):
        _, compact = rcw.build_facts(RECS_HIGH)
        compact["household"] = {}
        plan = rcw.template_plan(compact, HH_EMPTY)
        assert "Tsunami" in plan
        assert "Flood" in plan

    def test_contains_score(self, llm_off):
        _, compact = rcw.build_facts(RECS_HIGH)
        compact["household"] = {}
        plan = rcw.template_plan(compact, HH_EMPTY)
        assert "65" in plan

    def test_contains_walk_minutes(self, llm_off):
        _, compact = rcw.build_facts(RECS_HIGH)
        compact["household"] = {}
        plan = rcw.template_plan(compact, HH_EMPTY)
        expected_min = max(1, round(800 / rcw._WALK_PACE_M_PER_MIN))
        assert str(expected_min) in plan

    def test_household_kids_mentioned(self, llm_off):
        _, compact = rcw.build_facts(RECS_HIGH)
        compact["household"] = {"kids": True}
        plan = rcw.template_plan(compact, {"kids": True})
        assert "school" in plan.lower() or "meeting point" in plan.lower() or "children" in plan.lower()

    def test_household_no_car_mentioned(self, llm_off):
        _, compact = rcw.build_facts(RECS_HIGH)
        compact["household"] = {"noCar": True}
        plan = rcw.template_plan(compact, {"noCar": True})
        assert "foot" in plan.lower() or "walk" in plan.lower()

    def test_empty_recommendations_returns_fallback(self, llm_off):
        plan = rcw.template_plan({"hazards": []}, HH_EMPTY)
        assert "No scored hazards" in plan

    def test_active_warning_included(self, llm_off):
        recs = [_rec("tsunami", 65, "high",
                     outlook=[{"title": "Tsunami Watch for the Pacific Coast",
                               "hazard": "tsunami", "distanceKm": 1.2}])]
        _, compact = rcw.build_facts(recs)
        compact["household"] = {}
        plan = rcw.template_plan(compact, HH_EMPTY)
        assert "Tsunami Watch" in plan


# ---------------------------------------------------------------------------
# build_checklist
# ---------------------------------------------------------------------------

class TestBuildChecklist:
    def test_items_have_required_keys(self):
        items = rcw.build_checklist(RECS_HIGH, HH_EMPTY)
        for item in items:
            assert "id" in item and "text" in item and "hazard" in item

    def test_ids_are_unique(self):
        items = rcw.build_checklist(RECS_HIGH, HH_EMPTY)
        ids = [i["id"] for i in items]
        assert len(ids) == len(set(ids))

    def test_hazard_field_matches_recommendation(self):
        items = rcw.build_checklist(RECS_HIGH, HH_EMPTY)
        hazards_in_checklist = {i["hazard"] for i in items}
        assert hazards_in_checklist == {"tsunami", "flood"}

    def test_household_flags_add_items(self):
        base = rcw.build_checklist(RECS_HIGH, HH_EMPTY)
        with_flags = rcw.build_checklist(RECS_HIGH, {"kids": True, "pets": True})
        assert len(with_flags) > len(base)

    def test_all_household_flags(self):
        items = rcw.build_checklist(RECS_HIGH, HH_FULL)
        assert len(items) > 10  # before + during + 4 flags × 2 hazards

    def test_id_format(self):
        items = rcw.build_checklist([_rec("tsunami", 65, "high")], HH_EMPTY)
        # IDs start with the first two chars of the hazard
        assert all(i["id"].startswith("ts") for i in items)

    def test_during_items_included(self):
        items = rcw.build_checklist([_rec("tsunami", 65, "high")], HH_EMPTY)
        texts = " ".join(i["text"] for i in items)
        # A "during" item for tsunami is about shaking/high ground
        assert "shaking" in texts.lower() or "high ground" in texts.lower()

    def test_empty_recommendations(self):
        assert rcw.build_checklist([], HH_EMPTY) == []


# ---------------------------------------------------------------------------
# write() — integration (all paths)
# ---------------------------------------------------------------------------

class TestWrite:
    def test_template_path_when_llm_off(self, llm_off):
        result = rcw.write(RECS_HIGH, HH_EMPTY)
        assert result["method"] == "template"
        assert result["attempts"] == 0
        assert "plan" in result
        assert isinstance(result["checklist"], list)
        assert len(result["checklist"]) > 0

    def test_check_dict_present(self, llm_off):
        result = rcw.write(RECS_HIGH, HH_EMPTY)
        chk = result["check"]
        assert "passed" in chk and "checkedNumbers" in chk
        assert "unsupported" in chk and "flaggedWording" in chk

    def test_model_path_when_llm_good(self, llm_good):
        result = rcw.write(RECS_HIGH, HH_EMPTY)
        assert result["method"] == "model"
        assert result["attempts"] == 1
        assert result["check"]["passed"] is True
        assert "rejectedDraft" not in result

    def test_rewrite_path_on_first_draft_failure(self, llm_invents_then_good):
        result = rcw.write(RECS_HIGH, HH_EMPTY)
        assert result["method"] == "model"
        assert result["attempts"] == 2
        assert result["check"]["passed"] is True

    def test_template_fallback_when_both_drafts_fail(self, llm_always_bad):
        result = rcw.write(RECS_HIGH, HH_EMPTY)
        assert result["method"] == "template-fallback"
        assert result["attempts"] == 2
        assert "rejectedDraft" in result
        rejected = result["rejectedDraft"]
        assert rejected["check"]["passed"] is False

    def test_checklist_has_household_items(self, llm_off):
        result = rcw.write(RECS_HIGH, {"kids": True})
        texts = " ".join(i["text"] for i in result["checklist"])
        assert "school" in texts.lower() or "children" in texts.lower()

    def test_no_recommendations_produces_fallback_plan(self, llm_off):
        result = rcw.write([], HH_EMPTY)
        assert result["method"] == "template"
        assert "No scored hazards" in result["plan"]
        assert result["checklist"] == []

    def test_household_echoed_to_compact(self, llm_off):
        """Only truthy flags appear in compact household dict."""
        result = rcw.write(RECS_HIGH, {"kids": True, "pets": False, "noCar": False})
        # method is template, so plan came from facts that included kids=True
        assert "school" in result["plan"].lower() or "meeting point" in result["plan"].lower() \
               or "children" in result["plan"].lower()


# ---------------------------------------------------------------------------
# Integration: plan/check/checklist fields appear in the full endpoint result
# ---------------------------------------------------------------------------

class TestEndpointPlanFields:
    """Light smoke-tests: verify that the new fields are wired through the endpoint."""

    def test_plan_fields_in_result(self, llm_off, monkeypatch):
        from app import hazard_exposure as hx, geodata, outlook_store
        from app.scoring.riskmodel import GRID

        # minimal exposure patch — no data → empty result
        monkeypatch.setattr(hx, "_load", lambda: {})
        monkeypatch.setattr(hx, "cell_for", lambda lat, lng: None)
        monkeypatch.setattr(geodata, "nearest_for_hazard",
                            lambda lat, lng, hazard, limit=200: [])
        store = outlook_store.OutlookStore()
        monkeypatch.setattr(outlook_store, "STORE", store)

        from app import ready_check as rc
        result = rc.run(47.61, -122.33, {})

        for key in ("plan", "method", "attempts", "check", "checklist"):
            assert key in result, f"missing key: {key}"
        assert result["method"] == "template"
        assert isinstance(result["checklist"], list)
        assert isinstance(result["check"], dict)

    def test_plan_method_via_http(self, monkeypatch):
        """Full HTTP round-trip: plan/method/check/checklist in the JSON body."""
        from fastapi.testclient import TestClient
        from app import hazard_exposure as hx, geodata, outlook_store
        from app.main import app

        monkeypatch.setattr(hx, "_load", lambda: {})
        monkeypatch.setattr(hx, "cell_for", lambda lat, lng: None)
        monkeypatch.setattr(geodata, "nearest_for_hazard",
                            lambda lat, lng, hazard, limit=200: [])
        store = outlook_store.OutlookStore()
        monkeypatch.setattr(outlook_store, "STORE", store)
        monkeypatch.setattr(llm, "available", lambda: False)

        r = TestClient(app).post("/api/ready-check",
                                 json={"lat": 47.61, "lng": -122.33})
        assert r.status_code == 200
        body = r.json()
        for key in ("plan", "method", "attempts", "check", "checklist"):
            assert key in body, f"missing key in HTTP response: {key}"
        assert body["method"] == "template"
        assert isinstance(body["checklist"], list)
