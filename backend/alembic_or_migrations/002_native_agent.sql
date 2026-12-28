-- SQLite cannot extend a CHECK in place. Keep FK enforcement on and
-- restore every referenced job ID before the migration transaction commits.
PRAGMA defer_foreign_keys = ON;
CREATE TEMP TABLE saved_review_jobs AS SELECT * FROM review_jobs;
DROP TABLE review_jobs;

CREATE TABLE review_jobs (
    id TEXT PRIMARY KEY,
    plan_id TEXT NOT NULL REFERENCES plans(id),
    plan_version_id TEXT NOT NULL REFERENCES plan_versions(id),
    manifest_id TEXT REFERENCES evidence_manifests(id),
    cutoff_ts TEXT NOT NULL,
    run_mode TEXT NOT NULL DEFAULT 'live' CHECK (run_mode IN ('live', 'replay', 'historical_eval')),
    ledger_type TEXT NOT NULL CHECK (ledger_type IN ('daily', 'eval')),
    strategy_mode TEXT NOT NULL CHECK (strategy_mode IN ('fixed', 'agent', 'native_agent')),
    stage2_mode TEXT NOT NULL DEFAULT 'split' CHECK (stage2_mode IN ('split', 'combined')),
    model_provider TEXT NOT NULL,                 -- 'deepseek' | 'openai'
    model_name TEXT NOT NULL,
    rule_bundle_version TEXT NOT NULL,
    frozen_rule_version_ids_json TEXT NOT NULL,   -- 冻结提供给本次任务的确切 rule_version_id 列表（含未被引用的规则），供 replay 精确复现
    status TEXT NOT NULL CHECK (status IN (
        'queued', 'stage1', 'stage2', 'awaiting_clarification',
        'completed', 'partial_stage1_only', 'failed', 'cancelled', 'superseded', 'expired'
    )),
    failure_stage TEXT,
    failure_reason TEXT,
    is_published INTEGER NOT NULL DEFAULT 0 CHECK (is_published IN (0, 1)),
    -- 运行护栏累计计数
    turns_used INTEGER NOT NULL DEFAULT 0,
    tool_calls_used INTEGER NOT NULL DEFAULT 0,
    repair_retries_used INTEGER NOT NULL DEFAULT 0,
    started_at TEXT,
    finished_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX idx_review_jobs_plan ON review_jobs(plan_id, created_at DESC);

INSERT INTO review_jobs SELECT * FROM saved_review_jobs;
DROP TABLE saved_review_jobs;
