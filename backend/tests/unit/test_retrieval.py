import json

import pytest
from app.config import ROOT
from app.db.connection import connect, immediate, migrate
from app.db.records import insert, utc
from app.db.repositories import profiles
from app.retrieval.hybrid import retrieve, rules
from app.retrieval.importer import (
    Review,
    Rule,
    confirm_rule,
    import_reviews,
    import_rules,
)


def sample(ref, **kwargs):
    data = dict(
        symbol="XYZ",
        pattern_type="double_bottom",
        trade_occurred_at="2024-02-01T01:00:00Z",
        authored_at="2024-02-01T02:00:00Z",
        deviation_confirmed_at="2024-02-02T00:00:00Z",
        deviation_tags_json=["early"],
        source_system="import_csv",
        source_record_id=ref,
        body_text=ref,
    )
    return Review(**(data | kwargs))


def test_dedup_and_unknown(db):
    seeds = [Rule(**d) for d in json.loads((ROOT / "config/rules_seed/pa.json").read_text())]
    general = Rule(
        rule_key="general",
        pattern_type="general",
        title="background",
        body_text="trend",
        source_system="test",
        source_record_id="abc",
    )
    ids = import_rules(db, seeds + [general])
    assert import_rules(db, seeds + [general]) == ids
    assert rules(db, utc(), "live") == []
    for rid in ids:
        confirm_rule(db, rid)
    assert len(rules(db, utc(), "live", shared=True)) == 3
    assert rules(db, utc(), "live", query="trend")[0]["id"] == ids[-1]
    original, duplicate, edited, incomplete = import_reviews(
        db, [sample("a"), sample("a"), sample("a", body_text="v2"), sample("b", trade_occurred_at=None)]
    )
    assert original == duplicate
    assert edited["logical_review_id"] == original["logical_review_id"]
    assert edited["version_no"] == 2 and not incomplete["time_verified"]
    assert db.execute("SELECT count(*) FROM review_versions").fetchone() == (2,)
    result = retrieve(db, utc(), "live", "unknown")
    assert [r["id"] for r in result["rules"]] == [ids[-1]]
    assert not result["cases"] and not result["profiles"]


def test_rank_and_filter_before_top_k(db, manifest, tmp_path):
    features = dict(swing_sequence="LHL", retracement_pct=5, key_level_relation="above")
    for ref, split in [("final-group", "final"), ("other", "dev")]:
        insert(
            db,
            "eval_cases",
            dict(
                id=ref,
                split=split,
                segment_group_id=ref,
                symbol="AAPL",
                cutoff_ts=manifest["cutoff_ts"],
                manifest_id=manifest["id"],
                complexity="simple",
                case_category="pending",
                user_plan_json="{}",
                ground_truth_pattern_json="{}",
                ground_truth_signal_json="{}",
                created_at=utc(),
            ),
        )
    candidates = [
        sample(f"r{i}", eval_segment_group_id=group, structural_features_json=features)
        for i, group in enumerate(["same", "final-group", "other"])
    ]
    import_reviews(
        db,
        candidates
        + [
            sample("far"),
            sample("near", structural_features_json={"retracement_pct": 6}),
            sample("weekly", timeframe="W"),
        ],
    )
    result = retrieve(
        db, utc(), "historical_eval", "double_bottom", rule_ids=[], features=features, segment_group_id="same"
    )
    assert [c["body_text"] for c in result["cases"]] == ["r2", "near", "far"]
    assert result["cases"][0]["similarity_score"] == 1
    isolated = tmp_path / "eval_memory_fixture.sqlite"
    migrate(isolated)
    with connect(isolated) as memory:
        import_reviews(memory, [sample("fixture"), candidates[1]])
        statements = []
        memory.set_trace_callback(statements.append)
        result = retrieve(
            db,
            utc(),
            "historical_eval",
            "double_bottom",
            rule_ids=[],
            eval_memory_fixture=memory,
            segment_group_id="same",
        )
        memory.set_trace_callback(None)
        assert statements[0] == "BEGIN" and statements[-1] == "ROLLBACK"
        assert sum(sql.startswith("WITH visible") for sql in statements) == 2
        assert [c["body_text"] for c in result["cases"]] == ["fixture"]
    with pytest.raises(ValueError):
        retrieve(db, utc(), "historical_eval", "double_bottom", rule_ids=[], eval_memory_fixture=db)


