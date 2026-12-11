# Ready Check evaluation

100 land points sampled from the Seattle hazard grid (requested 100, seed 7). Run `PYTHONPATH=backend .venv/bin/python backend/eval/ready_check_eval.py` to reproduce.

| Metric | Result |
|---|---|
| Plans sampled | **100** |
| Names a safe place for the top hazard | **100%** (100 of 100) |
| Median seconds / plan (template writer) | **15.7 s** |

## Model comparison

| Metric | Template (no LLM) | `granite4:micro` |
| --- | --- | --- |
| Plans produced | 100 | 100 |
| Draft accepted on first try | 73% (73) | 80% (80) |
| Sent back for a rewrite | 7% (7) | 7% (7) |
| Fell back to fact template | 20% (20) | 13% (13) |
| Drafts rejected ≥ once | 27 | 20 |
| Names a safe place (top hazard) | 100% | 100% |
| Median seconds / plan | 15.7 s | 14.5 s |

## Sample plans

> **(47.645, -122.4015)** — top hazard: tsunami, method: `model`, checklist items: 12  
> The top risks in Seattle include a low-scoring tsunami (score 0) and flood (score 0), both posing minimal threat due to the city's elevation. For immediate preparation, ensure you have a clear path to the West Magnolia Playfield Emergency Hub, which is about 6 minutes on foot. During an event, prior

> **(47.517, -122.2545)** — top hazard: flood, method: `model`, checklist items: 12  
> The top risks in Seattle include a moderate flood hazard with a score of 33, located about 704 meters from your home and a moderate earthquake hazard with a score of 38. For flood risks, move to higher ground immediately before water levels rise, avoiding any paths through flood waters and staying c

> **(47.529, -122.3205)** — top hazard: earthquake, method: `model`, checklist items: 12  
> The top risks in Seattle include earthquakes with a score of 64 out of 100, indicating high danger, and volcanoes with a score of 54 out of 100, also indicating high danger. For earthquakes, prepare by knowing the safest areas, such as the New Holly Lucky Garden P-Patch Emergency Hub, which is about

## Method and limits

- Points are sampled at random from the Seattle hazard-exposure grid (land cells with at least one scored hazard). Water cells and cells outside the scored area are skipped.
- Household flags are all false (single person, no kids/pets/mobility/car flags) so the template and model produce a plain plan. Run with a custom household dict to test other profiles.
- "Names a safe place" means `recommendations[0]["places"]` is non-empty for the top hazard — this requires the geodata and exposure files to be built.
- Timing is wall-clock (monotonic) per `ready_check.run()` call, including the LLM round-trip when a model is running.
