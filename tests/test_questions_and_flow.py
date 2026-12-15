"""Question file round trip, Markdown rendering, and the practice flow with the LLM agents stubbed out."""
import asyncio
import importlib

import pytest
from PIL import Image


@pytest.fixture
def env(tmp_path, monkeypatch):
    from mathtrainer import config, db

    monkeypatch.setattr(config, "DB_PATH", tmp_path / "t.db")
    monkeypatch.setattr(config, "QUESTIONS_DIR", tmp_path / "questions")
    monkeypatch.setattr(config, "CAPTURES_DIR", tmp_path / "captures")
    (tmp_path / "captures").mkdir()
    monkeypatch.setattr(db, "_engine", None)
    return tmp_path


QUESTION = {
    "id": "t_ch02_ex01", "book": "Test", "chapter": 2, "exercise": "1", "page": 77, "topic": "group_theory",
    "subtopics": ["groups"], "difficulty_prior": 4, "has_book_answer": True, "verified": False,
    "statement": "Show that $G$ is abelian if $g^2 = e$ for all $g \\in G$.",
    "book_answer": "Consider $(ab)^2$.",
    "reference_solution": "For $a,b\\in G$, $abab = e$ so $ab = b^{-1}a^{-1} = ba$.",
    "hints": ["What is $g^{-1}$?", "Expand $(ab)^2 = e$.", "Multiply on the left by $a$ and right by $b$."],
}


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
        u = practice.finish(s, a, q, 3)
        assert a.status == "rated" and len(a.jget("hints")) == 1
        assert abs(u.score - 0.8 * 0.75) < 1e-9
        before = practice.theta_for(s, "group_theory")
        assert practice.recompute_all(s) == 1
        assert abs(practice.theta_for(s, "group_theory") - before) < 1e-9
        nxt = practice.next_question(s, "group_theory", {q.id})
        assert nxt.id != q.id
