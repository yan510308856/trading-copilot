import json
from decimal import Decimal

from app.config import LIMITS
from app.db.connection import snapshot_read
from app.db.records import dump, one, rows, utc


def rules(db, cutoff, mode, *, ids=None, pattern=None, timeframe="D", shared=False, query=""):
    t = utc(cutoff)
    if mode == "historical_eval" and ids is None:
        raise ValueError("模拟评测必须显式绑定规则版本")
    if mode not in ("live", "replay", "historical_eval"):
        raise ValueError("未知运行模式")
    # 不返回今日的状态和替代时间，避免回放泄漏后续变更。
    sql = """WITH eligible AS (
        SELECT id,rule_key,version_no,pattern_type,timeframe,title,body_text,is_shared_stage1,
        row_number() OVER (PARTITION BY rule_key ORDER BY version_no DESC) AS rn
        FROM rule_versions WHERE time_verified=1 AND confirmed_at IS NOT NULL AND status!='draft'
        AND (:simulation OR (confirmed_at<=:t AND first_seen_at<=:t
            AND (superseded_at IS NULL OR superseded_at>:t)))
        AND (:mode!='live' OR status='active')
        AND (:ids IS NULL OR id IN (SELECT value FROM json_each(:ids))))
        SELECT id,rule_key,version_no,pattern_type,timeframe,title,body_text,is_shared_stage1
        FROM eligible WHERE rn=1 AND (:shared=0 OR is_shared_stage1=1)
        AND (:pattern IS NULL OR (timeframe=:frame AND pattern_type IN ('general',:pattern)))"""
    params = dict(
        t=t,
        simulation=mode == "historical_eval",
        mode=mode,
        ids=None if ids is None else dump(ids),
        shared=shared,
        pattern=pattern,
        frame=timeframe,
    )
    if query.strip():
        # FTS 只提供候选 ID，避免未来文档改变全库 BM25 排名。
        sql += """ AND (id IN (SELECT rule_version_id FROM rule_versions_fts WHERE rule_versions_fts MATCH :q)
            OR instr(title,:literal)>0 OR instr(body_text,:literal)>0)"""
        # unicode61 不会把连续中文自动切词，保留原文匹配。
        params["literal"] = query.strip()
        params["q"] = '"' + query.strip().replace('"', '""') + '"'
    return rows(db, sql + " ORDER BY rule_key,id", params)


def job_rules(db, job_id, **filters):
    job = one(db, "SELECT * FROM review_jobs WHERE id=?", (job_id,))
    mode = "historical_eval" if job["run_mode"] == "historical_eval" else "replay"
    return rules(db, job["cutoff_ts"], mode, ids=json.loads(job["frozen_rule_version_ids_json"]), **filters)


VISIBLE = """SELECT r.* FROM review_versions r WHERE r.time_verified=1 AND r.trade_occurred_at<:t
    AND r.authored_at<:t AND r.first_seen_at<:t
    AND (:evaluation=0 OR (NOT EXISTS (SELECT 1 FROM eval_cases c WHERE c.id=r.source_record_id
        AND (c.split='final' OR c.segment_group_id=:segment))
        AND r.source_record_id NOT IN (SELECT value FROM json_each(:excluded_cases))
        AND (r.eval_segment_group_id IS NULL OR (
        r.eval_segment_group_id IS NOT :segment AND NOT EXISTS (
        SELECT 1 FROM eval_cases c WHERE c.split='final'
        AND c.segment_group_id=r.eval_segment_group_id)
        AND r.eval_segment_group_id NOT IN (SELECT value FROM json_each(:excluded))))))"""


def _score(features, candidate):
    reasons = []
    score = Decimal(0)
    for name, weight in LIMITS["similarity_weights"].items():
        if features.get(name) is None or candidate.get(name) is None:
            continue
        if name == "retracement_pct":
            distance = abs(Decimal(str(features[name])) - Decimal(str(candidate[name])))
            score += Decimal(weight) / (1 + distance)
            reasons.append(f"回撤幅度相差 {distance} 个百分点")
        elif features[name] == candidate[name]:
            score += weight
            reasons.append(f"{name} 相同")
    return float(score / sum(LIMITS["similarity_weights"].values())), reasons


def retrieve_for_job(db, job_id, pattern, *, eval_case_id=None, **kwargs):
    with snapshot_read(db):
        job = one(db, "SELECT * FROM review_jobs WHERE id=?", (job_id,))
        segment = None
        if job["ledger_type"] == "eval":
            case = one(
                db,
                """SELECT segment_group_id FROM eval_cases WHERE id=? AND manifest_id=?
                            AND cutoff_ts=?""",
                (eval_case_id, job["manifest_id"], job["cutoff_ts"]),
            )
            segment = case["segment_group_id"]
        mode = "historical_eval" if job["run_mode"] == "historical_eval" else "replay"
        return retrieve(
            db,
            job["cutoff_ts"],
            mode,
            pattern,
            segment_group_id=segment,
            rule_ids=json.loads(job["frozen_rule_version_ids_json"]),
            **kwargs,
        )


