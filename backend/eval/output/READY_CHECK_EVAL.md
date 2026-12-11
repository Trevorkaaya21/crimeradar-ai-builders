# Ready Check evaluation

100 land points sampled from the Seattle hazard grid (requested 100, seed 7). Run `PYTHONPATH=backend .venv/bin/python backend/eval/ready_check_eval.py` to reproduce.

| Metric | Result |
|---|---|
| Plans sampled | **100** |
| Names a safe place for the top hazard | **100%** (100 of 100) |
| Median seconds / plan (template writer) | **0.0 s** |

The local model was not running for this run (`--model MODEL ...` with Ollama adds a raw-draft comparison).

## Sample plans

> **(47.645, -122.4015)** — top hazard: tsunami, method: `template`, checklist items: 12  
> This location has Tsunami at low exposure (score 0 out of 100) and Flood at low exposure (score 0 out of 100). Before an event: keep a 72-hour emergency kit with water, food and first aid supplies. If you feel a strong earthquake near the coast or get a tsunami warning, go on foot to high ground or 

> **(47.517, -122.2545)** — top hazard: flood, method: `template`, checklist items: 12  
> This location has Flood at moderate exposure (score 33 out of 100) and Earthquake at moderate exposure (score 38 out of 100). Before an event: keep a 72-hour emergency kit with water, food and first aid supplies. Move to higher ground before water rises. Never walk or drive through flood water. In h

> **(47.529, -122.3205)** — top hazard: earthquake, method: `template`, checklist items: 12  
> This location has Earthquake at high exposure (score 64 out of 100) and Volcano at high exposure (score 54 out of 100). Before an event: keep a 72-hour emergency kit with water, food and first aid supplies. Drop, cover and hold on during shaking. Afterwards go to open ground away from buildings, pow

## Method and limits

- Points are sampled at random from the Seattle hazard-exposure grid (land cells with at least one scored hazard). Water cells and cells outside the scored area are skipped.
- Household flags are all false (single person, no kids/pets/mobility/car flags) so the template and model produce a plain plan. Run with a custom household dict to test other profiles.
- "Names a safe place" means `recommendations[0]["places"]` is non-empty for the top hazard — this requires the geodata and exposure files to be built.
- Timing is wall-clock (monotonic) per `ready_check.run()` call, including the LLM round-trip when a model is running.
