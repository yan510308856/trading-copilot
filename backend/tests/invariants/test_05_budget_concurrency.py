from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from app.config import MODELS
from app.db.connection import connect
from app.harness import budget

# 合成定价，1000 输入加 15% 余量与 100 输出正好 50,000 micro-USD。
MODEL = MODELS["deepseek"] | dict(
    input_price_micro_usd_per_1m=40_000_000, output_price_micro_usd_per_1m=40_000_000, pricing_version="test"
)


def test_two_writers_one_reservation(db, path):
    budget.configure(db, 80_000, 2_000_000)
    gate = Barrier(2, timeout=10)

    def compete(_):
        with connect(path) as conn:
            gate.wait()
            try:
                return budget.reserve(conn, MODEL, 1000, 100, ledger_type="daily", purpose="review_stage1")
            except budget.BudgetExceededError:
                return None

    with ThreadPoolExecutor(2) as pool:
        result = list(pool.map(compete, range(2)))
    assert result.count(None) == 1
    cid = next(filter(None, result))
    assert budget.balance(db)["daily"]["remaining_micro_usd"] == 30_000
    with pytest.raises(budget.BudgetExceededError):
        budget.configure(db, 49_999, 2_000_000)
    with pytest.raises(budget.BudgetExceededError):
        budget.configure(db, 3_000_001, 2_000_000)

    def deliver(_):
        with connect(path) as conn:
            gate.wait()
            return budget.settle(conn, cid, 20_000)

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(deliver, range(2))) == [False, True]
    assert budget.balance(db)["daily"]["remaining_micro_usd"] == 60_000
    assert budget.balance(db)["eval"]["remaining_micro_usd"] == 2_000_000
    with pytest.raises(budget.BudgetExceededError):
        budget.configure(db, 19_999, 2_000_000)
    assert not budget.settle(db, cid, 25_000)
    assert budget.balance(db)["pending"][0]["status"] == "conflict_needs_manual"
    assert budget.balance(db)["daily"]["remaining_micro_usd"] == 30_000
    budget.reconcile(db, cid, 20_000, "核对供应商账单")
    assert budget.balance(db)["daily"]["remaining_micro_usd"] == 60_000


def test_no_borrowing(db):
    budget.configure(db, 3_000_000, 0)
    with pytest.raises(budget.BudgetExceededError):
        budget.reserve(db, MODEL, 1000, 100, ledger_type="eval", purpose="eval_run")
    with pytest.raises(ValueError):
        budget.reserve(db, MODEL, 1000, 100, ledger_type="daily", purpose="eval_run")


def test_late_settlement_stays_in_initiating_month(db):
    from app.db.connection import immediate

    cid = budget.reserve(db, MODEL, 1000, 100, ledger_type="eval", purpose="eval_run")
    with immediate(db):
        db.execute(
            "UPDATE llm_calls SET billing_month='2024-01',created_at='2024-01-31T23:59:59.000000Z' WHERE call_id=?",
            (cid,),
        )
    assert budget.balance(db, "2024-01")["eval"]["reserved_micro_usd"] == 50_000
    assert budget.settle(db, cid, 20_000)
    assert budget.balance(db, "2024-01")["eval"]["spent_micro_usd"] == 20_000
    assert budget.balance(db)["eval"]["spent_micro_usd"] == 0


def test_above_reserved_reconcile_and_duplicate_bill(db):
    budget.configure(db, 50_000, 2_000_000)
    cid = budget.reserve(db, MODEL, 1000, 100, ledger_type="daily", purpose="review_stage1")
    assert not budget.settle(db, cid, 60_000)
    assert budget.balance(db)["pending"][0]["status"] == "conflict_needs_manual"
    with pytest.raises(ValueError):
        budget.reconcile(db, cid, -1, "错误金额")
    row = budget.reconcile(db, cid, 60_000, "供应商账单已核对")
    assert row["status"] == "reconciled_manual" and row["actual_micro_usd"] == 60_000
    assert not budget.settle(db, cid, 60_000)
    state = budget.balance(db)
    assert not state["pending"]
    assert state["daily"] == dict(spent_micro_usd=60_000, reserved_micro_usd=0, remaining_micro_usd=-10_000)
    with pytest.raises(budget.BudgetExceededError):
        budget.reserve(db, MODEL, 1000, 100, ledger_type="daily", purpose="review_stage1")


def test_manual_default_charges_whole_reservation(db):
    cid = budget.reserve(db, MODEL, 1000, 100, ledger_type="daily", purpose="review_stage1")
    budget.recover(db)
    assert budget.reconcile(db, cid, None, "无法确认，保守入账")["actual_micro_usd"] == 50_000


def test_reservation_lock_timeout_is_measured_without_billing(db, path, caplog):
    import json
    import sqlite3

    from app import telemetry
    from app.db.connection import immediate

    with connect(path) as other, immediate(db), telemetry.bind(trace_id="lock-test"):
        other.execute("PRAGMA busy_timeout = 15")
        with pytest.raises(sqlite3.OperationalError, match="locked"):
            budget.reserve(other, MODEL, 1000, 100, ledger_type="daily", purpose="review_stage1")
        assert not other.in_transaction
    assert db.execute("SELECT count(*) FROM llm_calls").fetchone()[0] == 0
    row, = [json.loads(r.getMessage()) for r in caplog.records if r.name == "copilot.trace"]
    assert row["event"] == "reserve" and row["error_type"] == "OperationalError"
    assert row["reserve_ms"] >= row["db_wait_ms"] > 0
