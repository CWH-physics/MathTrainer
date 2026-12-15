"""Markdown -> HTML with LaTeX protected from the Markdown parser (KaTeX renders it client-side)."""
from __future__ import annotations

import html
import re

import markdown as md
from markupsafe import Markup

_MATH = re.compile(r"(\$\$.+?\$\$|\\\[.+?\\\]|\\\(.+?\\\)|(?<![\\$])\$(?!\s)[^$\n]+?(?<!\s)\$)", re.S)


def render_md(text: str | None) -> Markup:
    if not text:
        return Markup("")
    stash: list[str] = []

    def keep(m: re.Match) -> str:
        stash.append(html.escape(m.group(0), quote=False))
        return f"\x00{len(stash) - 1}\x00"

    protected = _MATH.sub(keep, text)
    out = md.markdown(protected, extensions=["extra", "sane_lists"])
    out = re.sub(r"\x00(\d+)\x00", lambda m: stash[int(m.group(1))], out)
    return Markup(out)
