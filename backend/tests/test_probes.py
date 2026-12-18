import json
import sqlite3
from datetime import UTC, datetime

import httpx
import pytest
from app.config import ROOT
from app.db.connection import connect, migrate
from app.harness import budget

from evals.market_probe import inspect_bar
from evals.model_probe import MODELS, cost, probe, probe_body, reservation


def test_draft_rules():
    rules = json.loads((ROOT / "config/rules_seed/pa.json").read_text())
    assert {r["pattern_type"] for r in rules} == {"three_push_wedge", "double_bottom", "support_buy"}
    for rule in rules:
        assert rule["status"] == "draft" and rule["timeframe"] == "D"
        assert "正例" in rule["body_text"] and "反例" in rule["body_text"]


def test_market_observation_is_not_bucket_start():
    result = {
        "meta": {
            "symbol": "AAPL",
            "dataGranularity": "1d",
            "exchangeTimezoneName": "America/New_York",
            "regularMarketTime": 1797282001,
        },
        "timestamp": [1797258600],
        "indicators": {"quote": [{k: [1] for k in ("open", "high", "low", "close", "volume")}]},
    }
    start = datetime.fromtimestamp(1797258600, UTC)
    with pytest.raises(ValueError):
        inspect_bar(result, start)
    bar = inspect_bar(result, datetime(2026, 12, 15, tzinfo=UTC))
    assert bar["bar_ref"] == "AAPL/D/2026-12-14"
    assert bar["bucket_start"] < bar["regularMarketTime"] < bar["observed_at"] == bar["first_seen_at"]
    assert bar["time_verified"] == 0


@pytest.mark.parametrize("model", MODELS, ids=lambda m: m["provider"])
def test_probe_cap_and_reservation(tmp_path, monkeypatch, model):
    path = tmp_path / "probe.sqlite"
    migrate(path)
    estimate, amount = reservation(model, probe_body(model))
    assert amount == {"deepseek": 126, "openai": 66}[model["provider"]]
    assert cost(model, 1, 0) == 1

    def fake_post(url, *, json, **kwargs):
        assert not db.in_transaction
        assert db.execute("SELECT estimated_input_tokens FROM llm_calls").fetchone() == (estimate,)
        assert json[model["max_output_param_name"]] == 64
        assert db.execute("SELECT ledger_type,status,reserved_micro_usd FROM llm_calls").fetchone() == (
            "eval",
            "reserved",
            amount,
        )
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={
                "id": "example",
                "usage": {"prompt_tokens": 10, "completion_tokens": 1, "prompt_cache_hit_tokens": 0},
                "choices": [{"message": {"content": "OK"}}],
            },
        )

    monkeypatch.setattr(httpx, "post", fake_post)
    with connect(path) as db:
        probe(db, model, "fake")
        row = db.execute("SELECT status,actual_micro_usd FROM llm_calls").fetchone()
        assert row == ("settled", 3 if model["provider"] == "openai" else 5)
        budget.configure(db, 3_000_000, row[1])
        with pytest.raises(budget.BudgetExceededError):
            budget.reserve(db, model, estimate, 64, ledger_type="eval", purpose="eval_run")
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("UPDATE budget_configs SET eval_cap_micro_usd=2000001")


def test_http_failure_keeps_reservation_without_retry(tmp_path, monkeypatch):
    path = tmp_path / "probe.sqlite"
    migrate(path)
    requests = []

    def reject(url, **kwargs):
        requests.append(url)
        return httpx.Response(
            429,
            request=httpx.Request("POST", url),
            json={"error": {"code": "insufficient_quota", "message": "secret"}},
        )

    monkeypatch.setattr(httpx, "post", reject)
    model = next(m for m in MODELS if m["provider"] == "openai")
    with connect(path) as db, pytest.raises(SystemExit) as error:
        probe(db, model, "secret")
    assert len(requests) == 1
    assert "secret" not in str(error.value)
    with connect(path) as db:
        assert db.execute("SELECT status,actual_micro_usd,reconciliation_note FROM llm_calls").fetchone() == (
            "reserved",
            None,
            "probe_error=429 insufficient_quota",
        )


def test_probe_input_limit_and_ceiling():
    model = next(m for m in MODELS if m["provider"] == "deepseek")
    assert reservation(model, "x" * 11998) == (12000, 3677)
    with pytest.raises(ValueError, match="超限"):
        reservation(model, "x" * 11999)
    assert cost(model, 8, 1) == 4
    assert cost(model, 1000, 1, cached=1000) == 8
