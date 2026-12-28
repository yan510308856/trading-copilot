import json

from app import telemetry
from app.config import LIMITS, MODELS
from app.db.connection import immediate
from app.db.records import digest, dump, insert, one, uid, utc
from app.db.repositories.plans import retire_active
from app.domain.state_machine import allowed
from app.market.snapshot import _freeze, capture, read
from app.retrieval.hybrid import rules


def prepare_live(db, plan_id, fetch, **options):
    plan = one(db, "SELECT * FROM plans WHERE id=?", (plan_id,))
    with telemetry.timed("prefetch"):
        bars, events = fetch(plan["symbol"], LIMITS["max_daily_bars"])
    capture(db, plan["symbol"], bars, events)
    # 定格 T、冻结规则与切换任务在同一短事务，期间不允许规则被替换。
    with telemetry.timed("snapshot") as stats, immediate(db):
        manifest = _freeze(db, plan["symbol"], "live", None, "raw")
        jid = _start(db, plan_id, plan["current_version_id"], manifest["id"], **options)
        stats["job_id"] = jid
        return jid


def start(db, plan_id, version_id, manifest_id, **options):
    with immediate(db):
        return _start(db, plan_id, version_id, manifest_id, **options)


def _start(
    db,
    plan_id,
    version_id,
    manifest_id,
    *,
    provider="deepseek",
    strategy="fixed",
    mode="live",
    original_job_id=None,
    eval_run_id=None,
    combined=False,
):
    if mode not in ("live", "replay", "historical_eval") or (mode == "live" and combined):
        raise ValueError("运行模式不合法")
    plan = one(db, "SELECT * FROM plans WHERE id=?", (plan_id,))
    one(db, "SELECT id FROM plan_versions WHERE id=? AND plan_id=?", (version_id, plan_id))
    m = one(db, "SELECT * FROM evidence_manifests WHERE id=? AND symbol=?", (manifest_id, plan["symbol"]))
    if (mode == "historical_eval") != (m["provenance_mode"] == "historical_simulation"):
        raise ValueError("清单模式不匹配")
    ids = bundle = None
    if mode == "live":
        if plan["current_version_id"] != version_id:
            raise ValueError("预拉取期间计划已改版")
    elif mode == "replay":
        original = one(
            db,
            """SELECT * FROM review_jobs WHERE id=? AND manifest_id=?
            AND plan_version_id=? AND cutoff_ts=? AND run_mode='live'""",
            (original_job_id, manifest_id, version_id, m["cutoff_ts"]),
        )
        ids = json.loads(original["frozen_rule_version_ids_json"])
        bundle = original["rule_bundle_version"]
        read(db, manifest_id)
    else:
        config = json.loads(
            one(db, "SELECT config_json FROM eval_runs WHERE id=?", (eval_run_id,))["config_json"]
        )
        ids, bundle = config.get("frozen_rule_version_ids_json"), config.get("rule_bundle_version")
        if not bundle or not isinstance(ids, list):
            raise ValueError("评测配置缺少冻结规则列表")
    selected = [r["id"] for r in rules(db, m["cutoff_ts"], mode, ids=ids)]
    if ids is not None and sorted(ids) != sorted(selected):
        raise ValueError("冻结规则不可用")
    stamp, jid = utc(), uid("job")
    if mode == "live":
        retire_active(db, plan_id, "superseded", stamp)
    insert(
        db,
        "review_jobs",
        dict(
            id=jid,
            plan_id=plan_id,
            plan_version_id=version_id,
            manifest_id=manifest_id,
            cutoff_ts=m["cutoff_ts"],
            run_mode=mode,
            ledger_type="daily" if mode == "live" else "eval",
            strategy_mode=strategy,
            stage2_mode="combined" if combined else "split",
            model_provider=provider,
            model_name=MODELS[provider]["model_name"],
            rule_bundle_version=bundle or digest(selected),
            frozen_rule_version_ids_json=dump(selected),
            status="queued",
            created_at=stamp,
            updated_at=stamp,
        ),
    )
    if mode == "live":
        db.execute(
            "UPDATE plans SET active_review_job_id=?,updated_at=? WHERE id=? AND current_version_id=?",
            (jid, stamp, plan_id, version_id),
        )
    return jid


