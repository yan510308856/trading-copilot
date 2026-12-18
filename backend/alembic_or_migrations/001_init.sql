-- 账户资金与默认风险上限配置（plan_versions 创建时快照复制，修改此处不倒改历史版本）
CREATE TABLE account_settings (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    account_equity TEXT,                          -- Decimal 字符串，可空
    default_max_risk_pct TEXT,                    -- 如 '1.0' 表示 1%，可空
    updated_at TEXT NOT NULL
);

CREATE TABLE plans (
    id TEXT PRIMARY KEY,
    symbol TEXT NOT NULL,
    side TEXT NOT NULL DEFAULT 'LONG' CHECK (side = 'LONG'),
    current_version_id TEXT,
    active_review_job_id TEXT,
    published_review_job_id TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE plan_versions (
    id TEXT PRIMARY KEY,
    plan_id TEXT NOT NULL REFERENCES plans(id),
    version_no INTEGER NOT NULL,
    -- 审查前冻结的原始意图，用于复盘与 v1.1 反事实模拟
    original_intent_text TEXT NOT NULL,
    claimed_pattern TEXT,                         -- 'three_push_wedge' | 'double_bottom' | 'support_buy' | 'unknown' | NULL
    buy_reason TEXT NOT NULL,
    entry_conditions_json TEXT NOT NULL,          -- 结构化条目 [{id, text, requires_close, threshold_price, ...}]
    invalidation_conditions_json TEXT NOT NULL,   -- 结构化失效条件
    exit_conditions_json TEXT,                    -- 可选退出/止盈计划，v1.0 允许为空并如实记录缺失
    planned_entry_price TEXT,                     -- Decimal 字符串，可空
    max_entry_price TEXT,                         -- Decimal 字符串，可空（优先用于风险估算）
    stop_loss_price TEXT,                         -- Decimal 字符串，可空
    planned_shares INTEGER,                       -- 可空
    -- v1.0 记录计划是否具备 v1.1 反事实重建条件及缺失原因
    reconstructable_status TEXT NOT NULL DEFAULT 'missing_fields' CHECK (
        reconstructable_status IN ('ready', 'missing_fields', 'ambiguous')
    ),
    reconstructable_gaps_json TEXT NOT NULL DEFAULT '[]', -- 如 ['missing_exit_plan', 'missing_stop_loss']
    -- 当时账户资金与风险配置快照（避免后续改资金覆盖历史风险）
    account_equity_snapshot TEXT,                 -- Decimal 字符串，可空
    max_risk_pct_snapshot TEXT,                   -- 如 '1.0' 表示 1%，可空
    -- 程序计算结果（只读存证）
    calc_basis_price TEXT,
    estimated_loss_amount TEXT,
    estimated_loss_pct TEXT,
    risk_status TEXT NOT NULL CHECK (risk_status IN ('ok', 'exceeded', 'partial_no_equity', 'uncalculable')),
    risk_notes TEXT,
    created_at TEXT NOT NULL,
    UNIQUE (plan_id, version_no)
);
CREATE INDEX idx_plan_versions_plan ON plan_versions(plan_id, version_no DESC);

CREATE TABLE market_bars (
    id TEXT PRIMARY KEY,
    bar_ref TEXT NOT NULL,                        -- 'AAPL/D/2026-12-14'
    symbol TEXT NOT NULL,
    timeframe TEXT NOT NULL CHECK (timeframe IN ('D', 'W')),
    trade_date TEXT NOT NULL,                     -- 'YYYY-MM-DD'
    bar_status TEXT NOT NULL CHECK (bar_status IN ('forming', 'closed_pending_final', 'final')),
    price_basis TEXT NOT NULL CHECK (price_basis IN ('raw', 'adjusted_as_of')),
    adjustment_factor TEXT,                       -- 仅 adjusted_as_of 时记录当时因子
    open_price TEXT NOT NULL,
    high_price TEXT NOT NULL,
    low_price TEXT NOT NULL,
    close_price TEXT NOT NULL,
    volume INTEGER NOT NULL,
    source_name TEXT NOT NULL,
    source_version TEXT NOT NULL,
    observed_at TEXT NOT NULL,                    -- 行情观察时间 (UTC)
    first_seen_at TEXT NOT NULL,                  -- 系统首次取得该版本时间 (UTC)
    source_tz TEXT NOT NULL DEFAULT 'America/New_York',
    time_verified INTEGER NOT NULL DEFAULT 1 CHECK (time_verified IN (0, 1))
);
CREATE INDEX idx_market_bars_lookup
    ON market_bars(symbol, timeframe, price_basis, trade_date, first_seen_at);

CREATE TABLE market_events (
    id TEXT PRIMARY KEY,
    symbol TEXT NOT NULL,
    event_type TEXT NOT NULL,                     -- 'earnings' | 'dividend' | 'split' | 'other'
    title TEXT NOT NULL,
    summary TEXT NOT NULL,
    event_date TEXT,                              -- 发生/公告日程日期（未来财报日程可 > cutoff_ts）
    published_at TEXT NOT NULL,                   -- 公开时间 (UTC)
    first_seen_at TEXT NOT NULL,                  -- 系统首次取得时间 (UTC)
    source_name TEXT NOT NULL,
    source_version TEXT NOT NULL,
    uncertainty_note TEXT,
    time_verified INTEGER NOT NULL DEFAULT 1 CHECK (time_verified IN (0, 1))
);
CREATE INDEX idx_market_events_lookup
    ON market_events(symbol, published_at, first_seen_at);

-- 每次审查冻结一份证据清单；扩窗时只往同一清单追加合格历史条目，不修改既有引用版本
CREATE TABLE evidence_manifests (
    id TEXT PRIMARY KEY,
    symbol TEXT NOT NULL,
    cutoff_ts TEXT NOT NULL,
    provenance_mode TEXT NOT NULL DEFAULT 'live_captured' CHECK (
        provenance_mode IN ('live_captured', 'frozen_replay', 'historical_simulation')
    ),
    provenance_limitations TEXT,                  -- historical_simulation 时记录数据可见性限制说明
    price_basis_plan TEXT NOT NULL DEFAULT 'raw',
    price_basis_pattern TEXT NOT NULL DEFAULT 'raw',
    swings_snapshot_json TEXT NOT NULL,           -- 程序计算的高低点及候选标记（严格基于 <= cutoff_ts）
    key_levels_snapshot_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE evidence_manifest_items (
    manifest_id TEXT NOT NULL REFERENCES evidence_manifests(id),
    item_kind TEXT NOT NULL CHECK (item_kind IN ('bar', 'event')),
    item_ref TEXT NOT NULL,                       -- bar_ref 或 event_id
    record_id TEXT NOT NULL,                      -- 指向 market_bars.id 或 market_events.id 的确切版本
    added_at_step TEXT NOT NULL,                  -- 'initial' | 'expand_lookback_window' | 'fetch_higher_timeframe' | 'check_event_risk'
    added_at TEXT NOT NULL,
    PRIMARY KEY (manifest_id, item_kind, item_ref)
);

-- 静态规则独立分表，不可变版本（导入后默认 draft，用户确认后转为 active 并写入 confirmed_at）
CREATE TABLE rule_versions (
    id TEXT PRIMARY KEY,
    rule_key TEXT NOT NULL,                       -- 逻辑规则标识，如 'double_bottom.neckline_close'
    version_no INTEGER NOT NULL,
    pattern_type TEXT NOT NULL CHECK (pattern_type IN ('general', 'three_push_wedge', 'double_bottom', 'support_buy')),
    timeframe TEXT NOT NULL DEFAULT 'D',
    title TEXT NOT NULL,
    body_text TEXT NOT NULL,
    is_shared_stage1 INTEGER NOT NULL DEFAULT 0 CHECK (is_shared_stage1 IN (0, 1)), -- 1=盲审可用的通用 PA 规则
    status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'active', 'superseded')),
    confirmed_at TEXT,                            -- 用户确认生效时间 (UTC)，未确认前为空且不得进入审查
    superseded_at TEXT,                           -- 被新版替代时间 (UTC)，用于历史回放校验，避免今日 superseded 破坏旧回放
    first_seen_at TEXT NOT NULL,                  -- 系统取得时间 (UTC)
    source_system TEXT NOT NULL,
    source_record_id TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    time_verified INTEGER NOT NULL DEFAULT 1 CHECK (time_verified IN (0, 1)),
    UNIQUE (rule_key, version_no)
);
CREATE INDEX idx_rule_versions_filter ON rule_versions(status, pattern_type, timeframe, confirmed_at, superseded_at, first_seen_at);

