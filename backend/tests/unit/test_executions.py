import httpx
import pytest
from app import config
from app.main import app


@pytest.mark.anyio
@pytest.mark.parametrize(
    "kind,field",
    [
        ("ordered_as_planned", "order_submitted_at"),
        ("ordered_deviated_after_review", "filled_at"),
        ("ordered_bypassed_review", "order_submitted_at"),
        ("abandoned", "decision_at"),
    ],
)
async def test_publish_gate(path, db, monkeypatch, plan_data, kind, field):
    monkeypatch.setattr(config, "DB_PATH", path)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test/api/") as client,
    ):
        assert (await client.patch("settings/account", json={"account_equity": "10000"})).status_code == 200
        pid = (await client.post("plans", json=plan_data)).json()["plan"]["id"]
        body = dict(
            decision_type=kind,
            decision_reason="记录",
            reminder_influence="no_effect",
            post_trade_notes="草稿",
        )
        if kind != "abandoned":
            body.update(actual_shares=120, decision_at="2024-01-01T05:00:00Z")
        entry = (await client.post(f"plans/{pid}/executions", json=body)).json()
        assert entry["shares_delta"] == (None if kind == "abandoned" else 20)
        revision = dict(plan_data, planned_shares=200)
        revision.pop("symbol")
        assert (await client.post(f"plans/{pid}/versions", json=revision)).status_code == 200
        listed = (await client.get("executions")).json()
        assert listed == [dict(entry, symbol=plan_data["symbol"], planned_shares=100)]
        url = "executions/" + entry["id"]
        assert (await client.post(url + "/publish-review")).status_code == 422
        assert db.execute("SELECT count(*) FROM review_versions").fetchone() == (0,)
        assert db.execute("SELECT post_trade_notes FROM execution_records").fetchone() == ("草稿",)
        patch = {field: "2024-01-02T12:00:00+08:00"}
        if field == "order_submitted_at":
            patch["filled_at"] = "2024-01-02T05:00:00Z"
        assert (await client.patch(url, json=patch)).status_code == 200
        first = (await client.post(url + "/publish-review")).json()
        assert first["trade_occurred_at"] == "2024-01-02T04:00:00.000000Z"
        assert first["source_execution_id"] == entry["id"]
        assert (await client.post(url + "/publish-review")).json() == first
        await client.patch(url, json={"post_trade_notes": "补写"})
        second = (await client.post(url + "/publish-review")).json()
        assert second["logical_review_id"] == first["logical_review_id"]
        assert second["version_no"] == 2 and "草稿" in first["body_text"]
        assert (await client.get(f"plans/{pid}")).json()["executions"][0]["logical_review_id"] == first[
            "logical_review_id"
        ]
