"""Question markdown files <-> database.

File format (data/questions/<book>/<id>.md):

    ---
    id: gallian_ch05_ex12
    book: Gallian, Contemporary Abstract Algebra (9e)
    chapter: 5
    exercise: "12"
    page: 136
    topic: group_theory
    subtopics: [permutation_groups]
    difficulty_prior: 3
    has_book_answer: true
    verified: false
    ---
    ## Question
    ...
    ## Book answer
    ...
    ## Reference solution
    ...
    ## Hints
    1. ...
    2. ...
    3. ...

Usage: python -m mathtrainer.ingest.load      (re-import all files; keeps item ratings already learned)
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import yaml
from sqlmodel import select

from .. import config, db
from ..rating import difficulty_to_rating

SECTIONS = {"Background": "background", "Question": "statement", "Book answer": "book_answer",
            "Reference solution": "reference_solution", "Hints": "hints"}


def parse_file(path: Path) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8")
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n(.*)$", text, re.S)
    if not m:
        raise ValueError(f"{path}: missing YAML frontmatter")
    meta = yaml.safe_load(m.group(1)) or {}
    body = m.group(2)
    # Split only on our own headings: solutions may contain "## ..." headings of their own.
    parts = re.split(rf"^## ({'|'.join(SECTIONS)})\s*$", body, flags=re.M)
    sections: dict[str, str] = {}
    for title, content in zip(parts[1::2], parts[2::2]):
        if title.strip() in SECTIONS:
            sections[SECTIONS[title.strip()]] = content.strip()
    hints = [h.strip() for h in re.split(r"^\d+\.\s+", sections.pop("hints", ""), flags=re.M) if h.strip()]
    return {**meta, **sections, "hints": hints, "source_path": str(path)}


def write_file(path: Path, q: dict[str, Any]) -> None:
    meta_keys = ["id", "book", "chapter", "exercise", "page", "topic", "subtopics",
                 "unit", "notes_ref", "coverage", "difficulty_prior", "has_book_answer", "verified"]
    meta = {k: q.get(k) for k in meta_keys if q.get(k) is not None}
    hints = "\n".join(f"{i}. {h.strip()}" for i, h in enumerate(q.get("hints", []), 1))
    background = (q.get("background") or "").strip()
    body = (f"## Background\n\n{background}\n\n" if background else "") + (
        f"## Question\n\n{q['statement'].strip()}\n\n"
        f"## Book answer\n\n{(q.get('book_answer') or '').strip()}\n\n"
        f"## Reference solution\n\n{(q.get('reference_solution') or '').strip()}\n\n"
        f"## Hints\n\n{hints}\n"
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    front = yaml.safe_dump(meta, sort_keys=False, allow_unicode=True)
    path.write_text(f"---\n{front}---\n{body}", encoding="utf-8")


def load_all(root: Path | None = None) -> int:
    root = root or config.QUESTIONS_DIR
    n = 0
    with db.session() as s:
        for path in sorted(root.rglob("*.md")):
            d = parse_file(path)
            q = s.get(db.Question, d["id"])
            if q is None:
                q = db.Question(id=d["id"], book=d["book"], chapter=d["chapter"], exercise=str(d["exercise"]),
                                topic=d["topic"], difficulty_prior=d.get("difficulty_prior", 3), statement=d.get("statement", ""),
                                rating=difficulty_to_rating(d.get("difficulty_prior", 3)))
            prior_changed = q.difficulty_prior != d.get("difficulty_prior", 3)
            q.book, q.chapter, q.exercise = d["book"], d["chapter"], str(d["exercise"])
            q.page, q.topic = d.get("page"), d["topic"]
            q.subtopics_json = json.dumps(d.get("subtopics", []))
            q.difficulty_prior = d.get("difficulty_prior", 3)
            if prior_changed and q.n_attempts == 0:
                q.rating = difficulty_to_rating(q.difficulty_prior)
            q.statement = d.get("statement", "")
            q.book_answer = d.get("book_answer", "")
            q.reference_solution = d.get("reference_solution", "")
            q.hints_json = json.dumps(d["hints"])
            q.unit, q.notes_ref = d.get("unit", ""), d.get("notes_ref", "")
            q.coverage, q.background = d.get("coverage", ""), d.get("background", "")
            q.verified = bool(d.get("verified", False))
            q.source_path = d["source_path"]
            s.add(q)
            n += 1
        s.commit()
        print(f"loaded {n} questions; topics: {db.topics(s)}; total in db: {len(s.exec(select(db.Question)).all())}")
    return n


if __name__ == "__main__":
    load_all()