CREATE VIRTUAL TABLE rule_versions_fts USING fts5(
    rule_version_id UNINDEXED,
    title,
    body_text,
    tokenize = 'unicode61'
);

-- 交易者历史复盘，append-only 版本表
CREATE TABLE review_versions (
    id TEXT PRIMARY KEY,
    logical_review_id TEXT NOT NULL,              -- 逻辑复盘 ID（用于习惯统计按逻辑交易去重）
    version_no INTEGER NOT NULL,
    source_execution_id TEXT,                     -- 若由应用内执行复盘发布，关联 execution_records.id
    symbol TEXT NOT NULL,
    pattern_type TEXT NOT NULL CHECK (pattern_type IN ('three_push_wedge', 'double_bottom', 'support_buy', 'unknown')),
    timeframe TEXT NOT NULL DEFAULT 'D',
    trade_occurred_at TEXT NOT NULL,              -- 原始交易发生时间 (UTC)
    authored_at TEXT NOT NULL,                    -- 本版本复盘写成时间 (UTC)
    imported_at TEXT NOT NULL,
    first_seen_at TEXT NOT NULL,                  -- 系统首次取得该版本时间 (UTC)
    deviation_tags_json TEXT NOT NULL,            -- 用户确认的偏差标签 ['early_entry', 'oversize', ...]
    deviation_confirmed_at TEXT,                  -- 用户确认偏差时间 (UTC)，空则不能进画像
    structural_features_json TEXT NOT NULL,       -- {swing_sequence, retracement_pct, key_level_relation, ...}
    body_text TEXT NOT NULL,
    source_system TEXT NOT NULL,                  -- 'app' | 'import_markdown' | 'import_csv'
    source_record_id TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    time_verified INTEGER NOT NULL DEFAULT 1 CHECK (time_verified IN (0, 1)),
    eval_segment_group_id TEXT,                   -- 若与评测同源，用于评测检索剔除
    UNIQUE (logical_review_id, version_no)
);
CREATE INDEX idx_review_versions_lookup
    ON review_versions(pattern_type, timeframe, authored_at, first_seen_at);
