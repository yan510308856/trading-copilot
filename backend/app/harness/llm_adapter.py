import asyncio
import json
import os
from typing import Literal

import httpx
from pydantic import BaseModel, Field, ValidationError

from app import telemetry
from app.config import LIMITS, MODELS
from app.db.records import one
from app.harness import budget
from app.harness.compactor import count_tokens

ENDPOINTS = {
    "deepseek": "https://api.deepseek.com/chat/completions",
    "openai": "https://api.openai.com/v1/chat/completions",
}


class Function(BaseModel):
    name: str = Field(min_length=1)
    # Keep even a malformed wire value until invoke() can audit its rejection.
    arguments: object = None


class ToolCall(BaseModel):
    id: str = Field(min_length=1, pattern=r"^\S+$")
    type: Literal["function"]
    function: Function


class ToolBatch(BaseModel):
    """Only the provider's message envelope may initiate tool execution."""

    role: Literal["assistant"] = "assistant"
    content: str | None = None
    tool_calls: list[ToolCall] = Field(min_length=1)


class ModelAdapter:
    def __init__(self, transport=None):
        self.transport = transport

    def check(self, provider):
        if not os.getenv(provider.upper() + "_API_KEY"):
            raise ValueError("模型密钥未配置")

    async def send(self, provider, body):
        key = os.environ[provider.upper() + "_API_KEY"]
        async with httpx.AsyncClient(
            transport=self.transport, timeout=LIMITS["http_timeout_seconds"], follow_redirects=False
        ) as client:
            response = await client.post(
                ENDPOINTS[provider], headers={"Authorization": "Bearer " + key}, json=body
            )
            response.raise_for_status()
            return response.json()


async def request(
    db,
    adapter,
    provider,
    messages,
    *,
    purpose,
    job_id=None,
    ledger_type="daily",
    eval_run_id=None,
    emit=None,
    tools=None,
):
    adapter.check(provider)
    model = MODELS[provider]
    cap = LIMITS["max_output_tokens"]
    body = {
        "model": model["model_name"],
        "messages": messages,
        "response_format": {"type": "json_object"},
        model["max_output_param_name"]: cap,
        "temperature": 0,
    }
    if provider == "deepseek":
        body["thinking"] = {"type": "disabled"}
    else:
        body.update(store=False, service_tier="default")
    if tools:
        if not model["supports_tool_calling"]:
            raise ValueError("模型不支持原生工具调用")
        body["tools"] = tools
    estimate = count_tokens(messages, tools)
    cid = budget.reserve(
        db,
        model,
        estimate,
        cap,
        ledger_type=ledger_type,
        purpose=purpose,
        job_id=job_id,
        eval_run_id=eval_run_id,
    )

    if ledger_type == "eval" and hasattr(adapter, "call_ids"):
        adapter.call_ids.append(cid)

    def notify():
        if emit:
            row = one(db, "SELECT * FROM llm_calls WHERE call_id=?", (cid,))
            remaining = budget.balance(db, row["billing_month"])[ledger_type]["remaining_micro_usd"]
            emit(
                "budget_update",
                dict(
                    ledger_type=ledger_type,
                    reserved_micro_usd=row["reserved_micro_usd"],
                    actual_micro_usd=row["actual_micro_usd"],
                    remaining_micro_usd=remaining,
                ),
            )

    notify()
    # 事务已提交。HTTP/超时或缺少可信 usage 时保持原预留，绝不重发。
    with telemetry.timed("llm_http", call_id=cid, provider=provider, purpose=purpose):
        async with asyncio.timeout(LIMITS["http_timeout_seconds"]):
            data = await adapter.send(provider, body)
    with telemetry.timed("settle", call_id=cid) as stats:
        usage = data["usage"]
        inputs, outputs = usage["prompt_tokens"], usage["completion_tokens"]
        cached = usage.get(
            "prompt_cache_hit_tokens", (usage.get("prompt_tokens_details") or {}).get("cached_tokens", 0)
        )
        reasoning = (usage.get("completion_tokens_details") or {}).get("reasoning_tokens", 0)
        if (
            not all(type(x) is int for x in (inputs, outputs, cached, reasoning))
            or not 0 <= reasoning <= outputs
        ):
            raise ValueError("无效 usage")
        amount = budget.cost(model, inputs, outputs, cached)
        if not budget.settle(
            db,
            cid,
            amount,
            inputs=inputs,
            outputs=outputs,
            reasoning=reasoning,
            request_id=data.get("id"),
            note=f"usage_at_configured_upper_rate cached={cached} provider_cost={usage.get('cost')}",
        ):
            raise ValueError("账单冲突")
        stats.update(
            input_tokens=inputs,
            output_tokens=outputs,
            cached_tokens=cached,
            cache_hit_ratio=round(cached / inputs, 6) if inputs else None,
            cost_micro_usd=amount,
        )
        notify()
        if inputs > LIMITS["max_input_tokens"] or outputs > cap:
            raise ValueError("供应商用量超限")
    return _parse_message(data["choices"][0]["message"], tools), cid


def _parse_message(message, tools):
    if message.get("tool_calls") not in (None, []):
        if not tools:
            raise ValueError("本轮未开放原生工具")
        try:
            batch = ToolBatch.model_validate(message, strict=True)
        except ValidationError as exc:
            raise ValueError("原生工具调用格式错误") from exc
        if len({c.id for c in batch.tool_calls}) != len(batch.tool_calls):
            raise ValueError("重复的 tool_call_id")
        return batch
    content = message["content"]
    try:
        return json.loads(content)
    except (json.JSONDecodeError, TypeError):
        return content
