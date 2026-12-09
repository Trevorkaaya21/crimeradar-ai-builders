"""Trip assistant: parsing, places, the number checker and the full answer (offline, template writer)."""

from __future__ import annotations

from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from app.assistant import checker, places, service
from app.assistant.checker import Facts, check
from app.assistant.parse import parse_rules, parse_time
from app.main import app
from app.routers import assistant as assistant_api

from .conftest import HOT, FakeRouter, straight_route

NOW = datetime(2026, 11, 28, 17, 0)  # a Saturday, 5 pm
A, B = (47.6040, -122.3422), (47.6150, -122.3422)
THROUGH = [A, HOT, B]
AROUND = [A, (47.6040, -122.3330), (47.6150, -122.3330), B]


@pytest.mark.parametrize("text, expected", [
    ("at 10pm", "2026-11-28T22:00"), ("at 9:30 pm", "2026-11-28T21:30"), ("at 9", "2026-11-28T21:00"),
    ("at 8am", "2026-11-29T08:00"), ("tomorrow at 8am", "2026-11-29T08:00"), ("tonight", "2026-11-28T21:00"),
    ("in 2 hours", "2026-11-28T19:00"), ("right now", "2026-11-28T17:00"), ("3 blocks away", None),
])
def test_parse_time(text, expected):
    assert parse_time(text, NOW) == expected


def test_parse_route_question_and_follow_ups():
    s = parse_rules("Is it safe to walk from Pike Place to Capitol Hill at 10pm?", NOW)
    assert (s.intent, s.origin, s.destination, s.mode, s.leave_at) == \
        ("route", "Pike Place", "Capitol Hill", "walk", "2026-11-28T22:00")
    s2 = parse_rules("What if I leave at 11?", NOW, s)
    assert s2.destination == "Capitol Hill" and s2.leave_at == "2026-11-28T23:00" and s2.changed == ["leave_at"]
    s3 = parse_rules("by bike?", NOW, s2)
    assert s3.mode == "bike" and s3.leave_at == "2026-11-28T23:00"
    s4 = parse_rules("safest way please", NOW, s3)
    assert s4.preference == "safer"


@pytest.mark.parametrize("text, intent, dest", [
    ("When should I leave from Westlake Center to Volunteer Park?", "best_time", "Volunteer Park"),
    ("How is Pioneer Square at night?", "area", "Pioneer Square"),
    ("Where should I park near Lumen Field?", "parking", "Lumen Field"),
    ("help", "help", None),
    ("take me to the Space Needle", "route", "Space Needle"),
    ("Space Needle to Pike Place Market", "route", "Pike Place Market"),
])
def test_parse_intents(text, intent, dest):
    s = parse_rules(text, NOW)
    assert s.intent == intent and s.destination == dest


def test_places_gazetteer(model):
    places.gazetteer.cache_clear()
    assert places.lookup_local("pike place").name == "Pike Place Market"
    assert places.lookup_local("Space Needel").name == "Space Needle"      # typo
    assert places.lookup_local("UW").name == "University of Washington"
    assert places.lookup_local("Downtown").name == "Downtown Commercial"   # from the crime data
    assert places.lookup("Nowhere Special Town") is None                     # offline: no geocoder call
    places.gazetteer.cache_clear()


def _facts() -> Facts:
    f = Facts()
    for kind, v in [("minutes", 34), ("minutes", 7), ("percent", 16), ("km", 2.4), ("count", 9), ("score", 72)]:
        f.add(kind, v)
    f.add("time", 22 * 60)
    f.add("time", 22 * 60 + 34)
    f.route_ids |= {"R1", "R2"}
    f.add_text("Reports from the last 14 days are still coming in. The city hides the location of 42% of these reports.")
    return f


def test_checker_accepts_numbers_from_facts():
    text = ("Take R2: about 34 min, arriving around 10:34 pm, 7 min longer but 16% lower exposure over 2.4 km. "
            "9 reports were made along it; it scores 72 out of 100. The city hides 42% of locations, and the last "
            "14 days are incomplete.")
    r = check(text, _facts())
    assert r.passed, r.to_dict()
    assert r.checked >= 9


