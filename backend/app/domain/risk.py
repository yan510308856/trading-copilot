from decimal import Decimal, localcontext
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictInt,
    TypeAdapter,
    WithJsonSchema,
    field_validator,
)
from typing_extensions import TypedDict

Pattern = Literal["three_push_wedge", "double_bottom", "support_buy", "unknown"]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Account(StrictModel):
    account_equity: Decimal | None = None
    default_max_risk_pct: Decimal | None = Field(default=None, ge=0)


class PlanCondition(TypedDict, total=False):
    id: str
    text: str
    requires_close: bool
    threshold_price: str | float | None
    operator: Literal[">", ">=", "<", "<=", "=", "=="]
    bar_ref: str
    price_field: str


# 保持 v0.4 条件为可扩展字典，OpenAPI 描述已约定字段，读写时不裁掉扩展项。
ConditionData = Annotated[dict, WithJsonSchema(TypeAdapter(PlanCondition).json_schema())]


class PlanVersion(StrictModel):
    original_intent_text: str = Field(min_length=1)
    claimed_pattern: Pattern | None = None
    buy_reason: str
    entry_conditions_json: list[ConditionData]
    invalidation_conditions_json: list[ConditionData]
    exit_conditions_json: list[ConditionData] | None = None
    planned_entry_price: Decimal | None = None
    max_entry_price: Decimal | None = None
    stop_loss_price: Decimal | None = None
    planned_shares: StrictInt | None = None

    @field_validator("entry_conditions_json", "invalidation_conditions_json", "exit_conditions_json")
    @classmethod
    def distinct_ids(cls, values):
        ids = [item["id"] for item in values or [] if "id" in item]
        if any(not isinstance(i, str) or not i for i in ids) or len(ids) != len(set(ids)):
            raise ValueError("条件 ID 必须非空且唯一")
        return values


class NewPlan(PlanVersion):
    symbol: str = Field(pattern=r"^[A-Z][A-Z0-9.\-]*$")


def assess(plan: PlanVersion, account: Account):
    basis = plan.max_entry_price if plan.max_entry_price is not None else plan.planned_entry_price
    stop, shares = plan.stop_loss_price, plan.planned_shares
    gaps = []
    for value, name in [(basis, "entry_price"), (stop, "stop_loss"), (shares, "shares")]:
        if value is None:
            gaps.append("missing_" + name)
        elif value <= 0:
            gaps.append("invalid_" + name)
    if basis is not None and stop is not None and stop >= basis:
        gaps.append("stop_not_below_entry")
    notes = ["假设按止损价成交，跳空或滑点可能导致更高亏损", *gaps]
    loss = pct = None
    status = "uncalculable"
    if not gaps:
        equity, limit = account.account_equity, account.default_max_risk_pct
        with localcontext() as ctx:
            ctx.prec = max(38, len(basis.as_tuple().digits) + len(stop.as_tuple().digits) + 24)
            loss = (basis - stop) * shares
            if equity is None or equity <= 0:
                status = "partial_no_equity"
                notes.append("账户资金缺失或无效")
            else:
                pct = loss * 100 / equity
                status = "exceeded" if limit is not None and loss * 100 > equity * limit else "ok"

    if not plan.entry_conditions_json:
        gaps.append("missing_entry_conditions")
    if not plan.exit_conditions_json:
        gaps.append("missing_exit_plan")
    missing = any(g.startswith("missing_") for g in gaps)
    for condition in plan.entry_conditions_json + (plan.exit_conditions_json or []):
        if condition.get("ambiguous") or not str(condition.get("text") or "").strip():
            gaps.append("ambiguous_condition")
            break
    return dict(
        calc_basis_price=None if basis is None else str(basis),
        estimated_loss_amount=None if loss is None else str(loss),
        estimated_loss_pct=None if pct is None else str(pct),
        risk_status=status,
        risk_notes="；".join(notes),
        reconstructable_status="missing_fields" if missing else "ambiguous" if gaps else "ready",
        reconstructable_gaps_json=gaps,
    )
