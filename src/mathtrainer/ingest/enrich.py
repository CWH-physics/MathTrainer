"""Step 2 of ingestion: pick a POC subset, write reference solutions + hint ladders, emit question .md files.

Usage: python -m mathtrainer.ingest.enrich gallian [--per-chapter 9] [--force]
Then:  python -m mathtrainer.ingest.load
"""
from __future__ import annotations

import argparse
import asyncio
import json
import re

from .. import config
from ..llm import run_structured
from .load import write_file
from .render_pages import BOOKS, Book

SYSTEM = (
    "You are an expert mathematics tutor preparing exercise material for a second-year university student. "
    "Write in Markdown with KaTeX-compatible LaTeX ($...$ inline, $$...$$ display). Be rigorous and concise."
)

SCHEMA = {
    "type": "object",
    "properties": {
        "reference_solution": {"type": "string",
                               "description": "complete, rigorous model solution; cover every sub-part"},
        "hints": {"type": "array", "items": {"type": "string"}, "minItems": 3, "maxItems": 3,
                  "description": "[gentle nudge, key idea or lemma, proof outline]; never the full solution"},
        "difficulty": {"type": "integer", "minimum": 1, "maximum": 5,
                       "description": "1 routine .. 5 very hard, for a 2nd-year maths undergraduate"},
        "subtopics": {"type": "array", "items": {"type": "string"},
                      "description": "1-3 snake_case tags, e.g. cyclic_groups, subgroup_tests"},
        "book_answer_consistent": {"type": "boolean",
                                   "description": "false if the printed book answer looks wrong or mismatched"},
    },
    "required": ["reference_solution", "hints", "difficulty", "subtopics", "book_answer_consistent"],
}


def _num(e: str) -> int:
    return int(re.sub(r"\D", "", e) or 0)


def select_subset(exercises: list[dict], book: Book, per_chapter: int) -> list[dict]:
    """Self-contained exercises, stratified by difficulty and skewed towards the harder (proof) ones.

    Quotas per chapter: ~20% routine (1), ~30% standard (2), ~50% harder (3+), spread through the chapter.
    """
    quotas = {1: round(per_chapter * 0.2), 2: round(per_chapter * 0.3)}
    quotas[3] = per_chapter - quotas[1] - quotas[2]
    chosen = []
    for ch in book.chapters:
        pool = [e for e in exercises if e["chapter"] == ch and not e["needs_figure"]
                and not e["refers_to_other_exercise"] and len(e["statement"]) > 20]
        picked: list[dict] = []
        for level in (3, 2, 1):  # fill hard quota first; any shortfall rolls down to easier levels
            tier = [e for e in pool if min(e["difficulty"], 3) == level and e not in picked]
            tier.sort(key=lambda e: (not e["is_proof"], _num(e["exercise"])))
            want = quotas[level] + (sum(quotas[l] for l in quotas if l > level) - sum(
                1 for e in picked if min(e["difficulty"], 3) > level))
            if len(tier) > want > 0:  # spread through the chapter rather than taking the first few
                step = len(tier) / want
                tier = sorted(tier, key=lambda e: _num(e["exercise"]))
                tier = [tier[int(i * step)] for i in range(want)]
            picked += tier[:max(want, 0)]
        chosen += picked
    return chosen


async def _enrich(book: Book, e: dict, sem: asyncio.Semaphore, force: bool) -> None:
    qid = f"{book.key}_ch{e['chapter']:02d}_ex{_num(e['exercise']):02d}"
    path = config.QUESTIONS_DIR / book.key / f"{qid}.md"
    if path.exists() and not force:
        return
    prompt = (
        f"Exercise {e['exercise']}, Chapter {e['chapter']} ({book.chapters[e['chapter']].replace('_', ' ')}) "
        f"of {book.title}.\n\n## Exercise\n{e['statement']}\n\n"
        f"## Printed answer from the back of the book\n{e.get('book_answer') or '(none)'}\n\n"
        "Write a reference solution that uses only material up to this chapter of the book, a three-step hint "
        "ladder, a difficulty rating and subtopic tags."
    )
    async with sem:
        r = await run_structured(prompt, SCHEMA, system=SYSTEM, model=config.MODEL)
    write_file(path, {
        "id": qid, "book": book.title, "chapter": e["chapter"], "exercise": e["exercise"], "page": e["page"],
        "topic": book.topic, "subtopics": r["subtopics"], "difficulty_prior": r["difficulty"],
        "has_book_answer": bool(e.get("book_answer")), "verified": False,
        "statement": e["statement"], "book_answer": e.get("book_answer", ""),
        "reference_solution": r["reference_solution"]
        + ("" if r["book_answer_consistent"] else "\n\n> **Check:** the model flagged the printed answer as inconsistent."),
        "hints": r["hints"],
    })
    print(f"  {qid}: difficulty {r['difficulty']}", flush=True)


async def run(book: Book, per_chapter: int, force: bool) -> None:
    d = config.PAGES_DIR / book.key
    exercises = json.loads((d / "exercises.json").read_text(encoding="utf-8"))
    answers = {(a["chapter"], str(_num(a["exercise"]))): a["answer"]
               for a in json.loads((d / "answers.json").read_text(encoding="utf-8"))}
    for e in exercises:
        e["book_answer"] = answers.get((e["chapter"], str(_num(e["exercise"]))), "")
    subset = select_subset(exercises, book, per_chapter)
    print(f"enriching {len(subset)} of {len(exercises)} exercises ...")
    sem = asyncio.Semaphore(4)
    results = await asyncio.gather(*(_enrich(book, e, sem, force) for e in subset), return_exceptions=True)
    for e, r in zip(subset, results):
        if isinstance(r, Exception):
            print(f"  FAILED ch{e['chapter']} ex{e['exercise']}: {r}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("book", nargs="?", default="gallian")
    ap.add_argument("--per-chapter", type=int, default=9)
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args()
    asyncio.run(run(BOOKS[a.book], a.per_chapter, a.force))


if __name__ == "__main__":
    main()
