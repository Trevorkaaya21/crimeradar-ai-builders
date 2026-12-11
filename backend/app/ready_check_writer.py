"""Ready-check plan writer: build a Facts object from the scored hazard data, ask Granite 4 to
write a household-aware preparedness plan, run it through the number checker, rewrite once on
failure, then fall back to a template plan.  Also produces a structured checklist.

The module mirrors the pattern in ``app/assistant/service.py`` (``_write``) and
``app/assistant/writer.py`` (system prompt, schema, fallback template).

Output shape (merged into the ready-check result by ``ready_check.run``)::

    {
        "plan": "...",          # the written plan (string)
        "method": "model"       # or "template" / "template-fallback"
            | "template"
            | "template-fallback",
        "attempts": 0,          # how many LLM attempts were made (0 = LLM unavailable or off)
        "check": {
            "passed": true,
            "checkedNumbers": 4,
            "unsupported": [],
            "flaggedWording": []
        },
        "rejectedDraft": {...},  # only present when the first draft failed
        "checklist": [           # structured JSON checklist
            {"id": "ts-1", "text": "...", "hazard": "tsunami"},
            ...
        ]
    }
"""

from __future__ import annotations

import json

from .assistant import llm
from .assistant.checker import CheckResult, Facts, check

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

# Walking pace used to convert distances to minutes (m/min ≈ 5 km/h).
_WALK_PACE_M_PER_MIN = 83.0

# Hard limit on how many checklist items are generated per hazard.
_CHECKLIST_PER_HAZARD = 4

# JSON schema sent to the model so structured output constrains generation
# and avoids markdown/lists leaking in.
_PLAN_SCHEMA = {
    "type": "object",
    "properties": {
        "plan": {"type": "string"},
    },
    "required": ["plan"],
}

_SYSTEM = (
    "You are CrimeRadar's emergency-preparedness assistant for Seattle.\n"
    "Write a plain-language household readiness plan in 4 to 6 sentences.\n"
    "Rules:\n"
    "1. Use ONLY numbers, scores and distances that appear in FACTS. Never invent or round differently.\n"
    "2. Cover these four points in order: top risks at this location, what to prepare NOW, "
    "what to do DURING an event, and where to go (use the named places and areas from FACTS when present).\n"
    "3. Adjust advice for the household composition listed in FACTS (kids, pets, mobility help, no car).\n"
    "4. Do not name places or people as dangerous. Use 'higher exposure' or 'score N out of 100'.\n"
    "5. No lists, no markdown, no greetings. Write continuous prose.\n"
    "6. If FACTS includes outlook warnings, mention them briefly in the top-risks sentence.\n"
    "7. Walk-time estimates in FACTS are approximate (based on straight-line distance); say 'about N minutes on foot'."
)

# ---------------------------------------------------------------------------
# Facts builder
# ---------------------------------------------------------------------------

def _walk_minutes(dist_m: float | None) -> int | None:
    """Approximate walking minutes from straight-line metres."""
    if dist_m is None:
        return None
    return max(1, round(dist_m / _WALK_PACE_M_PER_MIN))


