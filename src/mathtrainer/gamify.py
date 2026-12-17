"""XP, levels, ranks, streaks and badges. Everything is derived from the attempt history, so there is no
extra state to store or to get out of step with it."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Callable

from .db import Attempt

DAILY_GOAL = 3
PASS_MARK = 0.6          # examiner's mark that keeps a run going (minor gaps or better)
DONE = ("rated", "reviewed")

RANKS = [  # (minimum rating, symbol, name)
    (0, "∅", "Empty Set"), (1100, "+", "Adder"), (1200, "√", "Root Finder"), (1300, "∂", "Differentiator"),
    (1400, "∫", "Integrator"), (1500, "∇", "Field Agent"), (1600, "Σ", "Summoner"), (1700, "ℵ", "Transfinite"),
    (1850, "∞", "Limitless"),
]


def rank(rating: float) -> dict:
    i = max(k for k, r in enumerate(RANKS) if round(rating) >= r[0])
    nxt = RANKS[i + 1] if i + 1 < len(RANKS) else None
    return {"index": i, "symbol": RANKS[i][1], "name": RANKS[i][2],
            "next": nxt and {"at": nxt[0], "symbol": nxt[1], "name": nxt[2]}}


def xp_for(difficulty: int, score: float) -> int:
    """5 XP for finishing, plus up to 10 per difficulty level for doing it well."""
    return 5 + round(10 * difficulty * score)


def level(xp: int) -> dict:
    """Level n starts at 50 n (n - 1) XP: 0, 100, 300, 600, 1000, ..."""
    n = 1
    while xp >= 50 * n * (n + 1):
        n += 1
    start, end = 50 * n * (n - 1), 50 * n * (n + 1)
    return {"level": n, "into": xp - start, "span": end - start, "pct": round(100 * (xp - start) / (end - start))}


def _day(a: Attempt) -> date:
    return a.rated_at.astimezone().date()


def day_streak(days: set[date], today: date) -> int:
    """Consecutive days practised, ending today (or yesterday, so a streak isn't lost until the day is over)."""
    d = today if today in days else today - timedelta(days=1)
    n = 0
    while d in days:
        n, d = n + 1, d - timedelta(days=1)
    return n


def _longest_day_streak(days: set[date]) -> int:
    return max((day_streak(days, d) for d in days), default=0)


def _longest_run(attempts: list[Attempt]) -> int:
    best = run = 0
    for a in attempts:
        run = run + 1 if (a.grade_score or 0) >= PASS_MARK else 0
        best = max(best, run)
    return best


@dataclass(frozen=True)
class Badge:
    key: str
    symbol: str
    name: str
    description: str
    earned: Callable[[list[Attempt]], bool]


def _comeback(done: list[Attempt]) -> bool:
    failed: set[str] = set()
    for a in done:
        if (a.grade_score or 0) < PASS_MARK:
            failed.add(a.question_id)
        elif a.question_id in failed:
            return True
    return False


BADGES = [
    Badge("first", "1", "Base Case", "Finish your first question", lambda d: len(d) >= 1),
    Badge("ten", "10", "Inductive Step", "Finish 10 questions", lambda d: len(d) >= 10),
    Badge("fifty", "50", "By Induction", "Finish 50 questions", lambda d: len(d) >= 50),
    Badge("perfect", "∎", "QED", "Get a Correct with no hints",
          lambda d: any(a.verdict == "correct" and not a.jget("hints") for a in d)),
    Badge("run3", "⇒", "Implication", "Pass 3 in a row", lambda d: _longest_run(d) >= 3),
    Badge("run7", "⇔", "If and Only If", "Pass 7 in a row", lambda d: _longest_run(d) >= 7),
    Badge("upset", "≫", "Upset", "Pass a question you had under a 40% chance on",
          lambda d: any((a.grade_score or 0) >= PASS_MARK and (a.expected if a.expected is not None else 1) < 0.4
                        for a in d)),
    Badge("comeback", "↺", "Proof by Contradiction", "Pass a question you once failed", _comeback),
    Badge("streak3", "3d", "Converging", "Practise 3 days in a row",
          lambda d: _longest_day_streak({_day(a) for a in d}) >= 3),
    Badge("streak7", "7d", "Bounded Below", "Practise 7 days in a row",
          lambda d: _longest_day_streak({_day(a) for a in d}) >= 7),
    Badge("climb", "1400", "Monotone Increasing", "Reach 1400 in any topic",
          lambda d: any((a.theta_topic_after or 0) >= 1400 for a in d)),
    Badge("polymath", "×", "Direct Product", "Finish questions in two different topics",
          lambda d: len({a.topic for a in d}) >= 2),
]


def profile(done: list[Attempt], difficulty: dict[str, int], today: date) -> dict:
    """`done`: completed attempts, oldest first. `difficulty`: question id -> 1..5."""
    xp = sum(xp_for(difficulty.get(a.question_id, 1), a.final_score or 0) for a in done)
    days = {_day(a) for a in done}
    run = 0
    for a in reversed(done):
        if (a.grade_score or 0) < PASS_MARK:
            break
        run += 1
    today_n = sum(_day(a) == today for a in done)
    return {"xp": xp, **level(xp), "streak": day_streak(days, today), "run": run, "today": today_n,
            "goal": DAILY_GOAL, "goal_pct": min(100, round(100 * today_n / DAILY_GOAL)),
            "badges": [{"key": b.key, "symbol": b.symbol, "name": b.name, "description": b.description,
                        "earned": b.earned(done)} for b in BADGES]}


def celebration(before: dict, after: dict, a: Attempt) -> dict:
    """What just changed, for the sound and visual effects on the result card."""
    had = {b["key"] for b in before["badges"] if b["earned"]}
    r0, r1 = a.theta_topic_before, a.theta_topic_after
    ranked_up = r0 is not None and r1 is not None and rank(r1)["index"] > rank(r0)["index"]
    return {
        "delta": round(r1) - round(r0) if r0 is not None and r1 is not None else 0,
        "verdict": a.verdict, "xp": after["xp"] - before["xp"], "run": after["run"],
        "level_up": after["level"] if after["level"] > before["level"] else None,
        "rank_up": rank(r1) if ranked_up else None,
        "goal_met": before["today"] < after["goal"] <= after["today"],
        "badges": [b for b in after["badges"] if b["earned"] and b["key"] not in had],
    }