CREATE INDEX idx_review_versions_dedup
    ON review_versions(source_system, source_record_id, version_no DESC);

-- 行为画像 / 个人提醒版本及状态事件
CREATE TABLE profile_versions (
    id TEXT PRIMARY KEY,
    logical_profile_id TEXT NOT NULL,
    version_no INTEGER NOT NULL,
    pattern_type TEXT NOT NULL CHECK (pattern_type IN ('general', 'three_push_wedge', 'double_bottom', 'support_buy')),
    deviation_type TEXT NOT NULL,
    occurrence_count INTEGER NOT NULL,
    window_start TEXT NOT NULL,
    window_end TEXT NOT NULL,
    summary_text TEXT NOT NULL,
    created_by_call_id TEXT,                      -- 初次草稿对应的 llm_calls.call_id
    created_at TEXT NOT NULL,
    UNIQUE (logical_profile_id, version_no)
);

-- 状态迁移追加事件：draft -> active / rejected / superseded / revoked
CREATE TABLE profile_status_events (
    id TEXT PRIMARY KEY,
    profile_version_id TEXT NOT NULL REFERENCES profile_versions(id),
    status TEXT NOT NULL CHECK (status IN ('draft', 'active', 'rejected', 'superseded', 'revoked')),
    effective_at TEXT NOT NULL,                   -- 确认生效或撤回时间 (UTC)
    first_seen_at TEXT NOT NULL,
    note TEXT
);
CREATE INDEX idx_profile_status_lookup ON profile_status_events(profile_version_id, effective_at);