def build_facts(recommendations: list[dict]) -> tuple[Facts, dict]:
    """Build a ``Facts`` object and a compact dict from the ready-check recommendations.

    The compact dict is passed to the model as FACTS; the Facts object is used by
    the number checker.  Every number in the compact dict is also registered in Facts
    so the checker accepts them.
    """
    facts = Facts()
    compact: dict = {
        "hazards": [],
        "household": {},
    }

    for rec in recommendations:
        hazard = rec["hazard"]
        score = rec.get("score")
        level = rec.get("level", "")

        h_entry: dict = {
            "hazard": hazard,
            "hazardLabel": rec.get("hazardLabel", hazard),
            "score": score,
            "level": level,
        }

        # Register the score as a number fact (checker kind "score" needs /100 wording
        # so we also register it as a plain number).
        if score is not None:
            facts.add("score", score)
            facts.add("number", score)

        # Safe areas: nearest distance in metres and approximate walk minutes.
        areas = rec.get("areas") or []
        if areas:
            nearest = areas[0]
            dist_m = nearest.get("distanceM")
            walk_min = _walk_minutes(dist_m)
            h_entry["nearestSafeArea"] = {
                "lat": nearest.get("lat"),
                "lng": nearest.get("lng"),
                "distanceM": dist_m,
                "walkMinutes": walk_min,
                "reason": nearest.get("reason"),
                "areaScore": nearest.get("score"),
            }
            if dist_m is not None:
                facts.add("meters", dist_m)
            if walk_min is not None:
                facts.add("minutes", walk_min)
            if nearest.get("score") is not None:
                facts.add("score", nearest["score"])
                facts.add("number", nearest["score"])

        # Safe places: first place's name and walk distance.
        places = rec.get("places") or []
        if places:
            first = places[0]
            p_dist_m = first.get("distanceM")
            p_walk_min = _walk_minutes(p_dist_m)
            h_entry["nearestPlace"] = {
                "name": first.get("name"),
                "kind": first.get("kindLabel") or first.get("kind"),
                "distanceM": p_dist_m,
                "walkMinutes": p_walk_min,
            }
            if p_dist_m is not None:
                facts.add("meters", p_dist_m)
            if p_walk_min is not None:
                facts.add("minutes", p_walk_min)

        # Outlook: first item title if present.
        outlook = rec.get("outlook") or []
        if outlook:
            h_entry["activeWarning"] = outlook[0].get("title")

        h_entry["advice"] = rec.get("advice")
        h_entry["householdNotes"] = rec.get("householdNotes") or []
        compact["hazards"].append(h_entry)

        # Let the checker accept any numbers that appear in advice text.
        if rec.get("advice"):
            facts.add_text(rec["advice"])
        for note in rec.get("householdNotes") or []:
            facts.add_text(note)

    return facts, compact


# ---------------------------------------------------------------------------
# Template fallback
# ---------------------------------------------------------------------------

def _level_phrase(level: str) -> str:
    return {"high": "high", "moderate": "moderate", "low": "low"}.get(level, level)


def template_plan(compact: dict, household: dict) -> str:
    """Build a template plan from facts alone — no model required."""
    hazards = compact.get("hazards") or []
    if not hazards:
        return ("No scored hazards were found for this location. "
                "Keep emergency supplies at home and follow local emergency management guidance.")

    # --- top risks sentence -------------------------------------------
    risk_parts = []
    warning_parts = []
    for h in hazards:
        label = h.get("hazardLabel", h["hazard"])
        score = h.get("score")
        level = h.get("level", "")
        score_str = f" (score {score} out of 100)" if score is not None else ""
        risk_parts.append(f"{label} at {_level_phrase(level)} exposure{score_str}")
        if h.get("activeWarning"):
            warning_parts.append(h["activeWarning"])
    top = "This location has " + " and ".join(risk_parts) + "."
    if warning_parts:
        top += " Active warning: " + "; ".join(warning_parts) + "."

    # --- prepare now --------------------------------------------------
    prep_items = []
    for flag, text in [
        ("kids",         "establish a household meeting point and practise school emergency plans"),
        ("pets",         "prepare pet carriers, food and water and identify a pet-friendly shelter"),
        ("mobilityHelp", "contact Seattle OEM about accessible evacuation resources"),
        ("noCar",        "walk your evacuation route and identify assembly points you can reach on foot"),
    ]:
        if household.get(flag):
            prep_items.append(text)
    if not prep_items:
        prep_items = ["keep a 72-hour emergency kit with water, food and first aid supplies"]
    prep = "Before an event: " + "; ".join(prep_items) + "."

    # --- during -------------------------------------------------------
    advice_parts = []
    for h in hazards:
        adv = h.get("advice")
        if adv:
            advice_parts.append(adv)
    during = (" ".join(advice_parts[:2]) if advice_parts
              else "During an event follow instructions from local emergency services.")

    # --- where to go --------------------------------------------------
    go_parts = []
    for h in hazards:
        label = h.get("hazardLabel", h["hazard"])
        area = h.get("nearestSafeArea")
        place = h.get("nearestPlace")
        if area and area.get("walkMinutes") is not None:
            reason = area.get("reason") or "low-exposure area"
            go_parts.append(
                f"For {label}: head to a {reason.lower()} "
                f"about {area['walkMinutes']} minutes on foot away."
            )
        elif place and place.get("walkMinutes") is not None:
            go_parts.append(
                f"For {label}: go to {place['name']}, "
                f"about {place['walkMinutes']} minutes on foot."
            )
    go = (" ".join(go_parts) if go_parts
          else "Follow official evacuation routes and signage.")

    return f"{top} {prep} {during} {go}"


