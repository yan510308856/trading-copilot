import re
import sqlite3

import httpx
import pytest
from app import config
from app.db import connection
from app.main import app


def test_schema_matches_spec():
    spec = (config.ROOT / "docs/data_and_api_spec.md").read_text()
    section = spec.split("## 2. SQLite")[1].split("## 3. ")[0]
    blocks = re.findall(r"```sql\n(.*?)```", section, re.S)
    assert len(blocks) == 7
    assert (connection.MIGRATIONS / "001_init.sql").read_text() == "\n".join(blocks)


def test_restart_preserves_rows_and_connection_settings(tmp_path):
    path = tmp_path / "test.sqlite"
    connection.migrate(path)
    with connection.connect(path) as db, connection.immediate(db):
        db.execute("INSERT INTO account_settings(id,updated_at) VALUES(1,'2026-12-15T00:00:00.000000Z')")
        db.execute("INSERT INTO rule_versions_fts VALUES ('r1','support','test')")
    connection.migrate(path)
    with connection.connect(path) as db:
        assert db.execute("SELECT id FROM account_settings").fetchall() == [(1,)]
        assert db.execute("SELECT rule_version_id FROM rule_versions_fts('support')").fetchall() == [("r1",)]
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        for key, value in {
            "journal_mode": "wal",
            "synchronous": 1,
            "foreign_keys": 1,
            "busy_timeout": 5000,
            "user_version": 1,
        }.items():
            assert db.execute(f"PRAGMA {key}").fetchone() == (value,)


def test_failed_migration_rolls_back(tmp_path, monkeypatch):
    path = tmp_path / "test.sqlite"
    monkeypatch.setattr(connection, "MIGRATIONS", tmp_path)
    (tmp_path / "001_bad.sql").write_text("CREATE TABLE sample(id TEXT); INVALID;")
    with pytest.raises(sqlite3.OperationalError):
        connection.migrate(path)
    with connection.connect(path) as db:
        assert db.execute("PRAGMA user_version").fetchone() == (0,)
        assert db.execute("SELECT name FROM sqlite_schema").fetchall() == []


@pytest.mark.anyio
async def test_startup_and_openapi(tmp_path, monkeypatch):
    path = tmp_path / "test.sqlite"
    monkeypatch.setattr(config, "DB_PATH", path)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client,
    ):
        assert path.exists()
        assert (await client.get("/api/health")).json() == {"status": "ok"}
        response = await client.get("/openapi.json", headers={"Origin": "http://localhost:5173"})
        assert response.status_code == 200
        assert response.headers["access-control-allow-origin"] == "http://localhost:5173"
        assert response.json()["info"]["title"] == "Trading Discipline Copilot"
