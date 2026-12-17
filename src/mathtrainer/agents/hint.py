"""Give the next hint, tailored to the student's work so far."""
from __future__ import annotations

from pathlib import Path

from .. import config
from ..llm import run_structured

SYSTEM = (
    "You are a Socratic maths and physics tutor. A second-year undergraduate is stuck and has asked for a hint. Give the "
    "SMALLEST hint that gets them moving from where they currently are; never give the full solution. "
    "Level 1: a gentle nudge or question. Level 2: the key idea, lemma or definition to use. Level 3: an outline "
    "of the argument with the details left to them. If their work so far contains a mistake, point to where "
    "it is rather than fixing it. Write in Markdown with KaTeX LaTeX, in at most about 3 sentences."
)

SCHEMA = {
    "type": "object",
    "properties": {
        "hint": {"type": "string"},
        "observed_progress": {"type": "string", "description": "one line: what the student has done so far"},
    },
    "required": ["hint", "observed_progress"],
}


async def next_hint(question: str, reference: str, ladder: list[str], given: list[str],
                    work_images: list[Path]) -> dict:
    level = min(len(given) + 1, 3)
    prompt = (
        f"## Question\n{question}\n\n## Reference solution (for you only)\n{reference}\n\n"
        f"## Prepared hint ladder (for you only)\n" + "\n".join(f"{i}. {h}" for i, h in enumerate(ladder, 1))
        + "\n\n## Hints already given\n" + ("\n".join(f"- {h}" for h in given) if given else "(none)")
        + f"\n\n"
        + (f"The image(s) show the student's handwritten work so far. " if work_images
           else "No image of the student's work is available. ")
        + f"Write a level-{level} hint that does not repeat earlier hints."
    )
    r = await run_structured(prompt, SCHEMA, system=SYSTEM, images=work_images, model=config.FAST_MODEL)
    r["level"] = level
    return r