def retrieve(db, cutoff, mode, pattern, **options):
    memory = options.get("eval_memory_fixture")
    with snapshot_read(db), snapshot_read(memory if memory is not None else db):
        return _retrieve(db, cutoff, mode, pattern, **options)


def _retrieve(
    db,
    cutoff,
    mode,
    pattern,
    *,
    timeframe="D",
    features=None,
    query="",
    rule_ids=None,
    segment_group_id=None,
    eval_memory_fixture=None,
):
    selected = rules(db, cutoff, mode, ids=rule_ids, pattern=pattern, timeframe=timeframe, query=query)
    if pattern == "unknown":
        return dict(rules=selected, cases=[], profiles=[])
    evaluation = mode == "historical_eval" or segment_group_id is not None
    excluded = []
    excluded_cases = []
    if eval_memory_fixture is not None:
        if (
            mode != "historical_eval"
            or eval_memory_fixture.execute("PRAGMA database_list").fetchone()[2]
            == db.execute("PRAGMA database_list").fetchone()[2]
        ):
            raise ValueError("模拟记忆必须使用独立评测库")
        excluded = [r[0] for r in db.execute("SELECT segment_group_id FROM eval_cases WHERE split='final'")]
        excluded_cases = [
            r[0]
            for r in db.execute(
                "SELECT id FROM eval_cases WHERE split='final' OR segment_group_id=?", (segment_group_id,)
            )
        ]
        db = eval_memory_fixture
    params = dict(
        t=utc(cutoff),
        evaluation=evaluation,
        segment=segment_group_id,
        excluded=dump(excluded),
        excluded_cases=dump(excluded_cases),
        pattern=pattern,
        frame=timeframe,
        minimum=LIMITS["profile_min_occurrences"],
    )
    cases = rows(
        db,
        f"""WITH visible AS ({VISIBLE}), ranked AS (
        SELECT *,row_number() OVER(PARTITION BY logical_review_id ORDER BY version_no DESC) AS rn FROM visible)
        SELECT id,logical_review_id,version_no,symbol,pattern_type,body_text,structural_features_json,
        CASE WHEN deviation_confirmed_at<:t THEN deviation_tags_json ELSE '[]' END AS deviation_tags_json
        FROM ranked WHERE rn=1 AND pattern_type=:pattern AND timeframe=:frame""",
        params,
    )
    for case in cases:
        score, reasons = _score(features or {}, json.loads(case["structural_features_json"]))
        case.update(similarity_score=score, match_reasons=["同周期同形态", *reasons])
    cases.sort(key=lambda c: (-c["similarity_score"], c["id"]))
    profiles = rows(
        db,
        f"""WITH visible AS ({VISIBLE}), states AS (
        SELECT *,row_number() OVER(PARTITION BY profile_version_id ORDER BY effective_at DESC,rowid DESC) rn
        FROM profile_status_events WHERE effective_at<:t AND first_seen_at<:t)
        SELECT p.* FROM profile_versions p JOIN states s ON s.profile_version_id=p.id
        WHERE s.rn=1 AND s.status='active' AND p.created_at<:t AND p.pattern_type IN ('general',:pattern)
        AND p.occurrence_count>=:minimum AND p.occurrence_count=(
            SELECT count(DISTINCT logical_review_id) FROM profile_sources WHERE profile_version_id=p.id)
        AND NOT EXISTS (SELECT 1 FROM profile_sources ps LEFT JOIN visible v
            ON v.id=ps.review_version_id AND v.logical_review_id=ps.logical_review_id
            WHERE ps.profile_version_id=p.id AND (v.id IS NULL OR v.deviation_confirmed_at IS NULL
                OR v.deviation_confirmed_at>=:t OR v.timeframe!=:frame))
        ORDER BY p.id""",
        params,
    )
    for p in profiles:
        p["sources"] = rows(
            db,
            """SELECT ps.logical_review_id,ps.review_version_id,v.symbol,substr(v.trade_occurred_at,1,10) AS trade_date
            FROM profile_sources ps JOIN review_versions v ON v.id=ps.review_version_id
            AND v.logical_review_id=ps.logical_review_id
            WHERE ps.profile_version_id=? ORDER BY ps.review_version_id""",
            (p["id"],),
        )
    return dict(rules=selected, cases=cases[: LIMITS["max_similar_cases"]], profiles=profiles)
