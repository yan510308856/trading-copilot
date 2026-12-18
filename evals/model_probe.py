"""M0 仅探测一次固定短文本。默认离线，--live 指定一家供应商才会计费。"""

import argparse
import json
import os

import httpx
from app.config import DB_PATH, LIMITS
from app.config import MODELS as MODEL_CONFIG
from app.db.connection import connect, immediate, migrate
from app.harness import budget
from app.harness.budget import cost

MODELS = list(MODEL_CONFIG.values())
ENDPOINTS = {
    "openai": "https://api.openai.com/v1/chat/completions",
    "deepseek": "https://api.deepseek.com/chat/completions",
}


def probe_body(model):
    provider = model["provider"]
    limit = model["probe_output_limit"]
    body = {
        "model": model["model_name"],
        model["max_output_param_name"]: limit,
        "messages": [{"role": "user", "content": "Reply only OK."}],
    }
    if provider == "deepseek":
        body["thinking"] = {"type": "disabled"}
    else:
        body.update(service_tier="default", store=False)
    return body


def reservation(model, body):
    # 仅用于固定 ASCII 探测请求，按整个请求的 UTF-8 字节数保守估算，包含消息封装。
    # 不能推广到含工具、图片或动态历史的正式审查。
    estimate = len(json.dumps(body, ensure_ascii=False).encode("utf-8"))
    return estimate, budget.upper_bound(model, estimate, model["probe_output_limit"])


def probe(db, model, key):
    provider = model["provider"]
    limit = model["probe_output_limit"]
    body = probe_body(model)
    estimate, amount = reservation(model, body)
    call_id = budget.reserve(db, model, estimate, limit, ledger_type="eval", purpose="eval_run")
    try:
        response = httpx.post(
            ENDPOINTS[provider],
            json=body,
            headers={"Authorization": f"Bearer {key}"},
            timeout=LIMITS["http_timeout_seconds"],
            follow_redirects=False,
        )
        response.raise_for_status()
        data = response.json()
        usage = data["usage"]
        inputs, outputs = usage["prompt_tokens"], usage["completion_tokens"]
        reasoning = usage.get("completion_tokens_details", {}).get("reasoning_tokens", 0)
        cached = (
            usage["prompt_cache_hit_tokens"]
            if provider == "deepseek"
            else usage.get("prompt_tokens_details", {}).get("cached_tokens", 0)
        )
        if not (0 <= cached <= inputs <= LIMITS["max_input_tokens"] and 0 <= reasoning <= outputs <= limit):
            raise ValueError("用量超出契约")
        charge = cost(model, inputs, outputs, cached)
        if charge > amount:
            raise ValueError("超过预留")
    except (httpx.HTTPError, KeyError, ValueError, TypeError) as exc:
        code = exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else type(exc).__name__
        if isinstance(exc, httpx.HTTPStatusError):
            try:
                reason = exc.response.json()["error"]["code"]
                if reason in (
                    "insufficient_quota",
                    "rate_limit_exceeded",
                    "model_not_found",
                    "invalid_api_key",
                    "unsupported_parameter",
                    "unsupported_value",
                ):
                    code = f"{code} {reason}"
            except (ValueError, KeyError, TypeError):
                pass
        with immediate(db):
            db.execute(
                "UPDATE llm_calls SET reconciliation_note=? WHERE call_id=? AND status='reserved'",
                (f"probe_error={code}", call_id),
            )
        raise SystemExit(f"{provider} {code}，用量未核实，保留预留且不自动重试") from None
    # 按实际用量与配置的上界价核销，保留计价依据以便与供应商对账。
    note = "usage_at_peak_rate" if provider == "deepseek" else "usage_at_standard_rate"
    budget.settle(
        db,
        call_id,
        charge,
        inputs=inputs,
        outputs=outputs,
        reasoning=reasoning,
        request_id=data["id"],
        note=note,
    )
    print(
        provider,
        response.status_code,
        "input",
        inputs,
        "cached",
        cached,
        "output",
        outputs,
        "reasoning",
        reasoning,
        "settled_micro_usd",
        charge,
    )
    if data["choices"][0]["message"]["content"].strip().rstrip(".。!！").casefold() != "ok":
        raise SystemExit("未得到预期 OK，请核对输出")
    print("OK")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", choices=ENDPOINTS)
    args = parser.parse_args()
    for model in MODELS:
        provider = model["provider"]
        if args.live and args.live != provider:
            continue
        _, amount = reservation(model, probe_body(model))
        print(provider, "reserve_micro_usd", amount)
        if args.live == provider:
            name = provider.upper() + "_API_KEY"
            key = os.getenv(name)
            if not key:
                raise SystemExit(f"缺少 {name}")
            migrate(DB_PATH)
            with connect(DB_PATH) as db:
                probe(db, model, key)
