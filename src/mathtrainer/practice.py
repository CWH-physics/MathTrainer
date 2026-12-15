"""Practice-session logic, independent of the web layer."""
from __future__ import annotations

import io
from datetime import datetime
from pathlib import Path

import pymupdf
from PIL import Image
from sqlmodel import Session, col, select

from . import capture as cap
from . import config, db, rating, selector
from .agents import grade as grade_agent
from .agents import hint as hint_agent
from .agents import transcribe as transcribe_agent
from .db import Attempt, Question


class PracticeError(RuntimeError):
    pass


# ---------- selection ---------------------------------------------------------------------------

def theta_for(s: Session, topic: str) -> float:
    return db.get_rating(s, db.GLOBAL).value + db.get_rating(s, topic).value


def weakest_topic(s: Session) -> str:
    ts = db.topics(s)
    if not ts:
        raise PracticeError("no questions loaded; run the ingest steps first")
    return min(ts, key=lambda t: db.get_rating(s, t).value)


def next_question(s: Session, topic: str | None, exclude: set[str] = frozenset()) -> Question:
    topic = topic or weakest_topic(s)
    qs = s.exec(select(Question).where(Question.topic == topic)).all()
    last: dict[str, Attempt] = {}
    for a in s.exec(select(Attempt).where(Attempt.status == "rated").order_by(col(Attempt.rated_at))).all():
        last[a.question_id] = a
    cands = [selector.Candidate(q.id, q.rating,
                                last[q.id].rated_at if q.id in last else None,
                                last[q.id].final_score if q.id in last else None) for q in qs]
    c = selector.choose(cands, theta_for(s, topic), db.utcnow(), exclude=exclude)
    if c is None:
        raise PracticeError(f"no questions available for topic {topic}")
    return s.get(Question, c.question_id)


def start_attempt(s: Session, q: Question) -> Attempt:
    a = Attempt(question_id=q.id, topic=q.topic)
    s.add(a)
    s.commit()
    s.refresh(a)
    return a


def get_attempt(s: Session, attempt_id: int) -> tuple[Attempt, Question]:
    a = s.get(Attempt, attempt_id)
    if a is None:
        raise PracticeError(f"attempt {attempt_id} not found")
    return a, s.get(Question, a.question_id)


# ---------- captures ----------------------------------------------------------------------------

def _capture_path(a: Attempt, tag: str) -> Path:
    n = len(a.jget("captures")) + 1
    return config.CAPTURES_DIR / f"attempt{a.id:05d}_{tag}{n:02d}.png"


def add_capture(s: Session, a: Attempt) -> str:
    """Grab the Screen Share window as the next answer page."""
    path = cap.capture(_capture_path(a, "p"))
    a.jset("captures", a.jget("captures") + [path.name])
    s.add(a)
    s.commit()
    return path.name


def add_upload(s: Session, a: Attempt, filename: str, data: bytes) -> list[str]:
    """Fallback: an exported PNG/JPG or PDF from the tablet. PDFs add one page per PDF page."""
    names = []
    if filename.lower().endswith(".pdf"):
        doc = pymupdf.open(stream=data, filetype="pdf")
        for page in doc:
            path = _capture_path(a, "u")
            page.get_pixmap(dpi=150).save(path)
            a.jset("captures", a.jget("captures") + [path.name])
            names.append(path.name)
    else:
        path = _capture_path(a, "u")
        Image.open(io.BytesIO(data)).convert("RGB").save(path)
        a.jset("captures", a.jget("captures") + [path.name])
        names.append(path.name)
    s.add(a)
    s.commit()
    return names


def remove_capture(s: Session, a: Attempt, name: str) -> None:
    a.jset("captures", [c for c in a.jget("captures") if c != name])
    s.add(a)
    s.commit()


def _capture_files(a: Attempt) -> list[Path]:
    return [config.CAPTURES_DIR / n for n in a.jget("captures")]


# ---------- agents ------------------------------------------------------------------------------

async def hint(s: Session, a: Attempt, q: Question) -> dict:
    given = a.jget("hints")
    if len(given) >= 3:
        raise PracticeError("all three hints have already been given")
    work: list[Path] = []
    try:  # look at the current state of the page, if Screen Share is running
        work = [cap.capture(config.CAPTURES_DIR / f"attempt{a.id:05d}_hint{len(given) + 1}.png")]
    except Exception:
        work = _capture_files(a)[-1:]
    try:
        r = await hint_agent.next_hint(q.statement, q.reference_solution, q.hints, given, work)
        text = r["hint"]
    except Exception as e:  # fall back to the prepared ladder
        ladder = q.hints
        text = ladder[len(given)] if len(given) < len(ladder) else "Re-read the definitions involved."
        r = {"hint": text, "level": len(given) + 1, "fallback_reason": str(e)}
    a.jset("hints", given + [text])
    s.add(a)
    s.commit()
    return r