@pytest.mark.parametrize("bad, flagged", [
    ("Take R2, it is 40% safer.", "40%"),
    ("It takes 12 minutes.", "12 minutes"),
    ("You'll arrive at 11:15 pm.", "11:15 pm"),
    ("Take R3.", "R3"),
    ("It is two minutes longer.", "two minutes"),
    ("There were 25 robberies here.", "25 robberies"),
])
def test_checker_rejects_invented_numbers(bad, flagged):
    r = check(bad, _facts())
    assert not r.passed and any(flagged in u for u in r.unsupported), r.to_dict()


def test_checker_blocks_stigmatizing_wording():
    r = check("Avoid that neighborhood, it is a dangerous area.", _facts())
    assert not r.passed and len(r.stigma) == 2
    assert "Do not use these words" in r.feedback()


def test_checker_allows_numbers_the_person_typed():
    assert check("For your 3 friends, take R1.", _facts(), question="Walking with 3 friends").passed


@pytest.fixture
def router():
    return FakeRouter([straight_route(THROUGH, 5), straight_route(AROUND, 6)])


def test_answer_route_question_end_to_end(model, router, monkeypatch):
    monkeypatch.setattr(places, "lookup", lambda name, client=None: {
        "start": places.Place("Start", *A, "gazetteer"), "end": places.Place("End", *B, "gazetteer")}.get(name.lower()))
    out = service.answer("walk from start to end at 9pm", model, router, now=NOW, use_llm=False)
    assert out["intent"] == "route" and out["method"] == "template"
    assert out["check"]["passed"] and out["check"]["checkedNumbers"] >= 3
    assert out["plan"]["recommendedId"] in out["answer"]
    assert "lower crime exposure" in out["answer"]
    follow = service.answer("what if I leave at 6am?", model, router, context=out["context"], now=NOW, use_llm=False)
    assert follow["plan"]["departure"]["hour"] == 6 and follow["check"]["passed"]


def test_answer_uses_the_model_but_falls_back_when_it_invents_numbers(model, router, monkeypatch):
    monkeypatch.setattr(places, "lookup", lambda name, client=None: places.Place(name, *(A if name == "start" else B), "x"))
    monkeypatch.setattr(service.llm, "available", lambda: True)
    drafts = iter(["Take R1, it is 250% safer and takes 47 minutes.", "Still 250% safer."])
    monkeypatch.setattr(service, "write_llm", lambda *a, **k: next(drafts))
    out = service.answer("walk from start to end at 9pm", model, router, now=NOW)
    assert out["method"] == "template-fallback" and out["attempts"] == 2
    assert out["rejectedDraft"]["check"]["unsupported"] and out["check"]["passed"]


def test_answer_accepts_a_good_model_draft(model, router, monkeypatch):
    monkeypatch.setattr(places, "lookup", lambda name, client=None: places.Place(name, *(A if name == "start" else B), "x"))
    monkeypatch.setattr(service.llm, "available", lambda: True)
    monkeypatch.setattr(service, "write_llm", lambda q, facts, *a, **k:
                        f"Take {facts['recommendedRoute']}, about {facts['routes'][0]['minutes']} min.")
    out = service.answer("walk from start to end at 9pm", model, router, now=NOW)
    assert out["method"] == "model" and out["check"]["passed"] and out["attempts"] == 1


def test_area_question(model, router, monkeypatch):
    monkeypatch.setattr(places, "lookup", lambda name, client=None: places.Place("Hot Spot", *HOT, "x"))
    out = service.answer("How is Hot Spot at night?", model, router, now=NOW, use_llm=False)
    assert out["intent"] == "area" and out["area"]["level"] == "high" and out["check"]["passed"]


