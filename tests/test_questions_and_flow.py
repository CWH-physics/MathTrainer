"""Question file round trip, Markdown rendering, and the practice flow with the LLM agents stubbed out."""
import asyncio

from conftest import QUESTION, load
from PIL import Image


def test_question_file_round_trip(env):
    from mathtrainer.ingest.load import parse_file, write_file

    p = env / "q.md"
    write_file(p, QUESTION)
    d = parse_file(p)
    for k in ["id", "chapter", "statement", "book_answer", "reference_solution", "hints", "subtopics", "difficulty_prior"]:
        assert d[k] == QUESTION[k], k


def test_render_md_protects_latex():
    from mathtrainer.web.render import render_md

    out = render_md("Let $a_1 * b_2$ and $$x_{i}^* = y_*$$ hold.\n\n- item $a<b$")
    assert "$a_1 * b_2$" in out and "$$x_{i}^* = y_*$$" in out and "<em>" not in out
    assert "$a&lt;b$" in out and "<li>" in out


def test_full_flow_with_stubbed_agents(env, monkeypatch):
    from mathtrainer import db, practice
    from mathtrainer.ingest.load import load_all, write_file

    write_file(env / "questions" / "t" / "q1.md", QUESTION)
    write_file(env / "questions" / "t" / "q2.md", {**QUESTION, "id": "t_ch02_ex02", "difficulty_prior": 2})
    load_all()

    async def fake_transcribe(images, q):
        return {"latex": "$abab=e$ so $ab=ba$.", "uncertain_spans": [], "confidence": 0.9, "blank": False}

    async def fake_grade(*a):
        return {"verdict": "minor_gaps", "score": 0.8, "feedback": "ok", "errors": [], "missing_steps": []}

    async def fake_hint(*a):
        return {"hint": "Think about inverses.", "observed_progress": "", "level": 1}

    monkeypatch.setattr(practice.transcribe_agent, "transcribe", fake_transcribe)
    monkeypatch.setattr(practice.grade_agent, "grade", fake_grade)
    monkeypatch.setattr(practice.hint_agent, "next_hint", fake_hint)
    monkeypatch.setattr(practice.cap, "capture", lambda out: (_ for _ in ()).throw(RuntimeError("no window")))

    with db.session() as s:
        q = practice.next_question(s, "group_theory")
        a = practice.start_attempt(s, q)
        img = env / "page.png"
        Image.new("RGB", (100, 140), "white").save(img)
        practice.add_upload(s, a, "page.png", img.read_bytes())
        asyncio.run(practice.hint(s, a, q))
        asyncio.run(practice.submit_and_transcribe(s, a, q))
        asyncio.run(practice.grade(s, a, q, None))
        news = practice.finish(s, a, q, 3)
        assert a.status == "rated" and len(a.jget("hints")) == 1
        assert abs(a.final_score - 0.8 * 0.75) < 1e-9
        assert "first" in {b["key"] for b in news["badges"]} and news["xp"] > 0
        before = practice.theta_for(s, "group_theory")
        assert practice.recompute_all(s) == 1
        assert abs(practice.theta_for(s, "group_theory") - before) < 1e-9
        nxt = practice.next_question(s, "group_theory", {q.id})
        assert nxt.id != q.id


def test_solution_headings_survive_round_trip(env):
    from mathtrainer.ingest.load import parse_file, write_file

    q = {**QUESTION, "background": "New: $\\nabla$.", "reference_solution": "Intro.\n\n## Part 1\n\nA\n\n## Part 2\n\nB"}
    write_file(env / "q.md", q)
    d = parse_file(env / "q.md")
    assert d["reference_solution"] == q["reference_solution"] and d["background"] == q["background"]
    assert d["hints"] == q["hints"]


