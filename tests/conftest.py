import pytest


@pytest.fixture
def env(tmp_path, monkeypatch):
    """Point the app at an empty data folder."""
    from mathtrainer import config, db

    monkeypatch.setattr(config, "DB_PATH", tmp_path / "t.db")
    monkeypatch.setattr(config, "QUESTIONS_DIR", tmp_path / "questions")
    monkeypatch.setattr(config, "CAPTURES_DIR", tmp_path / "captures")
    monkeypatch.setattr(config, "BACKUPS_DIR", tmp_path / "backups")
    (tmp_path / "captures").mkdir()
    db.reset_engine()
    yield tmp_path
    db.reset_engine()


QUESTION = {
    "id": "t_ch02_ex01", "book": "Test", "chapter": 2, "exercise": "1", "page": 77, "topic": "group_theory",
    "subtopics": ["groups"], "difficulty_prior": 4, "has_book_answer": True, "verified": False,
    "statement": "Show that $G$ is abelian if $g^2 = e$ for all $g \\in G$.",
    "book_answer": "Consider $(ab)^2$.",
    "reference_solution": "For $a,b\\in G$, $abab = e$ so $ab = b^{-1}a^{-1} = ba$.",
    "hints": ["What is $g^{-1}$?", "Expand $(ab)^2 = e$.", "Multiply on the left by $a$ and right by $b$."],
}


def load(env, *questions):
    from mathtrainer.ingest.load import load_all, write_file

    for q in questions:
        write_file(env / "questions" / "t" / f"{q['id']}.md", q)
    load_all()
