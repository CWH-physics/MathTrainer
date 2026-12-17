# MathTrainer

Adaptive maths and physics practice. You write answers by hand, Claude transcribes and grades them, and an Elo-style rating picks the next question.

## What's in the menu

| Section | What it does |
| --- | --- |
| **Revisel** | Practise the skills in a course you are taking. Currently Electromagnetism 1 (PHYS20141), split into units that follow the lecture notes. |
| **Trainl** | Empty for now. Later: make course notes in between questions. |
| **Practicel** | General skills. Currently group theory. |
| **History** | Every question you've finished, with the full solution, your answers and feedback. **Try again** starts a new attempt, and unfinished questions can be resumed. |
| **Question bank** | Browse, edit and verify questions. Shows solutions. |

## How a question works

1. The app picks a question you have about a 70% chance of getting right. If it needs something your notes skip or barely mention, a short background section introduces it.
2. Write on the tablet with **Screen Share** running. **Capture page** grabs the page, and **Hint** looks at your work so far.
3. **Submit** transcribes your handwriting. Fix any misreads, then Claude grades it and gives feedback.
4. Say how hard it felt. Your topic rating, your overall rating and the question's difficulty all update.

### No-wifi mode
Turn it on in the sidebar. The tablet capture and Claude are not used at all: hints are the prepared ones, and **Show full solution** lets you mark yourself. Self-marked questions change your Elo and are labelled in History. Fonts and maths rendering are bundled, so the app itself needs no internet.

### Study sessions and breaks
Opening your first question asks you to choose a session:

| Session | Study | Break |
| --- | --- | --- |
| Lemma | 25 min | 5 min |
| Proposition | 50 min | 10 min |
| Theorem | 3 hours | 30 min |

- Once the time is up **and** you have just finished a question, you get 2 minutes to look over the answer. Then the break starts by itself. Pressing **Next** during those 2 minutes starts it early. Skipping a question doesn't count as finishing it.
- The app is locked during a break, and the next question opens when it ends. The question's own timer starts then too.
- The clock only runs while a MathTrainer page is open. Closing the app or putting the PC to sleep pauses it, and being away for over 2 hours ends the session.
- The times are set in `src/mathtrainer/study.py`.

### Moving to another computer
**Move to another computer** in the sidebar downloads one zip with your questions, Elo, history and answer pages. To use it on your laptop:

1. Get the code from GitHub and follow **Setup** below.
2. Start MathTrainer there, open the same page and import the zip.

Importing replaces the Elo and history on that computer (two histories can't be merged), so always export from the computer you used last. What was there before is saved in `data/backups/`. Git ignores the zip, because the questions come from copyrighted books.

### Trying a question again
A repeat counts towards your Elo once 14 days have passed since you passed it, or 3 days since you didn't. Sooner than that it is saved as review: you get XP, but your Elo doesn't move, because the solution is still fresh.

### XP, ranks and badges
XP is 5 per finished question plus up to 10 per difficulty level, scaled by your score. Ranks come from your rating. Levels, streaks and badges are worked out from your attempt history (`src/mathtrainer/gamify.py`). Sound can be switched off in the sidebar.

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

## Building the question banks

### Group theory (Gallian, chapters 2–7)

```powershell
.venv\Scripts\python -m mathtrainer.ingest.extract_questions gallian   # page images -> exercises.json + answers.json
.venv\Scripts\python -m mathtrainer.ingest.enrich gallian --per-chapter 9  # reference solutions + hints -> data/questions/*.md
.venv\Scripts\python -m mathtrainer.ingest.load                        # .md files -> SQLite
```

Each question is a human-editable `.md` file. Reference solutions are AI-written and marked `verified: false`. Review them on the **Questions** page, which also lets you edit a question and mark it verified. To add a book, add a `Book` entry in `src/mathtrainer/ingest/render_pages.py`.

### Electromagnetism 1

```powershell
.venv\Scripts\python -m mathtrainer.ingest.course_candidates        # collect problems from the four textbooks
.venv\Scripts\python -m mathtrainer.ingest.course_enrich --total 90 # choose, write and check questions
.venv\Scripts\python -m mathtrainer.ingest.load
```

- Problems come from Griffiths, Grant & Phillips, Jackson (converted to SI) and Purcell. This Purcell has no problem sets, so its questions are written from its derivations and labelled that way.
- Each question is rewritten in the notation of `combined notes.pdf`, then checked by a second AI pass that works it out independently.
- The past paper is only used as an exclusion list, so you can still sit it as a mock.
- To add questions, run the second command with a larger `--total`. Existing questions are kept. It stops starting new questions at 70% of your Claude usage limit (`--max-usage`), and running it again carries on from there.
- Courses and their units are defined in `src/mathtrainer/courses.py`.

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