async def submit_and_transcribe(s: Session, a: Attempt, q: Question) -> dict:
    files = _capture_files(a)
    if not files:
        raise PracticeError("no answer pages captured yet")
    r = await transcribe_agent.transcribe(files, q.statement)
    a.transcription = r["latex"]
    a.jset("transcription_meta", r)
    a.submitted_at = a.submitted_at or db.utcnow()
    a.seconds_spent = int((a.submitted_at - a.started_at).total_seconds())
    a.status = "transcribed"
    s.add(a)
    s.commit()
    return r


async def grade(s: Session, a: Attempt, q: Question, edited_transcription: str | None = None) -> dict:
    if edited_transcription is not None:
        a.transcription = edited_transcription
    if not a.transcription.strip():
        raise PracticeError("nothing to grade: transcription is empty")
    r = await grade_agent.grade(q.statement, q.reference_solution, q.book_answer, a.transcription, a.jget("hints"))
    a.jset("grade", r)
    a.verdict, a.grade_score, a.status = r["verdict"], r["score"], "graded"
    s.add(a)
    s.commit()
    return r


def dispute(s: Session, a: Attempt, verdict: str) -> None:
    """Student overrides the verdict (e.g. the grader misjudged a valid alternative proof)."""
    if verdict not in grade_agent.VERDICT_SCORES:
        raise PracticeError(f"unknown verdict {verdict}")
    a.verdict, a.grade_score, a.disputed = verdict, grade_agent.VERDICT_SCORES[verdict], True
    s.add(a)
    s.commit()


# ---------- rating ------------------------------------------------------------------------------

def _apply(s: Session, a: Attempt, q: Question) -> rating.Update:
    g, t = db.get_rating(s, db.GLOBAL), db.get_rating(s, a.topic)
    st = rating.State(g.value, g.n, t.value, t.n, q.rating, q.n_attempts)
    score = rating.outcome_score(a.grade_score or 0.0, len(a.jget("hints")), a.self_difficulty)
    u = rating.update(st, score)
    g.value, g.n = u.after.theta_global, u.after.n_global
    t.value, t.n = u.after.offset_topic, u.after.n_topic
    q.rating, q.n_attempts = u.after.item, u.after.n_item
    a.final_score, a.expected = u.score, u.expected
    a.theta_topic_before, a.theta_topic_after = u.before.theta_topic, u.after.theta_topic
    a.item_before, a.item_after = u.before.item, u.after.item
    s.add_all([g, t, q, a])
    return u


def finish(s: Session, a: Attempt, q: Question, self_difficulty: int | None) -> rating.Update:
    if a.status != "graded":
        raise PracticeError("attempt must be graded before rating")
    a.self_difficulty = self_difficulty
    a.status, a.rated_at = "rated", db.utcnow()
    u = _apply(s, a, q)
    s.commit()
    return u


def skip(s: Session, a: Attempt) -> None:
    a.status = "skipped"
    s.add(a)
    s.commit()


def recompute_all(s: Session) -> int:
    """Replay every rated attempt from scratch, e.g. after changing the rating formula."""
    for r in s.exec(select(db.Rating)).all():
        s.delete(r)
    for q in s.exec(select(Question)).all():
        q.rating, q.n_attempts = rating.difficulty_to_rating(q.difficulty_prior), 0
        s.add(q)
    s.flush()
    attempts = s.exec(select(Attempt).where(Attempt.status == "rated").order_by(col(Attempt.rated_at))).all()
    for a in attempts:
        _apply(s, a, s.get(Question, a.question_id))
        s.flush()
    s.commit()
    return len(attempts)


# ---------- dashboard ---------------------------------------------------------------------------

def dashboard(s: Session) -> dict:
    g = db.get_rating(s, db.GLOBAL)
    topic_rows = []
    for t in db.topics(s):
        r = db.get_rating(s, t)
        n_q = len(s.exec(select(Question.id).where(Question.topic == t)).all())
        topic_rows.append({"topic": t, "theta": g.value + r.value, "n": r.n, "questions": n_q})
    recent = s.exec(select(Attempt).where(Attempt.status == "rated")
                    .order_by(col(Attempt.rated_at).desc()).limit(15)).all()
    history = s.exec(select(Attempt).where(Attempt.status == "rated").order_by(col(Attempt.rated_at))).all()
    return {"global": g.value, "n_global": g.n, "topics": topic_rows, "recent": recent,
            "history": [(a.rated_at.isoformat(timespec="minutes"), round(a.theta_topic_after or 0), a.topic)
                        for a in history]}


def now() -> datetime:
    return db.utcnow()
