import random
from datetime import datetime, timedelta

from mathtrainer import config
from mathtrainer.rating import expected
from mathtrainer.selector import Candidate, choose

NOW = datetime(2026, 12, 14, 12)


def pool():
    return [Candidate(f"q{d}", float(d)) for d in range(900, 1900, 50)]


def test_targets_desired_success_probability():
    theta = 1400.0
    for seed in range(20):
        c = choose(pool(), theta, NOW, rng=random.Random(seed))
        assert abs(expected(theta, c.difficulty) - config.TARGET_SUCCESS) < 0.08


def test_excludes_recent_successes_and_explicit_ids():
    cands = pool()
    best = min(cands, key=lambda c: abs(expected(1400, c.difficulty) - config.TARGET_SUCCESS))
    best.last_attempt_at, best.last_score = NOW - timedelta(days=1), 1.0
    for seed in range(20):
        c = choose(cands, 1400, NOW, exclude={"q1200"}, rng=random.Random(seed))
        assert c.question_id not in {best.question_id, "q1200"}


def test_failed_question_returns_after_retry_delay():
    q = Candidate("only", 1300, NOW - timedelta(days=config.RETRY_AFTER_DAYS + 1), 0.1)
    other = Candidate("other", 1300, NOW - timedelta(days=1), 1.0)
    assert choose([q, other], 1300, NOW, rng=random.Random(0)).question_id == "only"


def test_falls_back_when_everything_recent():
    c = Candidate("a", 1300, NOW, 1.0)
    assert choose([c], 1300, NOW).question_id == "a"
    assert choose([c], 1300, NOW, exclude={"a"}) is None
