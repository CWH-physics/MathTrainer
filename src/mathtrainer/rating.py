"""Elo/Rasch-style ability model with graded outcomes.

theta_topic = theta_global + offset_topic
E = P(success) = 1 / (1 + 10^((d - theta_topic) / 400))
s = outcome score in [0, 1] (grade x hint penalty, nudged by self-rated difficulty)
offset_topic += K_t (s - E);  theta_global += K_g (s - E);  d -= K_item (s - E)
K = K0 / (1 + N / half_life), floored at K0 * K_FLOOR, where N counts previous updates.
"""
from __future__ import annotations

from dataclasses import dataclass

from . import config


def expected(theta: float, d: float) -> float:
    return 1.0 / (1.0 + 10 ** ((d - theta) / 400.0))


def k_factor(k0: float, n: int) -> float:
    return max(k0 / (1.0 + n / config.K_HALF_LIFE), k0 * config.K_FLOOR)


def outcome_score(grade_score: float, hints_used: int, self_difficulty: int | None = None) -> float:
    """self_difficulty: 1 (very easy) .. 5 (very hard); 3 is neutral."""
    s = grade_score * config.HINT_FACTOR ** hints_used
    if self_difficulty is not None:
        s += (3 - self_difficulty) / 2 * config.SELF_RATING_NUDGE
    return min(1.0, max(0.0, s))


def difficulty_to_rating(level: int) -> float:
    return config.DIFFICULTY_TO_RATING[min(5, max(1, int(level)))]


@dataclass
class State:
    theta_global: float
    n_global: int
    offset_topic: float
    n_topic: int
    item: float
    n_item: int

    @property
    def theta_topic(self) -> float:
        return self.theta_global + self.offset_topic


@dataclass
class Update:
    expected: float
    score: float
    before: State
    after: State


def update(st: State, score: float) -> Update:
    e = expected(st.theta_topic, st.item)
    delta = score - e
    after = State(
        theta_global=st.theta_global + k_factor(config.K_GLOBAL0, st.n_global) * delta,
        n_global=st.n_global + 1,
        offset_topic=st.offset_topic + k_factor(config.K_TOPIC0, st.n_topic) * delta,
        n_topic=st.n_topic + 1,
        item=st.item - k_factor(config.K_ITEM0, st.n_item) * delta,
        n_item=st.n_item + 1,
    )
    return Update(expected=e, score=score, before=st, after=after)
