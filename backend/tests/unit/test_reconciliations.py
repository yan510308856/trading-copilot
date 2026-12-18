import httpx
import pytest
from app import config
from app.main import app


PERIOD = dict(
    period_start="2026-12-01",
    period_end="2026-12-15",
    broker_total_orders=10,
    matched_recorded_orders=7,
    abandoned_or_unmatched_count=2,
    notes="逐笔核对",
)


@pytest.mark.anyio
async def test_reconciliation_round_trip(path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", path)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        url = "/api/reconciliations"
        assert (await client.get(url)).json() == []
        response = await client.post(url, json=PERIOD)
        assert response.status_code == 200
        result = response.json()
        assert result == PERIOD | {
            "id": result["id"],
            "created_at": result["created_at"],
            "unrecorded_orders": 3,
        }
        earlier = await client.post(url, json=PERIOD | {"period_end": "2026-12-01", "unrecorded_orders": 3})
        assert (await client.get(url)).json() == [result, earlier.json()]


@pytest.mark.anyio
@pytest.mark.parametrize(
    "change",
    [
        {"period_end": "2026-11-30"},
        {"matched_recorded_orders": 11},
        {"broker_total_orders": -1},
        {"matched_recorded_orders": -1},
        {"abandoned_or_unmatched_count": -1},
        {"unrecorded_orders": 1},
        {"broker_total_orders": 10.5},
    ],
)
async def test_invalid_reconciliation_is_not_saved(path, monkeypatch, change):
    monkeypatch.setattr(config, "DB_PATH", path)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post("/api/reconciliations", json=PERIOD | change)
        assert response.status_code == 422
        assert (await client.get("/api/reconciliations")).json() == []
