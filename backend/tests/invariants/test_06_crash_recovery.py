import asyncio
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

import pytest
from app import config
from app.db.repositories import jobs
from app.harness import budget
from app.main import app


@pytest.mark.parametrize("point", ["reserved", "sent", "before_settle"])
def test_restart_without_resend(db, path, point, monkeypatch, start_job):
    jid = start_job(db)
    if point == "before_settle":
        jobs.publish(db, jid, "stage1", {"saved": True})
    # 子进程在三个边界硬退出。文件代表外部接收方，仅记录发送次数，不调用供应商。
    marker = path.with_suffix(".sent")
    code = """
import os,sys
from pathlib import Path
from app.config import MODELS
from app.db.connection import connect, immediate
from app.harness.budget import reserve
path, point, marker, jid = sys.argv[1:]
with connect(Path(path)) as db:
    cid = reserve(db, MODELS['deepseek'], 100, 64, ledger_type='daily', job_id=jid,
                  purpose='review_stage2a' if point=='before_settle' else 'review_stage1')
    if point != 'reserved':
        Path(marker).write_text(cid)
    if point == 'before_settle':
        with immediate(db):
            db.execute("UPDATE llm_calls SET status='settled',actual_micro_usd=4 WHERE call_id=?", (cid,))
            os._exit(17)
    os._exit(17)
"""
    result = subprocess.run(
        [sys.executable, "-c", code, str(path), point, str(marker), jid],
        cwd=config.ROOT / "backend",
        timeout=10,
    )
    assert result.returncode == 17
    cid, amount = db.execute(
        "SELECT call_id,reserved_micro_usd FROM llm_calls WHERE status='reserved'"
    ).fetchone()
    assert marker.exists() == (point != "reserved")
    if marker.exists():
        assert marker.read_text() == cid
    monkeypatch.setattr(config, "DB_PATH", path)

    async def restart():
        async with app.router.lifespan_context(app):
            pass

    with ThreadPoolExecutor(1) as pool:
        pool.submit(asyncio.run, restart()).result(timeout=10)
        pool.submit(asyncio.run, restart()).result(timeout=10)
    assert db.execute("SELECT status FROM llm_calls").fetchall() == [("unknown_after_crash",)]
    expected = "partial_stage1_only" if point == "before_settle" else "failed"
    assert db.execute("SELECT status FROM review_jobs WHERE id=?", (jid,)).fetchone() == (expected,)
    assert budget.balance(db)["daily"]["remaining_micro_usd"] == 3_000_000 - amount
    budget.reconcile(db, cid, 0, "供应商确认未收费")
    assert budget.balance(db)["daily"]["remaining_micro_usd"] == 3_000_000
    with pytest.raises(ValueError):
        budget.reconcile(db, cid, 0, "重复核销")


def test_late_bill_preserves_cancelled(db, start_job):
    jid = start_job(db)
    cid = budget.reserve(
        db, config.MODELS["deepseek"], 100, 64, ledger_type="daily", purpose="review_stage1", job_id=jid
    )
    jobs.transition(db, jid, "cancelled")
    budget.recover(db)
    assert budget.settle(db, cid, 4)
    assert not budget.settle(db, cid, 4)
    assert db.execute("SELECT status FROM review_jobs").fetchone() == ("cancelled",)
    assert budget.balance(db)["daily"]["remaining_micro_usd"] == 2_999_996
