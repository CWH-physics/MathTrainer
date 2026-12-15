"""FastAPI web UI. Run with `mathtrainer` (or `python -m mathtrainer.web.app`), then open http://localhost:8000."""
from __future__ import annotations

from pathlib import Path
from urllib.parse import urlencode

from fastapi import FastAPI, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlmodel import select

from .. import config, db, practice
from ..capture import CaptureError
from ..ingest.load import load_all, parse_file, write_file
from ..llm import LLMError
from ..practice import PracticeError
from .render import render_md

HERE = Path(__file__).parent
app = FastAPI(title="MathTrainer")
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
templates = Jinja2Templates(directory=HERE / "templates")
templates.env.filters["md"] = render_md
templates.env.filters["title"] = lambda s: s.replace("_", " ").title() if isinstance(s, str) else s

VERDICT_LABELS = {"correct": "Correct", "minor_gaps": "Minor gaps", "major_gaps": "Major gaps", "incorrect": "Incorrect"}
templates.env.globals["verdict_labels"] = VERDICT_LABELS


def _page(request: Request, name: str, **ctx) -> HTMLResponse:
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
            "theta": practice.theta_for(s, q.topic)}


@app.get("/", response_class=HTMLResponse)
def home(request: Request):
    with db.session() as s:
        return _page(request, "dashboard.html", d=practice.dashboard(s))


@app.get("/practice")
def practice_next(topic: str | None = None, exclude: str = ""):
    with db.session() as s:
        try:
            q = practice.next_question(s, topic or None, set(filter(None, exclude.split(","))))
        except PracticeError as e:
            raise HTTPException(400, str(e))
        a = practice.start_attempt(s, q)
        return RedirectResponse(f"/attempt/{a.id}", status_code=303)


@app.get("/question/{qid}/start")
def practice_specific(qid: str):
    with db.session() as s:
        q = s.get(db.Question, qid)
        if q is None:
            raise HTTPException(404)
        return RedirectResponse(f"/attempt/{practice.start_attempt(s, q).id}", status_code=303)


@app.get("/attempt/{attempt_id}", response_class=HTMLResponse)
def attempt_page(request: Request, attempt_id: int):
    with db.session() as s:
        return _page(request, "attempt.html", **_attempt_ctx(s, attempt_id))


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
            await practice.hint(s, a, q)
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


@app.post("/attempt/{attempt_id}/finish", response_class=HTMLResponse)
def do_finish(request: Request, attempt_id: int, self_difficulty: int = Form(3)):
    with db.session() as s:
        a, q = practice.get_attempt(s, attempt_id)
        try:
            u = practice.finish(s, a, q, self_difficulty)
        except PracticeError as e:
            return _error(request, e)
        nxt = practice.next_question(s, q.topic, {q.id})
        return _page(request, "_result.html", **_attempt_ctx(s, attempt_id), u=u,
                     next_expected=practice.rating.expected(practice.theta_for(s, q.topic), nxt.rating))


@app.post("/attempt/{attempt_id}/skip")
def do_skip(attempt_id: int):
    with db.session() as s:
        a, q = practice.get_attempt(s, attempt_id)
        practice.skip(s, a)
        return RedirectResponse("/practice?" + urlencode({"topic": q.topic, "exclude": q.id}), status_code=303)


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
        qs = s.exec(select(db.Question).order_by(db.Question.chapter, db.Question.id)).all()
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
