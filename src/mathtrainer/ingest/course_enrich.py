"""Course ingestion, step 2: turn candidate problems into question files that follow the lecture notes.

Usage: python -m mathtrainer.ingest.course_enrich [--total 90] [--max-usage 0.85]
Then:  python -m mathtrainer.ingest.load

For each unit of the course:
1. Select: pick a varied set of candidates that practise what the notes teach. The past paper is given only
   as an exclusion list, so it stays unseen for use as a mock.
2. Write: adapt each problem to the notes' notation and SI, add a short background intro for anything the notes
   leave out or only mention, and write the solution and hint ladder.
3. Check: an independent pass re-derives the answer and corrects the solution if needed.
Results are cached per question, so a run that stops at the usage ceiling can simply be repeated.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import re
import statistics

import pymupdf

from .. import config, llm
from ..courses import EM1, Unit
from .course_candidates import BOOK_TITLES, EM, NOTES, OUT, _text, cached, render
from .load import parse_file, write_file

PAST_PAPER = EM / "examplepaper_do_not_use_questions_from_here.pdf"
QUESTIONS = config.QUESTIONS_DIR / "em1"

SELECT_SYSTEM = "You design problem sets for a second-year university electromagnetism course."
SELECT = {
    "type": "object",
    "properties": {"chosen": {"type": "array", "items": {"type": "string"},
                              "description": "candidate ids in the order a student should meet them"}},
    "required": ["chosen"],
}

COVERAGE = ("judged against the index of the WHOLE course, not just this unit: covered = the notes teach everything "
            "needed, in any section; brief = something needed is only marked (brief); beyond = something needed is "
            "in no section. Routine algebra, calculus and first-year mechanics don't count")

WRITE_SYSTEM = (
    "You are an expert physics tutor preparing revision questions for a second-year university student. The lecture "
    "notes define the course. Use their notation, sign conventions and SI units throughout. Write Markdown with "
    "KaTeX-compatible LaTeX ($...$ inline, $$...$$ display; no \\label, \\ref or custom macros). Be correct first, "
    "then concise. Never refer to figures, equation numbers or examples that the student cannot see, except "
    "equation numbers in their own notes, written like 'notes eq. (2.66)'."
)
WRITE = {
    "type": "object",
    "properties": {
        "statement": {"type": "string", "description": "the question, self-contained, in SI and the notes' notation; "
                      "keep the original physics and difficulty; describe any figure in words; sub-parts as (a), (b)"},
        "coverage": {"type": "string", "enum": ["covered", "brief", "beyond"],
                     "description": COVERAGE},
        "background": {"type": "string", "description": "empty if covered. Otherwise 60-180 words introducing only the "
                       "missing ideas and formulas, linked to what the notes do teach, without giving away the answer"},
        "notes_ref": {"type": "string", "description": "where to look, e.g. 'Notes section 2.4.1, eqs (2.65)-(2.69)'; "
                      "empty if not in the notes"},
        "reference_solution": {"type": "string", "description": "complete worked solution covering every part"},
        "hints": {"type": "array", "items": {"type": "string"}, "minItems": 3, "maxItems": 3,
                  "description": "[gentle nudge, key idea or law, outline of the method]; never the full solution"},
        "difficulty": {"type": "integer", "minimum": 1, "maximum": 5,
                       "description": "1 routine .. 5 very hard, for this student"},
        "subtopics": {"type": "array", "items": {"type": "string"}, "description": "1-3 snake_case tags"},
    },
    "required": ["statement", "coverage", "background", "notes_ref", "reference_solution", "hints", "difficulty",
                 "subtopics"],
}

CHECK_SYSTEM = (
    "You check physics solutions before students see them. Work the problem out yourself first, then compare. Look for "
    "wrong factors, signs, directions, units, limits and numerical values, for statements that are ambiguous or "
    "missing data, and for a background section or hint that is false. Ignore style. Also check the background against "
    "the index of the student's lecture notes: it should introduce only what the notes leave out or mention briefly. "
    "Anything the notes teach in another section needs only a pointer to that section."
)
CHECK = {
    "type": "object",
    "properties": {
        "problems_found": {"type": "array", "items": {"type": "string"}, "description": "real errors only; empty if none"},
        "usable": {"type": "boolean", "description": "false if the question itself is broken and can't be repaired"},
        "fixed_statement": {"type": "string", "description": "corrected full statement, or '' if fine"},
        "coverage": {"type": "string", "enum": ["covered", "brief", "beyond"], "description": COVERAGE},
        "background": {"type": "string", "description": "the background to show: '' if covered; otherwise under 180 words on "
                       "only what is missing. It must not claim something is absent from the notes if the index has it"},
        "notes_ref": {"type": "string", "description": "where in the notes to look, across all sections, e.g. 'Notes "
                      "section 2.6.1, eqs (2.117)-(2.120); delta function in section 1.3'. '' if nowhere. Say only "
                      "where things are, not what is missing"},
        "fixed_solution": {"type": "string", "description": "corrected full solution, or '' if fine"},
    },
    "required": ["problems_found", "usable", "fixed_statement", "coverage", "background", "notes_ref", "fixed_solution"],
}


INDEX = {
    "type": "object",
    "properties": {"index": {"type": "string", "description": "Markdown list, one entry per numbered section"}},
    "required": ["index"],
}


async def notes_index() -> str:
    """What the whole course teaches and where, so a question can draw on sections outside its own unit."""
    r = await cached("notes_index", asyncio.Semaphore(1), (
        "Make an index of these lecture notes for deciding whether the course teaches a given idea. For every "
        "numbered section list each concept, law, result, worked example and formula it contains, with equation "
        "numbers. Mark anything that is only stated or mentioned in passing with '(brief)'. Include nothing that is "
        f"not in the notes. At most 2500 words.\n\n{_text(NOTES, 1, 95)}"),
        INDEX, system="You index lecture notes accurately.", model=config.MODEL, effort="medium")
    return r["index"]


def _id(c: dict) -> str:
    return re.sub(r"[^a-z0-9]+", "_", f"em1_{c['book']}_{c['number']}".lower()).strip("_")


def _notes(unit: Unit) -> str:
    if unit.notes_pages == (0, 0):
        return ("(The notes do not cover this unit. The closest material is section 4.5, reflection of waves from a "
                "perfect conductor, and section 4.2, the wave equation.)\n" + _text(NOTES, 87, 89))
    return _text(NOTES, *unit.notes_pages)


def quota(total: int, pools: dict[str, int]) -> dict[str, int]:
    """Share the total evenly across units, passing on what small pools can't fill."""
    out = {u: 0 for u in pools}
    while sum(out.values()) < total and any(out[u] < pools[u] for u in pools):
        for u in pools:
            if out[u] < pools[u] and sum(out.values()) < total:
                out[u] += 1
    return out


