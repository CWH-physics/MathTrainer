"""Judge a transcribed answer and give feedback."""
from __future__ import annotations

from .. import config
from ..llm import run_structured

VERDICT_SCORES = {"correct": 1.0, "minor_gaps": 0.75, "major_gaps": 0.35, "incorrect": 0.0}

STANDARDS = {
    "mathematics": "- Expect second-year rigour: every claim justified, though routine algebra can be brief.\n",
    "physics": "- Expect second-year physics standards: state the law or symmetry used, carry the working through, and "
               "get signs, directions, units and limits right. Formal mathematical rigour is not required.\n"
               "- A correct method with an arithmetic slip is minor_gaps. A correct final answer with no "
               "working is at most major_gaps, unless the question only asks to state a result.\n",
}

SYSTEM = (
    "You are a careful, fair university {subject} examiner marking a second-year undergraduate's answer. "
    "Judge the student's own argument on its merits:\n"
    "- Accept any valid approach, even if it differs from the reference solution (the reference is a guide, "
    "not a mark scheme, and may itself contain errors).\n"
    "{standards}"
    "- Never credit steps that are not written, and never fill in gaps on the student's behalf.\n"
    "- The answer was transcribed from handwriting; if an error looks like a transcription slip "
    "(e.g. a misread symbol) rather than a mathematical one, say so instead of penalising it.\n"
    "- For multi-part questions, judge each part and combine.\n"
    "Verdicts: correct = complete and rigorous; minor_gaps = right idea and essentially complete but with small "
    "omissions or slips; major_gaps = significant missing steps or a partly wrong argument; incorrect = wrong or "
    "no meaningful progress.\n"
    "Feedback is addressed to the student (\"you\"), in Markdown with KaTeX LaTeX: say what is good, then what is "
    "wrong or missing and how to fix it. Do not just restate the reference solution."
)

SCHEMA = {
    "type": "object",
    "properties": {
        "verdict": {"type": "string", "enum": list(VERDICT_SCORES)},
        "score": {"type": "number", "minimum": 0, "maximum": 1,
                  "description": "fine-grained mark consistent with the verdict"},
        "feedback": {"type": "string"},
        "errors": {"type": "array", "items": {
            "type": "object",
            "properties": {"location": {"type": "string"}, "issue": {"type": "string"},
                           "possibly_transcription": {"type": "boolean"}},
            "required": ["location", "issue", "possibly_transcription"]}},
        "missing_steps": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["verdict", "score", "feedback", "errors", "missing_steps"],
}


async def grade(question: str, reference: str, book_answer: str, answer_latex: str, hints: list[str],
                subject: str = "mathematics") -> dict:
    prompt = (
        f"## Question\n{question}\n\n## Reference solution\n{reference or '(none)'}\n\n"
        f"## Printed answer from the textbook\n{book_answer or '(none)'}\n\n"
        f"## Hints the student was shown before answering\n"
        + ("\n".join(f"- {h}" for h in hints) if hints else "(none)")
        + f"\n\n## Student's answer (transcribed from handwriting)\n{answer_latex}\n\nMark this answer."
    )
    r = await run_structured(prompt, SCHEMA, system=SYSTEM.replace("{subject}", subject).replace("{standards}", STANDARDS[subject]),
                             model=config.MODEL)
    # Keep the numeric score inside the band implied by the verdict.
    bands = {"correct": (0.9, 1.0), "minor_gaps": (0.6, 0.9), "major_gaps": (0.2, 0.6), "incorrect": (0.0, 0.2)}
    lo, hi = bands[r["verdict"]]
    r["score"] = min(hi, max(lo, float(r.get("score", VERDICT_SCORES[r["verdict"]]))))
    return r
