import io
import zipfile

import pytest
from conftest import QUESTION, load
from fastapi.testclient import TestClient

from mathtrainer import config, db, practice, transfer
from mathtrainer.web.app import app


def finish_one(env):
    with db.session() as s:
        q = s.get(db.Question, QUESTION["id"])
        a = practice.start_attempt(s, q)
        (config.CAPTURES_DIR / "page.png").write_bytes(b"page")
        a.jset("captures", ["page.png"])
        practice.reveal_solution(s, a)
        practice.self_mark(s, a, "correct")
        practice.finish(s, a, q, 3)
        return practice.theta_for(s, q.topic)


def test_export_then_import_on_another_computer(env, tmp_path_factory, monkeypatch):
    load(env, QUESTION)
    theta = finish_one(env)
    pc = TestClient(app)
    pc.post("/session", data={"mode": "lemma"})
    r = pc.get("/transfer/export")
    assert r.headers["content-disposition"].startswith('attachment; filename="MathTrainer-')

    laptop = tmp_path_factory.mktemp("laptop")
    for name in ("DB_PATH", "QUESTIONS_DIR", "CAPTURES_DIR", "BACKUPS_DIR"):
        monkeypatch.setattr(config, name, laptop / getattr(config, name).name)
    db.reset_engine()
    c = TestClient(app)
    assert "No questions loaded" in c.get("/practicel").text
    done = c.post("/transfer/import", files={"file": ("x.zip", r.content)})
    assert "Import finished" in done.text
    with db.session() as s:
        assert abs(practice.theta_for(s, QUESTION["topic"]) - theta) < 1e-9
        assert len(practice.history(s)) == 1
        assert str(laptop) in s.get(db.Question, QUESTION["id"]).source_path
    assert c.get("/captures/page.png").content == b"page"
    assert c.get("/session/state").json() is None  # the PC's running clock doesn't come along
    assert len(list((laptop / "backups").glob("before-import-*.zip"))) == 1


def test_bad_imports_change_nothing(env):
    load(env, QUESTION)
    theta = finish_one(env)
    good = transfer.export_to(env / "good.zip").read_bytes()

    def tampered(name, data):
        buf = io.BytesIO(good)
        with zipfile.ZipFile(buf, "a") as z:
            z.writestr(name, data)
        return buf.getvalue()

    c = TestClient(app)
    for data in (b"not a zip", tampered("questions/../../evil.md", "x"), tampered("captures/run.exe", "x"),
                 tampered("C:/evil.png", "x")):
        r = c.post("/transfer/import", files={"file": ("x.zip", data)})
        assert "Nothing was changed" in r.text
    r = c.post("/transfer/import", files={"file": ("x.zip", good)}, headers={"Origin": "https://evil.example"})
    assert r.status_code == 403
    assert not (env / "backups").exists()
    with db.session() as s:
        assert abs(practice.theta_for(s, QUESTION["topic"]) - theta) < 1e-9
