"""Locate exercise / answer pages from a PDF's table of contents and render them to PNG."""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import pymupdf

from .. import config


@dataclass
class Book:
    key: str                 # short id used in question ids, e.g. "gallian"
    title: str
    pdf: Path
    topic: str
    chapters: dict[int, str]  # chapter number -> subtopic slug
    answers_heading: str = "Selected Answers"


GALLIAN = Book(
    key="gallian",
    title="Gallian, Contemporary Abstract Algebra (9e)",
    pdf=config.TEXTBOOKS / "Year 2" / "Abstract Algebra" / "Gallian - Contemporary Abstract Algebra, 9th Edition.pdf",
    topic="group_theory",
    chapters={2: "groups", 3: "subgroups", 4: "cyclic_groups", 5: "permutation_groups",
              6: "isomorphisms", 7: "cosets_lagrange"},
)

BOOKS = {b.key: b for b in [GALLIAN]}


def _clean(s: str) -> str:
    return s.replace("\x00", "").strip()


def exercise_pages(book: Book) -> dict[int, list[int]]:
    """Chapter -> 1-based page numbers of its 'Exercises' section (up to the next TOC entry)."""
    toc = [(lvl, _clean(t), p) for lvl, t, p in pymupdf.open(book.pdf).get_toc()]
    out: dict[int, list[int]] = {}
    chapter = None
    for i, (lvl, title, page) in enumerate(toc):
        m = re.match(r"Ch (\d+):", title)
        if m:
            chapter = int(m.group(1))
        elif title == "Exercises" and chapter in book.chapters:
            end = toc[i + 1][2] if i + 1 < len(toc) else page + 1
            out[chapter] = list(range(page, max(end, page) + 1))  # include the boundary page
    return out


def answer_start_page(book: Book) -> int:
    for _, title, page in pymupdf.open(book.pdf).get_toc():
        if _clean(title) == book.answers_heading:
            return page
    raise ValueError(f"no '{book.answers_heading}' in TOC of {book.pdf.name}")


def render(book: Book, pages: list[int], dpi: int = 150) -> list[Path]:
    doc = pymupdf.open(book.pdf)
    outdir = config.PAGES_DIR / book.key
    outdir.mkdir(parents=True, exist_ok=True)
    paths = []
    for p in pages:
        path = outdir / f"p{p:04d}.png"
        if not path.exists():
            doc[p - 1].get_pixmap(dpi=dpi).save(path)
        paths.append(path)
    return paths