# ---------------------------------------------------------------------------
# Checklist generator
# ---------------------------------------------------------------------------

_CHECKLIST_BEFORE: dict[str, list[str]] = {
    "tsunami": [
        "Know your nearest high-ground evacuation route and practise walking it.",
        "Keep emergency supplies (water, food, first aid) for at least 72 hours.",
        "Sign up for Seattle's ShakeAlert Earthquake Early Warning notifications.",
        "Agree on a household meeting point away from the coast.",
    ],
    "flood": [
        "Move valuables and important documents to a higher floor.",
        "Keep a 72-hour emergency kit with water, food and first aid.",
        "Know the nearest high-ground assembly point you can reach on foot.",
        "Check the FEMA flood map and your insurance for flood coverage.",
    ],
    "earthquake": [
        "Secure tall furniture, water heaters and bookshelves to walls.",
        "Keep shoes and a torch beside your bed for post-shaking debris.",
        "Identify an open area away from buildings to gather after shaking.",
        "Know how to shut off your gas and water.",
    ],
    "volcano": [
        "Stock N95 respirator masks for every household member.",
        "Prepare a go-bag for rapid departure from river valleys.",
        "Know the lahar evacuation routes for your valley.",
        "Keep goggles to protect eyes from ash.",
    ],
}

_CHECKLIST_DURING: dict[str, list[str]] = {
    "tsunami": [
        "If you feel strong shaking near the coast, go immediately to high ground on foot — do not wait for an alert.",
        "Stay on high ground until officials declare the all-clear.",
    ],
    "flood": [
        "Move to higher ground before water rises.",
        "Never walk or drive through flood water.",
    ],
    "earthquake": [
        "Drop, Cover and Hold On during shaking.",
        "After shaking stops, check for injuries and move to open ground away from buildings.",
    ],
    "volcano": [
        "Move out of river valleys that drain the volcano immediately.",
        "Shelter indoors with windows closed during ash fall.",
    ],
}

_CHECKLIST_HOUSEHOLD: dict[str, dict[str, list[str]]] = {
    "kids": {
        "tsunami": ["Confirm your child's school emergency plan and reunification site."],
        "flood":   ["Plan a route with no water crossings for children to walk."],
        "earthquake": ["Teach children Drop, Cover and Hold On and agree on a meeting point."],
        "volcano": ["Fit children with N95 masks and limit their outdoor time during ash fall."],
    },
    "pets": {
        "tsunami": ["Identify a pet-friendly hotel or friend's home inland in advance."],
        "flood":   ["Pack pet carriers, food, water and leashes in your go-bag."],
        "earthquake": ["Microchip pets and keep carriers ready; animals may bolt after shaking."],
        "volcano": ["Bring pets indoors during ash fall and cover their water bowl."],
    },
    "mobilityHelp": {
        "tsunami": ["Register with Seattle OEM's Access and Functional Needs program."],
        "flood":   ["Identify an accessible shelter and a neighbour who can assist."],
        "earthquake": ["Know your building's accessible refuge area; elevators may be out."],
        "volcano": ["Prioritise indoor shelter with clean air; ash makes walking hazardous."],
    },
    "noCar": {
        "tsunami": ["Walk your high-ground route now — it may take 20+ minutes on foot."],
        "flood":   ["Know the walking route to the nearest high-ground assembly point."],
        "earthquake": ["Plan a walking route around liquefaction and slide zones."],
        "volcano": ["Stay indoors during ash fall; leave on foot only when roads are declared safe."],
    },
}