def test_old_database_is_upgraded_in_place(env):
    import sqlite3

    from mathtrainer import config, db

    con = sqlite3.connect(config.DB_PATH)
    con.execute("CREATE TABLE attempt (id INTEGER PRIMARY KEY, question_id VARCHAR NOT NULL, topic VARCHAR NOT NULL, "
                "status VARCHAR NOT NULL, started_at DATETIME NOT NULL, captures_json VARCHAR NOT NULL, "
                "hints_json VARCHAR NOT NULL, transcription VARCHAR NOT NULL, transcription_meta_json VARCHAR NOT NULL, "
                "grade_json VARCHAR NOT NULL, verdict VARCHAR NOT NULL, disputed BOOLEAN NOT NULL)")
    con.execute("INSERT INTO attempt VALUES (1, 'q', 'group_theory', 'open', '2026-12-14 17:00:00', '[]', '[]', '', "
                "'{}', '{}', '', 0)")
    con.commit()
    con.close()
    with db.session() as s:
        a = s.get(db.Attempt, 1)
        assert a.unit == "" and a.self_marked is False and a.rated_at is None and a.started_at.tzinfo


def test_no_wifi_flow_never_calls_claude_or_capture(env, monkeypatch):
    from fastapi.testclient import TestClient

    from mathtrainer import llm, practice
    from mathtrainer.web.app import app

    def forbidden(*a, **k):
        raise AssertionError("no-wifi mode must not use the network or the screen")

    monkeypatch.setattr(llm, "query", forbidden)
    monkeypatch.setattr(practice.cap, "capture", forbidden)
    load(env, QUESTION)
    c = TestClient(app, cookies={"offline": "1"})
    c.post("/session", data={"mode": "lemma"})
    page = c.get("/practice?topic=group_theory")
    url = page.url.path
    assert "Show full solution" in page.text and "btn-capture" not in page.text
    assert "b^{-1}a^{-1}" not in page.text  # the solution isn't in the page until asked for
    assert "What is $g^{-1}$?" in c.post(url + "/hint").text
    assert "look at the full solution" in c.post(url + "/self-mark", data={"verdict": "correct"}).text
    assert "b^{-1}a^{-1}" in c.post(url + "/reveal").text
    done = c.post(url + "/self-mark", data={"verdict": "correct", "self_difficulty": "3"})
    assert "data-celebrate" in done.text and "self-marked" in done.text and 'id="profile"' in done.text
    assert "already" in c.post(url + "/reveal").text
    history = c.get("/history").text
    assert "Test 2.1" in history and "Try again" in history
    assert "b^{-1}a^{-1}" in c.get("/history/t_ch02_ex01").text


def test_immediate_reattempt_is_review_only(env):
    from mathtrainer import db, practice

    load(env, QUESTION)
    with db.session() as s:
        q = s.get(db.Question, QUESTION["id"])
        for expected_status in ("rated", "reviewed"):
            before = practice.theta_for(s, q.topic)
            a = practice.start_attempt(s, q)
            practice.reveal_solution(s, a)
            practice.self_mark(s, a, "correct")
            news = practice.finish(s, a, q, 3)
            assert a.status == expected_status
            assert (practice.theta_for(s, q.topic) > before) == (expected_status == "rated")
            assert news["xp"] > 0
        assert len(practice.history(s)[0]["attempts"]) == 2
        assert practice.history(s, outcome="failed") == []


def test_course_questions_stay_in_their_unit(env):
    from fastapi.testclient import TestClient

    from mathtrainer.web.app import app

    em = {**QUESTION, "topic": "electromagnetism_1", "notes_ref": "Notes section 2.4", "coverage": "beyond",
          "background": "Something new."}
    load(env, QUESTION, {**em, "id": "a", "unit": "dipoles"}, {**em, "id": "b", "unit": "dipoles"},
          {**em, "id": "c", "unit": "poynting"})
    c = TestClient(app)
    c.post("/session", data={"mode": "lemma"})
    for _ in range(6):
        page = c.get("/practice?topic=electromagnetism_1&unit=dipoles")
        assert "Electric and magnetic dipoles" in page.text and "New idea" in page.text
        assert "Electric and magnetic dipoles" in c.post(page.url.path + "/skip").text
    assert "Electromagnetism 1" in c.get("/revisel").text and "Group Theory" not in c.get("/revisel").text
    assert "Group Theory" in c.get("/practicel").text and "Electromagnetism" not in c.get("/practicel").text
    for url in ["/", "/trainl", "/revisel/electromagnetism_1", "/questions", "/questions/a"]:
        assert c.get(url).status_code == 200, url
