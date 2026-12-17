"""Practice-session logic, independent of the web layer."""
from __future__ import annotations

import io
from pathlib import Path

import pymupdf
from PIL import Image
from sqlmodel import Session, col, select

from . import capture as cap
from . import config, courses, db, gamify, rating, selector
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


def completed(s: Session) -> list[Attempt]:
    """Finished attempts (rated or review-only), oldest first."""
    return list(s.exec(select(Attempt).where(col(Attempt.status).in_(gamify.DONE))
                       .order_by(col(Attempt.rated_at))).all())


def _candidate(q: Question, last: Attempt | None) -> selector.Candidate:
    return selector.Candidate(q.id, q.rating, last and last.rated_at, last and last.final_score)


def next_question(s: Session, topic: str | None, exclude: set[str] = frozenset(), unit: str = "") -> Question:
    topic = topic or weakest_topic(s)
    query = select(Question).where(Question.topic == topic)
    qs = s.exec(query.where(Question.unit == unit) if unit else query).all()
    last = {a.question_id: a for a in completed(s)}
    cands = [_candidate(q, last.get(q.id)) for q in qs]
    c = selector.choose(cands, theta_for(s, topic), db.utcnow(), exclude=exclude)
    if c is None:
        raise PracticeError(f"no questions available for topic {topic}")
    return s.get(Question, c.question_id)


def affects_rating(s: Session, q: Question) -> bool:
    """False if the question was finished too recently: its solution is fresh, so repeating it is review only."""
    last = next((a for a in reversed(completed(s)) if a.question_id == q.id), None)
    return selector.eligible(_candidate(q, last), db.utcnow())


def start_attempt(s: Session, q: Question, unit: str = "") -> Attempt:
    a = Attempt(question_id=q.id, topic=q.topic, unit=unit)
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

async def hint(s: Session, a: Attempt, q: Question, offline: bool = False) -> dict:
    """Next hint: tailored to the student's page, or straight from the prepared ladder when offline."""
    given = a.jget("hints")
    if len(given) >= 3:
        raise PracticeError("all three hints have already been given")
    if offline:
        return _prepared_hint(s, a, q, given)
    work: list[Path] = []
    try:  # look at the current state of the page, if Screen Share is running
        work = [cap.capture(config.CAPTURES_DIR / f"attempt{a.id:05d}_hint{len(given) + 1}.png")]
    except Exception:
        work = _capture_files(a)[-1:]
    try:
        r = await hint_agent.next_hint(q.full_text, q.reference_solution, q.hints, given, work)
    except Exception as e:  # fall back to the prepared ladder
        return {**_prepared_hint(s, a, q, given), "fallback_reason": str(e)}
    _add_hint(s, a, given, r["hint"])
    return r


def _add_hint(s: Session, a: Attempt, given: list[str], text: str) -> None:
    a.jset("hints", given + [text])
    s.add(a)
    s.commit()


def _prepared_hint(s: Session, a: Attempt, q: Question, given: list[str]) -> dict:
    ladder = q.hints
    text = ladder[len(given)] if len(given) < len(ladder) else "Re-read the definitions involved."
    _add_hint(s, a, given, text)
    return {"hint": text, "level": len(given) + 1}


def _stop_clock(a: Attempt) -> None:
    a.submitted_at = a.submitted_at or db.utcnow()
    a.seconds_spent = int((a.submitted_at - a.started_at).total_seconds())


def reveal_solution(s: Session, a: Attempt) -> None:
    """No-wifi mode: show the full solution so the student can mark their own work."""
    if a.status not in ("open", "transcribed", "revealed"):
        raise PracticeError("this attempt is already marked")
    _stop_clock(a)
    a.status = "revealed"
    s.add(a)
    s.commit()


def self_mark(s: Session, a: Attempt, verdict: str) -> None:
    if a.status != "revealed":
        raise PracticeError("look at the full solution before marking yourself")
    if verdict not in grade_agent.VERDICT_SCORES:
        raise PracticeError(f"unknown verdict {verdict}")
    a.verdict, a.grade_score = verdict, grade_agent.VERDICT_SCORES[verdict]
    a.self_marked, a.status = True, "graded"
    s.add(a)
    s.commit()


async def submit_and_transcribe(s: Session, a: Attempt, q: Question) -> dict:
    files = _capture_files(a)
    if not files:
        raise PracticeError("no answer pages captured yet")
    r = await transcribe_agent.transcribe(files, q.full_text)
    a.transcription = r["latex"]
    a.jset("transcription_meta", r)
    _stop_clock(a)
    a.status = "transcribed"
    s.add(a)
    s.commit()
    return r


