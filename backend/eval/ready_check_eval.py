"""Evaluate the Ready Check feature: does the LLM-written plan pass the number checker,
and does the plan name a safe place for the top hazard?

    PYTHONPATH=backend .venv/bin/python backend/eval/ready_check_eval.py [--points 100] [--seed 7]
                                                                         [--model MODEL [MODEL ...]]

Samples random land points inside the Seattle hazard grid, runs ``ready_check.run()`` on each,
and reports:

- Plans accepted on the first LLM draft.
- Plans sent back for a rewrite.
- Plans that fell back to the template (model unavailable or draft never passed).
- Median seconds per plan.
- Share of plans that name a safe place for the top hazard (``recommendations[0]["places"]``
  is non-empty).

With ``--model MODEL ...`` (requires Ollama running) the report shows a side-by-side comparison
table in the same format as ASSISTANT_EVAL.md.

Writes ``backend/eval/output/ready_check_eval.json`` and ``READY_CHECK_EVAL.md``.
"""

from __future__ import annotations

import argparse
import json
import random
import statistics
import sys
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "backend"))

from app import hazard_exposure as hx         # noqa: E402
from app.assistant import llm                 # noqa: E402
from app import ready_check                   # noqa: E402
from app.scoring.riskmodel import GRID        # noqa: E402

OUT = REPO / "backend" / "eval" / "output"

# Default household for every sample point (most representative: single person, no flags).
_HOUSEHOLD: dict = {}

# How many candidate grid positions to try before giving up on reaching --points land points.
_MAX_TRIES = 20_000


def _sample_land_points(n: int, rnd: random.Random) -> list[tuple[float, float]]:
    """Return up to n (lat, lng) pairs that fall on land cells with exposure data."""
    pts: list[tuple[float, float]] = []
    tries = 0
    while len(pts) < n and tries < _MAX_TRIES:
        tries += 1
        row = rnd.randrange(GRID.rows)
        col = rnd.randrange(GRID.cols)
        # cell id uses riskmodel convention: row * 100 + col
        cell = row * 100 + col
        lat, lng = GRID.center(cell)
        if hx.cell_for(lat, lng) is None:
            continue
        if not hx.at_cell(cell):
            continue
        pts.append((lat, lng))
    return pts


def _run_model(model_name: str, points: list[tuple[float, float]]) -> dict:
    """Run the LLM eval for one Ollama model name. Returns per-model stats."""
    orig = llm.OLLAMA_MODEL
    llm.OLLAMA_MODEL = model_name
    llm._status.update(checked=0.0, ok=False)

    stats: Counter = Counter()
    timings: list[float] = []
    try:
        for lat, lng in points:
            t0 = time.monotonic()
            result = ready_check.run(lat, lng, _HOUSEHOLD)
            elapsed = time.monotonic() - t0
            timings.append(elapsed)
            stats["plans"] += 1
            method = result.get("method", "template")
            attempts = result.get("attempts", 0)
            if method == "model":
                if attempts == 1:
                    stats["first_try"] += 1
                else:
                    stats["rewritten"] += 1
            else:
                stats["fallback"] += 1
            if result.get("rejectedDraft") or attempts > 1:
                stats["drafts_rejected"] += 1
            recs = result.get("recommendations") or []
            if recs and recs[0].get("places"):
                stats["names_safe_place"] += 1
    finally:
        llm.OLLAMA_MODEL = orig
        llm._status.update(checked=0.0, ok=False)

    median_s = round(statistics.median(timings), 1) if timings else None
    return {
        "model": model_name,
        "plans": stats["plans"],
        "first_try": stats["first_try"],
        "rewritten": stats["rewritten"],
        "fallback": stats["fallback"],
        "drafts_rejected": stats["drafts_rejected"],
        "names_safe_place": stats["names_safe_place"],
        "median_s": median_s,
    }


