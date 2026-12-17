"""Central configuration. Override any value with an environment variable of the same name prefixed MT_."""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"
TEXTBOOKS = DATA / "Textbooks_pdfs"
QUESTIONS_DIR = DATA / "questions"
CAPTURES_DIR = DATA / "captures"
PAGES_DIR = DATA / "pages"
BACKUPS_DIR = DATA / "backups"
DB_PATH = Path(os.environ.get("MT_DB_PATH", DATA / "mathtrainer.db"))


def _env(name: str, default: str) -> str:
    return os.environ.get(f"MT_{name}", default)


# --- LLM -------------------------------------------------------------------
MODEL = _env("MODEL", "opus")          # grading / reference solutions
FAST_MODEL = _env("FAST_MODEL", "sonnet")  # transcription, extraction
LLM_TIMEOUT_S = float(_env("LLM_TIMEOUT_S", "300"))

# --- Capture ---------------------------------------------------------------
# Substring of the Screen Share window's title (case-insensitive). The app's main window is titled
# "reMarkable" and is deliberately not matched.
WINDOW_TITLE = _env("WINDOW_TITLE", "Screen Share")
# Executable that owns the share window ("" = any process).
WINDOW_PROCESS = _env("WINDOW_PROCESS", "reMarkable.exe")
# Pixel inset trimmed from each edge of the window before auto-cropping (title bar etc.).
CAPTURE_INSET = tuple(int(x) for x in _env("CAPTURE_INSET", "40,8,8,8").split(","))  # top,right,bottom,left

# --- Rating ----------------------------------------------------------------
START_RATING = 1300.0
DIFFICULTY_TO_RATING = {1: 1000.0, 2: 1200.0, 3: 1400.0, 4: 1600.0, 5: 1800.0}
K_TOPIC0, K_GLOBAL0, K_ITEM0 = 64.0, 32.0, 16.0
K_FLOOR = 0.25          # K never decays below K0 * K_FLOOR
K_HALF_LIFE = 20        # K = K0 / (1 + N / K_HALF_LIFE)
HINT_FACTOR = 0.75      # each hint multiplies the score by this
SELF_RATING_NUDGE = 0.05
TARGET_SUCCESS = 0.7
RECENT_CORRECT_DAYS = 14
RETRY_AFTER_DAYS = 3