def test_profile_sources_and_events(db):
    sources = import_reviews(db, [sample(str(i)) for i in range(3)])
    args = dict(
        pattern_type="double_bottom",
        deviation_type="early",
        summary_text="提醒",
        source_ids=[s["id"] for s in sources],
    )
    pid = profiles.draft(db, **args)

    def lookup(t):
        return retrieve(db, t, "replay", "double_bottom")["profiles"]

    assert not lookup(utc())
    profiles.decide(db, pid, "confirm")
    effective = db.execute("SELECT effective_at FROM profile_status_events WHERE status='active'").fetchone()[
        0
    ]
    assert not lookup(effective)
    before = utc()
    assert len(lookup(before)[0]["sources"]) == 3
    new = profiles.draft(db, **args, previous_id=pid)
    profiles.decide(db, new, "confirm")
    assert [p["id"] for p in lookup(utc())] == [new]
    profiles.decide(db, new, "revoke")
    assert not lookup(utc())
    assert [p["id"] for p in lookup(before)] == [pid]
    with immediate(db):
        db.execute(
            "UPDATE review_versions SET deviation_confirmed_at=? WHERE id=?", (before, sources[1]["id"])
        )
    assert not lookup(before)
    with pytest.raises(ValueError):
        profiles.draft(db, **(args | {"source_ids": [sources[0]["id"]] * 2}))


def test_eval_job_binding_and_no_live_publication(db, plan, bar):
    from app.db.repositories import jobs
    from app.market.snapshot import capture, freeze
    from app.retrieval.hybrid import retrieve_for_job

    import_reviews(db, [sample("same", eval_segment_group_id="source"), sample("other")])
    cutoff = utc()
    capture(db, "AAPL", [bar()])
    m = freeze(db, "AAPL", cutoff=cutoff, mode="historical_eval")
    insert(
        db,
        "eval_cases",
        dict(
            id="case",
            split="dev",
            segment_group_id="source",
            symbol="AAPL",
            cutoff_ts=cutoff,
            manifest_id=m["id"],
            complexity="simple",
            case_category="pending",
            user_plan_json="{}",
            ground_truth_pattern_json="{}",
            ground_truth_signal_json="{}",
            created_at=utc(),
        ),
    )
    rule = Rule(
        rule_key="r",
        pattern_type="general",
        title="支撑规则",
        body_text="先看支撑区域",
        source_system="test",
        source_record_id="sim",
    )
    (rid,) = import_rules(db, [rule])
    confirm_rule(db, rid)
    config = {"rule_bundle_version": "simulated-v1", "frozen_rule_version_ids_json": [rid]}
    insert(
        db,
        "eval_runs",
        dict(
            id="run",
            experiment_type="retrieval",
            split="dev",
            config_json=json.dumps(config),
            status="running",
            started_at=utc(),
        ),
    )
    jid = jobs.start(
        db, plan["id"], plan["current_version_id"], m["id"], mode="historical_eval", eval_run_id="run"
    )
    result = retrieve_for_job(db, jid, "double_bottom", query="支撑", eval_case_id="case")
    assert [r["id"] for r in result["rules"]] == [rid]
    assert [r["body_text"] for r in result["cases"]] == ["other"]
    with pytest.raises(LookupError):
        retrieve_for_job(db, jid, "double_bottom")
    jobs.transition(db, jid, "stage1")
    assert jobs.publish(db, jid, "stage1", {"simulation": True})
    assert db.execute("SELECT active_review_job_id,published_review_job_id FROM plans").fetchone() == (
        None,
        None,
    )


def test_configured_minimum_applies_to_drafts_and_existing_profiles(db, monkeypatch):
    from app.config import LIMITS

    sources = import_reviews(db, [sample(str(i)) for i in range(3)])
    ids = [s["id"] for s in sources]
    args = dict(pattern_type="double_bottom", deviation_type="early", summary_text="提前")
    with pytest.raises(ValueError, match="门槛"):
        profiles.draft(db, **args, source_ids=ids[:2])
    with pytest.raises(ValueError, match="重复"):
        profiles.draft(db, **args, source_ids=[ids[0], ids[0], ids[1]])
    pid = profiles.draft(db, **args, source_ids=ids)
    profiles.decide(db, pid, "confirm")
    t = utc()
    assert len(retrieve(db, t, "live", "double_bottom")["profiles"]) == 1
    monkeypatch.setitem(LIMITS, "profile_min_occurrences", 4)
    assert not retrieve(db, t, "live", "double_bottom")["profiles"]
    with pytest.raises(ValueError, match="门槛"):
        profiles.draft(db, **args, source_ids=ids)
