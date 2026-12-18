import json

from app.db.connection import immediate, snapshot_read
from app.db.records import dump, insert, one, rows, uid, utc
from app.domain.risk import Account, assess

RUNNING = "('queued','stage1','stage2','awaiting_clarification')"


def account(db):
    result = rows(db, "SELECT * FROM account_settings WHERE id=1")
    return (
        result[0] if result else dict(id=1, account_equity=None, default_max_risk_pct=None, updated_at=None)
    )


def update_account(db, patch):
    with immediate(db):
        values = account(db) | patch.model_dump(mode="json", exclude_unset=True)
        db.execute(
            """INSERT INTO account_settings VALUES(1,:account_equity,:default_max_risk_pct,:updated_at)
            ON CONFLICT(id) DO UPDATE SET account_equity=excluded.account_equity,
            default_max_risk_pct=excluded.default_max_risk_pct, updated_at=excluded.updated_at""",
            values | {"updated_at": utc()},
        )
        return account(db)


def retire_active(db, plan_id, status, stamp):
    db.execute(
        """UPDATE review_clarifications SET status='cancelled' WHERE status='pending'
        AND job_id=(SELECT active_review_job_id FROM plans WHERE id=?)""",
        (plan_id,),
    )
    db.execute(
        f"""UPDATE review_jobs SET status=?,finished_at=?,updated_at=?
        WHERE id=(SELECT active_review_job_id FROM plans WHERE id=?) AND status IN {RUNNING}""",
        (status, stamp, stamp, plan_id),
    )


def save(db, version, plan_id=None):
    with immediate(db):
        return _save(db, version, plan_id)


def _save(db, version, plan_id):
    stamp = utc()
    if plan_id is None:
        plan_id = uid("plan")
        insert(db, "plans", dict(id=plan_id, symbol=version.symbol, created_at=stamp, updated_at=stamp))
    else:
        one(db, "SELECT id FROM plans WHERE id=?", (plan_id,))
        retire_active(db, plan_id, "expired", stamp)
    number = db.execute(
        "SELECT coalesce(max(version_no),0)+1 FROM plan_versions WHERE plan_id=?", (plan_id,)
    ).fetchone()[0]
    settings = account(db)
    snapshot = Account(
        account_equity=settings["account_equity"], default_max_risk_pct=settings["default_max_risk_pct"]
    )
    data = version.model_dump(mode="json", exclude={"symbol"}) | assess(version, snapshot)
    data.update(
        id=uid("pv"),
        plan_id=plan_id,
        version_no=number,
        created_at=stamp,
        account_equity_snapshot=settings["account_equity"],
        max_risk_pct_snapshot=settings["default_max_risk_pct"],
    )
    insert(
        db,
        "plan_versions",
        {k: dump(v) if k.endswith("_json") and v is not None else v for k, v in data.items()},
    )
    db.execute(
        """UPDATE plans SET current_version_id=?,published_review_job_id=NULL,
        active_review_job_id=NULL,updated_at=? WHERE id=?""",
        (data["id"], stamp, plan_id),
    )
    return {"plan": one(db, "SELECT * FROM plans WHERE id=?", (plan_id,)), "plan_version": data}


def detail(db, plan_id):
    with snapshot_read(db):
        return _detail(db, plan_id)


def _detail(db, plan_id):
    plan = one(db, "SELECT * FROM plans WHERE id=?", (plan_id,))
    published = rows(
        db,
        """SELECT * FROM review_jobs WHERE id=:published_review_job_id
        AND plan_id=:id AND plan_version_id=:current_version_id AND is_published=1 AND status='completed'""",
        plan,
    )
    if not published:
        plan["published_review_job_id"] = None
    versions = rows(db, "SELECT * FROM plan_versions WHERE plan_id=? ORDER BY version_no DESC", (plan_id,))
    for version in versions:
        for field in (
            "entry_conditions_json",
            "invalidation_conditions_json",
            "exit_conditions_json",
            "reconstructable_gaps_json",
        ):
            if version[field] is not None:
                version[field] = json.loads(version[field])
    return dict(
        plan=plan,
        published_review=published[0] if published else None,
        versions=versions,
        reviews=rows(
            db,
            "SELECT * FROM review_jobs WHERE plan_id=? AND run_mode='live' ORDER BY created_at DESC",
            (plan_id,),
        ),
        executions=rows(
            db, "SELECT * FROM execution_records WHERE plan_id=? ORDER BY created_at", (plan_id,)
        ),
    )
