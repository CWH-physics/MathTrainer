"""SQLite storage (SQLModel). Questions are loaded from data/questions/**/*.md; attempts and ratings live only here."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import inspect, text
from sqlmodel import Field, Session, SQLModel, create_engine, select

from . import config

GLOBAL = "__global__"


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Question(SQLModel, table=True):
    id: str = Field(primary_key=True)                 # e.g. gallian_ch05_ex12
    book: str
    chapter: int
    exercise: str
    page: Optional[int] = None
    topic: str = Field(index=True)
    subtopics_json: str = "[]"
    difficulty_prior: int = 3
    rating: float = 1400.0                            # item difficulty (Elo scale)
    n_attempts: int = 0
    statement: str                                    # markdown with $...$ LaTeX
    book_answer: str = ""
    reference_solution: str = ""
    hints_json: str = "[]"
    verified: bool = False
    source_path: str = ""
    unit: str = Field(default="", index=True)         # course unit slug (courses.py); "" outside courses
    background: str = ""                              # short intro to ideas the course doesn't cover in depth
    notes_ref: str = ""                               # where the material is in the lecture notes
    coverage: str = ""                                # covered | brief | beyond

    @property
    def label(self) -> str:
        """Human-readable name, e.g. 'Gallian 2.21' or 'Griffiths 4.15'."""
        return f"{self.book.split(',')[0]} {self.number}"

    @property
    def number(self) -> str:
        return self.exercise if "." in self.exercise else f"{self.chapter}.{self.exercise}"

    @property
    def full_text(self) -> str:
        """Statement plus the background shown with it, as context for the agents."""
        return f"Background given with the question:\n{self.background}\n\n{self.statement}" if self.background else self.statement

    @property
    def subtopics(self) -> list[str]:
        return json.loads(self.subtopics_json)

    @property
    def hints(self) -> list[str]:
        return json.loads(self.hints_json)


class Rating(SQLModel, table=True):
    """Global ability (topic == GLOBAL, absolute value) or a topic offset added to it."""
    topic: str = Field(primary_key=True)
    value: float = 0.0
    n: int = 0


class Attempt(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    question_id: str = Field(foreign_key="question.id", index=True)
    topic: str
    # open -> transcribed -> graded -> rated (Elo changed) | reviewed (too soon to re-rate), or skipped.
    # No-wifi path: open -> revealed (full solution shown) -> rated | reviewed, marked by the student.
    status: str = "open"
    started_at: datetime = Field(default_factory=utcnow)
    submitted_at: Optional[datetime] = None
    seconds_spent: Optional[int] = None
    captures_json: str = "[]"       # capture file names, in page order
    hints_json: str = "[]"          # hints shown, in order
    transcription: str = ""
    transcription_meta_json: str = "{}"
    grade_json: str = "{}"
    verdict: str = ""
    grade_score: Optional[float] = None
    disputed: bool = False
    self_difficulty: Optional[int] = None
    final_score: Optional[float] = None
    expected: Optional[float] = None
    theta_topic_before: Optional[float] = None
    theta_topic_after: Optional[float] = None
    item_before: Optional[float] = None
    item_after: Optional[float] = None
    rated_at: Optional[datetime] = None
    unit: str = ""                  # unit being practised, so "next question" stays in it
    self_marked: bool = False

    def jget(self, name: str) -> Any:
        return json.loads(getattr(self, f"{name}_json"))

    def jset(self, name: str, value: Any) -> None:
        setattr(self, f"{name}_json", json.dumps(value))


_engine = None


def reset_engine() -> None:
    """Close all connections, so the database file can be replaced."""
    global _engine
    if _engine is not None:
        _engine.dispose()
        _engine = None


def engine():
    global _engine
    if _engine is None:
        from . import study  # noqa: F401  (registers its table; imported here because it imports this module)

        config.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
        _engine = create_engine(f"sqlite:///{config.DB_PATH}", connect_args={"check_same_thread": False})
        SQLModel.metadata.create_all(_engine)
        _add_missing_columns(_engine)
    return _engine


def _add_missing_columns(eng) -> None:
    """Upgrade an older database in place: add columns introduced since it was created."""
    existing = {t: {c["name"] for c in inspect(eng).get_columns(t)} for t in SQLModel.metadata.tables}
    with eng.begin() as conn:
        for name, table in SQLModel.metadata.tables.items():
            for column in table.columns:
                if column.name in existing[name]:
                    continue
                default = column.default.arg if column.default is not None and column.default.is_scalar else None
                literal = {str: lambda v: "'" + v.replace("'", "''") + "'"}.get(type(default), lambda v: str(int(v)))
                clause = f" NOT NULL DEFAULT {literal(default)}" if default is not None else ""
                conn.execute(text(f'ALTER TABLE "{name}" ADD COLUMN "{column.name}" '
                                  f"{column.type.compile(eng.dialect)}{clause}"))


def session() -> Session:
    return Session(engine())


def get_rating(s: Session, topic: str) -> Rating:
    r = s.get(Rating, topic)
    if r is None:
        r = Rating(topic=topic, value=config.START_RATING if topic == GLOBAL else 0.0)
        s.add(r)
    return r


def topics(s: Session) -> list[str]:
    return sorted(set(s.exec(select(Question.topic)).all()))
