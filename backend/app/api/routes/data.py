import sqlite3
from datetime import date
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import Field, StrictInt

from app import config
from app.api import responses as res
from app.db.connection import connect, immediate
from app.db.records import insert, one, rows, uid, utc
from app.db.repositories import executions, plans, profiles
from app.domain.risk import Account, NewPlan, PlanVersion, StrictModel
from app.harness import budget
from app.retrieval import importer

router = APIRouter(prefix="/api")


def run(operation, *args, **kwargs):
    with connect(config.DB_PATH) as db:
        try:
            return operation(db, *args, **kwargs)
        except LookupError as exc:
            raise HTTPException(404, "记录不存在") from exc
        except (ValueError, sqlite3.IntegrityError) as exc:
            raise HTTPException(422, str(exc)) from exc
        except sqlite3.OperationalError as exc:
            if exc.sqlite_errorcode in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                raise HTTPException(503, "数据库繁忙，请稍后重试") from exc
            raise


@router.get("/settings/account", response_model=res.Settings, response_model_exclude_unset=True)
def account():
    return run(plans.account)


@router.patch("/settings/account", response_model=res.Settings, response_model_exclude_unset=True)
def update_account(body: Account):
    return run(plans.update_account, body)


@router.post("/plans", response_model=res.Saved, response_model_exclude_unset=True)
def create_plan(body: NewPlan):
    return run(plans.save, body)


@router.post("/plans/{plan_id}/versions", response_model=res.Saved, response_model_exclude_unset=True)
def new_version(plan_id: str, body: PlanVersion):
    return run(plans.save, body, plan_id)


@router.get("/plans/{plan_id}", response_model=res.Detail, response_model_exclude_unset=True)
def detail(plan_id: str):
    return run(plans.detail, plan_id)


@router.get("/plans", response_model=list[res.ListedPlan], response_model_exclude_unset=True)
def list_plans(symbol: str | None = None, status: str | None = None):
    return run(
        rows,
        """WITH items AS (SELECT p.*,v.version_no,v.original_intent_text,v.planned_entry_price,v.risk_status,v.estimated_loss_pct, CASE
        WHEN e.decision_type='abandoned' THEN 'abandoned' WHEN e.id IS NOT NULL THEN 'ordered'
        WHEN j.status IS NULL THEN 'pending' ELSE j.status END AS status
        FROM plans p JOIN plan_versions v ON v.id=p.current_version_id LEFT JOIN review_jobs j ON j.id=p.active_review_job_id
        LEFT JOIN execution_records e ON e.id=(SELECT id FROM execution_records
            WHERE plan_id=p.id AND plan_version_id=p.current_version_id ORDER BY created_at DESC LIMIT 1))
        SELECT * FROM items WHERE (:symbol IS NULL OR symbol=:symbol)
        AND (:status IS NULL OR status=:status) ORDER BY updated_at DESC""",
        dict(symbol=symbol, status=status),
    )


@router.get("/executions", response_model=list[res.ListedExecution])
def list_executions():
    return run(
        rows,
        """SELECT e.*, p.symbol, v.planned_shares
        FROM execution_records e JOIN plans p ON p.id=e.plan_id
        JOIN plan_versions v ON v.id=e.plan_version_id AND v.plan_id=e.plan_id
        ORDER BY e.created_at DESC, e.id DESC""",
    )


@router.post("/plans/{plan_id}/executions", response_model=res.Recorded, response_model_exclude_unset=True)
def record(plan_id: str, body: executions.Execution):
    return run(executions.save, body, plan_id=plan_id)


@router.patch("/executions/{execution_id}", response_model=res.Recorded, response_model_exclude_unset=True)
def patch(execution_id: str, body: executions.ExecutionPatch):
    return run(executions.save, body, execution_id=execution_id)


@router.post(
    "/executions/{execution_id}/publish-review", response_model=res.CaseRow, response_model_exclude_unset=True
)
def publish(execution_id: str):
    return run(executions.publish, execution_id)


@router.post("/imports/rules", response_model=list[str], response_model_exclude_unset=True)
def import_rules(body: list[importer.Rule]):
    return run(importer.import_rules, body)


@router.get("/rules", response_model=list[res.RuleRow], response_model_exclude_unset=True)
def list_rules():
    return run(rows, "SELECT * FROM rule_versions ORDER BY rule_key,version_no DESC")