def run(n: int, seed: int, model_names: list[str]) -> dict:
    rnd = random.Random(seed)

    # Check whether the exposure grid is built.
    grid_built = hx.available()

    if not grid_built:
        # Graceful degradation: report without sampling.
        return {
            "generatedAt": datetime.now().isoformat(timespec="seconds"),
            "seed": seed,
            "points": 0,
            "sampledPoints": 0,
            "gridBuilt": False,
            "note": "exposure grid not built — run build_outlook_grid.py first",
            "template": None,
            "models": None,
        }

    points = _sample_land_points(n, rnd)
    sampled = len(points)

    # --- template (no LLM) run ---
    template_stats: Counter = Counter()
    timings: list[float] = []
    samples: list[dict] = []
    for lat, lng in points:
        t0 = time.monotonic()
        result = ready_check.run(lat, lng, _HOUSEHOLD)
        elapsed = time.monotonic() - t0
        timings.append(elapsed)
        template_stats["plans"] += 1
        method = result.get("method", "template")
        attempts = result.get("attempts", 0)
        if method == "model":
            if attempts == 1:
                template_stats["first_try"] += 1
            else:
                template_stats["rewritten"] += 1
        else:
            template_stats["fallback"] += 1
        if result.get("rejectedDraft") or attempts > 1:
            template_stats["drafts_rejected"] += 1
        recs = result.get("recommendations") or []
        if recs and recs[0].get("places"):
            template_stats["names_safe_place"] += 1
        if len(samples) < 3:
            top_hazard = recs[0]["hazard"] if recs else None
            samples.append({
                "lat": round(lat, 5),
                "lng": round(lng, 5),
                "topHazard": top_hazard,
                "method": method,
                "plan": result.get("plan", "")[:300],
                "checklistItems": len(result.get("checklist") or []),
            })

    median_s = round(statistics.median(timings), 1) if timings else None
    template_result = {
        "plans": template_stats["plans"],
        "first_try": template_stats["first_try"],
        "rewritten": template_stats["rewritten"],
        "fallback": template_stats["fallback"],
        "drafts_rejected": template_stats["drafts_rejected"],
        "names_safe_place": template_stats["names_safe_place"],
        "median_s": median_s,
    }

    # --- per-model LLM eval ---
    model_results: list[dict] = []
    for name in model_names:
        print(f"  running model {name!r} …", flush=True)
        model_results.append(_run_model(name, points))

    return {
        "generatedAt": datetime.now().isoformat(timespec="seconds"),
        "seed": seed,
        "points": n,
        "sampledPoints": sampled,
        "gridBuilt": True,
        "template": template_result,
        "models": model_results if model_results else None,
        "samples": samples,
    }


def _pct(num: int, denom: int) -> str:
    if denom == 0:
        return "—"
    return f"{round(100 * num / denom)}%"


