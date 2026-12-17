"""Move MathTrainer between computers: one zip with the questions, ratings, history and answer pages."""
from __future__ import annotations

import json
import re
import sqlite3
import tempfile
import zipfile
from pathlib import Path
from typing import BinaryIO

from sqlmodel import select

from . import config, db
from .db import Attempt
from .ingest.load import load_all

FORMAT = 1
_NAME = re.compile(r"questions/\w[\w-]*/\w[\w-]*\.md|captures/\w[\w-]*\.png|progress\.db|manifest\.json", re.ASCII)


class TransferError(RuntimeError):
    pass


def _copy_db(src: Path, dst: Path) -> None:
    """Consistent copy even while the app is using either file."""
    a, b = sqlite3.connect(src), sqlite3.connect(dst)
    try:
        a.backup(b)
    finally:
        a.close()
        b.close()


def export_to(path: Path) -> Path:
    with db.session() as s:  # also makes sure the database exists
        captures = {name for a in s.exec(select(Attempt)).all() for name in a.jget("captures")}
        rated = s.get(db.Rating, db.GLOBAL)
        manifest = {"format": FORMAT, "created": db.utcnow().isoformat(timespec="seconds"),
                    "rating": round(rated.value) if rated else round(config.START_RATING)}
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp, zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        snapshot = Path(tmp) / "progress.db"
        _copy_db(config.DB_PATH, snapshot)
        con = sqlite3.connect(snapshot)  # a running study clock stays on this computer
        con.execute("UPDATE studysession SET state = 'ended'")
        con.commit()
        con.close()
        z.writestr("manifest.json", json.dumps(manifest))
        z.write(snapshot, "progress.db")
        for f in sorted(config.QUESTIONS_DIR.glob("*/*.md")):
            z.write(f, f"questions/{f.parent.name}/{f.name}")
        for name in sorted(captures):
            if (config.CAPTURES_DIR / name).exists():
                z.write(config.CAPTURES_DIR / name, f"captures/{name}")
    return path


def _check(z: zipfile.ZipFile, snapshot: Path) -> None:
    """Reject anything that isn't one of our exports before touching existing data."""
    names = z.namelist()
    if "manifest.json" not in names or "progress.db" not in names:
        raise TransferError("That isn't a MathTrainer export.")
    if any(not _NAME.fullmatch(n) for n in names) or z.testzip():
        raise TransferError("That export is damaged or has unexpected files in it.")
    if json.loads(z.read("manifest.json")).get("format") != FORMAT:
        raise TransferError("That export came from a different version. Update MathTrainer on both computers.")
    snapshot.write_bytes(z.read("progress.db"))
    con = sqlite3.connect(snapshot)
    try:
        tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        if con.execute("PRAGMA integrity_check").fetchone()[0] != "ok" or not {"question", "attempt", "rating"} <= tables:
            raise TransferError("The progress data in that export is damaged.")
    finally:
        con.close()


def import_from(file: BinaryIO) -> Path:
    """Replace this computer's progress with an export. Returns the backup made of what was here before."""
    with tempfile.TemporaryDirectory() as tmp:
        snapshot = Path(tmp) / "progress.db"
        try:
            z = zipfile.ZipFile(file)
            _check(z, snapshot)
        except (zipfile.BadZipFile, sqlite3.DatabaseError, ValueError, KeyError) as e:
            raise TransferError("That file can't be read as a MathTrainer export.") from e
        backup = export_to(config.BACKUPS_DIR / f"before-import-{db.utcnow():%Y%m%d-%H%M%S}.zip")
        with z:
            for name in z.namelist():
                kind, _, rest = name.partition("/")
                if rest:
                    target = {"questions": config.QUESTIONS_DIR, "captures": config.CAPTURES_DIR}[kind] / rest
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(z.read(name))
        db.reset_engine()
        _copy_db(snapshot, config.DB_PATH)
    load_all()  # points questions at this computer's files and upgrades the database if needed
    return backup