@router.post(
    "/rules/{rule_version_id}/confirm", response_model=res.RuleRow, response_model_exclude_unset=True
)
def confirm(rule_version_id: str):
    return run(importer.confirm_rule, rule_version_id)


@router.post("/imports/reviews", response_model=list[res.CaseRow], response_model_exclude_unset=True)
def import_reviews(body: list[importer.Review]):
    return run(importer.import_reviews, body)


@router.get("/cases", response_model=list[res.CaseRow], response_model_exclude_unset=True)
def cases():
    return run(rows, "SELECT * FROM review_versions ORDER BY logical_review_id,version_no DESC")


@router.get("/profiles", response_model=list[res.Profile], response_model_exclude_unset=True)
def list_profiles():
    def fetch(db):
        result = rows(db, profiles.LATEST)
        for p in result:
            p["events"] = rows(
                db,
                "SELECT * FROM profile_status_events WHERE profile_version_id=? ORDER BY rowid",
                (p["id"],),
            )
            p["sources"] = rows(db, "SELECT * FROM profile_sources WHERE profile_version_id=?", (p["id"],))
        return result

    return run(fetch)


class Decision(StrictModel):
    action: Literal["confirm", "edit", "reject", "revoke"]
    note: str | None = None
    summary_text: str | None = None
    source_ids: list[str] | None = None


@router.post("/profiles/{profile_version_id}/decision", response_model=str, response_model_exclude_unset=True)
def decision(profile_version_id: str, body: Decision):
    if body.action != "edit":
        return run(profiles.decide, profile_version_id, body.action, body.note)

    def edit(db):
        p = one(db, "SELECT * FROM profile_versions WHERE id=?", (profile_version_id,))
        sources = body.source_ids
        if sources is None:
            sources = [
                s[0]
                for s in db.execute(
                    "SELECT review_version_id FROM profile_sources WHERE profile_version_id=?",
                    (profile_version_id,),
                )
            ]
        return profiles.draft(
            db,
            previous_id=profile_version_id,
            pattern_type=p["pattern_type"],
            deviation_type=p["deviation_type"],
            summary_text=body.summary_text or p["summary_text"],
            source_ids=sources,
        )

    return run(edit)


class BrokerReconciliation(StrictModel):
    period_start: date
    period_end: date
    broker_total_orders: StrictInt = Field(ge=0)
    matched_recorded_orders: StrictInt = Field(ge=0)
    unrecorded_orders: StrictInt | None = Field(default=None, ge=0)
    abandoned_or_unmatched_count: StrictInt = Field(default=0, ge=0)
    notes: str | None = None


@router.post("/reconciliations", response_model=res.Reconciled, response_model_exclude_unset=True)
def create_reconciliation(body: BrokerReconciliation):
    missing = body.broker_total_orders - body.matched_recorded_orders
    if body.period_end < body.period_start:
        raise HTTPException(422, "对账结束日期不能早于开始日期")
    if missing < 0 or body.unrecorded_orders not in (None, missing):
        raise HTTPException(422, "已匹配笔数与漏记笔数之和必须等于券商挂单总数")

    def save(db):
        with immediate(db):
            data = body.model_dump(mode="json")
            data.update(id=uid("reconciliation"), unrecorded_orders=missing, created_at=utc())
            insert(db, "broker_reconciliations", data)
            return data

    return run(save)


@router.get("/reconciliations", response_model=list[res.Reconciled], response_model_exclude_unset=True)
def list_reconciliations():
    return run(
        rows, "SELECT * FROM broker_reconciliations ORDER BY period_end DESC, created_at DESC, id DESC"
    )


class Quotas(StrictModel):
    daily_cap_micro_usd: StrictInt
    eval_cap_micro_usd: StrictInt


class Reconciliation(StrictModel):
    actual_micro_usd: StrictInt | None = None
    reconciliation_note: str


@router.get("/budget/current", response_model=res.Budget, response_model_exclude_unset=True)
def balance():
    return run(budget.balance)


@router.patch("/budget/current", response_model=res.Budget, response_model_exclude_unset=True)
def quotas(body: Quotas):
    return run(budget.configure, body.daily_cap_micro_usd, body.eval_cap_micro_usd)


@router.post("/budget/calls/{call_id}/reconcile", response_model=res.Call, response_model_exclude_unset=True)
def reconcile(call_id: str, body: Reconciliation):
    return run(budget.reconcile, call_id, body.actual_micro_usd, body.reconciliation_note)
