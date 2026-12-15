"""Step 1 of ingestion: transcribe exercises and selected answers from rendered pages with Claude.

Usage: python -m mathtrainer.ingest.extract_questions gallian
Writes data/pages/<book>/exercises.json and answers.json (cached; delete to redo).
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

from .. import config
from ..llm import run_structured
from .render_pages import BOOKS, Book, answer_start_page, exercise_pages, render

SYSTEM = (
    "You transcribe mathematics textbook pages into Markdown with LaTeX. Use $...$ for inline maths and "
    "$$...$$ for display maths, valid for KaTeX. Transcribe faithfully: never paraphrase, solve or add anything. "
    "Keep sub-parts as a Markdown list labelled (a), (b), ... Use standard notation, e.g. $\\mathbb{Z}$, $U(n)$, "
    "$D_4$, $\\langle a \\rangle$, $|a|$, $a^{-1}$, $S_n$, $A_n$."
)

EX_SCHEMA = {
    "type": "object",
    "properties": {
        "exercises": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "exercise": {"type": "string", "description": "exercise number as printed, e.g. '12'"},
                    "statement": {"type": "string"},
                    "needs_figure": {"type": "boolean", "description": "relies on a figure/table not reproducible in text"},
                    "refers_to_other_exercise": {"type": "boolean"},
                    "is_proof": {"type": "boolean", "description": "asks for a proof rather than a computation"},
                    "difficulty": {"type": "integer", "minimum": 1, "maximum": 5,
                                   "description": "1 routine .. 5 very hard, for a 2nd-year undergraduate"},
                },
                "required": ["exercise", "statement", "needs_figure", "refers_to_other_exercise", "is_proof", "difficulty"],
            },
        }
    },
    "required": ["exercises"],
}

ANS_SCHEMA = {
    "type": "object",
    "properties": {
        "continuation_of_previous": {"type": "string",
                                     "description": "text at the top that finishes the previous page's last answer, else ''"},
        "answers": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"chapter": {"type": "integer"}, "exercise": {"type": "string"}, "answer": {"type": "string"}},
                "required": ["chapter", "exercise", "answer"],
            },
        },
    },
    "required": ["continuation_of_previous", "answers"],
}


async def _extract_page(book: Book, chapter: int, page: Path, nxt: Path | None, sem: asyncio.Semaphore) -> list[dict]:
    prompt = (
        f"Image 1 is a page from the Exercises section of Chapter {chapter} of {book.title}."
        + (" Image 2 is the following page, given only so you can finish exercises that run over the page break."
           if nxt else "")
        + "\nExtract every exercise whose number STARTS on image 1. Skip text at the top of image 1 that continues "
        "an exercise from an earlier page, skip anything from the next chapter, and skip 'Computer Exercises', "
        "historical notes, biographies and reading lists. If image 1 has no exercises, return an empty list."
    )
    async with sem:
        r = await run_structured(prompt, EX_SCHEMA, system=SYSTEM, images=[page] + ([nxt] if nxt else []),
                                 model=config.FAST_MODEL)
    for e in r["exercises"]:
        e["chapter"], e["page"] = chapter, int(page.stem[1:])
    print(f"  ch{chapter} {page.name}: {[e['exercise'] for e in r['exercises']]}", flush=True)
    return r["exercises"]


async def extract_exercises(book: Book) -> list[dict]:
    sem = asyncio.Semaphore(4)
    tasks = []
    for chapter, pages in exercise_pages(book).items():
        paths = render(book, pages)
        for i, p in enumerate(paths):
            tasks.append(_extract_page(book, chapter, p, paths[i + 1] if i + 1 < len(paths) else None, sem))
    results = await asyncio.gather(*tasks)
    seen: dict[tuple[int, str], dict] = {}
    for ex in (e for r in results for e in r):
        seen.setdefault((ex["chapter"], ex["exercise"]), ex)  # first page wins
    return sorted(seen.values(), key=lambda e: (e["chapter"], int("".join(c for c in e["exercise"] if c.isdigit()) or 0)))


async def extract_answers(book: Book, max_pages: int = 25) -> list[dict]:
    """Walk the answers section page by page (sequential: chapter context carries over)."""
    start = answer_start_page(book)
    last_ch = max(book.chapters)
    answers: list[dict] = []
    chapter = 0
    for p in range(start, start + max_pages):
        [path] = render(book, [p])
        prompt = (
            f"This page is from the 'Selected Answers' section of {book.title}. The previous page ended in "
            f"Chapter {chapter}. Chapter headings may appear on this page. Transcribe every answer with its "
            "chapter and exercise number. Put text at the top that finishes the previous page's last answer "
            "in continuation_of_previous."
        )
        r = await run_structured(prompt, ANS_SCHEMA, system=SYSTEM, images=[path], model=config.FAST_MODEL)
        if r["continuation_of_previous"] and answers:
            answers[-1]["answer"] += "\n" + r["continuation_of_previous"]
        answers.extend(r["answers"])
        if r["answers"]:
            chapter = max(chapter, max(a["chapter"] for a in r["answers"]))
        print(f"  answers p{p}: chapter now {chapter}, {len(r['answers'])} answers", flush=True)
        if chapter > last_ch:
            break
    return [a for a in answers if a["chapter"] in book.chapters]


def main(book_key: str) -> None:
    book = BOOKS[book_key]
    out = config.PAGES_DIR / book.key
    out.mkdir(parents=True, exist_ok=True)
    ex_path, ans_path = out / "exercises.json", out / "answers.json"
    if not ex_path.exists():
        print("extracting exercises ...")
        ex_path.write_text(json.dumps(asyncio.run(extract_exercises(book)), indent=1), encoding="utf-8")
    if not ans_path.exists():
        print("extracting selected answers ...")
        ans_path.write_text(json.dumps(asyncio.run(extract_answers(book)), indent=1), encoding="utf-8")
    ex = json.loads(ex_path.read_text(encoding="utf-8"))
    ans = json.loads(ans_path.read_text(encoding="utf-8"))
    print(f"{len(ex)} exercises, {len(ans)} answers -> {out}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "gallian")
