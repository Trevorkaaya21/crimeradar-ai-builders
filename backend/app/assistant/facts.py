"""Facts: the numbers the scoring API produced for one question, in the two shapes the assistant
needs: a compact JSON block for the language model, and a `Facts` set for the number checker."""

from __future__ import annotations

from datetime import datetime

from ..scoring.clock import clock_label
from .checker import Facts

LENS_WORD = {"walk": "crimes against people on foot", "park": "car break-ins and car thefts", "home": "burglaries"}


def _minutes_of_day(label_or_iso: str) -> int | None:
    try:
        t = datetime.fromisoformat(label_or_iso)
        return t.hour * 60 + t.minute
    except ValueError:
        return None


def route_facts(plan: dict, origin: str, destination: str) -> tuple[dict, Facts]:
    f = Facts()
    dep = datetime.fromisoformat(plan["departure"]["at"])
    f.add("time", dep.hour * 60 + dep.minute)
    f.add_text(plan["explanation"])
    for note in plan["dataNotes"]:
        f.add_text(note)
    f.add("count", len(plan["routes"]))
    f.add("number", len(plan["routes"]))
    f.add("minutes", plan.get("maximumAllowedMinutes"))
    routes = []
    for r in plan["routes"]:
        f.route_ids.add(r["id"])
        f.add("minutes", r["minutes"])
        f.add("minutes", abs(r["extraMinutes"]))
        f.add("km", r["distanceKm"])
        f.add("meters", round(r["distanceKm"] * 1000))
        if r["exposureVsFastestPercent"] is not None:
            f.add("percent", abs(r["exposureVsFastestPercent"]))
        f.add("score", r["score"])
        f.add("number", r["score"])
        arrive = datetime.strptime(r["arriveAt"].replace("pm", "PM").replace("am", "AM"),
                                   "%I:%M %p" if ":" in r["arriveAt"] else "%I %p")
        f.add("time", arrive.hour * 60 + arrive.minute)
        ev = r["evidence"] or {}
        f.add("count", ev.get("incidents"))
        f.add("number", ev.get("incidents"))
        f.add("meters", ev.get("radiusM"))
        f.add_text(ev.get("window", ""))
        for o in ev.get("topOffenses", []):
            f.add("count", o["count"])
            f.add("number", o["count"])
        # Per-route stats for the comparison checker.
        f.route_stats[r["id"]] = {
            "reports":    ev.get("incidents"),
            "minutes":    r["minutes"],
            "distanceKm": r["distanceKm"],
            "score":      r["score"],
        }
        routes.append({k: r[k] for k in ("id", "tags", "minutes", "extraMinutes", "distanceKm", "arriveAt",
                                           "withinLimit", "exposureVsFastestPercent", "score", "level")}
                      | {"reportsAlongRoute": ev.get("incidents"), "reportsWindow": ev.get("window"),
                         "commonReports": [o["offense"] for o in ev.get("topOffenses", [])]})
    better = plan.get("betterTime")
    if better:
        f.add("time", _minutes_of_day(better["leaveAt"]))
        f.add("percent", better["exposureDropPercent"])
    compact = {
        "trip": {"from": origin, "to": destination, "mode": plan["mode"], "leaveAt": plan["departure"]["label"],
                 "dayType": plan["departure"]["dayType"], "preference": plan["preference"],
                 "maxMinutesYouAccept": plan.get("maximumAllowedMinutes")},
        "recommendedRoute": plan["recommendedId"],
        "whyRecommended": plan["explanation"],
        "routes": routes,
        "leaveLaterOption": better and {"leaveAt": better["label"], "exposureDropPercent": better["exposureDropPercent"]},
        "reportTypeCounted": LENS_WORD[plan["lens"]],
        "dataLimits": plan["dataNotes"],
    }
    return compact, f


def area_facts(report: dict, place: str, when: datetime, notes: list[str]) -> tuple[dict, Facts]:
    f = Facts()
    f.add("time", when.hour * 60 + when.minute)
    for h in (report["busiestHour"], report["quietestHour"], report["hour"]):
        f.add("time", h * 60)
    f.add("score", report["score"])
    f.add("number", report["score"])
    ev = report["evidence"]
    f.add("count", ev["incidents"])
    f.add("number", ev["incidents"])
    f.add("meters", ev["radiusM"])
    f.add_text(ev["window"])
    for o in ev["topOffenses"]:
        f.add("count", o["count"])
    for n in notes:
        f.add_text(n)
    compact = {
        "place": place, "time": clock_label(when), "dayType": report["dayType"], "level": report["level"],
        "score": report["score"], "reportsNearby": ev["incidents"], "radiusM": ev["radiusM"], "window": ev["window"],
        "commonReports": [o["offense"] for o in ev["topOffenses"]],
        "busiestHour": clock_label(when.replace(hour=report["busiestHour"], minute=0)),
        "quietestHour": clock_label(when.replace(hour=report["quietestHour"], minute=0)),
        "reportTypeCounted": LENS_WORD[report["lens"]], "dataLimits": notes,
    }
    return compact, f


def parking_facts(result: dict, place: str) -> tuple[dict, Facts]:
    f = Facts()
    for label in (result["arriveLabel"], result["leaveLabel"]):
        t = datetime.strptime(label.replace("pm", "PM").replace("am", "AM"), "%I:%M %p" if ":" in label else "%I %p")
        f.add("time", t.hour * 60 + t.minute)
    f.add("minutes", result["stayMinutes"])
    f.add("meters", result["radiusM"])
    f.add("number", result["candidates"])
    f.add("count", result["candidates"])
    for n in result["dataNotes"]:
        f.add_text(n)
    spots = []
    for sp in result["spots"]:
        f.route_ids.add(sp["id"])
        f.add("minutes", sp["walkMinutes"])
        f.add("meters", sp["walkMeters"])
        f.add("percent", abs(sp["vsAveragePercent"]))
        f.add("score", sp["score"])
        f.add("number", sp["score"])
        f.add("count", sp["evidence"]["incidents"])
        f.add("number", sp["evidence"]["incidents"])
        f.add("meters", sp["evidence"]["radiusM"])
        f.add_text(sp["name"])
        f.add_text(sp["reason"])
        spots.append({k: sp[k] for k in ("id", "name", "type", "walkMinutes", "level", "vsAveragePercent", "fee")}
                     | {"reportsNearby": sp["evidence"]["incidents"], "reason": sp["reason"]})
    compact = {"parkingNear": place, "arrive": result["arriveLabel"], "leave": result["leaveLabel"],
               "lotsCompared": result["candidates"], "spots": spots,
               "reportTypeCounted": LENS_WORD["park"], "dataLimits": result["dataNotes"]}
    return compact, f
