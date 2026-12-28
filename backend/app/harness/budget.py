import os
from decimal import ROUND_CEILING, Decimal

from app import telemetry
from app.config import LIMITS
from app.db.connection import immediate
from app.db.records import insert, one, rows, uid, utc
from app.db.repositories.plans import RUNNING


class BudgetExceededError(ValueError):
    pass


def cost(model, inputs, outputs, cached=0):
    if not 0 <= cached <= inputs or outputs < 0:
        raise ValueError("用量无效")
    units = (
        (inputs - cached) * model["input_price_micro_usd_per_1m"]
        + cached * model["cached_input_price_micro_usd_per_1m"]
        + outputs * model["output_price_micro_usd_per_1m"]
    )
    return (units + 999_999) // 1_000_000


def upper_bound(model, estimate, max_output):
    factor = Decimal(str(model["tokenizer_safety_factor"]))
    if (
        type(estimate) is not int
        or not 0 < estimate <= LIMITS["max_input_tokens"]
        or type(max_output) is not int
        or max_output <= 0
        or factor < 1
        or not model["reasoning_tokens_included_in_cap"]
    ):
        raise ValueError("输入超限或无法确认计费上界")
    padded = int((estimate * factor).to_integral_value(rounding=ROUND_CEILING))
    inputs = min(padded, LIMITS["max_input_tokens"])
    if inputs + max_output > model["context_upper_bound"]:
        raise ValueError("超过模型上下文")
    return cost(model, inputs, max_output)


def _balance(db, month, stamp):
    db.execute(
        """INSERT INTO budget_configs VALUES(?,?,?,?,?) ON CONFLICT(billing_month) DO NOTHING""",
        (
            month,
            LIMITS["total_cap_micro_usd"],
            LIMITS["daily_cap_micro_usd"],
            LIMITS["eval_cap_micro_usd"],
            stamp,
        ),
    )
    result = one(db, "SELECT * FROM budget_configs WHERE billing_month=?", (month,))
    for ledger in ("daily", "eval"):
        spent, held = db.execute(
            """SELECT coalesce(sum(CASE WHEN status IN ('settled','reconciled_manual')
              THEN actual_micro_usd ELSE 0 END),0), coalesce(sum(CASE WHEN status IN
              ('reserved','unknown_after_crash','conflict_needs_manual') THEN reserved_micro_usd ELSE 0 END),0)
              FROM llm_calls WHERE billing_month=? AND ledger_type=?""",
            (month, ledger),
        ).fetchone()
        result[ledger] = dict(
            spent_micro_usd=spent,
            reserved_micro_usd=held,
            remaining_micro_usd=result[f"{ledger}_cap_micro_usd"] - spent - held,
        )
    return result


def balance(db, month=None):
    with immediate(db):
        stamp = utc()
        result = _balance(db, month or stamp[:7], stamp)
        result["pending"] = rows(
            db,
            """SELECT * FROM llm_calls WHERE billing_month=?
            AND status IN ('unknown_after_crash','conflict_needs_manual') ORDER BY call_id""",
            (result["billing_month"],),
        )
        return result


def configure(db, daily, eval_cap):
    with immediate(db):
        stamp = utc()
        state = _balance(db, stamp[:7], stamp)
        for ledger, cap in (("daily", daily), ("eval", eval_cap)):
            used = state[ledger]
            if type(cap) is not int or cap < used["spent_micro_usd"] + used["reserved_micro_usd"]:
                raise BudgetExceededError("配额不能低于已花与在途金额")
        if daily + eval_cap > state["total_cap_micro_usd"]:
            raise BudgetExceededError("超过月总额")
        db.execute(
            """UPDATE budget_configs SET daily_cap_micro_usd=?,eval_cap_micro_usd=?,updated_at=?
                      WHERE billing_month=?""",
            (daily, eval_cap, stamp, stamp[:7]),
        )
        return _balance(db, stamp[:7], stamp)


