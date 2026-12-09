"""The number checker: every number in an answer must come from the scoring API's facts.

A language model can write a friendly answer, but it can also invent "12 minutes" or "40% safer".
Before an answer is shown, `check()` pulls out every number, percent, distance and clock time and looks
for it among the facts the scoring API produced for this question. It also blocks wording that
stigmatizes places ("dangerous neighborhood", "bad area") or overclaims ("40% safer", "completely
safe"): the app talks about reports along a route at a time, not about safety guarantees or the people
who live somewhere.

It also checks **route comparisons**: claims like "R1 is safer than R2" or "R2 has the fewest
reports" must agree with the route facts (report counts, crime-exposure scores, travel minutes,
distance). A wrong direction ("R1 is safer than R2" when R1 has more reports than R2) fails the
same way an unsupported number does.

If anything fails, the assistant asks the model to rewrite once with the problems listed, and if it
still fails, it shows the template answer (built only from facts) instead.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

# kind -> how close a quoted number must be to a fact to count as the same number
TOLERANCE = {"minutes": 0.0, "percent": 1.0, "km": 0.05, "meters": 25.0, "count": 0.0, "score": 0.0,
             "time": 0.0, "number": 0.0}
UNIT_KIND = [
    (r"%|percent|per cent", "percent"),
    (r"min(?:ute)?s?\b", "minutes"),
    (r"km\b|kilomet(?:er|re)s?", "km"),
    (r"m\b|met(?:er|re)s?\b", "meters"),
    (r"(?:reports?|incidents?|crimes?|robber(?:y|ies)|assaults?|thefts?|spots?|lots?|routes?|places?|blocks?)\b",
     "count"),
    (r"(?:/|out of )\s?100\b|points?\b", "score"),
]
SMALL_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
               "nine": 9, "ten": 10, "twelve": 12, "fifteen": 15, "twenty": 20, "thirty": 30}
STIGMA = re.compile(
    r"\b(dangerous|bad|sketchy|shady|rough|unsafe|scary|ghetto|seedy|crime[- ]ridden|no[- ]go)\s+"
    r"(neighbou?rhoods?|areas?|parts? of town|places?|streets?|blocks?|people|residents?|community)\b"
    r"|\b(avoid|stay away from)\s+(that|this|the)\s+(neighbou?rhood|area|part of town)\b", re.I)
# Claims the data can't support: crime reports measure exposure, not safety.
OVERCLAIM = re.compile(
    r"\b\d+\s?%\s+(safer|less dangerous|more dangerous|riskier)\b"
    r"|\b(completely|totally|perfectly|100%|guaranteed|definitely)\s+safe\b|\bno risk\b|\bguarantee[sd]?\b", re.I)
TIME_RE = re.compile(r"\b(\d{1,2})(?::(\d{2}))?\s*(am|pm|a\.m\.|p\.m\.)", re.I)
# "16 fewer reports" is a count too: allow a comparison word between the number and its unit.
NUM_RE = re.compile(r"(?<![\w.])(\d+(?:[.,]\d+)?)(?![\w.]*\d)\s*(?:(?:more|fewer|less|extra|additional|longer|"
                    r"shorter|lower|higher)\s+)?(" + "|".join(p for p, _ in UNIT_KIND) + r")?", re.I)
ROUTE_ID = re.compile(r"\b([RP]\d)\b")


# Fields stored per route for the comparison checker.  Any field may be None when not available.
RouteStats = dict  # {"reports": int|None, "minutes": float|None, "distanceKm": float|None, "score": int|None}


@dataclass
class Facts:
    """Numbers the answer may use, by kind, plus route ids and any extra text the answer may quote."""
    values: dict[str, set[float]] = field(default_factory=dict)
    route_ids: set[str] = field(default_factory=set)
    times: set[int] = field(default_factory=set)       # minutes after midnight
    route_stats: dict[str, RouteStats] = field(default_factory=dict)  # route id → per-route facts

    def add(self, kind: str, value) -> None:
        if value is None:
            return
        if kind == "time":
            self.times.add(int(value))
            return
        self.values.setdefault(kind, set()).add(float(value))

    def add_text(self, text: str) -> None:
        """Numbers inside a sentence the API wrote (explanation, data notes) are facts too."""
        for m in TIME_RE.finditer(text):
            self.add("time", _clock(m))
        for raw, unit in NUM_RE.findall(text):
            self.add(_kind(unit), _num(raw))

    def allows(self, kind: str, value: float) -> bool:
        kinds = [kind] if kind != "number" else list(self.values)
        for k in kinds:
            tol = TOLERANCE.get(k, 0.0)
            if any(abs(value - v) <= tol + 1e-9 for v in self.values.get(k, ())):
                return True
        # an unlabelled number may be any fact; a "count" may also be a plain number fact
        return kind == "count" and any(abs(value - v) < 1e-9 for v in self.values.get("number", ()))


# ---------------------------------------------------------------------------
# Comparison-check patterns
# ---------------------------------------------------------------------------
# Each entry maps a direction word to (better_field, lower_is_better).
#   better_field   – the route_stats key to compare
#   lower_is_better – True  → smaller value wins ("fewer reports", "faster", "shorter")
#                     False → larger  value wins ("higher score")
_CMP_FIELDS: dict[str, tuple[str, bool]] = {
    # safety / exposure
    "safer":               ("reports",    True),
    "less safe":           ("reports",    False),   # less safe → more reports
    "more dangerous":      ("reports",    False),
    "less dangerous":      ("reports",    True),
    "lower exposure":      ("reports",    True),
    "higher exposure":     ("reports",    False),
    "lower crime exposure":("reports",    True),
    "higher crime exposure":("reports",   False),
    "fewer reports":       ("reports",    True),
    "more reports":        ("reports",    False),
    "higher score":        ("score",      False),
    "lower score":         ("score",      True),
    # speed
    "faster":              ("minutes",    True),
    "slower":              ("minutes",    False),
    "quicker":             ("minutes",    True),
    # distance
    "shorter":             ("distanceKm", True),
    "longer":              ("distanceKm", False),
}

# "R1 is WORD than R2"  or  "R1 has WORD than R2"  (the direction word may be multi-word)
_CMP_THAN_RE = re.compile(
    r"\b([RP]\d)\b"                                        # subject route
    r"(?:[^.!?]*?\b(?:is|has|be|are|was|were)\b[^.!?]*?)" # copula / verb (loose)
    r"\b(" + "|".join(re.escape(k) for k in sorted(_CMP_FIELDS, key=len, reverse=True)) + r")\b"
    r"(?:[^.!?]*?)\bthan\b[^.!?]*?\b([RP]\d)\b",          # "than" + object route
    re.I,
)

# "not as safe/fast/short as R2"  following a route mention
_NOT_AS_RE = re.compile(
    r"\b([RP]\d)\b"
    r"[^.!?]*?\bnot\s+as\s+(safe|fast|short|quick)\s+as\b"
    r"[^.!?]*?\b([RP]\d)\b",
    re.I,
)
# reverse mapping: "not as WORD" → equivalent positive comparison with flipped direction
_NOT_AS_MAP = {"safe": "safer", "fast": "faster", "short": "shorter", "quick": "quicker"}

# "RX has the fewest/most/least reports"  or  "RX is the fastest/slowest/shortest/longest [route]"
# The unit word is optional after speed/distance superlatives.
_SUPERLATIVE_RE = re.compile(
    r"\b([RP]\d)\b[^.!?]*?"
    r"\b(fewest|most|least|highest|lowest|fastest|slowest|shortest|longest)"
    r"(?:\s+(reports?|minutes?|min\b|seconds?|distance|km\b|score))?"
    r"(?:\s+routes?)?\b",
    re.I,
)
_SUPERLATIVE_KIND: dict[str, tuple[str, bool]] = {
    # (superlative, unit_hint): (field, is_minimum)
    "fewest":   ("reports",    True),
    "least":    ("reports",    True),
    "most":     ("reports",    False),
    "lowest":   ("score",      True),    # "lowest score" = worst safety
    "highest":  ("score",      False),
    "fastest":  ("minutes",    True),
    "slowest":  ("minutes",    False),
    "shortest": ("distanceKm", True),
    "longest":  ("distanceKm", False),
}
# Which superlative applies to which unit words:
_SUPERLATIVE_UNIT_FIELD: dict[str, str] = {
    "reports": "reports", "incidents": "reports",
    "minutes": "minutes", "min": "minutes", "seconds": "minutes",
    "distance": "distanceKm", "km": "distanceKm",
    "score": "score",
}


def _cmp_direction_wrong(subj: str, obj: str, field: str, lower_is_better: bool,
                          stats: dict[str, RouteStats]) -> bool:
    """Return True if the stated comparison direction contradicts the facts."""
    sv = stats.get(subj, {}).get(field)
    ov = stats.get(obj, {}).get(field)
    if sv is None or ov is None:
        return False   # missing data: don't flag
    if sv == ov:
        return False   # equal: either direction is defensible
    # "subj is WORD than obj" → subj should be better than obj
    # lower_is_better=True  → better = smaller value → sv < ov must hold
    # lower_is_better=False → better = larger  value → sv > ov must hold
    is_correct = sv < ov if lower_is_better else sv > ov
    return not is_correct


def _check_comparisons(answer: str, stats: dict[str, RouteStats]) -> list[str]:
    """Return a list of wrong-comparison snippets (empty list = no errors)."""
    if not stats:
        return []
    wrong: list[str] = []

    # --- "X is safer/faster/shorter than Y" ---
    for m in _CMP_THAN_RE.finditer(answer):
        subj, direction, obj = m.group(1), m.group(2).lower(), m.group(3)
        field, lower_is_better = _CMP_FIELDS[direction]
        if _cmp_direction_wrong(subj, obj, field, lower_is_better, stats):
            wrong.append(m.group(0).strip())

    # --- "X … not as safe/fast/short as Y" ---
    for m in _NOT_AS_RE.finditer(answer):
        subj, adj, obj = m.group(1), m.group(2).lower(), m.group(3)
        pos_key = _NOT_AS_MAP.get(adj)
        if pos_key is None:
            continue
        field, lower_is_better = _CMP_FIELDS[pos_key]
        # "not as safe as Y" = "less safe than Y" = Y is safer → flip the direction
        if _cmp_direction_wrong(subj, obj, field, not lower_is_better, stats):
            wrong.append(m.group(0).strip())

    # --- "X has the fewest/most/fastest/shortest ..." ---
    for m in _SUPERLATIVE_RE.finditer(answer):
        subj, superl = m.group(1), m.group(2).lower()
        unit_word = (m.group(3) or "").lower()
        entry = _SUPERLATIVE_KIND.get(superl)
        if entry is None:
            continue
        field, is_minimum = entry
        # Let the unit word override the field when it's unambiguous
        unit_field = _SUPERLATIVE_UNIT_FIELD.get(unit_word)
        if unit_field:
            field = unit_field
        # Check that subj is actually the min/max across all known routes
        all_vals = [(rid, s.get(field)) for rid, s in stats.items() if s.get(field) is not None]
        if len(all_vals) < 2:
            continue   # can't evaluate without at least two data points
        best_rid = min(all_vals, key=lambda x: x[1])[0] if is_minimum else max(all_vals, key=lambda x: x[1])[0]
        if subj != best_rid:
            wrong.append(m.group(0).strip())

    return wrong


@dataclass
class CheckResult:
    passed: bool
    checked: int
    unsupported: list[str]
    stigma: list[str]

    def feedback(self) -> str:
        parts = []
        if self.unsupported:
            parts.append("These numbers are not in FACTS: " + ", ".join(self.unsupported))
        if self.stigma:
            parts.append("Do not use these words (say 'lower crime exposure' or 'fewer reports' instead, and never "
                         "describe places or people as dangerous): " + ", ".join(self.stigma))
        return ". ".join(parts)

    def to_dict(self) -> dict:
        return {"passed": self.passed, "checkedNumbers": self.checked, "unsupported": self.unsupported,
                "flaggedWording": self.stigma}


def _num(raw: str) -> float:
    return float(raw.replace(",", ""))


def _kind(unit: str | None) -> str:
    if not unit:
        return "number"
    for pattern, kind in UNIT_KIND:
        if re.fullmatch(pattern, unit.strip(), re.I):
            return kind
    return "number"


def _clock(m: re.Match) -> int:
    hour, minute = int(m.group(1)) % 12, int(m.group(2) or 0)
    if m.group(3).lower().startswith("p"):
        hour += 12
    return hour * 60 + minute


def check(answer: str, facts: Facts, question: str = "") -> CheckResult:
    unsupported: list[str] = []
    checked = 0
    text = answer
    for m in list(TIME_RE.finditer(text)):
        checked += 1
        if _clock(m) not in facts.times:
            unsupported.append(m.group(0))
    text = TIME_RE.sub(" ", text)
    for m in ROUTE_ID.finditer(text):
        if m.group(1) not in facts.route_ids:
            unsupported.append(m.group(0))
    text = ROUTE_ID.sub(" ", text)
    question_numbers = {_num(n) for n, _ in NUM_RE.findall(TIME_RE.sub(" ", question))}
    for m in NUM_RE.finditer(text):
        raw, unit = m.group(1), m.group(2)
        value, kind = _num(raw), _kind(unit)
        checked += 1
        if facts.allows(kind, value) or (kind == "number" and value in question_numbers):
            continue
        unsupported.append(m.group(0).strip())
    for word, value in SMALL_WORDS.items():
        for m in re.finditer(rf"\b{word}\s+(minutes?|min|percent|reports?|incidents?|blocks?)\b", answer, re.I):
            checked += 1
            if not facts.allows(_kind(m.group(1)), value):
                unsupported.append(m.group(0))
    stigma = [m.group(0) for m in STIGMA.finditer(answer)] + [m.group(0) for m in OVERCLAIM.finditer(answer)]
    unsupported += _check_comparisons(answer, facts.route_stats)
    return CheckResult(not unsupported and not stigma, checked, unsupported, stigma)
