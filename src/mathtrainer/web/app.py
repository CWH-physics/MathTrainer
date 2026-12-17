"""FastAPI web UI. Run with `mathtrainer` (or `python -m mathtrainer.web.app`), then open http://localhost:8000."""
from __future__ import annotations

import re
import tempfile
from pathlib import Path
from urllib.parse import urlencode

from fastapi import Depends, FastAPI, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlmodel import select
from starlette.background import BackgroundTask

from .. import config, db, gamify, practice, study, transfer
from ..capture import CaptureError
from ..courses import COURSES, topic_title
from ..ingest.load import load_all, parse_file, write_file
from ..llm import LLMError
from ..practice import PracticeError
from .render import render_md

HERE = Path(__file__).parent


class OnBreak(Exception):
    pass


def study_clock(request: Request) -> None:
    """Runs before every page and action: keeps the study clock going and holds everything during a break."""
    with db.session() as s:
        request.state.study = study.view(study.current(s))
    on_break = request.state.study and request.state.study["state"] == "break"
    if on_break and request.url.path not in ("/break", "/session/state"):
        raise OnBreak


app = FastAPI(title="MathTrainer", dependencies=[Depends(study_clock)])


@app.exception_handler(OnBreak)
def to_break(request: Request, _: OnBreak) -> Response:
    if "HX-Request" in request.headers:
        return Response(headers={"HX-Redirect": "/break"})
    return RedirectResponse("/break", status_code=303)


app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
templates = Jinja2Templates(directory=HERE / "templates")
templates.env.filters["md"] = render_md
templates.env.filters["topic"] = topic_title
templates.env.globals["rank_of"] = gamify.rank

VERDICT_LABELS = {"correct": "Correct", "minor_gaps": "Minor gaps", "major_gaps": "Major gaps", "incorrect": "Incorrect"}
templates.env.globals["verdict_labels"] = VERDICT_LABELS


def _offline(request: Request) -> bool:
    return request.cookies.get("offline") == "1"


def _page(request: Request, name: str, **ctx) -> HTMLResponse:
    """Render a template; full pages (not "_partials") also get the sidebar's profile."""
    ctx.setdefault("offline", _offline(request))
    ctx.setdefault("study", request.state.study)
    if not name.startswith("_") and "me" not in ctx:
        with db.session() as s:
            ctx["me"] = practice.profile(s)
    return templates.TemplateResponse(request, name, ctx)


def _error(request: Request, e: Exception) -> HTMLResponse:
    return _page(request, "_error.html", message=str(e))


def _attempt_ctx(s, attempt_id: int) -> dict:
    try:
        a, q = practice.get_attempt(s, attempt_id)
    except PracticeError:
        raise HTTPException(404)
    return {"a": a, "q": q, "captures": a.jget("captures"), "hints": a.jget("hints"),
            "tmeta": a.jget("transcription_meta"), "grade": a.jget("grade"),
            "theta": practice.theta_for(s, q.topic), "course": COURSES.get(q.topic),
            "counts": a.status == "rated" or (a.status != "reviewed" and practice.affects_rating(s, q))}


# ---------- menus ---------------------------------------------------------------------------------

@app.get("/", response_class=HTMLResponse)
def home(request: Request):
    with db.session() as s:
        return _page(request, "home.html", me=practice.profile(s), unfinished=practice.unfinished(s)[:3],
                     series=practice.rating_history(s))


@app.get("/revisel", response_class=HTMLResponse)
def revisel(request: Request):
    with db.session() as s:
        return _page(request, "topics.html", mode="revisel", cards=practice.topic_cards(s, in_courses=True))


@app.get("/revisel/{topic}", response_class=HTMLResponse)
def course_page(request: Request, topic: str):
    course = COURSES.get(topic)
    if course is None:
        raise HTTPException(404)
    with db.session() as s:
        theta = practice.theta_for(s, topic)
        return _page(request, "course.html", course=course, units=practice.unit_progress(s, course), theta=theta)


@app.get("/trainl", response_class=HTMLResponse)
def trainl(request: Request):
    return _page(request, "trainl.html")


@app.get("/practicel", response_class=HTMLResponse)
def practicel(request: Request):
    with db.session() as s:
        return _page(request, "topics.html", mode="practicel", cards=practice.topic_cards(s, in_courses=False))