def reserve(db, model, estimate, max_output, *, ledger_type, purpose, job_id=None, eval_run_id=None):
    """estimate 必须来自完整请求的可信计数，未知输入上界的调用不得派发。"""
    amount = upper_bound(model, estimate, max_output)
    if (
        ledger_type not in ("daily", "eval")
        or (ledger_type == "daily" and (purpose in ("eval_run", "review_stage2_combined") or eval_run_id))
        or (purpose == "profile_draft" and ledger_type != "daily")
    ):
        raise ValueError("账本与用途不匹配")
    with telemetry.timed("reserve") as stats, immediate(db, metrics=stats):
        if job_id:
            job = one(db, "SELECT ledger_type,status FROM review_jobs WHERE id=?", (job_id,))
            if ledger_type != job["ledger_type"] or job["status"] not in ("stage1", "stage2"):
                raise ValueError("任务状态或账本不允许预留")
        stamp, cid = utc(), uid("call")
        state = _balance(db, stamp[:7], stamp)
        committed = sum(
            state[k]["spent_micro_usd"] + state[k]["reserved_micro_usd"] for k in ("daily", "eval")
        )
        if (
            amount > state[ledger_type]["remaining_micro_usd"]
            or committed + amount > state["total_cap_micro_usd"]
        ):
            raise BudgetExceededError("分类或总预算不足")
        if eval_run_id and eval_run_id.startswith("m4_"):
            m4 = db.execute(
                """SELECT coalesce(sum(CASE WHEN status IN ('settled','reconciled_manual')
                THEN actual_micro_usd ELSE reserved_micro_usd END),0)
                FROM llm_calls WHERE billing_month=? AND substr(eval_run_id,1,3)='m4_'""",
                (stamp[:7],),
            ).fetchone()[0]
            cap = min(1_850_000, int(os.getenv("M4_MONTHLY_CAP_MICRO_USD", "1850000")))
            if ledger_type != "eval" or m4 + amount > cap or committed + amount > 5_000_000:
                raise BudgetExceededError("M4 预算不足")
        insert(
            db,
            "llm_calls",
            dict(
                call_id=cid,
                billing_month=stamp[:7],
                ledger_type=ledger_type,
                purpose=purpose,
                job_id=job_id,
                eval_run_id=eval_run_id,
                model_provider=model["provider"],
                model_name=model["model_name"],
                pricing_version=model["pricing_version"],
                max_output_tokens_param=max_output,
                estimated_input_tokens=estimate,
                reserved_micro_usd=amount,
                status="reserved",
                created_at=stamp,
            ),
        )
        stats.update(call_id=cid, reserved_micro_usd=amount)
        return cid


def settle(db, cid, amount, *, inputs=None, outputs=None, reasoning=None, request_id=None, note=None):
    if type(amount) is not int or amount < 0:
        raise ValueError("费用必须为非负整数")
    with immediate(db):
        call = one(db, "SELECT * FROM llm_calls WHERE call_id=?", (cid,))
        if call["status"] in ("settled", "reconciled_manual") and call["actual_micro_usd"] == amount:
            return False
        if amount > call["reserved_micro_usd"]:
            db.execute(
                """UPDATE llm_calls SET status='conflict_needs_manual',
                reconciliation_note=coalesce(reconciliation_note,'') || ? WHERE call_id=?""",
                (f" above_reserved_micro_usd={amount}", cid),
            )
            return False
        changed = db.execute(
            """UPDATE llm_calls SET status='settled',actual_micro_usd=?,actual_input_tokens=?,
            actual_output_tokens=?,actual_reasoning_tokens=?,provider_request_id=coalesce(?,provider_request_id),
            settled_at=?,reconciliation_note=coalesce(?,reconciliation_note)
            WHERE call_id=? AND status IN ('reserved','unknown_after_crash')""",
            (amount, inputs, outputs, reasoning, request_id, utc(), note, cid),
        )
        if changed.rowcount == 0 and call["actual_micro_usd"] != amount:
            db.execute(
                """UPDATE llm_calls SET status='conflict_needs_manual',
                reconciliation_note=coalesce(reconciliation_note,'') || ? WHERE call_id=?""",
                (f" conflicting_micro_usd={amount}", cid),
            )
        return bool(changed.rowcount)


def reconcile(db, cid, amount, note):
    if not note.strip():
        raise ValueError("需要核销凭据或说明")
    with immediate(db):
        call = one(db, "SELECT * FROM llm_calls WHERE call_id=?", (cid,))
        if amount is None:
            amount = call["reserved_micro_usd"]
        if type(amount) is not int or amount < 0:
            raise ValueError("无效核销金额")
        updated = db.execute(
            """UPDATE llm_calls SET status='reconciled_manual',actual_micro_usd=?,
            settled_at=?,reconciliation_note=coalesce(reconciliation_note,'') || ?
            WHERE call_id=? AND status IN ('unknown_after_crash','conflict_needs_manual')""",
            (amount, utc(), " " + note, cid),
        )
        if not updated.rowcount:
            raise ValueError("该调用不可人工核销")
        return one(db, "SELECT * FROM llm_calls WHERE call_id=?", (cid,))


def recover(db):
    with immediate(db):
        stamp = utc()
        db.execute("""UPDATE llm_calls SET status='unknown_after_crash',
            reconciliation_note='process_restarted_while_inflight' WHERE status='reserved'""")
        db.execute(
            f"""UPDATE review_jobs SET failure_stage=status, failure_reason='process_restarted_while_inflight',
            status=CASE WHEN EXISTS(SELECT 1 FROM review_stage_outputs o WHERE o.job_id=review_jobs.id
                AND o.stage='stage1' AND o.validation_status IN ('passed','repaired_passed')
                AND o.validated_output_json IS NOT NULL) THEN 'partial_stage1_only' ELSE 'failed' END,
            finished_at=?, updated_at=? WHERE status IN {RUNNING} AND status!='awaiting_clarification'""",
            (stamp, stamp),
        )