def transition(db, jid, target):
    with immediate(db):
        job = one(db, "SELECT * FROM review_jobs WHERE id=?", (jid,))
        if (
            not allowed(job["status"], target)
            or target == "completed"
            or (target == "stage2" and job["status"] != "awaiting_clarification")
        ):
            raise ValueError("非法状态迁移或需要发布事务")
        if (
            target == "awaiting_clarification"
            and db.execute(
                "SELECT 1 FROM llm_calls WHERE job_id=? AND status IN ('reserved','unknown_after_crash','conflict_needs_manual')",
                (jid,),
            ).fetchone()
        ):
            raise ValueError("在途费用未结，不能进入等待")
        stamp = utc()
        db.execute(
            """UPDATE review_jobs SET status=?,updated_at=?,
            started_at=CASE WHEN ?='stage1' THEN ? ELSE started_at END,
            finished_at=CASE WHEN ? IN ('failed','cancelled','expired','superseded','partial_stage1_only') THEN ? ELSE NULL END
            WHERE id=?""",
            (target, stamp, target, stamp, target, stamp, jid),
        )


def publish(
    db,
    jid,
    stage,
    payload,
    *,
    inputs=None,
    raw_output=None,
    validation="passed",
    errors=None,
    clarification_answered_at=None,
):
    """仅接收上游阶段结果。迟到结果照常归档，不能改写终态和当前指针。"""
    if (stage == "stage2a_clarified") != (clarification_answered_at is not None):
        raise ValueError("仅澄清补充阶段必须提供实际回答时间")
    answered = utc(clarification_answered_at) if clarification_answered_at is not None else None
    expected, target = {
        "stage1": ("stage1", "stage2"),
        "stage2a": ("stage2", "stage2"),
        "stage2a_clarified": ("stage2", "stage2"),
        "stage2b": ("stage2", "completed"),
        "stage2_combined": ("stage2", "completed"),
    }[stage]
    with immediate(db):
        job = one(db, "SELECT * FROM review_jobs WHERE id=?", (jid,))
        stamp = utc()
        seq = db.execute(
            "SELECT coalesce(max(seq_no),0)+1 FROM review_stage_outputs WHERE job_id=? AND stage=?",
            (jid, stage),
        ).fetchone()[0]
        valid = (
            validation in ("passed", "repaired_passed") and payload is not None and job["status"] == expected
        )
        live = job["run_mode"] == "live"
        # BEGIN IMMEDIATE 持有写锁，校验到推进期间计划和活跃指针不能被其他写入修改。
        if (
            live
            and not db.execute(
                """SELECT 1 FROM plans WHERE id=:plan_id AND current_version_id=:plan_version_id
                AND active_review_job_id=:id""",
                job,
            ).fetchone()
        ):
            valid = False
        if stage != "stage1" and (stage == "stage2_combined") != (job["stage2_mode"] == "combined"):
            valid = False
        if (
            stage == "stage2b"
            and not db.execute(
                """SELECT 1 FROM review_stage_outputs WHERE job_id=?
                AND stage IN ('stage2a','stage2a_clarified') AND validated_output_json IS NOT NULL""",
                (jid,),
            ).fetchone()
        ):
            valid = False
        insert(
            db,
            "review_stage_outputs",
            dict(
                id=uid("out"),
                job_id=jid,
                stage=stage,
                seq_no=seq,
                prompt_digest=digest(inputs or {}),
                sanitized_input_json=dump(inputs or {}),
                raw_output_json=dump(payload if raw_output is None else raw_output),
                validated_output_json=dump(payload) if valid else None,
                validation_status=validation,
                clarification_answered_at=answered,
                validation_errors_json=dump(errors) if errors else None,
                created_at=stamp,
            ),
        )
        if not valid:
            return False
        publish_live = live and target == "completed"
        if publish_live:
            db.execute(
                "UPDATE plans SET published_review_job_id=?,updated_at=? WHERE id=?",
                (jid, stamp, job["plan_id"]),
            )
        db.execute(
            """UPDATE review_jobs SET status=?,is_published=?,updated_at=?,finished_at=? WHERE id=?""",
            (target, int(publish_live), stamp, stamp if target == "completed" else None, jid),
        )
        return True
