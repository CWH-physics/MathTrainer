from datetime import timedelta

import pytest
from conftest import QUESTION, load
from fastapi.testclient import TestClient

from mathtrainer import db, study
from mathtrainer.web.app import app


@pytest.fixture
def clock(monkeypatch):
    """Time only moves when told to. `study_for` sends heartbeats like an open page does."""
    class Clock:
        now = db.utcnow() + timedelta(seconds=1)

        def jump(self, minutes):
            self.now += timedelta(minutes=minutes)

        def study_for(self, client, minutes):
            for _ in range(round(minutes * 2)):
                self.jump(0.5)
                client.get("/session/state")

    c = Clock()
    monkeypatch.setattr(db, "utcnow", lambda: c.now)
    return c


@pytest.fixture
def client(env, clock):
    load(env, *({**QUESTION, "id": f"q{i}"} for i in range(6)))
    return TestClient(app, cookies={"offline": "1"})


def state(client):
    s = client.get("/session/state").json()
    return s and s["state"]


def begin(client, mode="lemma"):
    """Choose a session on the way to a question; returns the question's path."""
    page = client.get("/practice?topic=group_theory")
    assert page.url.path == "/session"
    page = client.post("/session", data={"mode": mode, "next": "/practice?topic=group_theory"})
    assert page.url.path.startswith("/attempt/")
    return page.url.path


def finish(client, url):
    client.post(url + "/reveal")
    return client.post(url + "/self-mark", data={"verdict": "correct", "self_difficulty": "3"})


@pytest.mark.parametrize("mode, work, rest", [("lemma", 25, 5), ("proposition", 50, 10), ("theorem", 180, 30)])
def test_full_cycle(client, clock, mode, work, rest):
    url = begin(client, mode)
    clock.study_for(client, work + 10)
    assert state(client) == "work"  # time is met, but the question is still open
    assert "Rating" in client.get("/").text
    finish(client, url)
    assert state(client) == "review"
    assert client.get(url).url.path == url  # the answer can be reviewed
    clock.jump(1.9)
    assert state(client) == "review"
    clock.jump(0.2)
    assert state(client) == "break"
    for path in ("/", url, "/history", "/practice"):
        assert client.get(path).url.path == "/break"
    assert client.post(url + "/hint", headers={"HX-Request": "true"}).headers["HX-Redirect"] == "/break"
    client.post("/session/end")
    assert state(client) == "break"  # can't be skipped
    clock.jump(rest - 0.3)
    assert state(client) == "break"
    clock.jump(0.3)
    page = client.get("/break")  # what the break page requests at zero
    assert page.url.path.startswith("/attempt/") and page.url.path != url
    s = client.get("/session/state").json()
    assert s["state"] == "work" and s["left"] == work * 60


def test_finishing_early_does_not_start_a_break(client, clock):
    url = begin(client)
    clock.study_for(client, 24)
    finish(client, url)
    assert state(client) == "work"
    clock.study_for(client, 2)  # time runs out while looking at the result, before another question
    assert state(client) == "review"


def test_next_question_is_not_interrupted(client, clock):
    finish(client, begin(client))
    client.get("/practice?topic=group_theory")
    clock.study_for(client, 40)
    assert state(client) == "work"


def test_moving_on_during_review_starts_the_break(client, clock):
    url = begin(client)
    clock.study_for(client, 26)
    finish(client, url)
    assert client.get("/practice?topic=group_theory").url.path == "/break"
    s = client.get("/session/state").json()
    assert s["state"] == "break" and s["left"] == 5 * 60


def test_time_away_is_not_study_time(client, clock):
    begin(client)
    clock.study_for(client, 10)
    clock.jump(60)  # app closed or PC asleep
    s = client.get("/session/state").json()
    assert s["total"] == 600 and s["left"] == 15 * 60
    clock.jump(121)
    assert state(client) is None
    assert client.get("/practice").url.path == "/session"


def test_session_only_returns_to_question_pages(client):
    for bad in ("https://evil.example", "//evil.example", "/practice.evil", "/session/end"):
        assert f'value="{bad}"' not in client.get("/session", params={"next": bad}).text
    r = client.post("/session", data={"mode": "nope"})
    assert r.status_code == 400


def test_clock_survives_restart(client, clock):
    begin(client)
    clock.study_for(client, 10)
    db.reset_engine()
    assert client.get("/session/state").json()["total"] == 600
    with db.session() as s:
        assert study.current(s).mode == "lemma"
