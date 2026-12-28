from decimal import Decimal
from typing import Any, Literal, Protocol

from pydantic import Field

from app.config import LIMITS
from app.domain.risk import StrictModel
from app.harness.llm_adapter import ToolBatch


class StrategyAction(StrictModel):
    action_type: Literal["call_tool", "ask_user", "submit_stage"]
    tool_name: str | None = None
    tool_args: dict[str, Any] = Field(default_factory=dict)
    gap_reason: str = ""
    question: str | None = None
    payload: dict[str, Any] | None = None


class ReviewStrategy(Protocol):
    async def next_action(
        self,
        stage: Literal["stage1", "stage2a", "stage2a_clarified", "stage2_combined"],
        context_bundle: dict,
        limits_state: dict,
    ) -> StrategyAction: ...


def market_actions(evidence):
    cfg = LIMITS["fixed_pipeline"]
    bars = [b for b in evidence["bars"] if b["timeframe"] == "D"]
    points = [x for x in evidence["swings"] if x["status"] == "confirmed"]
    closes = [Decimal(b["close_price"]) for b in bars]
    changes = [b - a for a, b in zip(closes, closes[1:])]
    first = changes[: cfg["min_swings"]]
    if len(points) - 1 < cfg["min_swings"] or (first and (min(first) > 0 or max(first) < 0)):
        yield (
            "expand_lookback_window",
            {"target_bars": cfg["expanded_daily_bars"]},
            "起始趋势可能截断或有效波段不足",
        )
    days = cfg["volume_average_days"]
    for i in range(max(1, len(bars) - cfg["event_lookback_bars"]), len(bars)):
        gap = abs(Decimal(bars[i]["open_price"]) / closes[i - 1] - 1) * 100
        total = sum(b["volume"] for b in bars[i - days : i]) if i >= days else 0
        if gap >= cfg["gap_pct"] or (
            total and bars[i]["volume"] * days >= Decimal(str(cfg["volume_multiple"])) * total
        ):
            yield "check_event_risk", {}, "跳空或放量达到条件表阈值"
            break
    # 最近两个高点和低点未同向移动时，补查周线。
    levels = [[Decimal(p["price"]) for p in points if p["kind"] == kind] for kind in ("high", "low")]
    if (
        all(len(x) >= 2 for x in levels)
        and (levels[0][-1] - levels[0][-2]) * (levels[1][-1] - levels[1][-2]) <= 0
    ):
        yield "fetch_higher_timeframe", {"timeframe": "W"}, "高低点方向不一致"


def _submit(raw):
    return StrategyAction(action_type="submit_stage", payload=raw if isinstance(raw, dict) else None)


class FixedPipelineStrategy:
    async def next_action(self, stage, context_bundle, limits_state):
        if context_bundle["pending"]:
            name, args, gap = context_bundle["pending"].pop(0)
            return StrategyAction(
                action_type="call_tool", tool_name=name, tool_args=args, gap_reason=gap
            )
        return _submit(await context_bundle["call"]())


class AgentLoopStrategy:
    async def next_action(self, stage, context_bundle, limits_state):
        raw = await context_bundle["call"]()
        if not isinstance(raw, dict) or "action_type" not in raw:
            return _submit(raw)
        action = StrategyAction.model_validate(raw)
        # 澄清也必须走阶段提交和校验，不能单独执行提问工具。
        if stage in ("stage2a", "stage2_combined") and (
            action.action_type == "ask_user"
            or (action.action_type == "call_tool" and action.tool_name == "request_user_clarification")
        ):
            return _submit(action.payload)
        return action


class NativeToolAction(StrategyAction):
    batch: ToolBatch


class NativeToolCallingStrategy:
    async def next_action(self, stage, context_bundle, limits_state):
        raw = await context_bundle["call"]()
        if isinstance(raw, ToolBatch):
            return NativeToolAction(action_type="call_tool", batch=raw)
        return _submit(raw)


STRATEGIES = {
    "fixed": FixedPipelineStrategy,
    "agent": AgentLoopStrategy,
    "native_agent": NativeToolCallingStrategy,
}
