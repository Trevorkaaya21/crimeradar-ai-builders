"""Ready-check logic: given a household's location and composition, assess its natural-hazard
exposure and produce go-to recommendations for the hazards that matter most.

The module is intentionally side-effect-free (no I/O other than the in-memory data already loaded
by hazard_exposure and outlook_store); the router calls `run()` and serialises the result.

Algorithm
---------
1. Score the four SCORED_HAZARDS (tsunami, flood, earthquake, volcano) for the grid cell that
   contains the point (cell_for / at_cell).
2. Select the hazards to act on:
   - Any hazard whose level is "moderate" or "high" is *active*.
   - If none are, take the top two by score (they might all be "low").
3. For each active hazard, find the nearest safe areas and nearest safe places (the same logic as
   /safe-areas), plus the ADVICE text and any current outlook items within 25 km.
4. Attach household-specific notes when kids, pets, mobility help or no-car flags are set.
"""

from __future__ import annotations

from datetime import datetime, timezone

from . import hazard_exposure as hx
from . import outlook_store
from .hazard_taxonomy import HAZARDS
from .routers.outlook import (
    ADVICE,
    AREA_SPACING_M,
    DISCLAIMER,
    PLACE_CANDIDATES,
    SAFE_AREAS_NOTE,
    area_reason,
    item_json,
    label,
)
from . import geodata
from . import ready_check_writer as _writer

# How many safe areas / places to include per hazard
_AREA_LIMIT = 3
_PLACE_LIMIT = 3
# How many active-hazard outlook items to surface
_OUTLOOK_LIMIT = 5

# Household-specific notes keyed by flag and hazard
_HOUSEHOLD_NOTES: dict[str, dict[str, str]] = {
    "kids": {
        "tsunami": "Schools may shelter-in-place first; confirm your child's school emergency plan in advance.",
        "flood": "Children tire quickly. Plan a route that avoids water crossings and steep climbs.",
        "earthquake": "Teach children Drop, Cover and Hold On. Agree on a household meeting point.",
        "volcano": "Children are more sensitive to ash; use a fitted N95 mask and limit outdoor time.",
    },
    "pets": {
        "tsunami": "Most tsunami shelters do not accept pets. Identify a pet-friendly hotel or friend's home inland.",
        "flood": "Keep pets on a leash; flood water disorients animals. Bring food, water and carriers.",
        "earthquake": "Pets may bolt after shaking. Microchip them and keep carriers ready.",
        "volcano": "Pets are vulnerable to ash inhalation. Bring them indoors and cover their water.",
    },
    "mobilityHelp": {
        "tsunami": "Walking to high ground may not be possible. Contact Seattle OEM about Persons with Disabilities evacuation resources.",
        "flood": "Avoid routes with stairs or uneven surfaces. Identify an accessible shelter in advance.",
        "earthquake": "Have a plan for accessible evacuation; elevators may be out of service. Know your building's refuge area.",
        "volcano": "Ash can make walking difficult. Prioritise indoor shelter with clean air.",
    },
    "noCar": {
        "tsunami": "Without a car you must walk to high ground. Practise the route — the nearest safe area may be several km away.",
        "flood": "Metro buses and light rail may be suspended. Know the nearest high-ground assembly point you can reach on foot.",
        "earthquake": "Roads may be blocked. Plan a walking route away from liquefaction and slide zones.",
        "volcano": "Without a car, stay indoors during ash fall. Leave only when authorities declare roads safe.",
    },
}


def _household_notes(household: dict, hazard: str) -> list[str]:
    notes = []
    for flag, by_hazard in _HOUSEHOLD_NOTES.items():
        if household.get(flag) and hazard in by_hazard:
            notes.append(by_hazard[hazard])
    return notes


def _iso(dt: datetime | None) -> str | None:
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z") if dt else None