def build_checklist(recommendations: list[dict], household: dict) -> list[dict]:
    """Return a list of ``{id, text, hazard}`` checklist items for the active hazards."""
    items: list[dict] = []
    counters: dict[str, int] = {}

    def _add(hazard: str, text: str) -> None:
        counters[hazard] = counters.get(hazard, 0) + 1
        items.append({"id": f"{hazard[:2]}-{counters[hazard]}", "text": text, "hazard": hazard})

    for rec in recommendations:
        hazard = rec["hazard"]

        # Before items (up to _CHECKLIST_PER_HAZARD)
        for text in (_CHECKLIST_BEFORE.get(hazard) or [])[:_CHECKLIST_PER_HAZARD]:
            _add(hazard, text)

        # During items
        for text in (_CHECKLIST_DURING.get(hazard) or []):
            _add(hazard, text)

        # Household-specific items
        for flag, by_hazard in _CHECKLIST_HOUSEHOLD.items():
            if household.get(flag):
                for text in (by_hazard.get(hazard) or []):
                    _add(hazard, text)

    return items


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------

def _write_plan(compact: dict, facts: Facts, template: str) -> dict:
    """LLM draft → check → one rewrite → template fallback.

    Mirrors ``app/assistant/service._write`` exactly.
    """
    attempts = 0
    draft: str | None = None
    result: CheckResult | None = None

    if llm.available():
        messages = [
            {"role": "system", "content": _SYSTEM},
            {"role": "user", "content": f"FACTS: {json.dumps(compact, ensure_ascii=False)}"},
        ]
        feedback: str | None = None
        for _ in range(2):
            attempts += 1
            try:
                if feedback and draft:
                    messages = messages[:2] + [
                        {"role": "assistant", "content": draft},
                        {"role": "user", "content": f"Rewrite it. {feedback} Use only the numbers in FACTS."},
                    ]
                raw = llm.chat_json(messages, _PLAN_SCHEMA, temperature=0.3, timeout=60, max_tokens=400)
                draft = str(raw.get("plan", "")).strip()
                if not draft:
                    raise llm.LLMUnavailable("the model returned an empty plan")
            except llm.LLMUnavailable:
                break
            result = check(draft, facts)
            if result.passed:
                return {"plan": draft, "method": "model", "check": result.to_dict(), "attempts": attempts}
            feedback = result.feedback()

    # Template fallback
    tcheck = check(template, facts)
    method = "template-fallback" if attempts else "template"
    out: dict = {"plan": template, "method": method, "check": tcheck.to_dict(), "attempts": attempts}
    if result is not None and not result.passed:
        out["rejectedDraft"] = {"text": draft, "check": result.to_dict()}
    return out


def write(recommendations: list[dict], household: dict) -> dict:
    """Write the ready-check plan and produce the checklist.

    Parameters
    ----------
    recommendations:
        The ``recommendations`` list from ``ready_check.run()``.
    household:
        The household dict (keys: kids, pets, mobilityHelp, noCar).

    Returns
    -------
    A dict with keys: plan, method, attempts, check, checklist,
    and optionally rejectedDraft.
    """
    facts, compact = build_facts(recommendations)
    compact["household"] = {
        k: v for k, v in household.items()
        if k in ("kids", "pets", "mobilityHelp", "noCar") and v
    }
    template = template_plan(compact, household)
    result = _write_plan(compact, facts, template)
    result["checklist"] = build_checklist(recommendations, household)
    return result
