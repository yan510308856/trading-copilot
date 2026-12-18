from concurrent.futures import ThreadPoolExecutor

import pytest
from app.db.connection import connect, immediate
from app.db.records import dump, utc
from app.db.repositories import jobs, profiles
from app.market.snapshot import capture, expand, freeze, read
from app.retrieval.hybrid import job_rules, retrieve, rules
from app.retrieval.importer import (
    Review,
    Rule,
    confirm_rule,
    import_reviews,
    import_rules,
)

T = "2024-12-05T21:00:00.000000Z"
EARLY = "2024-12-01T10:00:00.000000Z"
LATE = "2024-12-10T10:00:00.000000Z"


def rule(text):
    return Rule(
        rule_key="double_bottom.neckline",
        title="neckline",
        body_text=text,
        pattern_type="double_bottom",
        is_shared_stage1=True,
        source_system="fixture",
        source_record_id="1",
    )


def review(ref, **changes):
    return Review(
        **(
            dict(
                symbol="AAPL",
                pattern_type="double_bottom",
                trade_occurred_at=EARLY,
                authored_at=EARLY,
                deviation_confirmed_at=EARLY,
                deviation_tags_json=["early"],
                body_text="original",
                source_system="import_csv",
                source_record_id=ref,
            )
            | changes
        )
    )


def test_rule_replay_after_superseded(db, plan, bar):
    # 在测试库重建 12/01 已确认的历史资料。生产导入接口不允许回填首次取得时间。
    (v1,) = import_rules(db, [rule("first")])
    confirm_rule(db, v1)
    capture(db, "AAPL", [bar(observed_at=T)])
    with immediate(db):
        db.execute("UPDATE rule_versions SET confirmed_at=?,first_seen_at=?", (EARLY, EARLY))
        db.execute("UPDATE market_bars SET first_seen_at=?", (T,))
    m = freeze(db, "AAPL", cutoff=T)
    job = jobs.start(db, plan["id"], plan["current_version_id"], m["id"])
    before = job_rules(db, job, shared=True)
    assert [r["id"] for r in before] == [v1]
    (v2,) = import_rules(db, [rule("second")])
    confirm_rule(db, v2)
    assert (
        db.execute("SELECT status,superseded_at FROM rule_versions WHERE id=?", (v1,)).fetchone()[0]
        == "superseded"
    )
    with immediate(db):
        db.execute("UPDATE rule_versions SET superseded_at=? WHERE id=?", (LATE, v1))
        db.execute("UPDATE rule_versions SET first_seen_at=?,confirmed_at=? WHERE id=?", (LATE, LATE, v2))
    replay = jobs.start(
        db, plan["id"], plan["current_version_id"], m["id"], mode="replay", original_job_id=job
    )
    assert job_rules(db, replay, shared=True) == before
    assert rules(db, LATE, "replay")[0]["id"] == v2
    assert rules(db, T, "live") == []
    assert db.execute("SELECT active_review_job_id FROM plans").fetchone() == (job,)


def test_exact_cutoff_and_late_import(db, path, bar):
    capture(db, "AAPL", [bar(observed_at=T), bar(1, observed_at=LATE)])
    (rid,) = import_rules(db, [rule("before")])
    confirm_rule(db, rid)
    original, *_ = import_reviews(
        db,
        [
            review("old"),
            review("equal", authored_at=T),
            review("trade", trade_occurred_at=T),
            review("seen"),
            review("unverified", time_verified=False),
        ],
    )
    with immediate(db):
        db.execute("UPDATE market_bars SET first_seen_at=?", (T,))
        db.execute(
            "UPDATE review_versions SET first_seen_at=CASE WHEN source_record_id='seen' THEN ? ELSE ? END",
            (T, EARLY),
        )
        db.execute("UPDATE rule_versions SET confirmed_at=?, first_seen_at=?", (T, T))
    manifest = freeze(db, "AAPL", cutoff=T)
    assert [b["observed_at"] for b in read(db, manifest["id"])["bars"]] == [T]

    def lookup():
        return retrieve(db, T, "replay", "double_bottom", query="neckline")

    before = lookup()
    assert [c["id"] for c in before["cases"]] == [original["id"]]
    assert len(before["rules"]) == 1

    def mutate():
        with connect(path) as writer:
            latest = import_reviews(
                writer, [review("old", body_text="changed"), review("late"), review("another")]
            )
            import_rules(writer, [rule("future")])
            with immediate(writer):
                writer.execute("INSERT INTO rule_versions_fts(rule_versions_fts) VALUES ('rebuild')")
            pid = profiles.draft(
                writer,
                pattern_type="double_bottom",
                deviation_type="early",
                summary_text="late",
                source_ids=[item["id"] for item in latest],
            )
            profiles.decide(writer, pid, "confirm")

    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(mutate)
        assert lookup() == before
        future.result(timeout=10)
    assert dump(before) == dump(lookup())
    assert retrieve(db, T, "historical_eval", "double_bottom", rule_ids=[rid], query="neckline") == before
    assert retrieve(db, utc(), "live", "double_bottom")["profiles"]
    with pytest.raises(ValueError):
        rules(db, T, "historical_eval")


def test_historical_simulation(db, bar):
    event = dict(
        event_type="earnings",
        source_name="test",
        source_version="1",
        title="earnings",
        summary="announced",
        event_date="2025-01-01",
        published_at=T,
    )
    capture(
        db,
        "AAPL",
        [bar(observed_at=T), bar(1, observed_at=LATE)],
        [event, event | {"published_at": LATE, "source_version": "2"}],
    )
    with pytest.raises(ValueError):
        freeze(db, "AAPL", cutoff=T)
    m = freeze(db, "AAPL", cutoff=T, mode="historical_eval")
    expand(db, m["id"], "check_event_risk")
    result = read(db, m["id"], mode="historical_eval")
    assert len(result["events"]) == len(result["bars"]) == 1
    assert m["provenance_limitations"]
    with pytest.raises(ValueError):
        read(db, m["id"])
    (rid,) = import_rules(db, [rule("sim")])
    assert not rules(db, T, "historical_eval", ids=[rid])
    confirm_rule(db, rid)
    assert rules(db, T, "historical_eval", ids=[rid])[0]["id"] == rid
    assert not rules(db, T, "replay", ids=[rid])
