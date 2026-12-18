from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from app.db.connection import connect, immediate
from app.db.repositories import jobs, plans
from app.domain.risk import PlanVersion


def complete(db, jid):
    for stage in ("stage1", "stage2a", "stage2b"):
        assert jobs.publish(db, jid, stage, {"result": jid})


def test_late_result_cannot_overwrite(db, path, plan, start_job):
    ready, release = Event(), Event()

    def delayed():
        with connect(path) as conn:
            a = start_job(conn)
            ready.set()
            assert release.wait(10)
            assert not jobs.publish(conn, a, "stage1", {"old": True})
            return a

    with ThreadPoolExecutor(1) as pool:
        task = pool.submit(delayed)
        assert ready.wait(10)
        b = start_job(db)
        complete(db, b)
        release.set()
        a = task.result(timeout=10)
    assert plans.detail(db, plan["id"])["published_review"]["id"] == b
    assert db.execute("SELECT status,is_published FROM review_jobs WHERE id=?", (a,)).fetchone() == (
        "superseded",
        0,
    )
    assert db.execute("SELECT count(*) FROM review_stage_outputs WHERE job_id=?", (a,)).fetchone() == (1,)


def test_revision_clears_pointers(db, plan, plan_data, start_job):
    a = start_job(db)
    complete(db, a)
    b = start_job(db)
    assert plans.detail(db, plan["id"])["published_review"]["id"] == a
    plan_data.pop("symbol")
    plans.save(db, PlanVersion(**plan_data), plan["id"])
    assert db.execute("SELECT active_review_job_id,published_review_job_id FROM plans").fetchone() == (
        None,
        None,
    )
    assert db.execute("SELECT status FROM review_jobs WHERE id=?", (b,)).fetchone() == ("expired",)
    assert not jobs.publish(db, b, "stage1", {"late": True})
    with immediate(db):
        db.execute("UPDATE plans SET published_review_job_id=?", (a,))
    assert plans.detail(db, plan["id"])["published_review"] is None
    assert db.execute("SELECT count(*) FROM review_stage_outputs WHERE job_id=?", (a,)).fetchone() == (3,)


def test_cancel_is_terminal(db, start_job):
    jid = start_job(db)
    jobs.transition(db, jid, "cancelled")
    assert not jobs.publish(db, jid, "stage1", {})
    with pytest.raises(ValueError):
        jobs.transition(db, jid, "stage1")


def test_live_fetch_before_t_and_edit_while_fetching(db, path, plan, plan_data, bar):
    def fetch(symbol, size):
        assert not db.in_transaction and symbol == "AAPL" and size == 250
        return [bar(n) for n in range(size)], []

    jid = jobs.prepare_live(db, plan["id"], fetch)
    t, mid = db.execute("SELECT cutoff_ts,manifest_id FROM review_jobs WHERE id=?", (jid,)).fetchone()
    assert db.execute("SELECT count(*) FROM market_bars WHERE first_seen_at<=?", (t,)).fetchone() == (250,)
    assert db.execute(
        "SELECT count(*) FROM evidence_manifest_items WHERE manifest_id=?", (mid,)
    ).fetchone() == (60,)

    def edit():
        with connect(path) as other:
            plan_data.pop("symbol")
            plans.save(other, PlanVersion(**plan_data), plan["id"])

    def delayed(symbol, size):
        with ThreadPoolExecutor(1) as pool:
            pool.submit(edit).result(timeout=10)
        return fetch(symbol, size)

    with pytest.raises(ValueError, match="改版"):
        jobs.prepare_live(db, plan["id"], delayed)
    assert db.execute("SELECT count(*) FROM evidence_manifests").fetchone() == (1,)
    assert db.execute("SELECT active_review_job_id FROM plans").fetchone() == (None,)