def test_clarifying_questions(model, router, monkeypatch):
    monkeypatch.setattr(places, "lookup", lambda name, client=None: None)
    assert "Where are you going" in service.answer("is it safe?", model, router, now=NOW, use_llm=False)["answer"]
    assert "couldn't find" in service.answer("walk to Atlantis", model, router, now=NOW, use_llm=False)["answer"]


def test_assistant_endpoint(model, router, monkeypatch):
    monkeypatch.setattr(assistant_api, "get_router", lambda: router)
    client = TestClient(app)
    r = client.post("/api/assistant", json={"message": "help"})
    assert r.status_code == 200 and r.json()["intent"] == "help" and r.headers["cache-control"] == "no-store"
    assert client.post("/api/assistant", json={"message": ""}).status_code == 422
    assert client.get("/api/assistant/status").json()["llmAvailable"] is False  # offline in tests


@pytest.mark.parametrize("text", ["R2 is 17% safer.", "This route is completely safe.", "There is no risk."])
def test_checker_blocks_overclaims(text):
    r = check(text, _facts())
    assert not r.passed and r.stigma


def test_area_question_after_a_route_question():
    s = parse_rules("walk from Pike Place to Capitol Hill at 10pm", NOW)
    s2 = parse_rules("How is Pioneer Square at night?", NOW, s)
    assert s2.intent == "area" and s2.destination == "Pioneer Square" and s2.origin is None


def test_checker_binds_comparisons_to_their_unit():
    r = check("R2 has 16 fewer reports and is 7 min longer.", _facts())
    assert r.unsupported == ["16 fewer reports"]


def test_parking_question(model, router, monkeypatch, geodata_dir):
    from .conftest import CENTER
    monkeypatch.setattr(places, "lookup", lambda name, client=None: places.Place("Stadium", *CENTER, "x"))
    out = service.answer("Where should I park near the stadium at 6pm?", model, router, now=NOW, use_llm=False)
    assert out["intent"] == "parking" and out["check"]["passed"], out
    assert out["parking"]["spots"] and out["answer"].startswith("Park at P1")


def test_when_should_i_leave_for_a_place():
    s = parse_rules("When should I leave for Volunteer Park?", NOW)
    assert s.intent == "best_time" and s.destination == "Volunteer Park"


def test_follow_up_about_the_mode_is_not_a_place():
    s = parse_rules("walk from Pike Place to Capitol Hill at 10pm", NOW)
    s2 = parse_rules("what about walking instead", NOW, s)
    assert s2.intent == "route" and s2.destination == "Capitol Hill" and s2.mode == "walk"


@pytest.mark.parametrize("text, intent, dest", [
    ("from Museum of Pop Culture to Green Lake Park at 9pm on foot", "route", "Green Lake Park"),
    ("What about Volunteer Park at 11 pm?", "area", "Volunteer Park"),
    ("How is Lumen Field at 10:30 pm?", "area", "Lumen Field"),
    ("When should I leave for Kerry Park from Pioneer Square?", "best_time", "Kerry Park"),
])
def test_place_names_with_park_and_area_questions(text, intent, dest):
    s = parse_rules(text, NOW)
    assert s.intent == intent and s.destination == dest


# ---------------------------------------------------------------------------
# Comparison checker tests
# R1: 9 reports, 34 min, 2.4 km, score 72
# R2: 13 reports, 41 min, 2.9 km, score 58
# (R1 is safer / faster / shorter / higher-score than R2)
# ---------------------------------------------------------------------------

def _facts_with_routes() -> Facts:
    """Facts for two routes where R1 is safer, faster, shorter and higher-score than R2."""
    f = _facts()
    # R1: fewer reports (9), faster (34 min), shorter (2.4 km), better score (72)
    f.route_stats["R1"] = {"reports": 9,  "minutes": 34.0, "distanceKm": 2.4, "score": 72}
    # R2: more reports (13), slower (41 min), longer (2.9 km), worse score (58)
    f.route_stats["R2"] = {"reports": 13, "minutes": 41.0, "distanceKm": 2.9, "score": 58}
    f.add("count", 13)
    f.add("minutes", 41)
    f.add("km", 2.9)
    f.add("score", 58)
    return f