async def select(unit: Unit, pool: list[dict], n: int, taken: list[str], sem: asyncio.Semaphore) -> list[dict]:
    listing = "\n\n".join(f"### {_id(c)} (difficulty {c['difficulty']}, {BOOK_TITLES[c['book']]})\n{c['statement']}"
                          for c in pool)
    r = await cached(f"select_{unit.slug}_{n}", sem, (
        f"Choose {n} problems for the unit '{unit.title}'.\n"
        "- They should practise what the notes below teach, in a sensible order, each testing something different.\n"
        "- Mix difficulty: about a third routine, a third standard and a third challenging.\n"
        "- Use several of the books where the quality allows, including Jackson and Purcell.\n"
        "- A problem may need a little physics beyond the notes if it can be introduced in a short paragraph.\n"
        "- Exclude anything that repeats or closely resembles a question on the past paper below. The student is "
        "saving that paper as a mock exam.\n"
        + (f"- Already chosen, so keep them in your list: {', '.join(taken)}\n" if taken else "")
        + f"\n## Notes\n{_notes(unit)}\n\n## Past paper (exclusions only)\n{_text(PAST_PAPER, 3, 5)}\n\n"
        f"## Candidates\n{listing}"), SELECT, system=SELECT_SYSTEM, model=config.MODEL, effort="medium")
    by_id = {_id(c): c for c in pool}
    ids = list(dict.fromkeys(taken + [i for i in r["chosen"] if i in by_id]))
    return [by_id[i] for i in ids[:max(n, len(taken))]]


def over_budget(max_usage: float) -> bool:
    return max(llm.usage.values(), default=0) >= max_usage


async def write(unit: Unit, c: dict, slots: asyncio.Semaphore, max_usage: float) -> str:
    """Write and check one question. Holding a slot throughout means each question is finished before another
    starts, and that the usage ceiling is tested when work actually begins rather than when it is queued."""
    if (QUESTIONS / f"{_id(c)}.md").exists():
        return "kept"
    async with slots:
        return "stopped at usage ceiling" if over_budget(max_usage) else await _write(unit, c)


