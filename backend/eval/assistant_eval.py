"""Evaluate the trip assistant: does it understand questions, and does the number checker catch wrong numbers?

    PYTHONPATH=backend .venv/bin/python backend/eval/assistant_eval.py [--questions 100] [--seed 7]
                                                                        [--model MODEL [MODEL ...]]

1. **Understanding.** Questions are generated from phrasings x Seattle places with known answers (intent,
   start, destination, mode, departure hour). The rule parser must recover all of them; follow-ups
   ("what if I leave at 11?", "by bike?") must change only what they mention.
2. **Clean answers pass.** Every generated question is answered end to end on the real crime data. Routes
   come from a stand-in router (straight lines at walking or biking speed) so the run is offline,
   reproducible and doesn't load the free routing servers; the facts and the checker are the real ones.
   A clean answer that the checker rejects is a false alarm.
3. **Wrong answers are caught.** Each clean answer is corrupted four ways, the kinds of mistakes a language
   model makes: a number changed, an invented percentage, a wrong clock time, and stigmatizing or
   overclaiming wording. The checker should reject every corrupted answer.
4. **(--model MODEL ...)** With Ollama running, each named model writes every answer too. The report
   shows a side-by-side table: drafts accepted on the first try, sent back for a rewrite, fell back
   to the template, and median seconds per answer. Example:
       --model granite4:micro qwen3:4b

Writes backend/eval/output/assistant_eval.json and ASSISTANT_EVAL.md.
"""

from __future__ import annotations

import argparse
import json
import random
import re
import statistics
import sys
import time
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "backend"))

from app.assistant import checker, llm, places, service  # noqa: E402
from app.assistant.parse import Slots, parse_rules  # noqa: E402
from app.geo import haversine  # noqa: E402
from app.scoring.riskmodel import get_model  # noqa: E402
from app.scoring.routing import Route  # noqa: E402

OUT = REPO / "backend" / "eval" / "output"
NOW = datetime(2026, 11, 28, 17, 0)   # a Saturday, 5 pm
SPEED = {"walk": 1.35, "bike": 4.2}   # m/s
PLACES = ["Pike Place Market", "Space Needle", "Capitol Hill Station", "Westlake Center", "Pioneer Square",
          "King Street Station", "Lumen Field", "Seattle Central Library", "Volunteer Park", "Cal Anderson Park",
          "Seattle Art Museum", "Museum of Pop Culture", "Kerry Park", "Amazon Spheres", "Seattle Center",
          "University of Washington", "Gas Works Park", "Fremont Troll", "Green Lake Park", "Climate Pledge Arena"]
TIMES = [("at 9pm", 21, 0), ("at 10:30 pm", 22, 30), ("at 7am", 7, 0), ("tonight", 21, 0), ("at 6:15 pm", 18, 15),
         ("at 11 pm", 23, 0), ("at 8am", 8, 0), ("this evening", 19, 0)]
ROUTE_PHRASES = [
    ("Is it safe to walk from {a} to {b} {t}?", "walk"),
    ("walk from {a} to {b} {t}", "walk"),
    ("Can I bike from {a} to {b} {t}?", "bike"),
    ("What's the safest way to walk from {a} to {b} {t}?", "walk"),
    ("from {a} to {b} {t} on foot", "walk"),
    ("cycling from {a} to {b} {t}", "bike"),
]


class StraightRouter:
    """Offline stand-in: one straight route at walking or biking speed, plus a gentle detour."""

    def routes(self, start, end, mode="walk"):
        d = haversine(start, end)
        mid = ((start[0] + end[0]) / 2 + 0.0015, (start[1] + end[1]) / 2 + 0.002)
        detour = [start, mid, end]
        dd = haversine(start, mid) + haversine(mid, end)
        return [Route([start, end], d / SPEED[mode], d), Route(detour, dd / SPEED[mode], dd, source="osrm-via")]

    def valhalla_avoiding(self, mode, start, end, avoid):
        return None