async def grade(s: Session, a: Attempt, q: Question, edited_transcription: str | None = None) -> dict:
    if edited_transcription is not None:
        a.transcription = edited_transcription
    if a.status not in ("transcribed", "graded"):
        raise PracticeError("this attempt can't be graded now")
    if not a.transcription.strip():
        raise PracticeError("nothing to grade: transcription is empty")
    r = await grade_agent.grade(q.full_text, q.reference_solution, q.book_answer, a.transcription, a.jget("hints"),
                                courses.subject_of(q.topic))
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


def finish(s: Session, a: Attempt, q: Question, self_difficulty: int | None) -> dict:
    """Close the attempt, update Elo unless it is review only, and return what to celebrate."""
    if a.status != "graded":
        raise PracticeError("attempt must be graded before rating")
    before = profile(s)
    rated = affects_rating(s, q)
    a.self_difficulty, a.rated_at = self_difficulty, db.utcnow()
    if rated:
        a.status = "rated"
        _apply(s, a, q)
    else:
        a.status = "reviewed"
        a.final_score = rating.outcome_score(a.grade_score or 0.0, len(a.jget("hints")), self_difficulty)
        a.expected = rating.expected(theta_for(s, a.topic), q.rating)
        s.add(a)
    s.commit()
    return gamify.celebration(before, profile(s), a)


def skip(s: Session, a: Attempt) -> None:
    if a.status in gamify.DONE:
        raise PracticeError("this attempt is already finished")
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


# ---------- profile, courses, history ------------------------------------------------------------

def profile(s: Session) -> dict:
    """XP, level, streaks and badges, plus overall rating and rank."""
    difficulty = dict(s.exec(select(Question.id, Question.difficulty_prior)).all())
    g = db.get_rating(s, db.GLOBAL)
    return {**gamify.profile(completed(s), difficulty, db.utcnow().astimezone().date()),
            "rating": g.value, "n_rated": g.n, "rank": gamify.rank(g.value)}


def topic_cards(s: Session, in_courses: bool) -> list[dict]:
    cards = []
    done = {a.question_id for a in completed(s)}
    for t in db.topics(s):
        if (t in courses.COURSES) != in_courses:
            continue
        ids = s.exec(select(Question.id).where(Question.topic == t)).all()
        theta = theta_for(s, t)
        cards.append({"topic": t, "title": courses.topic_title(t), "theta": theta, "rank": gamify.rank(theta),
                      "n": db.get_rating(s, t).n, "questions": len(ids), "done": len(done & set(ids)),
                      "course": courses.COURSES.get(t)})
    return cards


def unit_progress(s: Session, course: courses.Course) -> list[dict]:
    """Per unit: questions finished at least once, and 0-3 stars for average best mark across the unit."""
    best: dict[str, float] = {}
    for a in completed(s):
        best[a.question_id] = max(best.get(a.question_id, 0.0), a.final_score or 0.0)
    rows = []
    for u in course.units:
        ids = s.exec(select(Question.id).where(Question.topic == course.topic, Question.unit == u.slug)).all()
        mastery = sum(best.get(i, 0.0) for i in ids) / len(ids) if ids else 0.0
        rows.append({"unit": u, "questions": len(ids), "done": sum(i in best for i in ids),
                     "pct": round(100 * mastery), "stars": sum(mastery >= x for x in (0.3, 0.6, 0.85))})
    return rows


def rating_history(s: Session) -> list[dict]:
    """Rating after each rated attempt, per topic, for the progress chart."""
    return [{"t": a.rated_at.astimezone().strftime("%d %b %H:%M"), "rating": round(a.theta_topic_after),
             "topic": a.topic, "id": a.id} for a in completed(s) if a.theta_topic_after is not None]


def unfinished(s: Session) -> list[tuple[Attempt, Question]]:
    """Attempts with work in them that can be resumed, newest first (an untouched question isn't worth listing)."""
    rows = s.exec(select(Attempt).where(col(Attempt.status).in_(["open", "transcribed", "revealed", "graded"]))
                  .order_by(col(Attempt.started_at).desc())).all()
    return [(a, s.get(Question, a.question_id)) for a in rows
            if a.status != "open" or a.jget("captures") or a.jget("hints")]


def history(s: Session, topic: str = "", outcome: str = "") -> list[dict]:
    """Attempted questions, most recent first, each with its finished attempts (newest first)."""
    grouped: dict[str, list[Attempt]] = {}
    for a in reversed(completed(s)):
        grouped.setdefault(a.question_id, []).append(a)
    rows = []
    for qid, attempts in grouped.items():
        q = s.get(Question, qid)
        if q is None or (topic and q.topic != topic):
            continue
        passed = (attempts[0].grade_score or 0) >= gamify.PASS_MARK
        if outcome and (outcome == "passed") != passed:
            continue
        rows.append({"q": q, "attempts": attempts, "last": attempts[0], "passed": passed,
                     "best": max(a.final_score or 0 for a in attempts)})
    return rows