async def _write(unit: Unit, c: dict) -> str:
    qid, path, sem = _id(c), QUESTIONS / f"{_id(c)}.md", asyncio.Semaphore(1)
    pages = range(unit.notes_pages[0], unit.notes_pages[1] + 1) if unit.notes_pages != (0, 0) else range(87, 90)
    extra = "\nThis unit is not in the notes, so coverage is 'beyond' and a background section is required." \
        if unit.notes_pages == (0, 0) else ""
    index = await notes_index()
    r = await cached(f"write_{qid}", sem, (
        f"## Index of the whole course\n{index}\n\nThe images are the lecture notes for the unit '{unit.title}'.{extra}\n\n## Problem {c['number']} from "
        f"{BOOK_TITLES[c['book']]}\n{c['statement']}\n\n## Printed answer\n{c.get('book_answer') or '(none)'}\n\n"
        "Write this up as a revision question that follows on from the notes."),
        WRITE, system=WRITE_SYSTEM, images=render(NOTES, pages, dpi=90), model=config.MODEL, effort="medium")
    k = await cached(f"check_{qid}", sem, (
        f"## Index of the student's lecture notes\n{index}\n\n## Question\n{r['statement']}\n\n## Background shown to the student\n{r['background'] or '(none)'}\n\n"
        f"## Printed answer from the book\n{c.get('book_answer') or '(none)'}\n\n"
        f"## Solution to check\n{r['reference_solution']}\n\n## Hints\n" + "\n".join(r["hints"])),
        CHECK, system=CHECK_SYSTEM, model=config.MODEL, effort="medium")
    if not k["usable"]:
        print(f"  DROPPED {qid}: {k['problems_found']}", flush=True)
        return "dropped"
    if k["problems_found"]:
        print(f"  fixed {qid}: {k['problems_found']}", flush=True)
    chapter = re.match(r"\d+", c["number"])
    write_file(path, {
        "id": qid, "book": BOOK_TITLES[c["book"]] + (", written from the text" if c["book"] == "purcell" else ""),
        "chapter": int(chapter.group()) if chapter else 0, "exercise": c["number"], "page": c["page"],
        "topic": EM1.topic, "unit": unit.slug, "subtopics": r["subtopics"], "difficulty_prior": r["difficulty"],
        "notes_ref": k["notes_ref"], "coverage": k["coverage"],
        "has_book_answer": bool(c.get("book_answer")), "verified": False,
        "background": k["background"] if k["coverage"] != "covered" else "",
        "statement": k["fixed_statement"] or r["statement"], "book_answer": c.get("book_answer", ""),
        "reference_solution": k["fixed_solution"] or r["reference_solution"], "hints": r["hints"],
    })
    return "written"


async def run(total: int, max_usage: float) -> None:
    pymupdf.TOOLS.mupdf_display_errors(False)
    candidates = [c for c in json.loads((OUT / "candidates.json").read_text(encoding="utf-8")) if c["self_contained"]]
    pools = {u.slug: [c for c in candidates if c["unit"] == u.slug] for u in EM1.units}
    existing = {f.stem: parse_file(f)["unit"] for f in QUESTIONS.glob("*.md")}
    want = quota(total, {u: len(p) for u, p in pools.items()})
    sem, slots = asyncio.Semaphore(5), asyncio.Semaphore(5)

    await notes_index()

    async def unit_job(u: Unit) -> list[str]:
        if not want[u.slug]:
            return []
        taken = [i for i, unit in existing.items() if unit == u.slug]
        chosen = await select(u, pools[u.slug], want[u.slug], taken, sem)
        out = await asyncio.gather(*(write(u, c, slots, max_usage) for c in chosen), return_exceptions=True)
        for c, r in zip(chosen, out):
            if isinstance(r, Exception):
                print(f"  FAILED {_id(c)}: {r}", flush=True)
        return ["failed" if isinstance(r, Exception) else r for r in out]

    results = [x for r in await asyncio.gather(*(unit_job(u) for u in EM1.units)) for x in r]
    levels = [parse_file(f)["difficulty_prior"] for f in QUESTIONS.glob("*.md")]
    print({k: results.count(k) for k in sorted(set(results))}, f"| {len(levels)} questions, mean difficulty "
          f"{statistics.mean(levels) if levels else 0:.1f} | usage {llm.usage}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--total", type=int, default=90)
    ap.add_argument("--max-usage", type=float, default=0.7,
                    help="stop starting new questions once this fraction of either usage window is spent")
    args = ap.parse_args()
    asyncio.run(run(args.total, args.max_usage))