@app.get("/history", response_class=HTMLResponse)
def history(request: Request, topic: str = "", outcome: str = ""):
    with db.session() as s:
        return _page(request, "history.html", rows=practice.history(s, topic, outcome), topics=db.topics(s),
                     unfinished=practice.unfinished(s), topic=topic, outcome=outcome)


@app.get("/history/{qid}", response_class=HTMLResponse)
def history_question(request: Request, qid: str):
    with db.session() as s:
        row = next((r for r in practice.history(s) if r["q"].id == qid), None)
        if row is None:
            raise HTTPException(404)
        return _page(request, "history_question.html", **row, counts=practice.affects_rating(s, row["q"]))


@app.post("/mode")
def set_mode(request: Request, offline: str = Form("")):
    """Switch no-wifi mode on or off, then return to the same page."""
    back = request.headers.get("referer", "/")
    if not back.startswith(str(request.base_url)):
        back = "/"
    response = RedirectResponse(back, status_code=303)
    response.set_cookie("offline", "1" if offline else "0", max_age=365 * 86400, samesite="lax", httponly=True)
    return response


# ---------- study sessions ------------------------------------------------------------------------

@app.get("/session", response_class=HTMLResponse)
def choose_session(request: Request, next: str = "/"):
    # Only ever return to one of our own question pages.
    target = next if re.match(r"/(practice|question|attempt)(?![^/?])", next) else "/"
    if request.state.study:
        return RedirectResponse(target, status_code=303)
    return _page(request, "session.html", modes=study.MODES, next=target)


@app.post("/session")
def start_session(mode: str = Form(...), next: str = Form("/")):
    with db.session() as s:
        try:
            study.start(s, mode)
        except ValueError as e:
            raise HTTPException(400, str(e))
    return RedirectResponse("/session?" + urlencode({"next": next}), status_code=303)


@app.post("/session/end")
def end_session():
    with db.session() as s:
        study.end(s)
    return RedirectResponse("/", status_code=303)


@app.get("/session/state")
def session_state(request: Request):
    """Heartbeat from open pages."""
    return request.state.study


@app.get("/break", response_class=HTMLResponse)
def break_page(request: Request):
    if request.state.study and request.state.study["state"] == "break":
        return _page(request, "break.html", me=None)
    with db.session() as s:  # over: straight on to the next question
        ss = study.current(s)
        return RedirectResponse(ss.resume_url if ss else "/", status_code=303)


# ---------- moving to another computer --------------------------------------------------------------

@app.get("/transfer", response_class=HTMLResponse)
def transfer_page(request: Request, done: bool = False):
    return _page(request, "transfer.html", done=done)


@app.get("/transfer/export")
def export_data():
    path = transfer.export_to(Path(tempfile.mkdtemp()) / "export.zip")

    def clean_up() -> None:
        path.unlink(missing_ok=True)
        path.parent.rmdir()

    name = f"MathTrainer-{db.utcnow().astimezone():%Y-%m-%d}.zip"
    return FileResponse(path, filename=name, media_type="application/zip", background=BackgroundTask(clean_up))


@app.post("/transfer/import", response_class=HTMLResponse)
def import_data(request: Request, file: UploadFile):
    # This replaces data, so refuse a form posted from some other website.
    origin = request.headers.get("origin")
    if origin and origin != str(request.base_url).rstrip("/"):
        raise HTTPException(403)
    try:
        transfer.import_from(file.file)
    except transfer.TransferError as e:
        return _page(request, "transfer.html", error=str(e))
    return RedirectResponse("/transfer?done=1", status_code=303)


# ---------- attempts ------------------------------------------------------------------------------

def _hold(request: Request, s) -> RedirectResponse | None:
    """Before showing a question: choose a session first, or take a break that is due."""
    here = request.url.path + (f"?{request.url.query}" if request.url.query else "")
    to = {"choose": "/session?" + urlencode({"next": here}), "break": "/break"}.get(study.open_question(s))
    return RedirectResponse(to, status_code=303) if to else None


