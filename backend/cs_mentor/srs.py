"""Deterministic Concept-Level Spaced Repetition (SRS), Retention & Adaptive Weights.

Pure Python math — never delegated to an LLM:
  * Intervals: Day 1 -> Day 3 -> Day 7 -> Day 14 -> Day 30 (and 1.5x thereafter, max 90d)
  * Advancement rules:
      - recall_score >= 3: advance to next step
      - recall_score == 2: stay at current step
      - recall_score <= 1: reset to step 0 (Day 1)
  * Long-term Retention (0-4): computed deterministically from concept review logs.
  * Assessor Guardrails: max +/-1 score delta per turn + evidence quote grounding check.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any

from .models import ALL_DIMENSIONS

SRS_INTERVALS_DAYS: tuple[int, ...] = (1, 3, 7, 14, 30)
MAX_INTERVAL_DAYS = 90

# Subject-adaptive base multipliers per Topic Characteristic (Section 9)
_CHARACTERISTIC_WEIGHT_PROFILES: dict[str, dict[str, float]] = {
    "Conceptual": {
        "conceptual": 1.6,
        "mechanism": 1.0,
        "analytical": 1.1,
        "practical": 0.8,
        "problem_solving": 0.9,
        "retention": 1.2,
    },
    "Mathematical": {
        "conceptual": 1.1,
        "mechanism": 0.9,
        "analytical": 1.8,
        "practical": 0.7,
        "problem_solving": 1.5,
        "retention": 1.0,
    },
    "Algorithmic": {
        "conceptual": 1.0,
        "mechanism": 1.2,
        "analytical": 1.6,
        "practical": 1.0,
        "problem_solving": 1.8,
        "retention": 1.0,
    },
    "Architectural": {
        "conceptual": 1.3,
        "mechanism": 1.6,
        "analytical": 1.2,
        "practical": 1.2,
        "problem_solving": 1.3,
        "retention": 1.1,
    },
    "Mechanistic": {
        "conceptual": 1.1,
        "mechanism": 1.8,
        "analytical": 1.3,
        "practical": 1.1,
        "problem_solving": 1.3,
        "retention": 1.1,
    },
    "Programming": {
        "conceptual": 0.9,
        "mechanism": 1.1,
        "analytical": 1.1,
        "practical": 1.7,
        "problem_solving": 1.6,
        "retention": 1.0,
    },
    "Systems-oriented": {
        "conceptual": 1.1,
        "mechanism": 1.6,
        "analytical": 1.2,
        "practical": 1.5,
        "problem_solving": 1.5,
        "retention": 1.1,
    },
    "Experimental": {
        "conceptual": 1.0,
        "mechanism": 1.1,
        "analytical": 1.5,
        "practical": 1.6,
        "problem_solving": 1.3,
        "retention": 1.0,
    },
    "Design-oriented": {
        "conceptual": 1.2,
        "mechanism": 1.2,
        "analytical": 1.5,
        "practical": 1.4,
        "problem_solving": 1.7,
        "retention": 1.0,
    },
}

_CHARACTERISTIC_STRATEGIES: dict[str, list[str]] = {
    "Conceptual": ["Mental Models", "Feynman Technique", "Retrieval Practice"],
    "Mathematical": ["Step-by-step Derivation", "Worked Examples", "Socratic Dialogue"],
    "Algorithmic": ["Tracing and Simulation", "Worked Examples", "Retrieval Practice"],
    "Architectural": ["Diagrams and Data Flows", "Trade-off Analysis", "Mental Models"],
    "Mechanistic": ["Diagrams and Data Flows", "Debugging Scenarios", "Feynman Technique"],
    "Programming": ["Source-code Exploration", "Worked Examples", "Debugging Scenarios"],
    "Systems-oriented": ["Debugging Scenarios", "Diagrams and Data Flows", "Trade-off Analysis"],
    "Experimental": ["Experiments", "Trade-off Analysis", "Worked Examples"],
    "Design-oriented": ["Trade-off Analysis", "Socratic Dialogue", "Diagrams and Data Flows"],
}


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso_utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat()


def parse_iso(val: str | None) -> datetime | None:
    if not val:
        return None
    try:
        dt = datetime.fromisoformat(val.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


def compute_dimension_weights(characteristics: list[str]) -> dict[str, float]:
    """Compute subject-adaptive normalized weights across all 6 dimensions."""
    totals = {d: 0.0 for d in ALL_DIMENSIONS}
    matched = 0
    for c in characteristics:
        prof = _CHARACTERISTIC_WEIGHT_PROFILES.get(c)
        if prof:
            matched += 1
            for d in ALL_DIMENSIONS:
                totals[d] += prof[d]
    if matched == 0:
        return {d: round(1.0 / len(ALL_DIMENSIONS), 4) for d in ALL_DIMENSIONS}
    grand = sum(totals.values())
    weights = {d: round(totals[d] / grand, 4) for d in ALL_DIMENSIONS}
    # Correct rounding drift on largest weight
    drift = round(1.0 - sum(weights.values()), 4)
    if drift != 0:
        top_key = max(weights, key=weights.get)  # type: ignore[arg-type]
        weights[top_key] = round(weights[top_key] + drift, 4)
    return weights


def recommended_strategies_for(characteristics: list[str]) -> list[str]:
    """Select adaptive teaching strategies based on topic characteristics."""
    counts: dict[str, int] = {}
    for c in characteristics:
        for s in _CHARACTERISTIC_STRATEGIES.get(c, []):
            counts[s] = counts.get(s, 0) + 1
    if not counts:
        return ["Mental Models", "Feynman Technique", "Socratic Dialogue"]
    ordered = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    return [k for k, _ in ordered[:4]]


def compute_next_review(
    current_step: int,
    current_interval_days: int,
    recall_score: int,
    now: datetime | None = None,
) -> tuple[int, int, str]:
    """Deterministic concept-level SRS schedule transition.

    Returns (new_step, new_interval_days, next_review_at_iso).
    """
    now = now or utc_now()
    step = max(0, int(current_step))
    prev_interval = max(1, int(current_interval_days or 1))

    if recall_score >= 3:
        new_step = step + 1
        if new_step < len(SRS_INTERVALS_DAYS):
            new_interval = SRS_INTERVALS_DAYS[new_step]
        elif step < len(SRS_INTERVALS_DAYS):
            new_interval = SRS_INTERVALS_DAYS[-1]
        else:
            new_interval = min(MAX_INTERVAL_DAYS, max(30, int(round(prev_interval * 1.5))))
    elif recall_score == 2:
        new_step = step
        idx = min(step, len(SRS_INTERVALS_DAYS) - 1)
        new_interval = SRS_INTERVALS_DAYS[idx] if step < len(SRS_INTERVALS_DAYS) else prev_interval
    else:
        new_step = 0
        new_interval = SRS_INTERVALS_DAYS[0]

    next_dt = now + timedelta(days=new_interval)
    return new_step, new_interval, iso_utc(next_dt)


def compute_retention_score(
    review_logs: list[dict[str, Any]],
    next_review_at: str | None = None,
    interval_days: int = 1,
    now: datetime | None = None,
) -> int:
    """Deterministically compute Long-term Retention (0-4) from review history.

    Scale:
      0: No successful review yet (or last review failed <= 1)
      1: Passed at least 1 review (Day 1 tier)
      2: Passed review after >= 3-day interval or >= 2 consecutive passes
      3: Passed review after >= 7-day interval or >= 3 consecutive passes
      4: Passed review after >= 14-day interval with independent recall (score 4)
         or >= 30-day interval with score >= 3
    If severely overdue (> 2x scheduled interval), cap retention down by 1.
    """
    if not review_logs:
        return 0

    now = now or utc_now()
    # Sort chronologically oldest -> newest
    ordered = sorted(review_logs, key=lambda r: str(r.get("created_at") or ""))
    latest = ordered[-1]
    latest_score = int(latest.get("recall_score") or 0)
    if latest_score <= 1:
        return 0

    consecutive_passes = 0
    max_passed_interval = 0
    max_passed_elapsed = 0.0
    independent_long_pass = False

    for log in reversed(ordered):
        sc = int(log.get("recall_score") or 0)
        if sc >= 3:
            consecutive_passes += 1
            iv = int(log.get("interval_days") or 1)
            el = float(log.get("elapsed_days") or 0.0)
            max_passed_interval = max(max_passed_interval, iv)
            max_passed_elapsed = max(max_passed_elapsed, el)
            if (iv >= 14 or el >= 14.0) and sc >= 4:
                independent_long_pass = True
            if (iv >= 30 or el >= 30.0) and sc >= 3:
                independent_long_pass = True
        else:
            break

    if consecutive_passes == 0:
        # Latest was score == 2 (partial with assistance)
        score = 1 if len(ordered) >= 2 else 0
    elif independent_long_pass or (consecutive_passes >= 4 and max_passed_interval >= 14):
        score = 4
    elif max_passed_interval >= 7 or max_passed_elapsed >= 7.0 or consecutive_passes >= 3:
        score = 3
    elif max_passed_interval >= 3 or max_passed_elapsed >= 3.0 or consecutive_passes >= 2:
        score = 2
    else:
        score = 1

    # Gentle overdue decay if way past due date (> 2x scheduled interval)
    due_dt = parse_iso(next_review_at)
    if due_dt is not None and score > 1:
        overdue_days = (now - due_dt).total_seconds() / 86400.0
        if overdue_days > max(7.0, float(interval_days) * 2.0):
            score = max(1, score - 1)

    return max(0, min(4, score))


def _normalize_text(text: str) -> str:
    return re.sub(r"[\s`*_\"'「」『』()（）\[\],.，。、;:：；!?！？\-]+", "", text.lower())


def is_evidence_grounded(evidence_quote: str, user_message: str) -> bool:
    """Verify the Assessor's quoted evidence actually comes from the learner's message."""
    q_norm = _normalize_text(evidence_quote)
    m_norm = _normalize_text(user_message)
    if len(q_norm) < 2 or len(m_norm) < 2:
        return False
    if q_norm in m_norm:
        return True
    # Allow minor ellipses or partial span matching (check 60%+ bigram overlap)
    if len(q_norm) >= 6:
        bigrams = [q_norm[i : i + 2] for i in range(len(q_norm) - 1)]
        hits = sum(1 for bg in bigrams if bg in m_norm)
        if hits / len(bigrams) >= 0.65:
            return True
    return False


def clamp_dimension_delta(
    old_score: int,
    proposed_score: int,
    evidence_quote: str,
    user_message: str,
) -> tuple[int, bool, bool]:
    """Enforce max +/-1 delta per turn AND grounded evidence quote.

    Returns (final_score, was_clamped, evidence_valid).
    """
    valid = is_evidence_grounded(evidence_quote, user_message)
    if not valid:
        return old_score, False, False

    proposed = max(0, min(4, int(proposed_score)))
    delta = proposed - old_score
    if delta > 1:
        return old_score + 1, True, True
    if delta < -1:
        return old_score - 1, True, True
    return proposed, False, True
