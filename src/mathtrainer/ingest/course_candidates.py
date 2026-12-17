"""Course ingestion, step 1: gather candidate problems for a course from its textbooks.

Usage: python -m mathtrainer.ingest.course_candidates
Writes data/pages/em1/candidates.json (per-call results are cached in data/pages/em1/cache, so it can resume).

Sources for Electromagnetism 1 (data/Otherreasources/EM):
- Griffiths (3rd ed.) and Grant & Phillips (2nd ed.): end-of-section/chapter problems, with the printed
  Grant & Phillips solutions.
- Jackson (1st ed.): graduate level and in Gaussian units, so only problems accessible from the notes.
- Purcell: this copy has no problem sets, so problems are written from its worked derivations.
The past paper in that folder is never a source of questions (see course_enrich.py).
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pymupdf

from .. import config, llm
from ..courses import EM1
from ..llm import run_structured

EM = config.DATA / "Otherreasources" / "EM"
OUT = config.PAGES_DIR / "em1"
GRIFFITHS = EM / "David Griffiths Electrodynamics_text.pdf"
GRANT = EM / "grant_ian_s_phillips_wr_electromagnetism.pdf"
JACKSON = EM / "Jackson-ClassicalElectrodynamics.pdf"
PURCELL = EM / "purcell.pdf"
NOTES = EM / "combined notes.pdf"

BOOK_TITLES = {
    "griffiths": "Griffiths, Introduction to Electrodynamics (3e)",
    "grant": "Grant & Phillips, Electromagnetism (2e)",
    "jackson": "Jackson, Classical Electrodynamics (1e)",
    "purcell": "Purcell, Electricity and Magnetism (1965)",
}

# PDF pages of Griffiths holding problems on material in the notes.
GRIFFITHS_PAGES = [
    31, 32, 34, 36, 38, 40, 44, 49, 52, 54, 58, 61, 65, 68, 70, 71, 72, 73,          # vector calculus, delta
    79, 80, 85, 91, 95, 98, 102, 103, 106, 109, 117, 119, 122, 123, 124, 125,        # electrostatics
    142, 143, 165, 167, 170, 171,                                                    # images, multipoles
    179, 181, 185, 186, 189, 193, 195, 200, 201, 206, 212, 214,                      # dielectrics
    230, 235, 236, 247, 248, 255, 258, 262, 263, 264, 268,                           # magnetostatics
    275, 279, 281, 284, 288, 290, 293, 297, 299, 300,                                # magnetic media
    306, 309, 315, 321, 325, 331, 332, 340, 341, 343, 353, 355,                      # induction, Maxwell
    365, 383, 386, 390, 396, 398, 402, 408, 412, 414, 420, 424, 427, 428, 429,       # energy, waves
    434, 435, 436, 438, 549, 550,                                                    # gauge, relativity
]
# Chapter -> PDF pages (book page + 18 for Grant & Phillips, + 19 for Jackson).
GRANT_PAGES = {1: (64, 66), 2: (100, 102), 3: (127, 129), 4: (181, 183), 5: (227, 229), 6: (268, 270),
               10: (380, 382), 11: (424, 426), 12: (448, 450), 14: (494, 494)}
GRANT_SOLUTIONS = (515, 535)
JACKSON_PAGES = {1: (42, 44), 2: (70, 72), 4: (147, 150), 5: (184, 187), 6: (217, 220), 7: (250, 253), 8: (283, 286)}
# Purcell section -> PDF pages of the derivation.
PURCELL_SECTIONS = {
    "2.6 Uniformly charged disk": (42, 46), "2.7 The force on a surface charge": (47, 48),
    "3.2 Conductors in the electrostatic field": (70, 74), "4.2-4.3 Stationary currents and Ohm's law": (91, 95),
    "6.5 Fields of rings and coils": (155, 157), "6.6 Change in B at a current sheet": (157, 159),
    "6.9 The Hall effect": (165, 167), "7.10 Energy stored in the magnetic field": (191, 192),
    "7.12 The displacement current": (195, 197), "9.10 The field of a polarized sphere": (242, 245),
    "9.17 The bound-charge current": (257, 259), "10.3-10.4 Current loops and the force on a dipole": (270, 275),
    "10.9 The field of a permanent magnet": (289, 291),
}

UNIT_GUIDE = "\n".join(f"- {u.slug}: {u.title}" + (f" (notes section {u.section})" if u.section else "")
                       for u in EM1.units)

SYSTEM = (
    "You prepare physics problems from textbooks for a second-year electromagnetism course. Write Markdown with "
    "KaTeX-compatible LaTeX ($...$ inline, $$...$$ display). Transcribe problems faithfully and never solve them. "
    "If a problem relies on a figure, describe the figure completely in words inside the statement so that it "
    "can be attempted without it. If it refers to a worked example or another problem, add the facts it needs."
)

SCHEMA = {
    "type": "object",
    "properties": {"problems": {"type": "array", "items": {
        "type": "object",
        "properties": {
            "number": {"type": "string", "description": "problem number as printed, e.g. '4.15'"},
            "statement": {"type": "string"},
            "unit": {"type": "string", "enum": [u.slug for u in EM1.units] + ["none"],
                     "description": "best matching course unit, or 'none' if outside the course"},
            "self_contained": {"type": "boolean", "description": "can be attempted from the statement alone"},
            "difficulty": {"type": "integer", "minimum": 1, "maximum": 5,
                           "description": "1 routine .. 5 very hard, for a 2nd-year physics undergraduate"},
        },
        "required": ["number", "statement", "unit", "self_contained", "difficulty"]}}},
    "required": ["problems"],
}
ANSWERS = {
    "type": "object",
    "properties": {"answers": {"type": "array", "items": {
        "type": "object",
        "properties": {"number": {"type": "string"}, "answer": {"type": "string"}},
        "required": ["number", "answer"]}}},
    "required": ["answers"],
}


def render(pdf: Path, pages: range | list[int], dpi: int = 130) -> list[Path]:
    """Render 1-based PDF pages to greyscale PNG (cached)."""
    outdir = OUT / "png"
    outdir.mkdir(parents=True, exist_ok=True)
    doc, paths = pymupdf.open(pdf), []
    for p in pages:
        path = outdir / f"{pdf.stem[:8].replace(' ', '_')}_{p:04d}.png"
        if not path.exists():
            doc[p - 1].get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY).save(path)
        paths.append(path)
    return paths


def _text(pdf: Path, first: int, last: int) -> str:
    doc = pymupdf.open(pdf)
    return "\n".join(doc[p - 1].get_text() for p in range(first, last + 1))


async def cached(key: str, sem: asyncio.Semaphore, prompt: str, schema: dict, **kw) -> dict:
    path = OUT / "cache" / f"{key}.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    async with sem:
        r = await run_structured(prompt, schema, system=kw.pop("system", SYSTEM), **kw)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(r, indent=1), encoding="utf-8")
    print(f"  {key} done; usage {llm.usage}", flush=True)
    return r


async def _problems(book: str, key: str, prompt: str, sem: asyncio.Semaphore, page: int, **kw) -> list[dict]:
    r = await cached(key, sem, f"{prompt}\n\nCourse units:\n{UNIT_GUIDE}", SCHEMA, model=config.FAST_MODEL, **kw)
    return [{**p, "book": book, "page": page} for p in r["problems"]]


async def gather() -> list[dict]:
    pymupdf.TOOLS.mupdf_display_errors(False)
    sem = asyncio.Semaphore(5)
    jobs = []
    for p in GRIFFITHS_PAGES:
        jobs.append(_problems("griffiths", f"griffiths_{p:04d}", (
            f"Image 1 is a page of {BOOK_TITLES['griffiths']}; image 2 is the next page, given only so you can "
            "finish a problem that runs over. Transcribe every numbered Problem that STARTS on image 1 and "
            "fits one of the course units below. Skip the rest."), sem, p, images=render(GRIFFITHS, [p, p + 1])))
    for book, pdf, chapters, extra in [
        ("grant", GRANT, GRANT_PAGES, ""),
        ("jackson", JACKSON, JACKSON_PAGES, " This is a graduate text in Gaussian units: keep only problems a strong "
         "second-year could attempt without Green's functions, Legendre or Bessel expansions, keeping suitable "
         "parts of longer problems. Leave the units as printed."),
    ]:
        for ch, (a, b) in chapters.items():
            jobs.append(_problems(book, f"{book}_ch{ch:02d}", (
                f"These pages hold the problems for chapter {ch} of {BOOK_TITLES[book]}. Transcribe every numbered "
                f"problem of chapter {ch} that fits one of the course units below.{extra}"),
                sem, a, images=render(pdf, range(a, b + 1))))
    for i, (section, (a, b)) in enumerate(PURCELL_SECTIONS.items(), 1):
        jobs.append(_problems("purcell", f"purcell_{i:02d}", (
            f"Below is the text of section {section} of {BOOK_TITLES['purcell']}. This edition has no problem "
            "sets. Write 2 problems that lead a student through results derived in this section (convert "
            f"Gaussian formulas to SI). Number them '{section.split()[0]}a' and '{section.split()[0]}b'.\n\n"
            f"{_text(PURCELL, a, b)}"), sem, a))
    results = await asyncio.gather(*jobs, return_exceptions=True)
    problems: dict[tuple[str, str], dict] = {}
    for r in results:
        if isinstance(r, Exception):
            print("  FAILED:", r)
            continue
        for p in r:
            p["number"] = p["number"].replace("Problem", "").strip().rstrip(".")
            problems.setdefault((p["book"], p["number"]), p)
    a, b = GRANT_SOLUTIONS
    chunks = [range(s, min(s + 3, b) + 1) for s in range(a, b, 3)]  # overlapping by a page
    sols = await asyncio.gather(*(cached(f"grant_sol_{c[0]}", sem, (
        "These pages are from the 'Solutions to problems' section of Grant & Phillips. Transcribe each solution "
        "that STARTS on these pages with its problem number."), ANSWERS, images=render(GRANT, c),
        model=config.FAST_MODEL) for c in chunks))
    for s in sols:
        for x in s["answers"]:
            p = problems.get(("grant", x["number"].strip().rstrip(".")))
            if p and len(x["answer"]) > len(p.get("book_answer", "")):
                p["book_answer"] = x["answer"]
    return [p for p in problems.values() if p["unit"] != "none"]


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    found = asyncio.run(gather())
    (OUT / "candidates.json").write_text(json.dumps(found, indent=1), encoding="utf-8")
    print(f"{len(found)} candidates")


if __name__ == "__main__":
    main()