def _safe_areas_for(hazard: str, lat: float, lng: float) -> list[dict]:
    """Nearest safe area cells, same logic as /safe-areas."""
    hc = hx.cells(hazard)
    if hc is None:
        return []
    out = []
    for i, dist in hx.safe_cells_near(hazard, lat, lng, _AREA_LIMIT, AREA_SPACING_M):
        f = hc.factors_at(i)
        out.append({
            "cellId": int(hc.cell_id[i]),
            "lat": round(float(hc.lat[i]), 6),
            "lng": round(float(hc.lng[i]), 6),
            "distanceM": round(dist),
            "score": int(hc.score[i]),
            "level": hc.level[i],
            "reason": area_reason(hazard, f, int(hc.score[i])),
        })
    return out


def _safe_places_for(hazard: str, lat: float, lng: float) -> list[dict]:
    """Nearest suitable safe places in a low-exposure cell, same filter as /safe-areas."""
    hc = hx.cells(hazard)
    scored = hc is not None
    candidates = geodata.nearest_for_hazard(lat, lng, hazard, limit=PLACE_CANDIDATES)
    places = []
    for p in candidates:
        score = level = reason = None
        if scored:
            j = hc.index(hx.cell_for(p.lat, p.lng))
            if j is None or not hc.safe[j]:
                continue
            score, level = int(hc.score[j]), hc.level[j]
            reason = (f"{p.kind_label} in a low-exposure area: "
                      f"{area_reason(hazard, hc.factors_at(j), score).lower()}")
        else:
            reason = f"{p.kind_label}, a suitable place for {label(hazard).lower()}"
        places.append({**p.as_json(), "score": score, "level": level, "reason": reason})
        if len(places) >= _PLACE_LIMIT:
            break
    return places


def _outlook_near(lat: float, lng: float, hazard: str) -> list[dict]:
    """Current outlook items for this hazard within 25 km."""
    near = outlook_store.STORE.near_point(lat, lng)
    return [
        item_json(it, d)
        for it, d in near
        if it["hazard"] == hazard
    ][:_OUTLOOK_LIMIT]


def run(lat: float, lng: float, household: dict) -> dict:
    """Compute the ready-check result for the given location and household.

    Returns a dict ready for JSON serialisation.
    """
    cell = hx.cell_for(lat, lng)
    scores = hx.at_cell(cell)   # [{hazard, score, level}, ...]

    # --- select active hazards -------------------------------------------
    moderate_or_high = [s for s in scores if s["level"] in ("moderate", "high")]
    if moderate_or_high:
        active = moderate_or_high
    else:
        # top two by score (may be ties)
        active = sorted(scores, key=lambda s: -s["score"])[:2]

    # --- build per-hazard recommendations --------------------------------
    recommendations = []
    for s in active:
        hazard = s["hazard"]
        areas = _safe_areas_for(hazard, lat, lng)
        places = _safe_places_for(hazard, lat, lng)
        outlook_items = _outlook_near(lat, lng, hazard)
        notes = _household_notes(household, hazard)
        recommendations.append({
            "hazard": hazard,
            "hazardLabel": label(hazard),
            "score": s["score"],
            "level": s["level"],
            "advice": ADVICE.get(hazard),
            "householdNotes": notes,
            "areas": areas,
            "places": places,
            "outlook": outlook_items,
        })

    # --- all outlook items near (regardless of hazard) -------------------
    all_outlook = [
        item_json(it, d)
        for it, d in outlook_store.STORE.near_point(lat, lng)
    ][:_OUTLOOK_LIMIT]

    # --- write the plan (LLM or template) + checklist --------------------
    written = _writer.write(recommendations, household)

    return {
        "location": {
            "lat": round(lat, 5),
            "lng": round(lng, 5),
            "cellId": cell,
            "inRegion": cell is not None,
        },
        "household": household,
        "exposure": [
            {
                "hazard": s["hazard"],
                "hazardLabel": label(s["hazard"]),
                "score": s["score"],
                "level": s["level"],
            }
            for s in scores
        ],
        "recommendations": recommendations,
        "outlook": all_outlook,
        "plan": written["plan"],
        "method": written["method"],
        "attempts": written["attempts"],
        "check": written["check"],
        "checklist": written["checklist"],
        **( {"rejectedDraft": written["rejectedDraft"]} if "rejectedDraft" in written else {} ),
        "note": SAFE_AREAS_NOTE,
        "disclaimer": DISCLAIMER,
    }
