import asyncio

from mathtrainer import llm
from mathtrainer.courses import EM1
from mathtrainer.ingest import course_enrich as ce


def test_usage_ceiling_stops_queued_work(tmp_path, monkeypatch):
    """Every job is queued at once, so the ceiling must be tested as each starts, not as it is queued."""
    monkeypatch.setattr(ce, "QUESTIONS", tmp_path)
    monkeypatch.setattr(llm, "usage", {"five_hour": 0.1})
    started = []

    async def fake(unit, c):
        started.append(c["number"])
        await asyncio.sleep(0)
        llm.usage["five_hour"] += 0.1
        return "written"

    monkeypatch.setattr(ce, "_write", fake)

    async def go():
        slots = asyncio.Semaphore(2)
        jobs = [{"book": "griffiths", "number": f"1.{i}"} for i in range(50)]
        return await asyncio.gather(*(ce.write(EM1.units[0], c, slots, 0.5) for c in jobs))

    results = asyncio.run(go())
    assert len(started) <= 6 and results.count("stopped at usage ceiling") >= 44


def test_quota_passes_on_what_small_pools_cannot_fill():
    q = ce.quota(10, {"a": 1, "b": 20, "c": 20})
    assert q["a"] == 1 and sum(q.values()) == 10 and abs(q["b"] - q["c"]) <= 1
