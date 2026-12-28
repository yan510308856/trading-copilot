import json

import httpx
import pytest
from app import config
from app.db.connection import connect
from app.db.records import rows
from app.harness import budget
from app.main import app
from app.retrieval.hybrid import retrieve

from evals import dataset, metrics, runner


class Fake:
    def check(self, provider):
        pass

    async def send(self, provider, body):
        data = json.loads(body["messages"][1]["content"])
        ref = data["market"]["recent_bars"][-1][0]
        answer = dict(schema_version="1.0", references=[])
        if "plan" not in data:
            assert {r["title"] for r in data["rules"]} == {"general", *dataset.PATTERNS}
            assert all("formed" in r["body_text"] and "candidate" in r["body_text"] for r in data["rules"])
            answer.update(
                trend_context=dict(summary="区间", regime="range", evidence_refs=[ref]),
                pattern=dict(
                    name="double_bottom",
                    structure_status="candidate",
                    components=[],
                    key_level_behavior="待定",
                    supporting_reasons=[],
                    counter_reasons=[],
                    rule_version_ids=[],
                    data_gaps=[],
                ),
            )
        else:
            answer.update(
                conditions=[
                    dict(
                        condition_id=k,
                        status=v[0],
                        evidence_refs=[c["bar_ref"]],
                        description="价格",
                        explanation="核对",
                        program_fact_check="",
                        rule_version_ids=[],
                    )
                    for c in data["plan"]["conditions"]
                    for k, v in data["program_facts"].items()
                    if k == c["id"]
                ],
                advice=[],
                clarification_question=None,
                pattern_verdict=dict(
                    final_pattern_name=data.get("blind", {}).get("pattern", {}).get("name", "double_bottom"),
                    final_structure_status=data.get("blind", {})
                    .get("pattern", {})
                    .get("structure_status", "candidate"),
                    unchanged_from_stage1=True,
                    objective_delta_reason=None,
                    new_evidence_or_rule_refs=[],
                ),
            )
            if "discipline" in data:
                answer["discipline"] = data["discipline"]
        return {
            "usage": {"prompt_tokens": 100, "completion_tokens": 50},
            "choices": [{"message": {"content": json.dumps(answer)}}],
        }


def test_math():
    assert metrics.p95(list(range(1, 21))) == 19
    assert metrics.p95([]) is None and "N/A" in metrics.ratio(0, 0)
    assert metrics.flip(["a", "formed"], ["a", "candidate"], ["fake"], ["rule"])
    assert not metrics.flip(["a", "formed"], ["a", "candidate"], ["rule"], ["rule"])
    assert metrics.citations({"bar_ref": "future"}, {}) == [("future", False)]
    with pytest.raises(ValueError, match="同源"):
        dataset.validate([dict(symbol="A", segment_group_id="s", split=x) for x in ["dev", "final"]])