def test_re_review_switches_only_on_publication(db, plan, start_job):
    first = start_job(db)
    complete(db, first)
    second = start_job(db)
    assert plans.detail(db, plan["id"])["published_review"]["id"] == first
    assert not jobs.publish(db, second, "stage1", {"invalid": True}, validation="unparseable")
    assert plans.detail(db, plan["id"])["published_review"]["id"] == first
    complete(db, second)
    assert plans.detail(db, plan["id"])["published_review"]["id"] == second


@pytest.mark.parametrize("terminal", ["failed", "cancelled", "partial_stage1_only"])
def test_incomplete_rereview_keeps_last_complete_result(db, plan, start_job, terminal):
    first = start_job(db)
    complete(db, first)
    second = start_job(db)
    assert jobs.publish(db, second, "stage1", {"blind": True})
    assert plans.detail(db, plan["id"])["published_review"]["id"] == first
    jobs.transition(db, second, terminal)
    assert not jobs.publish(db, second, "stage2a", {"late": True})
    assert db.execute("SELECT is_published FROM review_jobs WHERE id=?", (second,)).fetchone() == (0,)
    assert plans.detail(db, plan["id"])["published_review"]["id"] == first
    third = start_job(db)
    for stage in ("stage1", "stage2a"):
        assert jobs.publish(db, third, stage, {})
        assert plans.detail(db, plan["id"])["published_review"]["id"] == first
    assert jobs.publish(db, third, "stage2b", {})
    assert plans.detail(db, plan["id"])["published_review"]["id"] == third


def test_clarified_output_records_answer_and_satisfies_stage2b(db, start_job, plan):
    from app.db.records import utc

    jid = start_job(db)
    assert jobs.publish(db, jid, "stage1", {})
    assert not jobs.publish(db, jid, "stage2b", {})
    jobs.transition(db, jid, "awaiting_clarification")
    answered = utc()
    jobs.transition(db, jid, "stage2")
    with pytest.raises(ValueError):
        jobs.publish(db, jid, "stage2a_clarified", {})
    with pytest.raises(ValueError):
        jobs.publish(db, jid, "stage2a", {}, clarification_answered_at=answered)
    assert jobs.publish(db, jid, "stage2a_clarified", {"answer": True}, clarification_answered_at=answered)
    assert db.execute(
        "SELECT clarification_answered_at FROM review_stage_outputs WHERE stage='stage2a_clarified'"
    ).fetchone() == (answered,)
    assert plans.detail(db, plan["id"])["published_review"] is None
    assert jobs.publish(db, jid, "stage2b", {})
    assert plans.detail(db, plan["id"])["published_review"]["id"] == jid


@pytest.mark.parametrize("pointer", ["active_review_job_id", "current_version_id"])
def test_inactive_stage_is_archived_without_advancing(db, start_job, pointer):
    jid = start_job(db)
    with immediate(db):
        db.execute(f"UPDATE plans SET {pointer}=NULL")
    assert not jobs.publish(db, jid, "stage1", {"stale": True})
    assert db.execute("SELECT status,is_published FROM review_jobs").fetchone() == ("stage1", 0)
    assert db.execute(
        "SELECT raw_output_json,validated_output_json FROM review_stage_outputs"
    ).fetchone() == ('{"stale":true}', None)


def test_combined_replay_completes_without_publishing_to_live_plan(db, plan, manifest, start_job):
    first = start_job(db)
    complete(db, first)
    replay = jobs.start(
        db,
        plan["id"],
        plan["current_version_id"],
        manifest["id"],
        mode="replay",
        original_job_id=first,
        combined=True,
    )
    jobs.transition(db, replay, "stage1")
    assert jobs.publish(db, replay, "stage1", {})
    assert jobs.publish(db, replay, "stage2_combined", {})
    assert db.execute("SELECT status,is_published FROM review_jobs WHERE id=?", (replay,)).fetchone() == (
        "completed",
        0,
    )
    assert plans.detail(db, plan["id"])["published_review"]["id"] == first