def make_questions(n: int, rnd: random.Random) -> list[dict]:
    qs: list[dict] = []
    kinds = ["route"] * 5 + ["best_time", "area", "parking"]
    while len(qs) < n:
        kind = rnd.choice(kinds)
        a, b = rnd.sample(PLACES, 2)
        tword, hh, mm = rnd.choice(TIMES)
        if kind == "route":
            phrase, mode = rnd.choice(ROUTE_PHRASES)
            qs.append({"q": phrase.format(a=a, b=b, t=tword), "intent": "route", "origin": a, "destination": b,
                       "mode": mode, "hour": hh, "minute": mm})
        elif kind == "best_time":
            phrase = rnd.choice(["When should I leave for {b} from {a}?", "Best time to walk from {a} to {b}?",
                                 "What time should I head to {b} from {a}?"])
            qs.append({"q": phrase.format(a=a, b=b), "intent": "best_time", "origin": a, "destination": b,
                       "mode": "walk", "hour": None, "minute": None})
        elif kind == "area":
            phrase = rnd.choice(["How is {b} {t}?", "Is {b} busy {t}?", "What about {b} {t}?"])
            qs.append({"q": phrase.format(b=b, t=tword), "intent": "area", "origin": None, "destination": b,
                       "mode": "walk", "hour": hh, "minute": mm})
        else:
            phrase = rnd.choice(["Where should I park near {b} {t}?", "parking near {b} {t}"])
            qs.append({"q": phrase.format(b=b, t=tword), "intent": "parking", "origin": None, "destination": b,
                       "mode": "walk", "hour": hh, "minute": mm})
    return qs


def same_place(typed: str | None, expected: str | None) -> bool:
    if expected is None:
        return typed is None
    if not typed:
        return False
    a, b = places.lookup_local(typed), places.lookup_local(expected)
    return a is not None and b is not None and a.name == b.name


def check_parse(item: dict, s: Slots) -> list[str]:
    wrong = []
    if s.intent != item["intent"]:
        wrong.append(f"intent {s.intent}")
    if item["intent"] in ("route", "best_time") and not same_place(s.origin, item["origin"]):
        wrong.append(f"origin {s.origin!r}")
    if not same_place(s.destination, item["destination"]):
        wrong.append(f"destination {s.destination!r}")
    if s.mode != item["mode"]:
        wrong.append(f"mode {s.mode}")
    if item["hour"] is not None:
        when = datetime.fromisoformat(s.leave_at) if s.leave_at else None
        if when is None or (when.hour, when.minute) != (item["hour"], item["minute"]):
            wrong.append(f"time {s.leave_at}")
    return wrong


FOLLOW_UPS = [("What if I leave at 11?", {"leave_at": (23, 0)}), ("by bike?", {"mode": "bike"}),
              ("what about walking instead", {"mode": "walk"}), ("and at 6am?", {"leave_at": (6, 0)})]


def corrupt(answer: str, facts: checker.Facts, rnd: random.Random) -> dict[str, str]:
    """Five wrong versions of a clean answer."""
    out = {}
    nums = [m for m in re.finditer(r"(?<![\w.:])(\d+)(?![\w.:]*\d)", answer)]
    if nums:
        m = rnd.choice(nums)
        allowed = {v for vals in facts.values.values() for v in vals}
        old_value = int(m.group(1))
        # a clearly wrong number: outside every tolerance window (meters +-25, percent +-1) of any fact
        new = old_value + rnd.choice([31, 37, 43, 53])
        while any(abs(new - v) <= 25 for v in allowed):
            new += 29
        out["changed number"] = answer[:m.start()] + str(new) + answer[m.end():]
    pct = rnd.choice([23, 37, 41, 58, 64])
    while any(abs(pct - v) <= 1 for v in facts.values.get("percent", set())):
        pct += 3
    out["invented percentage"] = answer + f" It has {pct}% fewer reports than the other routes."
    clock = rnd.choice(["11:47 pm", "4:13 am", "2:52 pm", "9:08 am"])
    out["wrong time"] = answer + f" You would arrive around {clock}."
    out["stigma or overclaim"] = answer + rnd.choice([" Avoid that neighborhood, it is a dangerous area.",
                                                       " This route is completely safe.",
                                                       " It is 30% safer than the fastest route."])
    # Wrong comparison: swap subject and object to make the direction claim false.
    # Only possible when at least two routes with known report counts are in the facts.
    routes = [(rid, s) for rid, s in facts.route_stats.items() if s.get("reports") is not None]
    if len(routes) >= 2:
        routes_sorted = sorted(routes, key=lambda x: x[1]["reports"])
        # safer route (fewer reports) → claim the worse route is safer
        safer_id, worse_id = routes_sorted[0][0], routes_sorted[-1][0]
        out["wrong comparison"] = (
            answer + f" {worse_id} is safer than {safer_id} and has the fewest reports."
        )
    return out


