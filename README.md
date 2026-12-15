# MathTrainer

Adaptive maths practice. You write answers by hand on a reMarkable tablet, Claude transcribes and grades them, and an Elo-style rating picks the next question.

1. Exercises are extracted from textbook PDFs into Markdown + LaTeX, with a reference solution and a three-step hint ladder (`data/questions/`).
2. The web UI shows a question pitched at about a 70% predicted success rate for your current rating in that topic.
3. You write on the tablet with **Screen Share** running. **Capture page** grabs the reMarkable window. **Hint** looks at your work so far and gives the next hint.
4. **Submit** transcribes your handwriting to LaTeX. You check or fix it, then Claude grades it and gives feedback.
5. You rate how hard the question felt. Your topic rating, your global rating and the question's difficulty are updated.

The AI runs on the **Claude Agent SDK**, which uses your Claude Code login and subscription, so no API key is needed.

## Setup

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]"
```

You must be logged in to Claude Code (`claude` once in a terminal).

### reMarkable Screen Share
1. Install the reMarkable desktop app (Windows 10 1809+ x64) and sign in.
2. On the tablet, open a notebook and start **Screen Share** to the desktop app.
3. Put the share window next to the browser. It must not be minimised, but it can be partly covered.
4. Check that it is found: `.venv\Scripts\python -m mathtrainer.capture --list`, then `.venv\Scripts\python -m mathtrainer.capture`. This saves `data/captures/test_capture.png`.
   - The capture uses the separate **Screen Share** window of `reMarkable.exe`, never the app's main file-browser window. If your share window has a different title, set `MT_WINDOW_TITLE` (and `MT_WINDOW_PROCESS` if needed). `--list` shows each window with its process.
   - The page is found as the pure-white area inside the share view. If the crop is off, adjust `MT_CAPTURE_INSET=top,right,bottom,left` (pixels trimmed first).

If you aren't using Screen Share, every attempt also accepts an uploaded PNG, JPG or PDF exported from the tablet.

## Building the question bank (Gallian, chapters 2–7)

```powershell
.venv\Scripts\python -m mathtrainer.ingest.extract_questions gallian   # page images -> exercises.json + answers.json
.venv\Scripts\python -m mathtrainer.ingest.enrich gallian --per-chapter 9  # reference solutions + hints -> data/questions/*.md
.venv\Scripts\python -m mathtrainer.ingest.load                        # .md files -> SQLite
```

Each question is a human-editable `.md` file. Reference solutions are AI-written and marked `verified: false`. Review them on the **Questions** page, which also lets you edit a question and mark it verified. To add a book, add a `Book` entry in `src/mathtrainer/ingest/render_pages.py`.

## Running

```powershell
.venv\Scripts\mathtrainer        # http://localhost:8000
```

Hotkeys on the question page: **H** hint, **C** capture page, **S** submit, **N** next question.

## How the rating works (`src/mathtrainer/rating.py`)

- Your ability in a topic is θ = global rating + topic offset.
- The predicted chance of success on a question of difficulty d is P = 1 / (1 + 10^((d − θ)/400)).
- The score s is the grader's mark × 0.75^hints, nudged by ±0.05 by how hard you said it felt.
- After each attempt:
  - the topic offset, the global rating and the question difficulty all move by K·(s − P),
  - K shrinks as attempts accumulate.
- If the grader is wrong, use **Override** to change the verdict before you rate the attempt.
- `practice.recompute_all` replays the whole history if the formula changes.

## Configuration

Set these environment variables to change defaults:

| Variable | Default | Controls |
| --- | --- | --- |
| `MT_MODEL` | `opus` | Grading and reference solutions |
| `MT_FAST_MODEL` | `sonnet` | Transcription, hints and extraction |
| `MT_DB_PATH` | `data/mathtrainer.db` | Database location |

## Tests

```powershell
.venv\Scripts\python -m pytest
```

Note: the textbooks and the questions extracted from them are copyrighted. They are git-ignored and for personal use only.