@app.get("/practice")
def practice_next(request: Request, topic: str | None = None, unit: str = "", exclude: str = ""):
    with db.session() as s:
        if held := _hold(request, s):
            return held
        try:
            try:
                q = practice.next_question(s, topic or None, set(filter(None, exclude.split(","))), unit)
            except PracticeError:  # a unit can have a single question: repeating it beats an error
                q = practice.next_question(s, topic or None, unit=unit)
        except PracticeError as e:
            raise HTTPException(400, str(e))
        a = practice.start_attempt(s, q, unit)
        return RedirectResponse(f"/attempt/{a.id}", status_code=303)


@app.get("/question/{qid}/start")
def practice_specific(request: Request, qid: str):
    with db.session() as s:
        if held := _hold(request, s):
            return held
        q = s.get(db.Question, qid)
        if q is None:
            raise HTTPException(404)
        return RedirectResponse(f"/attempt/{practice.start_attempt(s, q).id}", status_code=303)


@app.get("/attempt/{attempt_id}", response_class=HTMLResponse)
def attempt_page(request: Request, attempt_id: int):
    with db.session() as s:
        ctx = _attempt_ctx(s, attempt_id)
        if ctx["a"].status not in (*gamify.DONE, "skipped"):
            if held := _hold(request, s):
                return held
        return _page(request, "attempt.html", **ctx)


@app.post("/attempt/{attempt_id}/capture", response_class=HTMLResponse)
def do_capture(request: Request, attempt_id: int):
    with db.session() as s:
        a, _ = practice.get_attempt(s, attempt_id)
        try:
            practice.add_capture(s, a)
        except (CaptureError, OSError) as e:
            return _page(request, "_captures.html", **_attempt_ctx(s, attempt_id), capture_error=str(e))
        return _page(request, "_captures.html", **_attempt_ctx(s, attempt_id))


@app.post("/attempt/{attempt_id}/upload", response_class=HTMLResponse)
async def do_upload(request: Request, attempt_id: int, file: UploadFile):
    with db.session() as s:
        a, _ = practice.get_attempt(s, attempt_id)
        try:
            practice.add_upload(s, a, file.filename or "", await file.read())
        except Exception as e:
            return _page(request, "_captures.html", **_attempt_ctx(s, attempt_id), capture_error=f"upload failed: {e}")
        return _page(request, "_captures.html", **_attempt_ctx(s, attempt_id))


@app.post("/attempt/{attempt_id}/capture/{name}/delete", response_class=HTMLResponse)
def delete_capture(request: Request, attempt_id: int, name: str):
    with db.session() as s:
        a, _ = practice.get_attempt(s, attempt_id)
        practice.remove_capture(s, a, name)
        return _page(request, "_captures.html", **_attempt_ctx(s, attempt_id))


@app.post("/attempt/{attempt_id}/hint", response_class=HTMLResponse)
async def do_hint(request: Request, attempt_id: int):
    with db.session() as s:
        a, q = practice.get_attempt(s, attempt_id)
        try:
            await practice.hint(s, a, q, offline=_offline(request))
        except PracticeError as e:
            return _error(request, e)
        return _page(request, "_hints.html", **_attempt_ctx(s, attempt_id))


@app.post("/attempt/{attempt_id}/submit", response_class=HTMLResponse)
async def do_submit(request: Request, attempt_id: int):
    with db.session() as s:
        a, q = practice.get_attempt(s, attempt_id)
        try:
            await practice.submit_and_transcribe(s, a, q)
        except (PracticeError, LLMError) as e:
            return _error(request, e)
        return _page(request, "_review.html", **_attempt_ctx(s, attempt_id))


@app.post("/attempt/{attempt_id}/grade", response_class=HTMLResponse)
async def do_grade(request: Request, attempt_id: int, transcription: str = Form("")):
    with db.session() as s:
        a, q = practice.get_attempt(s, attempt_id)
        try:
            await practice.grade(s, a, q, transcription)
        except (PracticeError, LLMError) as e:
            return _error(request, e)
        return _page(request, "_feedback.html", **_attempt_ctx(s, attempt_id))


@app.post("/attempt/{attempt_id}/dispute", response_class=HTMLResponse)
def do_dispute(request: Request, attempt_id: int, verdict: str = Form(...)):
    with db.session() as s:
        a, _ = practice.get_attempt(s, attempt_id)
        practice.dispute(s, a, verdict)
        return _page(request, "_feedback.html", **_attempt_ctx(s, attempt_id))