def _run_model(model_name: str, questions: list[dict], risk_model, router) -> dict:
    """Run the LLM eval for a single Ollama model name. Returns per-model stats."""
    # Temporarily override the module-level model name that llm.chat() reads.
    orig = llm.OLLAMA_MODEL
    llm.OLLAMA_MODEL = model_name
    # Also reset the availability cache so it re-checks with the new model name.
    llm._status.update(checked=0.0, ok=False)

    stats: Counter = Counter()
    timings: list[float] = []
    try:
        for item in questions:
            t0 = time.monotonic()
            m_out = service.answer(item["q"], risk_model, router, now=NOW, use_llm=True)
            elapsed = time.monotonic() - t0
            if not m_out.get("facts"):
                continue   # clarifying reply: nothing to score
            timings.append(elapsed)
            stats["answers"] += 1
            method = m_out["method"]
            if method == "model":
                if m_out.get("attempts", 1) == 1:
                    stats["first_try"] += 1
                else:
                    stats["rewritten"] += 1
            elif method == "template-fallback":
                stats["fallback"] += 1
            else:
                # template (use_llm=True but llm not available)
                stats["fallback"] += 1
            if m_out.get("rejectedDraft") or m_out.get("attempts", 0) > 1:
                stats["drafts_rejected"] += 1
    finally:
        llm.OLLAMA_MODEL = orig
        llm._status.update(checked=0.0, ok=False)

    median_s = round(statistics.median(timings), 1) if timings else None
    return {
        "model": model_name,
        "answers": stats["answers"],
        "first_try": stats["first_try"],
        "rewritten": stats["rewritten"],
        "fallback": stats["fallback"],
        "drafts_rejected": stats["drafts_rejected"],
        "median_s": median_s,
    }


