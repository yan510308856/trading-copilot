import re

import pytest
from fastapi.testclient import TestClient

from app import config
from app.db.connection import connect
from app.db.repositories import plans
from app.domain.risk import Account
from app.main import app
from evals.seed_demo import seed_demo


def test_seed_twice_and_browse_offline(tmp_path, monkeypatch):
    # Simulate a clone with no m4.sqlite3 and no provider credentials.
    for key in ("OPENAI_API_KEY", "DEEPSEEK_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    for name in ("evals", "config"):
        (tmp_path / name).symlink_to(config.ROOT / name, target_is_directory=True)
    path = tmp_path / "data/demo.sqlite3"
    monkeypatch.setattr(config, "DB_PATH", path)
    monkeypatch.setattr(config, "ROOT", tmp_path)
    seed_demo()
    with connect(path) as db:
        first = list(db.iterdump())
    seed_demo()
    with connect(path) as db:
        assert list(db.iterdump()) == first
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        assert db.execute("SELECT count(*) FROM rule_versions WHERE status='active'").fetchone() == (3,)
        assert db.execute("SELECT count(*) FROM profile_status_events WHERE status='active'").fetchone() == (
            1,
        )
        assert db.execute("SELECT count(*) FROM eval_runs").fetchone() == (14,)
    with TestClient(app) as client:

        def get(url):
            result = client.get("/api" + url)
            assert result.status_code == 200, url
            return result.json()

        assert get("/settings/account")["account_equity"] == "50000"
        listed = get("/plans")
        assert sorted(p["symbol"] for p in listed) == ["AAPL", "NVDA", "TSLA"]
        details = {p["symbol"]: get("/plans/" + p["id"]) for p in listed}
        aapl = details["AAPL"]
        assert aapl["executions"][0]["shares_delta"] == 10
        assert aapl["executions"][0]["logical_review_id"]
        assert details["NVDA"]["versions"][0]["risk_status"] == "exceeded"
        assert details["TSLA"]["executions"][0]["decision_type"] == "abandoned"
        jid = aapl["plan"]["published_review_job_id"]
        assert jid == aapl["published_review"]["id"]
        review = get("/reviews/" + jid)
        assert review["job"]["status"] == "completed" and not review["calls"]
        bars = {b["bar_ref"]: b for b in review["evidence"]["bars"]}
        assert len(bars) == 60 and review["evidence"]["swings"]
        stages = review["stages"]
        assert stages["stage1"]["pattern"]["name"] == "double_bottom"
        for stage in ("stage1", "stage2a"):
            for ref in stages[stage]["references"]:
                assert bars[ref["ref_id"]]["id"] == ref["record_id"]
        assert stages["stage2a"]["conditions"][0]["status"] == "met"
        assert len(stages["stage2b"]["reminders"][0]["source_review_refs"]) == 3
        assert client.post(f"/api/plans/{aapl['plan']['id']}/reviews").status_code == 403
        assert client.post("/api/profiles/draft", json={}).status_code == 403
        runs = get("/evals/runs")
        assert len(runs) == 14
        assert runs[0]["metrics"]["completed_items"] == 99
        assert runs[0]["metrics"]["paired"]["split_hash"] == "15/15 = 100.00%"
        folder = tmp_path / "evals/reports"
        for run in runs:
            url = "/evals/runs/" + run["id"]
            detail = get(url)
            assert len(detail["items"]) == run["metrics"]["completed_items"]
            assert sum(x["cost_micro_usd"] for x in detail["items"]) == run["metrics"]["cost_micro_usd"]
            for ext in ("html", "md"):
                res = client.get("/api" + url + "/report/" + ext)
                assert res.status_code == 200 and "sandbox" in res.headers["content-security-policy"]
                assert res.content == (folder / (run["id"] + "." + ext)).read_bytes()
        comparison = client.get("/api/evals/runs/archive/retest.html")
        assert comparison.status_code == 200
        links = re.findall(r'href="\./([^"]+)"', comparison.text)
        assert len(links) == 8
        for name in links:
            assert client.get("/api/evals/runs/archive/" + name).status_code == 200
        assert client.get("/api/evals/runs/archive/.env").status_code == 404
    assert not (tmp_path / "data/m4.sqlite3").exists()
    with connect(path) as db:
        assert db.execute("SELECT count(*) FROM llm_calls").fetchone() == (0,)


def test_seed_refuses_personal_database(db, path):
    plans.update_account(db, Account(account_equity=12345))
    with pytest.raises(ValueError, match="空库"):
        seed_demo(path)
    assert plans.account(db)["account_equity"] == "12345"
