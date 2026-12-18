import pytest
from app.db.repositories import plans
from app.domain.risk import Account, NewPlan, PlanVersion, assess


@pytest.mark.parametrize(
    ("changes", "equity", "status", "loss", "pct"),
    [
        ({}, "10000", "exceeded", "200", "2"),
        ({"planned_shares": 50}, "10000", "ok", "100", "1"),
        ({"max_entry_price": "51.01"}, "0", "partial_no_equity", "301.00", None),
        ({"planned_entry_price": "48.03"}, None, "partial_no_equity", "3.00", None),
        ({"stop_loss_price": "50"}, "10000", "uncalculable", None, None),
        ({"stop_loss_price": None}, "10000", "uncalculable", None, None),
        ({"planned_shares": -1}, "10000", "uncalculable", None, None),
        ({"max_entry_price": "0"}, "10000", "uncalculable", None, None),
    ],
)
def test_decimal_risk(plan_data, changes, equity, status, loss, pct):
    result = assess(
        NewPlan(**(plan_data | changes)), Account(account_equity=equity, default_max_risk_pct="1")
    )
    assert result["risk_status"] == status
    assert result["estimated_loss_amount"] == loss
    assert result["estimated_loss_pct"] == pct


def test_snapshot_and_reconstructability(db, plan_data):
    plans.update_account(db, Account(account_equity="10000", default_max_risk_pct="1"))
    result = plans.save(db, NewPlan(**plan_data))
    assert result["plan_version"]["reconstructable_status"] == "ready"
    plans.update_account(db, Account(account_equity="20000"))
    pid = result["plan"]["id"]
    del plan_data["symbol"]
    plan_data["exit_conditions_json"] = None
    new = plans.save(db, PlanVersion(**plan_data), pid)["plan_version"]
    assert new["reconstructable_gaps_json"] == ["missing_exit_plan"]
    assert new["reconstructable_status"] == "missing_fields"
    assert new["risk_status"] == "ok"
    latest, first = plans.detail(db, pid)["versions"]
    assert (latest["account_equity_snapshot"], first["account_equity_snapshot"]) == ("20000", "10000")
    assert (
        first["risk_status"] == "exceeded"
        and first["original_intent_text"] == plan_data["original_intent_text"]
    )
    plan_data["exit_conditions_json"] = [{"text": "择机卖出", "ambiguous": True}]
    assert assess(PlanVersion(**plan_data), Account())["reconstructable_status"] == "ambiguous"
