from datetime import datetime, timedelta

from app import telemetry
from app.config import LIMITS
from app.db.connection import immediate
from app.db.records import insert, one, uid, utc
from app.db.repositories import jobs, plans
from app.market import snapshot


def ask(db, jid, question):
    with immediate(db):
        stamp = utc()
        expires = utc(datetime.fromisoformat(stamp) + timedelta(hours=LIMITS["clarification_expiry_hours"]))
        if not db.execute(
            """UPDATE review_jobs SET status='awaiting_clarification',updated_at=?
            WHERE id=? AND status='stage2' AND run_mode='live'
            AND EXISTS(SELECT 1 FROM plans WHERE active_review_job_id=? AND current_version_id=review_jobs.plan_version_id)
            AND NOT EXISTS(SELECT 1 FROM llm_calls WHERE job_id=? AND status NOT IN ('settled','reconciled_manual'))""",
            (stamp, jid, jid, jid),
        ).rowcount:
            raise ValueError("任务失效或费用尚未结清")
        cid = uid("clarification")
        insert(
            db,
            "review_clarifications",
            dict(
                id=cid,
                job_id=jid,
                question_text=question,
                status="pending",
                asked_at=stamp,
                expires_at=expires,
            ),
        )
        return dict(clarification_id=cid, question_text=question, expires_at=expires)


def expire(db):
    with immediate(db):
        stamp = utc()
        db.execute(
            """UPDATE review_jobs SET status='expired',updated_at=?,finished_at=?
            WHERE status='awaiting_clarification' AND id IN
            (SELECT job_id FROM review_clarifications WHERE status='pending' AND expires_at<=?)""",
            (stamp, stamp, stamp),
        )
        db.execute(
            "UPDATE review_clarifications SET status='expired' WHERE status='pending' AND expires_at<=?",
            (stamp,),
        )


def answer(db, jid, body, fetch=None):
    expire(db)
    if body.modifies_plan != (body.plan_version is not None) or not body.answer_text.strip():
        raise ValueError("请提供澄清内容，修改计划时须提交完整新版本")
    if body.modifies_plan:
        target = one(
            db,
            """SELECT p.symbol FROM plans p JOIN review_jobs j ON j.id=p.active_review_job_id
            JOIN review_clarifications c ON c.job_id=j.id WHERE j.id=? AND c.id=?
            AND j.status='awaiting_clarification' AND c.status='pending' AND c.expires_at>?""",
            (jid, body.clarification_id, utc()),
        )
        symbol = target["symbol"]
        with telemetry.timed("prefetch"):
            bars, events = fetch(symbol, LIMITS["max_daily_bars"])
        snapshot.capture(db, symbol, bars, events)
    # 网络调用结束后再加写锁，复核有效性，改版与新任务同时提交。

    with immediate(db):
        stamp = utc()
        job = one(db, "SELECT * FROM review_jobs WHERE id=?", (jid,))
        if (
            job["status"] != "awaiting_clarification"
            or not db.execute(
                """SELECT 1 FROM plans WHERE id=:plan_id
            AND current_version_id=:plan_version_id AND active_review_job_id=:id""",
                job,
            ).fetchone()
        ):
            raise ValueError("任务已失效")
        if not db.execute(
            """UPDATE review_clarifications SET answer_text=?,answered_at=?,modifies_plan=?,status='answered'
            WHERE id=? AND job_id=? AND status='pending' AND expires_at>?""",
            (body.answer_text, stamp, body.modifies_plan, body.clarification_id, jid, stamp),
        ).rowcount:
            raise ValueError("问题不匹配、已回答或超期")
        if body.modifies_plan:
            plan = plans._save(db, body.plan_version, job["plan_id"])["plan"]
            with telemetry.timed("snapshot"):
                manifest = snapshot._freeze(db, symbol, "live", None, "raw")
            return jobs._start(
                db,
                plan["id"],
                plan["current_version_id"],
                manifest["id"],
                provider=job["model_provider"],
                strategy=job["strategy_mode"],
            )
        db.execute("UPDATE review_jobs SET status='stage2',updated_at=? WHERE id=?", (stamp, jid))
        return jid


def cancel(db, jid):
    with immediate(db):
        stamp = utc()
        if not db.execute(
            f"""UPDATE review_jobs SET status='cancelled',updated_at=?,finished_at=?
            WHERE id=? AND status IN {plans.RUNNING}""",
            (stamp, stamp, jid),
        ).rowcount:
            raise ValueError("任务已结束")
        db.execute(
            "UPDATE review_clarifications SET status='cancelled' WHERE job_id=? AND status='pending'", (jid,)
        )
        return one(db, "SELECT * FROM review_jobs WHERE id=?", (jid,))