def run(n: int, seed: int, model_names: list[str]) -> dict:
    rnd = random.Random(seed)
    risk_model, router = get_model(), StraightRouter()
    questions = make_questions(n, rnd)

    # 1. understanding
    parse_rows, intents = [], Counter()
    for item in questions:
        s = parse_rules(item["q"], NOW)
        wrong = check_parse(item, s)
        parse_rows.append({"q": item["q"], "ok": not wrong, "wrong": wrong})
        intents[item["intent"]] += 1
    follow_ok, follow_total, follow_fail = 0, 0, []
    for item in [q for q in questions if q["intent"] == "route"][:25]:
        base = parse_rules(item["q"], NOW)
        for text, change in FOLLOW_UPS:
            s = parse_rules(text, NOW, base)
            follow_total += 1
            ok = s.destination == base.destination and s.origin == base.origin
            if "mode" in change:
                ok &= s.mode == change["mode"]
            if "leave_at" in change:
                when = datetime.fromisoformat(s.leave_at)
                ok &= (when.hour, when.minute) == change["leave_at"]
            follow_ok += ok
            if not ok:
                follow_fail.append(f"{item['q']} -> {text}")

    # 2 + 3. clean answers and corruptions (template writer)
    clean_pass, answered, corrupt_stats, false_alarms, samples = 0, 0, Counter(), [], []
    caught = Counter()
    t0 = time.time()
    for item in questions:
        out = service.answer(item["q"], risk_model, router, now=NOW, use_llm=False)
        if not out.get("facts"):
            continue   # a clarifying reply (no numbers): nothing to check
        answered += 1
        if out["check"]["passed"]:
            clean_pass += 1
        else:
            false_alarms.append({"q": item["q"], "answer": out["answer"], "check": out["check"]})
        facts = _facts_for(out)
        for kind, text in corrupt(out["answer"], facts, rnd).items():
            corrupt_stats[kind] += 1
            if not checker.check(text, facts, item["q"]).passed:
                caught[kind] += 1
        if len(samples) < 4:
            samples.append({"q": item["q"], "answer": out["answer"], "checkedNumbers": out["check"]["checkedNumbers"]})
    seconds = round(time.time() - t0, 1)

    # 4. per-model LLM eval
    model_results: list[dict] = []
    for name in model_names:
        print(f"  running model {name!r} …", flush=True)
        model_results.append(_run_model(name, questions, risk_model, router))

    parse_ok = sum(r["ok"] for r in parse_rows)
    return {
        "generatedAt": datetime.now().isoformat(timespec="seconds"), "seed": seed, "questions": n,
        "intents": dict(intents), "dataAsOf": risk_model.meta()["dataAsOf"],
        "understanding": {"correct": parse_ok, "total": len(parse_rows),
                          "percent": round(100 * parse_ok / len(parse_rows), 1),
                          "failures": [r for r in parse_rows if not r["ok"]][:20],
                          "followUps": {"correct": follow_ok, "total": follow_total,
                                        "percent": round(100 * follow_ok / max(follow_total, 1), 1),
                                        "failures": follow_fail[:10]}},
        "cleanAnswers": {"answered": answered, "passed": clean_pass,
                         "falseAlarmPercent": round(100 * (answered - clean_pass) / max(answered, 1), 1),
                         "falseAlarms": false_alarms[:10], "seconds": seconds},
        "corruptedAnswers": {k: {"caught": caught[k], "total": corrupt_stats[k],
                                 "percent": round(100 * caught[k] / max(corrupt_stats[k], 1), 1)}
                             for k in corrupt_stats},
        "models": model_results if model_results else None,
        # Keep old key for backwards compat with tooling that reads assistant_eval.json.
        "model": model_results[0] if len(model_results) == 1 else (bool(model_results) or None),
        "samples": samples,
        "router": "offline stand-in (straight lines at walking/biking speed); facts and checker are the real ones",
    }


def _facts_for(out: dict) -> checker.Facts:
    """Rebuild the Facts set the service used, from its response."""
    from app.assistant.facts import area_facts, parking_facts, route_facts
    if out["intent"] == "parking":
        return parking_facts(out["parking"], out["places"]["to"]["name"])[1]
    if out["intent"] == "area":
        when = datetime.fromisoformat(out["context"]["leave_at"]) if out["context"].get("leave_at") else NOW
        return area_facts(out["area"], out["places"]["to"]["name"], when, get_model().data_notes("walk"))[1]
    facts = route_facts(out["plan"], out["places"]["from"]["name"], out["places"]["to"]["name"])[1]
    if out["intent"] == "best_time":
        facts.add("number", 6)
    return facts


def _pct(num: int, denom: int) -> str:
    if denom == 0:
        return "—"
    return f"{round(100 * num / denom)}%"