@app.post("/attempt/{attempt_id}/reveal", response_class=HTMLResponse)
def do_reveal(request: Request, attempt_id: int):
    with db.session() as s:
        a, _ = practice.get_attempt(s, attempt_id)
        try:
            practice.reveal_solution(s, a)
        except PracticeError as e:
            return _error(request, e)
        return _page(request, "_self_mark.html", **_attempt_ctx(s, attempt_id), swapped=True)


def _result(request: Request, s, a, q, self_difficulty: int) -> HTMLResponse:
    celebrate = practice.finish(s, a, q, self_difficulty)
    study.question_finished(s, a)
    try:
        nxt = practice.next_question(s, q.topic, {q.id}, a.unit)
        expected = practice.rating.expected(practice.theta_for(s, q.topic), nxt.rating)
    except PracticeError:
        expected = None
    return _page(request, "_result.html", **_attempt_ctx(s, a.id), celebrate=celebrate, next_expected=expected,
                 me=practice.profile(s))


@app.post("/attempt/{attempt_id}/self-mark", response_class=HTMLResponse)
def do_self_mark(request: Request, attempt_id: int, verdict: str = Form(""), self_difficulty: int = Form(3)):
    with db.session() as s:
        a, q = practice.get_attempt(s, attempt_id)
        try:
            practice.self_mark(s, a, verdict)
            return _result(request, s, a, q, self_difficulty)
        except PracticeError as e:
            return _error(request, e)


@app.post("/attempt/{attempt_id}/finish", response_class=HTMLResponse)
def do_finish(request: Request, attempt_id: int, self_difficulty: int = Form(3)):
    with db.session() as s:
        a, q = practice.get_attempt(s, attempt_id)
        try:
            return _result(request, s, a, q, self_difficulty)
        except PracticeError as e:
            return _error(request, e)


@app.post("/attempt/{attempt_id}/skip")
def do_skip(attempt_id: int):
    with db.session() as s:
        a, q = practice.get_attempt(s, attempt_id)
        try:
            practice.skip(s, a)
        except PracticeError as e:
            raise HTTPException(400, str(e))
        return RedirectResponse("/practice?" + urlencode({"topic": q.topic, "unit": a.unit, "exclude": q.id}),
                                status_code=303)


@app.post("/preview", response_class=HTMLResponse)
def preview(transcription: str = Form("")):
    return HTMLResponse(render_md(transcription))


@app.get("/captures/{name}")
def capture_file(name: str):
    path = (config.CAPTURES_DIR / name).resolve()
    if path.parent != config.CAPTURES_DIR.resolve() or not path.exists():
        raise HTTPException(404)
    return FileResponse(path)


@app.get("/questions", response_class=HTMLResponse)
def questions(request: Request):
    with db.session() as s:
        qs = s.exec(select(db.Question).order_by(db.Question.topic, db.Question.chapter, db.Question.id)).all()
        return _page(request, "questions.html", qs=qs)


@app.get("/questions/{qid}", response_class=HTMLResponse)
def question_detail(request: Request, qid: str):
    with db.session() as s:
        q = s.get(db.Question, qid)
        if q is None:
            raise HTTPException(404)
        raw = Path(q.source_path).read_text(encoding="utf-8") if q.source_path else ""
        return _page(request, "question.html", q=q, raw=raw)


@app.post("/questions/{qid}")
def question_save(qid: str, raw: str = Form(...), verify: str = Form("")):
    with db.session() as s:
        q = s.get(db.Question, qid)
        if q is None or not q.source_path:
            raise HTTPException(404)
        path = Path(q.source_path)
    path.write_text(raw.replace("\r\n", "\n"), encoding="utf-8")
    if verify:
        d = parse_file(path)
        d["verified"] = True
        write_file(path, d)
    load_all()
    return RedirectResponse(f"/questions/{qid}", status_code=303)


def main() -> None:
    import uvicorn

    uvicorn.run("mathtrainer.web.app:app", host="127.0.0.1", port=8000)


if __name__ == "__main__":
    main()
