"""Study sessions: a clock for time spent studying, with enforced breaks.

    work --(time met AND a question just finished)--> review --(2 minutes)--> break --(time up)--> work

State lives in the database and moves on lazily: every call to `current` brings it up to date, so it
survives page reloads and restarts. Pages send a heartbeat while open, and only time between heartbeats counts
as study, so closing the app or putting the PC to sleep pauses the clock.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Optional
from urllib.parse import urlencode

from sqlmodel import Field, Session, SQLModel, col, select

from . import db
from .db import Attempt


@dataclass(frozen=True)
class Mode:
    name: str
    work_min: int
    break_min: int
    blurb: str


MODES = {
    "lemma": Mode("Lemma", 25, 5, "Short and sharp. Good for getting started."),
    "proposition": Mode("Proposition", 50, 10, "Enough time to get into a topic."),
    "theorem": Mode("Theorem", 180, 30, "A long haul, with a proper rest after it."),
}
REVIEW = timedelta(minutes=2)
MAX_GAP = timedelta(minutes=5)   # a longer silence between heartbeats means you were away: not counted
STALE = timedelta(hours=2)       # away this long and the session is over

_lock = threading.Lock()


class StudySession(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    mode: str
    state: str = "work"             # work | review | break | ended
    worked: float = 0.0             # seconds studied since the last break
    total: float = 0.0              # seconds studied in the whole session
    last_seen: datetime = Field(default_factory=db.utcnow)
    until: Optional[datetime] = None  # when the review or break ends
    between: bool = False           # a question has just been finished and no new one opened
    resume_url: str = "/"           # gives the next question after the break
    started_at: datetime = Field(default_factory=db.utcnow)


def _advance(ss: StudySession, now: datetime) -> None:
    mode = MODES[ss.mode]
    if ss.state == "work":
        gap = now - ss.last_seen
        if gap > STALE:
            ss.state = "ended"
            return
        if timedelta(0) < gap <= MAX_GAP:
            ss.worked += gap.total_seconds()
            ss.total += gap.total_seconds()
        ss.last_seen = now
        if ss.between and ss.worked >= mode.work_min * 60:
            ss.state, ss.until = "review", now + REVIEW
    if ss.state == "review" and now >= ss.until:
        ss.state, ss.until = "break", ss.until + timedelta(minutes=mode.break_min)
    if ss.state == "break" and now >= ss.until:
        if now - ss.until > STALE:
            ss.state = "ended"
        else:
            ss.state, ss.worked, ss.between, ss.last_seen, ss.until = "work", 0.0, False, now, None


def current(s: Session) -> StudySession | None:
    """The active session, brought up to date, or None."""
    with _lock:
        ss = s.exec(select(StudySession).where(StudySession.state != "ended")
                    .order_by(col(StudySession.id).desc())).first()
        if ss is None:
            return None
        s.refresh(ss)
        _advance(ss, db.utcnow())
        s.add(ss)
        s.commit()
        return None if ss.state == "ended" else ss


def start(s: Session, mode: str) -> StudySession:
    if mode not in MODES:
        raise ValueError(f"unknown session type {mode}")
    ss = current(s)
    if ss is None:
        ss = StudySession(mode=mode, started_at=db.utcnow(), last_seen=db.utcnow())
        s.add(ss)
        s.commit()
    return ss


def end(s: Session) -> None:
    """Stop for now. Only while working: an owed or running break can't be dodged by restarting."""
    ss = current(s)
    if ss and ss.state == "work":
        ss.state = "ended"
        s.add(ss)
        s.commit()


def question_finished(s: Session, a: Attempt) -> None:
    ss = current(s)
    if ss and ss.state == "work":
        ss.between = True
        ss.resume_url = "/practice?" + urlencode({"topic": a.topic, "unit": a.unit, "exclude": a.question_id})
        s.add(ss)
        s.commit()
        current(s)


def open_question(s: Session) -> str:
    """Called before any question is shown. Returns "ok", "choose" (no session yet) or "break" (one is due)."""
    ss = current(s)
    if ss is None:
        return "choose"
    if ss.state == "review":  # moving on ends the review early
        ss.state, ss.until = "break", db.utcnow() + timedelta(minutes=MODES[ss.mode].break_min)
    ss.between = False
    s.add(ss)
    s.commit()
    return "break" if ss.state == "break" else "ok"


def view(ss: StudySession | None) -> dict | None:
    """What the clock needs. `left` is negative once the work time is met but a question is still open."""
    if ss is None:
        return None
    mode = MODES[ss.mode]
    length = {"work": mode.work_min * 60, "review": REVIEW.total_seconds(), "break": mode.break_min * 60}[ss.state]
    left = length - ss.worked if ss.state == "work" else (ss.until - db.utcnow()).total_seconds()
    return {"name": mode.name, "state": ss.state, "length": length, "left": round(left, 1), "total": round(ss.total),
            "break_min": mode.break_min}
