# Trip assistant evaluation

30 generated questions (3 best_time, 21 route, 5 area, 1 parking), real crime data as of 2026-12-08, seed 7. Run `PYTHONPATH=backend .venv/bin/python backend/eval/assistant_eval.py` to reproduce.

| Question | Result |
|---|---|
| Does it understand the question (intent, start, destination, mode, time)? | **100.0%** (30 of 30) |
| Do follow-ups change only what they mention? | **100.0%** (84 of 84) |
| Do correct answers pass the number checker? | **100.0%** (30 of 30; false alarms 0.0%) |
| Does the checker catch wrong answers? | **98.3%** (118 of 120) |

Wrong answers by kind:

| Kind of mistake | Caught |
|---|---|
| changed number | 93.3% (28 of 30) |
| invented percentage | 100.0% (30 of 30) |
| wrong time | 100.0% (30 of 30) |
| stigma or overclaim | 100.0% (30 of 30) |

## Model comparison

| Metric | `granite4:micro` | `qwen3:4b` |
| --- | --- | --- |
| Questions answered by model | 30 | 30 |
| Draft accepted on first try | 93% (28) | 100% (30) |
| Sent back for a rewrite | 7% (2) | 0% (0) |
| Fell back to fact template | 0% (0) | 0% (0) |
| Drafts rejected ≥ once | 2 | 0 |
| Median seconds / answer | 7.1 s | 8.2 s |

## Example answers

> **When should I leave for Kerry Park from Pioneer Square?**  
> Take R1: about 44 min of walking, arriving around 5:44 pm. The fastest route also has the lowest crime exposure, so there is no reason to detour. In the last 12 months, 9 reports of crimes against people on foot were made along it at this kind of time, mostly aggravated assault. Leaving at 7:30 pm would cut exposure on this route by 32%. The city hides the location of 42% of these reports to protect victims, so they are not on the map.  
> *(7 numbers checked)*

> **from Museum of Pop Culture to Green Lake Park at 9pm on foot**  
> Take R1: about 83 min of walking, arriving around 10:22 pm. The fastest route is recommended. Other routes within your time limit are only 3% lower in crime exposure, below the 15% needed to be worth a detour. In the last 12 months, 0 reports of crimes against people on foot were made along it at this kind of time. The city hides the location of 42% of these reports to protect victims, so they are not on the map.  
> *(7 numbers checked)*

> **What's the safest way to walk from Space Needle to Capitol Hill Station at 8am?**  
> Take R2: about 27 min of walking, arriving around 8:27 am. This walking route takes about the same time as the fastest option (27 min) and has 47% lower crime exposure. In the last 12 months, 1 report of crimes against people on foot was made along it at this kind of time, mostly robbery. The city hides the location of 42% of these reports to protect victims, so they are not on the map.  
> *(7 numbers checked)*

> **Is it safe to walk from Seattle Central Library to Capitol Hill Station at 8am?**  
> Take R1: about 21 min of walking, arriving around 8:20 am. The fastest route also has the lowest crime exposure, so there is no reason to detour. In the last 12 months, 0 reports of crimes against people on foot were made along it at this kind of time. The city hides the location of 42% of these reports to protect victims, so they are not on the map.  
> *(5 numbers checked)*

## Method and limits

- Questions come from fixed phrasings and 20 Seattle places, so this measures the phrasings we support, not every way people talk. Misses are listed in assistant_eval.json.
- Routes: offline stand-in (straight lines at walking/biking speed); facts and checker are the real ones. The real app scores real street routes.
- The four corruptions mimic common language-model mistakes. The checker matches numbers to facts by kind (minutes, percent, km, counts, clock times); it cannot tell if a real number is attached to the wrong thing (for example a real time used as advice).