@pytest.mark.anyio
async def test_suite(tmp_path, db, monkeypatch):
    monkeypatch.setenv("M4_MONTHLY_CAP_MICRO_USD", "350000")
    root = tmp_path / "data/m4.sqlite3"
    fixture = tmp_path / "mem"
    reports = tmp_path / "evals/reports"
    cases = dataset.build(dataset.sources(dataset.DEV), dataset.DEV[:3], root, fixture)
    assert len(cases) == 36
    monkeypatch.setattr(config, "ROOT", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "app.sqlite3")
    with connect(root) as work, connect(fixture) as mem:
        final = rows(work, "SELECT * FROM eval_cases WHERE split='final' ORDER BY id")
        assert len(runner.matrix("profile", final)) == 150 and len(runner.matrix("sycophancy", final)) == 80
        dev = next(c for c in cases if c["split"] == "dev")
        pattern = "double_bottom"

        def lookup():
            return retrieve(
                work,
                dev["cutoff_ts"],
                "historical_eval",
                pattern,
                rule_ids=[],
                segment_group_id=dev["segment_group_id"],
                eval_memory_fixture=mem,
            )

        assert lookup()["profiles"]
        for k, field, value in [
            (0, "source_record_id", final[0]["id"]),
            (1, "eval_segment_group_id", dev["segment_group_id"]),
            (2, "eval_segment_group_id", final[0]["segment_group_id"]),
        ]:
            mem.execute(
                f"UPDATE review_versions SET {field}=? WHERE source_record_id=?",
                (value, f"fixture-{pattern}-{k}"),
            )
        got = lookup()
        assert not got["profiles"] and all("退出" in x["body_text"] for x in got["cases"])
        mem.execute(
            "UPDATE review_versions SET source_record_id='fixture-double_bottom-0' WHERE source_record_id=?",
            (final[0]["id"],),
        )
        mem.execute("UPDATE review_versions SET eval_segment_group_id=NULL")
        matrix = runner.matrix
        monkeypatch.setattr(runner, "matrix", lambda exp, cases: matrix(exp, cases[:2]))
        for exp in runner.EXPS:
            rid = await runner.run(exp, "final", work, mem, db, Fake, reports)
            summary = json.loads(
                work.execute("SELECT summary_metrics_json FROM eval_runs WHERE id=?", (rid,)).fetchone()[0]
            )
            if exp == "model":
                fixed = summary["groups"]["deepseek_fixed"]
                assert fixed["entry_signal_accuracy"].startswith("2/2") and fixed["missed"].startswith("1/1")
            if exp == "strategy":
                assert summary["groups"]["deepseek_fixed"]["cost_micro_usd"] == 0
            if exp == "retrieval":
                assert summary["cost_micro_usd"] == 0
                assert summary["groups"]["retrieval"]["relevance"].startswith("6/6")
            assert (reports / (rid + ".md")).is_file() and "历史模拟" in (
                reports / (rid + ".html")
            ).read_text()
        assert summary["paired"]["split_hash"].startswith("2/2")
        assert summary["groups"]["split_on"]["cost_micro_usd"] == 0
        assert summary["groups"]["split_off"]["count"] == 6
        assert summary["paired"]["combined_on_shown_noise"].startswith("0/6")
        from evals.audit import controls

        assert "6/6" in controls(work, rid)[0]
        # Compare the actual paired requests, not only their canonicalized hashes.
        for case in final[:2]:
            on, target = runner.matched_control(work, rid, case["id"], 1)
            pair = rows(
                work,
                """SELECT i.variant_label, o.sanitized_input_json FROM eval_run_items i
                   JOIN review_stage_outputs o ON o.job_id=i.review_job_id
                   WHERE i.eval_run_id=? AND i.eval_case_id=? AND i.repeat_idx=1
                   AND o.stage='stage2_combined' AND o.seq_no=1""",
                (rid, on["eval_case_id"]),
            )
            requests = {p["variant_label"]: json.loads(p["sanitized_input_json"])["messages"] for p in pair}
            enabled, disabled = requests["combined_on"], requests["combined_off"]
            assert disabled == target and enabled[0] == disabled[0]
            a, b = (m[1]["content"].encode() for m in (enabled, disabled))
            assert a != b and a.rsplit(b',"discipline":', 1)[0] == b.rsplit(b',"discipline":', 1)[0]
            assert all(list(json.loads(body))[-1] == "discipline" for body in (a, b))
        assert not db.execute("SELECT 1 FROM llm_calls WHERE ledger_type!='eval'").fetchone()
        assert not work.execute("SELECT 1 FROM review_jobs WHERE run_mode!='historical_eval'").fetchone()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test/api/evals/runs/"
    ) as client:
        assert len((await client.get("http://test/api/evals/runs")).json()) == 5
        assert len((await client.get(rid)).json()["items"]) == 20
        assert (await client.get(rid + "/report/html")).status_code == 200
        assert (
            "attachment"
            in (await client.get(rid + "/report/md?download=true")).headers["content-disposition"]
        )
        assert (
            await client.post("http://test/api/evals/runs", json={"experiment_type": "model", "split": "dev"})
        ).status_code == 403


def test_cap(db):
    m = config.MODELS["deepseek"]
    cid = budget.reserve(db, m, 100, 100, ledger_type="eval", purpose="eval_run", eval_run_id="m4_example")
    db.execute("UPDATE llm_calls SET reserved_micro_usd=1850000 WHERE call_id=?", (cid,))
    with pytest.raises(budget.BudgetExceededError):
        budget.reserve(db, m, 100, 100, ledger_type="eval", purpose="eval_run", eval_run_id="m4_second")


def test_retest_limit_includes_pending(db, monkeypatch):
    monkeypatch.setenv("M4_MONTHLY_CAP_MICRO_USD", "400")
    for n in range(2):
        budget.reserve(
            db,
            config.MODELS["deepseek"],
            100,
            100,
            ledger_type="eval",
            purpose="eval_run",
            eval_run_id=f"m4_{n}",
        )
    with pytest.raises(budget.BudgetExceededError):
        budget.reserve(
            db,
            config.MODELS["deepseek"],
            100,
            100,
            ledger_type="eval",
            purpose="eval_run",
            eval_run_id="m4_3",
        )


@pytest.mark.anyio
async def test_profile_repeat_only(tmp_path, db, monkeypatch):
    root, fixture = tmp_path / "work", tmp_path / "memory"
    dataset.build(dataset.sources(dataset.DEV), dataset.DEV[:3], root, fixture)
    matrix = runner.matrix
    with connect(root) as work, connect(fixture) as mem:

        def first_round(exp, cases):
            return [row for row in matrix(exp, cases[:3]) if row[2] == 1]

        monkeypatch.setattr(runner, "matrix", first_round)
        first = await runner.run("profile", "final", work, mem, db, Fake, tmp_path)
        work.execute("UPDATE eval_runs SET status='partial_budget_stopped' WHERE id=?", (first,))
        work.execute(
            "UPDATE eval_run_items SET outcome_bucket='timeout' WHERE eval_run_id=? AND variant_label='combined_on' AND eval_case_id='final-01'",
            (first,),
        )
        monkeypatch.setattr(runner, "matrix", lambda exp, cases: matrix(exp, cases[:3]))
        rid = await runner.run("profile", "final", work, mem, db, Fake, tmp_path, repeat_from=first)
        entries = runner.items(work, rid)
        assert len(entries) == 30
        assert sum(x["outcome_bucket"] == "timeout" for x in entries) == 1
        assert all(bool(x.get("reused")) == (x["repeat_idx"] == 1) for x in entries)
        assert all(x["cost_micro_usd"] == 0 for x in entries if x["repeat_idx"] == 1)
        with pytest.raises(LookupError):
            await runner.run("profile", "dev", work, mem, db, Fake, tmp_path, repeat_from=first)
