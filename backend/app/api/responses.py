"""SQLite 行保留其余审计字段，客户端使用的列显式进入 OpenAPI。"""

from typing import Literal

from pydantic import BaseModel, ConfigDict

from app.domain.risk import PlanVersion


class Row(BaseModel):
    model_config = ConfigDict(extra="allow")


class Settings(Row):
    account_equity: str | None
    default_max_risk_pct: str | None


class Plan(Row):
    id: str
    symbol: str
    current_version_id: str
    active_review_job_id: str | None
    published_review_job_id: str | None
    updated_at: str


class ListedPlan(Plan):
    status: str
    version_no: int
    original_intent_text: str
    planned_entry_price: str | None
    risk_status: str
    estimated_loss_pct: str | None


class Version(PlanVersion, extra="allow"):
    id: str
    version_no: int
    created_at: str
    risk_status: str
    estimated_loss_amount: str | None
    estimated_loss_pct: str | None
    risk_notes: str
    account_equity_snapshot: str | None
    max_risk_pct_snapshot: str | None


class Saved(BaseModel):
    plan: Plan
    plan_version: Version


StrategyMode = Literal["fixed", "agent", "native_agent"]


class Job(Row):
    strategy_mode: StrategyMode
    id: str
    plan_version_id: str
    model_provider: str
    model_name: str
    status: Literal[
        "queued",
        "stage1",
        "stage2",
        "awaiting_clarification",
        "completed",
        "partial_stage1_only",
        "failed",
        "cancelled",
        "superseded",
        "expired",
    ]
    failure_stage: str | None
    failure_reason: str | None
    created_at: str
    cutoff_ts: str
    turns_used: int
    tool_calls_used: int


class Recorded(Row):
    id: str
    plan_id: str
    plan_version_id: str
    decision_type: str
    decision_reason: str
    decision_at: str | None
    order_submitted_at: str | None
    filled_at: str | None
    actual_avg_price: str | None
    actual_shares: int | None
    logical_review_id: str | None
    created_at: str
    post_trade_notes: str | None
    next_time_action: str | None
    user_confirmed_deviations_json: str


class ListedExecution(Recorded):
    symbol: str
    planned_shares: int | None
    shares_delta: int | None


class Detail(BaseModel):
    plan: Plan
    versions: list[Version]
    published_review: Job | None
    reviews: list[Job]
    executions: list[Recorded]


class Candle(Row):
    trade_date: str
    open_price: str
    high_price: str
    low_price: str
    close_price: str
    volume: int
    bar_status: Literal["forming", "closed_pending_final", "final"]


class Bar(Candle):
    id: str
    bar_ref: str
    timeframe: Literal["D", "W"]


class Swing(Row):
    kind: Literal["high", "low"]
    status: Literal["confirmed", "candidate"]
    bar_ref: str
    price: str
    trade_date: str


class MarketEvent(Row):
    id: str
    title: str
    summary: str
    published_at: str
    source_name: str
    uncertainty_note: str | None


class Evidence(Row):
    bars: list[Bar]
    swings: list[Swing]
    expanded_swings: list[Swing] | None = None
    weekly_swings: list[Swing]
    derived_weeks: list[Candle] | None = None
    events: list[MarketEvent]


class OutputRow(Row):
    id: str
    stage: str
    validation_status: str
    raw_output_json: str | None
    validation_errors_json: str | None
    sanitized_input_json: str


class Tool(Row):
    id: str
    stage: str
    tool_name: str
    status: str
    latency_ms: int | None
    gap_reason: str
    impact_note: str | None
    result_refs_json: str | None
    args_json: str


class Clarification(Row):
    id: str
    question_text: str
    expires_at: str
    status: str
    answer_text: str | None


class Call(Row):
    call_id: str
    purpose: str
    model_name: str
    ledger_type: str
    status: str
    actual_input_tokens: int | None
    actual_output_tokens: int | None
    actual_micro_usd: int | None
    reserved_micro_usd: int
    reconciliation_note: str | None


class Ledger(BaseModel):
    spent_micro_usd: int
    reserved_micro_usd: int
    remaining_micro_usd: int


class Budget(Row):
    daily: Ledger
    eval: Ledger
    daily_cap_micro_usd: int
    eval_cap_micro_usd: int
    total_cap_micro_usd: int
    billing_month: str
    pending: list[Call] | None = None


class RuleRow(Row):
    id: str
    title: str
    body_text: str
    status: str
    version_no: int
    pattern_type: str


class CaseRow(Row):
    id: str | None
    symbol: str
    body_text: str
    trade_occurred_at: str | None
    pattern_type: str


class Profile(Row):
    id: str
    status: str
    summary_text: str
    occurrence_count: int
    deviation_type: str


class Reconciled(Row):
    id: str
    period_start: str
    period_end: str
    broker_total_orders: int
    matched_recorded_orders: int
    unrecorded_orders: int
    abandoned_or_unmatched_count: int
    notes: str | None


class Started(BaseModel):
    job_id: str


class Drafted(BaseModel):
    profile_version_id: str