# -- correct comparisons: must pass -----------------------------------------

@pytest.mark.parametrize("text", [
    # R1 IS safer/faster/shorter — all correct
    "Take R1: it is safer than R2.",
    "R1 has fewer reports than R2.",
    "R1 is faster than R2.",
    "R1 is shorter than R2.",
    "R2 is slower than R1.",
    "R2 has more reports than R1.",
    # superlatives — R1 is the min-reports and min-minutes route
    "R1 has the fewest reports.",
    "R1 is the fastest route.",
    "R2 has the most reports.",
    # "not as safe/fast" — R2 is not as safe/fast as R1 (R2 worse → correct)
    "R2 is not as safe as R1.",
    "R2 is not as fast as R1.",
    # original prompt example: 9 < 13 so R1 IS safer than R2
    "R1 has 9 reports. It's safer than R2 (13 reports).",
])
def test_checker_accepts_correct_comparisons(text):
    r = check(text, _facts_with_routes())
    assert r.passed, f"should pass but got unsupported={r.unsupported!r}: {text!r}"


# -- wrong comparisons: must fail -------------------------------------------

@pytest.mark.parametrize("text, snippet", [
    # R1 has fewer reports (9 < 13), so "R2 is safer than R1" is wrong
    ("R2 is safer than R1.", "safer"),
    ("R1 has more reports than R2.", "more reports"),
    # R1 is faster (34 < 41 min), so "R2 is faster than R1" is wrong
    ("R2 is faster than R1.", "faster"),
    # R1 is shorter (2.4 < 2.9 km), so "R2 is shorter than R1" is wrong
    ("R2 is shorter than R1.", "shorter"),
    # Superlative: R2 has the most reports (13 > 9), not the fewest
    ("R2 has the fewest reports.", "fewest"),
    # R1 is the fastest (34 < 41), not R2
    ("R2 is the fastest route.", "fastest"),
    # "not as safe as" with wrong direction: R1 (9 reports) is NOT less safe than R2 (13 reports)
    ("R1 is not as safe as R2.", "not as safe as"),
])
def test_checker_rejects_wrong_comparisons(text, snippet):
    r = check(text, _facts_with_routes())
    assert not r.passed, f"should fail: {text!r}"
    assert any(snippet in u for u in r.unsupported), \
        f"expected {snippet!r} in unsupported, got {r.unsupported!r}"


def test_checker_rejects_prompt_example():
    """Prompt example: R1 (9) is safer than R2 (13) is correct, but
    'not as safe as R3 (20 reports)' is wrong on two counts:
      – R3 is not a known route (caught by route-id check)
      – R1 (9 reports) is actually safer than a hypothetical R3, not less safe
    The checker catches it because R3 is unknown."""
    text = "R1 has 9 reports. It's safer than R2 (13 reports) but not as safe as R3 (20 reports)."
    r = check(text, _facts_with_routes())
    assert not r.passed
    # R3 is unknown → flagged by route-id check
    assert any("R3" in u for u in r.unsupported), r.to_dict()


def test_comparison_check_skipped_without_route_stats():
    """When no route_stats are populated (area/parking answers), comparisons are not checked."""
    f = _facts()   # no route_stats
    r = check("R2 is safer than R1.", f)
    # R1/R2 are both in route_ids so no unsupported route-id error,
    # but without route_stats the comparison is not flagged either.
    assert r.passed


def test_comparison_check_skipped_when_data_missing():
    """If a route's reports field is None, that dimension is skipped."""
    f = _facts_with_routes()
    f.route_stats["R1"]["reports"] = None
    f.route_stats["R2"]["reports"] = None
    # Can't evaluate the comparison → should pass
    r = check("R2 is safer than R1.", f)
    assert r.passed


def test_comparison_in_feedback():
    r = check("R2 is safer than R1.", _facts_with_routes())
    assert not r.passed
    assert "FACTS" in r.feedback()