def write_report(r: dict) -> str:
    lines = [
        "# Ready Check evaluation", "",
        f"{r['sampledPoints']} land points sampled from the Seattle hazard grid "
        f"(requested {r['points']}, seed {r['seed']}). Run "
        f"`PYTHONPATH=backend .venv/bin/python backend/eval/ready_check_eval.py` to reproduce.", "",
    ]

    if not r.get("gridBuilt"):
        lines += [
            f"> **{r.get('note', 'exposure grid not built')}**", "",
            "Re-run after `python backend/scripts/build_outlook_grid.py`.", "",
        ]
        return "\n".join(lines) + "\n"

    t = r["template"]
    plans = t["plans"]
    lines += [
        "| Metric | Result |", "|---|---|",
        f"| Plans sampled | **{plans}** |",
        f"| Names a safe place for the top hazard | "
        f"**{_pct(t['names_safe_place'], plans)}** ({t['names_safe_place']} of {plans}) |",
        f"| Median seconds / plan (template writer) | **{t['median_s']} s** |",
        "",
    ]

    model_results: list[dict] = r.get("models") or []
    if model_results:
        lines += ["## Model comparison", ""]
        header_cols = ["Metric", "Template (no LLM)"] + [f"`{m['model']}`" for m in model_results]
        sep_cols = ["---"] * len(header_cols)
        lines += ["| " + " | ".join(header_cols) + " |",
                  "| " + " | ".join(sep_cols) + " |"]

        def _row(label: str, values: list[str]) -> str:
            return "| " + " | ".join([label] + values) + " |"

        def _mval(m: dict, key: str) -> str:
            return str(m[key])

        t_first = _pct(t["first_try"], plans)
        t_rew   = _pct(t["rewritten"], plans)
        t_fall  = _pct(t["fallback"], plans)

        lines += [
            _row("Plans produced",
                 [str(plans)] + [str(m["plans"]) for m in model_results]),
            _row("Draft accepted on first try",
                 [f"{t_first} ({t['first_try']})"] +
                 [f"{_pct(m['first_try'], m['plans'])} ({m['first_try']})" for m in model_results]),
            _row("Sent back for a rewrite",
                 [f"{t_rew} ({t['rewritten']})"] +
                 [f"{_pct(m['rewritten'], m['plans'])} ({m['rewritten']})" for m in model_results]),
            _row("Fell back to fact template",
                 [f"{t_fall} ({t['fallback']})"] +
                 [f"{_pct(m['fallback'], m['plans'])} ({m['fallback']})" for m in model_results]),
            _row("Drafts rejected ≥ once",
                 [str(t["drafts_rejected"])] + [str(m["drafts_rejected"]) for m in model_results]),
            _row("Names a safe place (top hazard)",
                 [_pct(t["names_safe_place"], plans)] +
                 [_pct(m["names_safe_place"], m["plans"]) for m in model_results]),
            _row("Median seconds / plan",
                 [f"{t['median_s']} s"] +
                 [f"{m['median_s']} s" if m["median_s"] is not None else "—" for m in model_results]),
        ]
        lines += [""]
    else:
        lines += [
            "The local model was not running for this run "
            "(`--model MODEL ...` with Ollama adds a raw-draft comparison).", "",
        ]

    if r.get("samples"):
        lines += ["## Sample plans", ""]
        for s in r["samples"]:
            lines += [
                f"> **({s['lat']}, {s['lng']})** — top hazard: {s['topHazard'] or '—'}, "
                f"method: `{s['method']}`, checklist items: {s['checklistItems']}  ",
                f"> {s['plan'].replace(chr(10), ' ')}",
                "",
            ]

    lines += [
        "## Method and limits", "",
        "- Points are sampled at random from the Seattle hazard-exposure grid (land cells with "
        "at least one scored hazard). Water cells and cells outside the scored area are skipped.",
        "- Household flags are all false (single person, no kids/pets/mobility/car flags) so the "
        "template and model produce a plain plan. Run with a custom household dict to test other "
        "profiles.",
        "- \"Names a safe place\" means `recommendations[0][\"places\"]` is non-empty for the "
        "top hazard — this requires the geodata and exposure files to be built.",
        "- Timing is wall-clock (monotonic) per `ready_check.run()` call, including the LLM "
        "round-trip when a model is running.",
    ]
    return "\n".join(lines) + "\n"


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--points", type=int, default=100)
    p.add_argument("--seed", type=int, default=7)
    p.add_argument("--model", nargs="+", metavar="MODEL",
                   help="Ollama model name(s) to benchmark, e.g. --model granite4:micro. "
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
        llm._status.update(checked=0.0, ok=False)

    print(f"Running {args.points} points (seed {args.seed}) …", flush=True)
    r = run(args.points, args.seed, model_names)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "ready_check_eval.json").write_text(json.dumps(r, indent=1, default=str))
    report = write_report(r)
    (OUT / "READY_CHECK_EVAL.md").write_text(report)
    print(report)


if __name__ == "__main__":
    main()
