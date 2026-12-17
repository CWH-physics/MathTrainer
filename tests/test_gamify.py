from datetime import date, datetime, timedelta, timezone

from mathtrainer import gamify
from mathtrainer.db import Attempt

NOW = datetime(2026, 12, 14, 12, tzinfo=timezone.utc)
TODAY = NOW.astimezone().date()


def done(qid, grade, days_ago=0, **kw):
    return Attempt(question_id=qid, topic=kw.pop("topic", "t"), status="rated", grade_score=grade, final_score=grade,
                   verdict="correct" if grade == 1 else "incorrect", rated_at=NOW - timedelta(days=days_ago), **kw)


def earned(p):
    return {b["key"] for b in p["badges"] if b["earned"]}


def test_levels():
    assert [gamify.level(x)["level"] for x in (0, 99, 100, 299, 300)] == [1, 1, 2, 2, 3]
    assert gamify.level(150) == {"level": 2, "into": 50, "span": 200, "pct": 25}


def test_day_streak_survives_until_the_day_is_over():
    d = date(2026, 12, 14)
    days = {d - timedelta(days=k) for k in (1, 2, 3)}
    assert gamify.day_streak(days, d) == 3 and gamify.day_streak(days | {d}, d) == 4
    assert gamify.day_streak(days, d + timedelta(days=1)) == 0


def test_ranks_rise_with_rating():
    assert [gamify.rank(r)["index"] for r in (900, 1300, 1399.4, 1399.6, 5000)] == [0, 3, 3, 4, len(gamify.RANKS) - 1]
    assert gamify.rank(5000)["next"] is None


def test_profile_badges_and_celebration():
    before = [done("a", 0.0, 2), done("b", 1.0, 1), done("c", 1.0)]
    last = done("a", 1.0, theta_topic_before=1380.0, theta_topic_after=1405.0, expected=0.3)
    p0, p1 = (gamify.profile(x, {"a": 2}, TODAY) for x in (before, before + [last]))
    assert p1["streak"] == 3 and p1["run"] == 3
    assert {"comeback", "run3", "upset", "climb"} <= earned(p1) - earned(p0)
    c = gamify.celebration(p0, p1, last)
    assert c["delta"] == 25 and c["rank_up"]["name"] == "Integrator" and c["xp"] == 25
