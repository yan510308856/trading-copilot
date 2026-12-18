from datetime import date, timedelta

import pytest
from app.db.connection import connect, migrate
from app.db.repositories import jobs, plans
from app.domain.risk import NewPlan
from app.market.snapshot import capture, freeze


@pytest.fixture
def path(tmp_path):
    path = tmp_path / "trading.sqlite3"
    migrate(path)
    return path


@pytest.fixture
def db(path):
    with connect(path) as db:
        yield db


@pytest.fixture
def plan_data():
    return dict(
        symbol="AAPL",
        original_intent_text="收盘突破才入场",
        buy_reason="双底",
        claimed_pattern="double_bottom",
        planned_entry_price="50",
        stop_loss_price="48",
        planned_shares=100,
        entry_conditions_json=[dict(id="e", text="收盘突破", requires_close=True)],
        invalidation_conditions_json=[],
        exit_conditions_json=[dict(id="x", text="55 离场")],
    )


@pytest.fixture
def plan(db, plan_data):
    return plans.save(db, NewPlan(**plan_data))["plan"]


@pytest.fixture
def bar():
    def make(index=0, **changes):
        day = (date(2024, 1, 1) + timedelta(days=index)).isoformat()
        return (
            dict(
                timeframe="D",
                trade_date=day,
                bar_status="final",
                open_price="10",
                high_price="12",
                low_price="8",
                close_price="11",
                volume=100,
                source_name="fixture",
                source_version="v1",
                observed_at=day + "T21:00:00.000000Z",
            )
            | changes
        )

    return make


@pytest.fixture
def manifest(db, bar):
    capture(db, "AAPL", [bar()])
    return freeze(db, "AAPL")


@pytest.fixture
def start_job(plan, manifest):
    def start(db):
        jid = jobs.start(db, plan["id"], plan["current_version_id"], manifest["id"])
        jobs.transition(db, jid, "stage1")
        return jid

    return start