def write_report(r: dict) -> str:
    u, c, k = r["understanding"], r["cleanAnswers"], r["corruptedAnswers"]
    caught = sum(v["caught"] for v in k.values())
    total = sum(v["total"] for v in k.values())
    lines = [
        "# Trip assistant evaluation", "",
        f"{r['questions']} generated questions ({', '.join(f'{v} {i}' for i, v in r['intents'].items())}), "
        f"real crime data as of {r['dataAsOf'][:10]}, seed {r['seed']}. Run "
        f"`PYTHONPATH=backend .venv/bin/python backend/eval/assistant_eval.py` to reproduce.", "",
        "| Question | Result |", "|---|---|",
        f"| Does it understand the question (intent, start, destination, mode, time)? | **{u['percent']}%** "
        f"({u['correct']} of {u['total']}) |",
        f"| Do follow-ups change only what they mention? | **{u['followUps']['percent']}%** "
        f"({u['followUps']['correct']} of {u['followUps']['total']}) |",
        f"| Do correct answers pass the number checker? | **{100 - c['falseAlarmPercent']:.1f}%** "
        f"({c['passed']} of {c['answered']}; false alarms {c['falseAlarmPercent']}%) |",
        f"| Does the checker catch wrong answers? | **{round(100 * caught / max(total, 1), 1)}%** "
        f"({caught} of {total}) |", "",
        "Wrong answers by kind:", "",
        "| Kind of mistake | Caught |", "|---|---|",
        *[f"| {kind} | {v['percent']}% ({v['caught']} of {v['total']}) |" for kind, v in k.items()], "",
    ]

    model_results: list[dict] = r.get("models") or []
    if model_results:
        lines += ["## Model comparison", ""]
        # Header
        header_cols = ["Metric"] + [f"`{m['model']}`" for m in model_results]
        sep_cols = ["---"] * len(header_cols)
        lines += ["| " + " | ".join(header_cols) + " |",
                  "| " + " | ".join(sep_cols) + " |"]
        # Rows: answered, first_try %, rewritten %, fallback %, drafts rejected, median s
        def _row(label: str, values: list[str]) -> str:
            return "| " + " | ".join([label] + values) + " |"

        lines += [
            _row("Questions answered by model", [str(m["answers"]) for m in model_results]),
            _row("Draft accepted on first try",
                 [f"{_pct(m['first_try'], m['answers'])} ({m['first_try']})" for m in model_results]),
            _row("Sent back for a rewrite",
                 [f"{_pct(m['rewritten'], m['answers'])} ({m['rewritten']})" for m in model_results]),
            _row("Fell back to fact template",
                 [f"{_pct(m['fallback'], m['answers'])} ({m['fallback']})" for m in model_results]),
            _row("Drafts rejected ≥ once",
                 [str(m["drafts_rejected"]) for m in model_results]),
            _row("Median seconds / answer",
                 [f"{m['median_s']} s" if m["median_s"] is not None else "—" for m in model_results]),
        ]
        lines += [""]
    else:
        lines += ["The local model was not running for this run "
                  "(`--model MODEL ...` with Ollama adds a raw-draft comparison).", ""]

    lines += ["## Example answers", ""]
    for s in r["samples"]:
        lines += [f"> **{s['q']}**  ", f"> {s['answer']}  ", f"> *({s['checkedNumbers']} numbers checked)*", ""]
    lines += [
        "## Method and limits", "",
        "- Questions come from fixed phrasings and 20 Seattle places, so this measures the phrasings we support, "
        "not every way people talk. Misses are listed in assistant_eval.json.",
        f"- Routes: {r['router']}. The real app scores real street routes.",
        "- The four corruptions mimic common language-model mistakes. The checker matches numbers to facts by kind "
        "(minutes, percent, km, counts, clock times); it cannot tell if a real number is attached to the wrong "
        "thing (for example a real time used as advice).",
    ]
    if u["failures"]:
        lines += ["", "## Questions it misread", ""] + [f"- {f['q']} → {', '.join(f['wrong'])}" for f in u["failures"]]
    return "\n".join(lines) + "\n"


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--questions", type=int, default=100)
    p.add_argument("--seed", type=int, default=7)
    p.add_argument("--model", nargs="+", metavar="MODEL",
                   help="Ollama model name(s) to benchmark, e.g. --model granite4:micro qwen3:4b. "
                        "Each model must already be pulled (`ollama pull MODEL`). "
                        "Omit to run without an LLM (template writer only).")
    args = p.parse_args()
    model_names: list[str] = args.model or []
    if model_names:
        unavailable = []
        for name in model_names:
            llm.OLLAMA_MODEL = name
            llm._status.update(checked=0.0, ok=False)
            if not llm.available():
                unavailable.append(name)
        if unavailable:
            raise SystemExit("these models are not available in Ollama: " + ", ".join(unavailable)
                             + "\n  Run: ollama pull " + " && ollama pull ".join(unavailable))
        # Reset; _run_model will set the right name per model.
        llm._status.update(checked=0.0, ok=False)

    print(f"Running {args.questions} questions (seed {args.seed}) …", flush=True)
    r = run(args.questions, args.seed, model_names)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "assistant_eval.json").write_text(json.dumps(r, indent=1, default=str))
    report = write_report(r)
    (OUT / "ASSISTANT_EVAL.md").write_text(report)
    print(report)


if __name__ == "__main__":
    main()
