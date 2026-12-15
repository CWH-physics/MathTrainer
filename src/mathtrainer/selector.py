"""Choose the next question: aim for P(success) ~= TARGET_SUCCESS, avoid recent successes, retry failures."""
from __future__ import annotations

import random
from dataclasses import dataclass
from datetime import datetime, timedelta

from . import config
from .rating import expected


@dataclass
class Candidate:
    question_id: str
    difficulty: float
    last_attempt_at: datetime | None = None
    last_score: float | None = None


def eligible(c: Candidate, now: datetime) -> bool:
    if c.last_attempt_at is None:
        return True
    age = now - c.last_attempt_at
    if c.last_score is not None and c.last_score >= 0.5:
        return age >= timedelta(days=config.RECENT_CORRECT_DAYS)
    return age >= timedelta(days=config.RETRY_AFTER_DAYS)


def choose(
    candidates: list[Candidate],
    theta: float,
    now: datetime,
    *,
    exclude: set[str] = frozenset(),
    top_n: int = 3,
    rng: random.Random | None = None,
) -> Candidate | None:
    rng = rng or random.Random()
    pool = [c for c in candidates if c.question_id not in exclude and eligible(c, now)]
    if not pool:  # everything recently done: fall back to anything not excluded
        pool = [c for c in candidates if c.question_id not in exclude]
    if not pool:
        return None
    # Due retries of failed questions take priority over fresh ones.
    retries = [c for c in pool if c.last_score is not None and c.last_score < 0.5]
    if retries and rng.random() < 0.3:
        pool = retries
    pool.sort(key=lambda c: abs(expected(theta, c.difficulty) - config.TARGET_SUCCESS))
    return rng.choice(pool[:top_n])
