import math

from mathtrainer import config
from mathtrainer.rating import State, expected, k_factor, outcome_score, update


def st(theta=1300.0, item=1300.0, n=0):
    return State(theta_global=theta, n_global=n, offset_topic=0.0, n_topic=n, item=item, n_item=n)


def test_expected_symmetry():
    assert math.isclose(expected(1300, 1300), 0.5)
    assert expected(1500, 1300) > 0.7
    assert math.isclose(expected(1300, 1500) + expected(1500, 1300), 1.0)


def test_correct_on_hard_item_raises_more_than_on_easy():
    hard = update(st(item=1700), 1.0)
    easy = update(st(item=1000), 1.0)
    assert hard.after.theta_topic > easy.after.theta_topic > 1300


def test_failure_lowers_ability_and_raises_item_difficulty():
    u = update(st(), 0.0)
    assert u.after.theta_topic < 1300
    assert u.after.item > 1300


def test_hints_reduce_score_and_gain():
    s0, s2 = outcome_score(1.0, 0), outcome_score(1.0, 2)
    assert s0 == 1.0 and math.isclose(s2, config.HINT_FACTOR ** 2)
    assert update(st(), s0).after.theta_topic > update(st(), s2).after.theta_topic


def test_self_difficulty_is_a_small_nudge_and_clamped():
    assert outcome_score(0.5, 0, 1) > outcome_score(0.5, 0, 3) > outcome_score(0.5, 0, 5)
    assert abs(outcome_score(0.5, 0, 1) - 0.5) <= config.SELF_RATING_NUDGE + 1e-9
    assert outcome_score(1.0, 0, 1) == 1.0 and outcome_score(0.0, 0, 5) == 0.0


def test_k_decays_with_floor():
    assert k_factor(64, 0) == 64
    assert k_factor(64, 20) == 32
    assert k_factor(64, 10_000) == 64 * config.K_FLOOR


def test_topic_offset_and_global_both_move():
    u = update(st(), 1.0)
    assert u.after.offset_topic > 0 and u.after.theta_global > 1300
    assert u.after.n_topic == 1 and u.after.n_item == 1