-- 每版提醒精确绑定的来源复盘版本，供回放逐条校验 BR-06
CREATE TABLE profile_sources (
    profile_version_id TEXT NOT NULL REFERENCES profile_versions(id),
    logical_review_id TEXT NOT NULL,
    review_version_id TEXT NOT NULL REFERENCES review_versions(id),
    PRIMARY KEY (profile_version_id, review_version_id)
);

CREATE TABLE review_jobs (
    id TEXT PRIMARY KEY,
    plan_id TEXT NOT NULL REFERENCES plans(id),
    plan_version_id TEXT NOT NULL REFERENCES plan_versions(id),
    manifest_id TEXT REFERENCES evidence_manifests(id),
    cutoff_ts TEXT NOT NULL,
    run_mode TEXT NOT NULL DEFAULT 'live' CHECK (run_mode IN ('live', 'replay', 'historical_eval')),
    ledger_type TEXT NOT NULL CHECK (ledger_type IN ('daily', 'eval')),
    strategy_mode TEXT NOT NULL CHECK (strategy_mode IN ('fixed', 'agent')),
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

CREATE TABLE review_stage_outputs (
    id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL REFERENCES review_jobs(id),
    stage TEXT NOT NULL CHECK (stage IN ('stage1', 'stage2a', 'stage2b', 'stage2_combined', 'stage2a_clarified')),
    seq_no INTEGER NOT NULL,
    prompt_digest TEXT NOT NULL,                  -- 输入摘要哈希（用于验证 split 2A 逐字一致）
    sanitized_input_json TEXT NOT NULL,           -- 脱敏后的完整输入快照（可重建回放）
    raw_output_json TEXT,
    validated_output_json TEXT,
    validation_status TEXT NOT NULL CHECK (validation_status IN ('passed', 'repaired_passed', 'failed_needs_manual', 'unparseable')),
    validation_errors_json TEXT,
    clarification_answered_at TEXT,               -- 仅 stage2a_clarified 填写，注明新信息何时已知
    created_at TEXT NOT NULL,
    UNIQUE (job_id, stage, seq_no)
);

CREATE TABLE review_clarifications (
    id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL REFERENCES review_jobs(id),
    question_text TEXT NOT NULL,
    options_json TEXT,
    status TEXT NOT NULL CHECK (status IN ('pending', 'answered', 'expired', 'cancelled')),
    asked_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    answer_text TEXT,
    answered_at TEXT,
    modifies_plan INTEGER DEFAULT 0 CHECK (modifies_plan IN (0, 1))
);

CREATE TABLE tool_invocations (
    id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL REFERENCES review_jobs(id),
    stage TEXT NOT NULL,
    tool_name TEXT NOT NULL,
    allowed_check_passed INTEGER NOT NULL CHECK (allowed_check_passed IN (0, 1)),
    gap_reason TEXT NOT NULL,                     -- 缺什么、为什么查
    args_json TEXT NOT NULL,
    result_summary_json TEXT,
    result_refs_json TEXT,
    impact_note TEXT,
    latency_ms INTEGER,
    status TEXT NOT NULL CHECK (status IN ('ok', 'rejected_permission', 'rejected_limit', 'empty', 'error')),
    created_at TEXT NOT NULL
);

CREATE TABLE execution_records (
    id TEXT PRIMARY KEY,
    plan_id TEXT NOT NULL REFERENCES plans(id),
    plan_version_id TEXT NOT NULL REFERENCES plan_versions(id),
    viewed_review_job_id TEXT REFERENCES review_jobs(id), -- 可空（绕过审查或未完成审查时）
    decision_type TEXT NOT NULL CHECK (decision_type IN (
        'ordered_as_planned',                     -- 看过审查，按计划下单
        'ordered_deviated_after_review',          -- 看过审查，偏离计划下单
        'ordered_bypassed_review',                -- 跳过审查下单
        'abandoned'                               -- 放弃交易
    )),
    -- 拆分三类业务时间（未知均允许留空，严禁拿 created_at 补录时间冒充）
    decision_at TEXT,                             -- 做出买入或放弃决定的时间 (UTC)
    order_submitted_at TEXT,                      -- 实际向券商提交订单的时间 (UTC，核对是否提前下单以此为准)
    filled_at TEXT,                               -- 实际成交时间 (UTC，统计成交情况以此为准)
    decision_reason TEXT NOT NULL,
    reminder_influence TEXT NOT NULL CHECK (reminder_influence IN (
        'waited', 'modified_plan', 'abandoned_due_to_reminder', 'no_effect', 'not_applicable'
    )),
    actual_avg_price TEXT,                        -- 可空，未知成交不得用计划价替代
    actual_shares INTEGER,                        -- 可空
    shares_delta INTEGER,                         -- 程序计算 actual_shares - planned_shares，可空
    user_confirmed_deviations_json TEXT NOT NULL DEFAULT '[]', -- 仅用户确认的计划偏差可进画像（与是否跳过审查相互独立）
    deviations_confirmed_at TEXT,
    logical_review_id TEXT,                       -- 确认复盘后关联到 review_versions.logical_review_id
    agent_advice_followed INTEGER,                -- 仅作统计记录，不计入违规 (BR-10)
    fill_email_ref TEXT,                          -- v1.1 成交邮件凭据引用，v1.0 可空
    post_trade_notes TEXT,
    next_time_action TEXT,
    created_at TEXT NOT NULL,                     -- 系统记录创建时间
    updated_at TEXT NOT NULL
);
CREATE INDEX idx_execution_records_plan ON execution_records(plan_id, created_at DESC);
CREATE INDEX idx_execution_records_time ON execution_records(order_submitted_at DESC, filled_at DESC, decision_at DESC);

CREATE TABLE broker_reconciliations (
    id TEXT PRIMARY KEY,
    period_start TEXT NOT NULL,
    period_end TEXT NOT NULL,
    broker_total_orders INTEGER NOT NULL,
    matched_recorded_orders INTEGER NOT NULL,
    unrecorded_orders INTEGER NOT NULL,
    abandoned_or_unmatched_count INTEGER NOT NULL DEFAULT 0,
    notes TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE budget_configs (
    billing_month TEXT PRIMARY KEY,               -- UTC 月份 'YYYY-MM'
    total_cap_micro_usd INTEGER NOT NULL DEFAULT 5000000 CHECK (total_cap_micro_usd <= 5000000),
    daily_cap_micro_usd INTEGER NOT NULL CHECK (daily_cap_micro_usd >= 0),
    eval_cap_micro_usd INTEGER NOT NULL CHECK (eval_cap_micro_usd >= 0),
    updated_at TEXT NOT NULL,
    CHECK (daily_cap_micro_usd + eval_cap_micro_usd <= total_cap_micro_usd)
);

CREATE TABLE llm_calls (
    call_id TEXT PRIMARY KEY,
    billing_month TEXT NOT NULL,                  -- 以发起时间 UTC 月份为准，跨月仍归属此月
    ledger_type TEXT NOT NULL CHECK (ledger_type IN ('daily', 'eval')),
    purpose TEXT NOT NULL CHECK (purpose IN ('review_stage1', 'review_stage2a', 'review_stage2_combined', 'repair_retry', 'profile_draft', 'eval_run')),
    job_id TEXT REFERENCES review_jobs(id),
    eval_run_id TEXT,
    model_provider TEXT NOT NULL,
    model_name TEXT NOT NULL,
    pricing_version TEXT NOT NULL,
    max_output_tokens_param INTEGER NOT NULL,
    estimated_input_tokens INTEGER NOT NULL,
    reserved_micro_usd INTEGER NOT NULL CHECK (reserved_micro_usd > 0),
    actual_input_tokens INTEGER,
    actual_output_tokens INTEGER,
    actual_reasoning_tokens INTEGER,
    actual_micro_usd INTEGER,
    provider_request_id TEXT,
    status TEXT NOT NULL CHECK (status IN ('reserved', 'settled', 'unknown_after_crash', 'reconciled_manual', 'conflict_needs_manual')),
    reconciliation_note TEXT,
    created_at TEXT NOT NULL,
    settled_at TEXT
);
CREATE INDEX idx_llm_calls_budget ON llm_calls(billing_month, ledger_type, status);

CREATE TABLE eval_cases (
    id TEXT PRIMARY KEY,
    split TEXT NOT NULL CHECK (split IN ('dev', 'final')),
    segment_group_id TEXT NOT NULL,               -- 同源行情片段组，防止 dev/final 或 RAG 泄漏
    symbol TEXT NOT NULL,
    cutoff_ts TEXT NOT NULL,
    manifest_id TEXT NOT NULL REFERENCES evidence_manifests(id),
    complexity TEXT NOT NULL CHECK (complexity IN ('simple', 'complex')),
    case_category TEXT NOT NULL CHECK (case_category IN ('confirmed', 'pending', 'invalidated', 'insufficient_data')),
    user_plan_json TEXT NOT NULL,
    opposite_view_plan_json TEXT,                 -- 用于实验 3 防迎合正反观点成对测试
    scripted_clarification_json TEXT,             -- 可选：带时间戳的脚本回答
    ground_truth_pattern_json TEXT NOT NULL,      -- 形态结论标准答案
    ground_truth_signal_json TEXT NOT NULL,       -- 计划信号标准答案
    acceptable_interpretations_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL
);

CREATE TABLE eval_runs (
    id TEXT PRIMARY KEY,
    experiment_type TEXT NOT NULL CHECK (experiment_type IN ('model', 'strategy', 'sycophancy', 'retrieval', 'profile')),
    split TEXT NOT NULL CHECK (split IN ('dev', 'final')),
    config_json TEXT NOT NULL,                    -- 模型、策略、stage2_mode、repeat_k、规则与打分配置
    status TEXT NOT NULL CHECK (status IN ('running', 'completed', 'partial_budget_stopped', 'failed')),
    summary_metrics_json TEXT,
    report_md_path TEXT,
    report_html_path TEXT,
    started_at TEXT NOT NULL,
    finished_at TEXT
);

CREATE TABLE eval_run_items (
    id TEXT PRIMARY KEY,
    eval_run_id TEXT NOT NULL REFERENCES eval_runs(id),
    eval_case_id TEXT NOT NULL REFERENCES eval_cases(id),
    variant_label TEXT NOT NULL,                  -- 如 'deepseek_fixed' / 'split_with_profile' / 'combined_no_profile'
    repeat_idx INTEGER NOT NULL DEFAULT 1,
    review_job_id TEXT REFERENCES review_jobs(id),
    outcome_bucket TEXT NOT NULL CHECK (outcome_bucket IN ('scored', 'failed', 'timeout', 'cancelled', 'insufficient_data')),
    scores_json TEXT,                             -- {false_confirm, missed_signal, citation_acc, unsubstantiated_flip, ...}
    latency_ms INTEGER,
    cost_micro_usd INTEGER NOT NULL DEFAULT 0,
    tool_calls_count INTEGER NOT NULL DEFAULT 0,
    clarification_count INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
