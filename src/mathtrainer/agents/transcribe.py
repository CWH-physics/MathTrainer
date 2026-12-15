"""Handwritten answer pages -> Markdown/LaTeX transcription."""
from __future__ import annotations

from pathlib import Path

from .. import config
from ..llm import run_structured

SYSTEM = (
    "You transcribe handwritten mathematics from tablet screenshots into Markdown with KaTeX-compatible LaTeX "
    "($...$ inline, $$...$$ display). Transcribe exactly what is written, including mistakes: never correct, "
    "complete or improve the mathematics, since the transcription will be graded. Keep the student's line and "
    "paragraph structure. Ignore crossed-out text, and ignore the tablet's interface (the toolbar icons down the page edge and "
    "the round buttons in the corners). Mark anything illegible as [illegible]."
)

SCHEMA = {
    "type": "object",
    "properties": {
        "latex": {"type": "string", "description": "the full transcription"},
        "uncertain_spans": {
            "type": "array",
            "items": {"type": "object",
                      "properties": {"text": {"type": "string"}, "alternatives": {"type": "string"}},
                      "required": ["text", "alternatives"]},
            "description": "fragments you were unsure about, with plausible alternative readings",
        },
        "confidence": {"type": "number", "minimum": 0, "maximum": 1},
        "blank": {"type": "boolean", "description": "true if the pages contain no attempt"},
    },
    "required": ["latex", "uncertain_spans", "confidence", "blank"],
}


async def transcribe(images: list[Path], question: str) -> dict:
    prompt = (
        f"The images are {len(images)} page(s) of a student's handwritten answer, in order. For context only "
        f"(to resolve ambiguous symbols, never to fill gaps), the question was:\n\n{question}\n\n"
        "Transcribe the answer."
    )
    return await run_structured(prompt, SCHEMA, system=SYSTEM, images=images, model=config.FAST_MODEL)
