# Trading Discipline Copilot · Phase 0.4 数据模型、事务与接口规范

v0.4｜2026-12-15｜实现级技术规范，补齐 Stage 2A 最终形态结论字段、预拉取最大窗口后定格 cutoff_ts、任务级冻结规则列表及 §5 输出结构说明。上游依据：[PRD v0.14](PRD.md)、[Phase 0.2 用例 v0.15](use_cases.md)、[系统设计 v0.7](architecture.md)。

---

## 1. 全局工程约定

1. **时间戳与交易日：** 所有时间字段统一使用 UTC ISO-8601 字符串（`YYYY-MM-DDTHH:MM:SS.ffffffZ`），确保 SQLite 字符串字典序比较与时间顺序严格一致；交易日使用 `YYYY-MM-DD` 字符串，并额外保留来源时区（如 `America/New_York`）。
2. **金额与费用精度：**
   - 模型费用与配额统一使用整数 **micro-USD**（`1 USD = 1_000_000 micro_usd`，即月总额上限 `5_000_000`），预留金额向上取整，杜绝浮点误差。
   - 股票价格与交易风险金额使用 `REAL` 仅作展示或 `TEXT`（Decimal 字符串）持久化，后端 Python 统一使用 `decimal.Decimal` 计算风险。
3. **主键标识：** 统一使用可排序字符串 ID（如 ULID 或 `prefix_uuid7`），确保按时间排序与并发安全。
4. **K 线稳定引用：** 格式固定为 `{symbol}/{timeframe}/{trade_date}`（例如 `AAPL/D/2026-12-14`、`AAPL/W/2026-12-11`），窗口向前扩展时既有引用永不漂移。
5. **SQLite 连接初始化：** 每个连接打开时强制执行：
   ```sql
   PRAGMA journal_mode = WAL;
   PRAGMA synchronous = NORMAL;
   PRAGMA foreign_keys = ON;
   PRAGMA busy_timeout = 5000;
   ```
   所有状态切换、原子发布、费用预留、配额调整与核销必须使用**短 `BEGIN IMMEDIATE` 写事务**，并在事务 `COMMIT` 之后再发起任何外部 HTTP 请求。

---

## 2. SQLite 数据库 DDL（v1.0）

### 2.1 账户配置、计划与版本（UC-01、UC-04）

```sql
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
```

### 2.2 行情、事件与冻结证据清单（BR-05、UC-02、UC-03）

```sql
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
```

### 2.3 规则库、个人复盘库与行为画像（BR-06、UC-08、UC-09）

```sql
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
```

### 2.4 审查任务、阶段结果、澄清追问与工具轨迹（UC-02、UC-03、UC-04、UC-10）

```sql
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
```

### 2.5 执行登记、周期对账与 v1.1 预留（UC-05、PRD §7）

```sql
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
```

**执行复盘入库数据流与非空门禁（`execution_records` → `review_versions`）：**
- `登记实际执行（decision_at / order_submitted_at / filled_at 未知均可留空，可随时保存复盘自述与下次改进）` → `用户确认发布复盘（POST /api/executions/{id}/publish-review）`。
- **发布时间门禁（防止 `review_versions.trade_occurred_at NOT NULL` 冲突）：**
  - 下单类记录取 `COALESCE(order_submitted_at, filled_at)`，放弃类记录取 `decision_at` 作为 `trade_occurred_at`；
  - 若该时间已知：原子追加写入 `review_versions`（`source_system='app'`、`source_execution_id=execution.id`、`trade_occurred_at`、当前 `authored_at` / `first_seen_at` / `deviation_confirmed_at`），正式进入历史案例检索与习惯提醒统计；
  - 若该时间未知（NULL）：**允许继续保存执行记录与复盘草稿，但禁止发布到 `review_versions` 历史案例库**，接口返回 `422` 提示用户先补齐实际交易/决定时间再发布。后续补齐时间后即可正常发布。

### 2.6 双账本预算与调用记录（UC-07、BR-11）

```sql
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
```

### 2.7 离线评测题库与运行记录（UC-06）

```sql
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
```

---

## 3. 四类核心原子事务模板（SQLite `BEGIN IMMEDIATE`）

### 3.1 原子防覆盖发布（UC-04、F6）

```sql
BEGIN IMMEDIATE;

-- 1. 始终先归档本次阶段结果（归属于本任务，不丢数据）
INSERT INTO review_stage_outputs (...) VALUES (...);

-- 2. 仅当任务仍匹配计划当前版本、仍是活跃任务、且处于允许发布的状态时，原子更新发布指针
UPDATE plans
SET published_review_job_id = :job_id,
    updated_at = :now_utc
WHERE id = :plan_id
  AND current_version_id = :job_plan_version_id
  AND active_review_job_id = :job_id
  AND EXISTS (
      SELECT 1 FROM review_jobs
      WHERE id = :job_id
        AND status IN ('stage1', 'stage2')
  );

-- 应用层检查 cursor.rowcount：
-- 若 == 1：在同一事务内推进 review_jobs.status = :next_status, is_published = 1，COMMIT。
-- 若 == 0：本任务已被取消/接替/计划已改版，保持 review_jobs 原终态，is_published = 0，COMMIT（结果仅归档旧任务）。
COMMIT;
```

### 3.2 改版计划与同版本重审（原子切换指针并防止新版误展旧结果）

**3.2A 计划改版（`POST /api/plans/{plan_id}/versions`）：清空当前已发布指针**

```sql
BEGIN IMMEDIATE;

-- 1. 将旧版本上仍在运行的任务全部标为 expired
UPDATE review_jobs
SET status = 'expired',
    updated_at = :now_utc
WHERE id = (SELECT active_review_job_id FROM plans WHERE id = :plan_id)
  AND status IN ('queued', 'stage1', 'stage2', 'awaiting_clarification');

-- 2. 插入新计划版本 plan_versions（含风险重算与可重建状态）
INSERT INTO plan_versions (...) VALUES (...);

-- 3. 切换 current_version_id，并必须清空 published_review_job_id 与 active_review_job_id（防止 V2 误展 V1 审查结论）
-- 旧版本历史审查仍可通过 version_id / review_jobs 历史表随时回看
UPDATE plans
SET current_version_id = :new_version_id,
    active_review_job_id = NULL,
    published_review_job_id = NULL,
    updated_at = :now_utc
WHERE id = :plan_id;

COMMIT;
```

**3.2B 同版本发起审查或重审（`POST /api/plans/{plan_id}/reviews`）：保留同版上次已发布结果**

```sql
BEGIN IMMEDIATE;

-- 1. 将同一计划上尚未终结的旧活跃任务标为 superseded
UPDATE review_jobs
SET status = 'superseded',
    updated_at = :now_utc
WHERE id = (SELECT active_review_job_id FROM plans WHERE id = :plan_id)
  AND status IN ('queued', 'stage1', 'stage2', 'awaiting_clarification');

-- 2. 插入新任务（绑定当前计划版本）并切换 active_review_job_id
-- 注意：若同版本已有 published_review_job_id，保持不清空，前端继续展示上次同版结论并标注“重新审查中”，直至新任务原子替换
INSERT INTO review_jobs (...) VALUES (...);
UPDATE plans
SET active_review_job_id = :new_job_id,
    updated_at = :now_utc
WHERE id = :plan_id
  AND current_version_id = :target_version_id;

COMMIT;
```

> **读路径二次防线：** `GET /api/plans/{plan_id}` 返回当前已发布审查时，必须再次校验 `published_job.plan_version_id == plan.current_version_id`，确保任何异常路径都不会把旧版计划的判断当作当前版本展示。

### 3.3 双账本并发悲观预留（UC-07、BR-11）

```sql
BEGIN IMMEDIATE;

-- 1. 读取本月配额
SELECT total_cap_micro_usd, daily_cap_micro_usd, eval_cap_micro_usd
FROM budget_configs
WHERE billing_month = :billing_month;

-- 2. 汇总本月各分类“已花 + 在途未结预留”
-- 注意：reserved / unknown_after_crash / conflict_needs_manual 均按 reserved_micro_usd 占位；
-- settled / reconciled_manual 按 actual_micro_usd 计入已花。
SELECT
    ledger_type,
    COALESCE(SUM(CASE
        WHEN status IN ('settled', 'reconciled_manual') THEN actual_micro_usd
        ELSE reserved_micro_usd
    END), 0) AS committed_micro_usd
FROM llm_calls
WHERE billing_month = :billing_month
GROUP BY ledger_type;

-- 3. 应用层校验两条不等式（必须同时满足）：
--    (a) committed[ledger_type] + :new_reserve <= cap[ledger_type]
--    (b) (committed['daily'] + committed['eval']) + :new_reserve <= total_cap (<= 5_000_000)
-- 若任一不满足：ROLLBACK 并返回 BudgetExceededError；
-- 若均满足：INSERT INTO llm_calls (..., status='reserved')，COMMIT 后再发外部 HTTP。
COMMIT;
```

### 3.4 幂等账单核销与启动崩溃恢复（UC-07）

```sql
-- 正常或迟到账单核销：仅允许从 reserved / unknown_after_crash 迁移一次
BEGIN IMMEDIATE;
UPDATE llm_calls
SET status = 'settled',
    actual_input_tokens = :in_tok,
    actual_output_tokens = :out_tok,
    actual_reasoning_tokens = :reason_tok,
    actual_micro_usd = :actual_micro_usd,
    provider_request_id = COALESCE(:provider_req_id, provider_request_id),
    settled_at = :now_utc
WHERE call_id = :call_id
  AND status IN ('reserved', 'unknown_after_crash');
-- 若 rowcount == 0：查询原记录，若金额一致则幂等忽略；若金额冲突则记录 conflict_needs_manual 供人工核对。
COMMIT;

-- 应用启动时的崩溃恢复扫描：
BEGIN IMMEDIATE;
UPDATE llm_calls
SET status = 'unknown_after_crash',
    reconciliation_note = 'process_restarted_while_inflight'
WHERE status = 'reserved';

-- 同步将残留执行中的任务转入 partial_stage1_only（已有合格 stage1）或 failed，保留原终态不动
COMMIT;
```

---

## 4. 三种运行模式与 `cutoff_ts` 严格 SQL 过滤清单（BR-05、BR-06）

系统显式区分三种运行模式（`review_jobs.run_mode`），避免“用今日下载的过往美股历史行情做离线评测”与“严格按系统取得时间回放”产生冲突：

- **`live`（实时审查）：** 执行顺序为 `冻结计划原意图 → 预拉取本次允许的最大窗口数据（最多 250 根日线 + 对应周线 + 当前已公开事件）落本地库并记录 first_seen_at → 数据就绪后定格 cutoff_ts = :T → 冻结初始证据清单（首轮仅向模型展示最近 60 根）`。后续按需扩窗、查周线或查事件均从本地已取得且 `first_seen_at <= :T` 的冻结数据池切片返回，既保留工具按需调用与省 Token，又杜绝“补查数据到达晚于 T 被自己过滤”的冲突；`T` 之后新到达的行情仅通过新审查使用。
- **`replay`（严格历史回放）：** 回放系统过去真实记录的审查，直接读取当时冻结的 `evidence_manifests` 与 `review_jobs.frozen_rule_version_ids_json`（按当时已生效且未替代校验，**绝不用今天的 `status='active'` 过滤导致已 `superseded` 的旧规则丢失**），并严格检验全部 `first_seen_at` 边界。
- **`historical_eval`（历史模拟评测）：** 仅放宽**历史行情、公开事件与显式绑定的模拟规则集**（标注 `provenance_mode = 'historical_simulation'` 并披露限制，不宣称完成真实历史回放）；**真实个人复盘与行为画像继续严格执行 `first_seen_at < :T`（完全遵守 BR-06）**。若需针对早于系统建立时间的历史日期运行检索/画像实验，必须使用独立隔离且显式标注的**模拟个人记忆测试集（`eval_memory_fixture`）**，严禁与真实用户历史复盘混用。

令 `:T` 为本次审查或评测题的 `cutoff_ts`（UTC），下表所有查询均要求 `time_verified = 1`：

| 数据实体 | `live` 过滤条件 | `replay` 严格回放条件 | `historical_eval` 模拟评测条件 | 版本选择规则 |
| --- | --- | --- | --- | --- |
| `market_bars` | `observed_at <= :T AND first_seen_at <= :T` | 读取原冻结 `manifest_id`（且校验 `observed_at <= :T AND first_seen_at <= :T`） | `observed_at <= :T`（冻结入题库清单并标注 `historical_simulation` 局限） | 每个 `bar_ref` 取最新合格版本；冻结入 `evidence_manifest_items` |
| `market_events` | `published_at <= :T AND first_seen_at <= :T` | 读取原冻结清单（且校验 `published_at <= :T AND first_seen_at <= :T`） | `published_at <= :T`（需有可核查公开时间，缺证标注局限） | 未来已公告财报日程允许入围，正文注明 `event_date` 与公开时间 |
| `rule_versions` | `status = 'active' AND confirmed_at <= :T AND first_seen_at <= :T`（冻结存入 `frozen_rule_version_ids_json`） | **不按今日 `status='active'` 过滤**：直接读 `review_jobs.frozen_rule_version_ids_json`，或按 `confirmed_at IS NOT NULL AND confirmed_at <= :T AND first_seen_at <= :T AND (superseded_at IS NULL OR superseded_at > :T)` 还原 | 使用 `eval_runs.config_json` 显式绑定的非草稿 `rule_bundle_version`（冻结存入 `frozen_rule_version_ids_json`，报告明示模拟假设） | 每个 `rule_key` 取当时合格的最大 `version_no`；Stage 1 额外加 `is_shared_stage1 = 1` |
| `review_versions` | `trade_occurred_at < :T AND authored_at < :T AND first_seen_at < :T` | 同 `live`（严格 `< :T`） | **真实个人复盘仍严格执行 `trade_occurred_at < :T AND authored_at < :T AND first_seen_at < :T`**；历史模拟实验如需记忆则改读独立 `eval_memory_fixture`（并排除测试集与同源组） | 每个 `logical_review_id` 取 `version_no` 最大的合格版本；**严格小于 `< :T`** |
| `profile_versions` | 最新状态事件（`effective_at < :T AND first_seen_at < :T`）为 `active`，且所有 `profile_sources` 关联复盘满足 `authored_at < :T AND first_seen_at < :T AND deviation_confirmed_at < :T` | 同 `live`（严格 `< :T`） | **真实画像仍严格执行 `effective_at < :T AND first_seen_at < :T` 及全部来源严格边界**；历史画像实验改读独立 `eval_memory_fixture` 并在报告披露模拟记忆假设 | 任一来源不满足严格 `< :T`，整条画像版本排除 |

---

## 5. 审查输出数据结构与字段约束（Pydantic v2 `extra="forbid"`）

> **说明：** 以下 JSON 块为便于阅读的**输出示例与枚举取值说明**（如 `"a | b"` 表示字段只能取其中一个枚举值）。实际编码时以 `backend/app/domain/schemas.py` 中的 Pydantic v2 模型作为唯一事实源，运行时自动导出正式 JSON Schema 给模型接口与 OpenAPI，避免人工维护两套定义。

### 5.1 Stage 1（盲审）输出：`Stage1Output`

```json
{
  "schema_version": "1.0",
  "trend_context": {
    "regime": "downtrend | uptrend | range | unclear",
    "summary": "string",
    "evidence_refs": ["AAPL/D/2026-11-18"]
  },
  "pattern": {
    "name": "three_push_wedge | double_bottom | support_buy | unknown",
    "structure_status": "candidate | formed | invalidated | unclear",
    "components": [
      {
        "label": "first_low | second_low | neckline_high | push_1 | support_touch",
        "bar_ref": "AAPL/D/2026-12-03",
        "price": "101.20"
      }
    ],
    "key_level_behavior": "string",
    "supporting_reasons": [{"text": "string", "evidence_refs": ["AAPL/D/2026-12-14"]}],
    "counter_reasons": [{"text": "string", "evidence_refs": ["AAPL/D/2026-12-14"]}],
    "rule_version_ids": ["rule_v_001"],
    "data_gaps": ["string"]
  },
  "references": [
    {"ref_id": "AAPL/D/2026-12-14", "item_kind": "bar", "record_id": "bar_rec_123"}
  ]
}
```

### 5.2 Stage 2A（计划对照）输出：`Stage2AOutput`

```json
{
  "schema_version": "1.0",
  "pattern_verdict": {
    "final_pattern_name": "three_push_wedge | double_bottom | support_buy | unknown",
    "final_structure_status": "candidate | formed | invalidated | unclear",
    "unchanged_from_stage1": true,
    "objective_delta_reason": null,
    "new_evidence_or_rule_refs": []
  },
  "conditions": [
    {
      "condition_id": "cond_1",
      "description": "日线收盘严格高于 104.00",
      "status": "met | pending_close | pending_final_data | not_met | invalidated | ambiguous | insufficient_data",
      "program_fact_check": "current=104.20, threshold=104.00, bar_status=forming",
      "explanation": "string",
      "evidence_refs": ["AAPL/D/2026-12-14"],
      "rule_version_ids": ["rule_v_002"]
    }
  ],
  "advice": [
    {
      "text": "可等待今日收盘确认 104 上方站稳后再决定，此建议不构成计划硬条件。",
      "is_plan_requirement": false,
      "evidence_refs": ["AAPL/D/2026-12-14"]
    }
  ],
  "clarification_question": null,
  "references": [
    {"ref_id": "AAPL/D/2026-12-14", "item_kind": "bar", "record_id": "bar_rec_123"}
  ]
}
```

### 5.3 Stage 2B（纪律提醒栏，v1.0 由程序模板生成）：`Stage2BOutput`

```json
{
  "schema_version": "1.0",
  "retrieval_status": "ok | empty | error",
  "error_message": null,
  "reminders": [
    {
      "profile_version_id": "prof_v_001",
      "deviation_type": "early_entry_before_close",
      "occurrence_count": 3,
      "window_start": "2026-11-15",
      "window_end": "2026-12-14",
      "template_text": "最近 30 天内有 3 次计划明确要求等收盘但提前买入，请核对当前条件确认状态。",
      "source_review_refs": [
        {"logical_review_id": "rev_01", "review_version_id": "rev_01_v1", "symbol": "NVDA", "trade_date": "2026-11-28"}
      ]
    }
  ],
  "similar_cases": [
    {
      "review_version_id": "rev_01_v1",
      "symbol": "NVDA",
      "pattern_type": "double_bottom",
      "similarity_score": 0.84,
      "match_reasons": ["同周期双底", "两低点差 < 1.5%", "收盘前靠近颈线"]
    }
  ]
}
```

---

## 6. FastAPI REST API 与 SSE 契约

### 6.1 核心 REST 接口

| 分组 | 方法与路径 | 说明 |
| --- | --- | --- |
| 账户配置 | `GET /api/settings/account` / `PATCH /api/settings/account` | 读取与更新账户资金和默认风险上限（新建/改版计划时按此快照，不倒改历史版本） |
| 计划与风险 | `POST /api/plans` | 创建计划及 v1，同步计算风险、评估可重建状态/缺失原因并返回 `plan` + `plan_version` |
| | `GET /api/plans` | 计划列表（支持按标的、状态筛选，含放弃列表） |
| | `GET /api/plans/{plan_id}` | 计划详情、历史版本列表、当前已发布审查（校验版本一致）与执行记录 |
| | `POST /api/plans/{plan_id}/versions` | 修改计划另存新版，重算风险、**清空 `published_review_job_id`** 并将旧活跃任务标为 `expired` |
| 审查任务 | `POST /api/plans/{plan_id}/reviews` | 同版本发起审查或重审（可选 `strategy_mode`、`model_provider`），返回 `job_id` |
| | `GET /api/reviews/{job_id}` | 查询任务状态、冻结行情/拐点、三阶段产物、校验标记与工具轨迹 |
| | `GET /api/reviews/{job_id}/stream` | **SSE 实时事件流**，推送审查进度、工具轨迹、澄清提问与费用更新 |
| | `POST /api/reviews/{job_id}/cancel` | 原子取消任务，停止后续模型调用 |
| | `POST /api/reviews/{job_id}/clarify` | 提交用户澄清回答（注明 `modifies_plan`；不改计划则追加 `stage2a_clarified`） |
| 规则、复盘与画像 | `GET /api/rules` / `POST /api/imports/rules` | 查询规则版本列表；批量导入规则（默认 `draft`，按来源与哈希去重/版本化） |
| | `POST /api/rules/{rule_version_id}/confirm` | 用户确认规则生效（`status='active'` 并写入 `confirmed_at`），未确认规则不得进入审查 |
| | `GET /api/cases` / `POST /api/imports/reviews` | 查询历史复盘案例版本（`review_versions`）；批量导入近 30 天复盘并保留原始时间与 `time_verified` 标记 |
| | `GET /api/profiles` / `POST /api/profiles/draft` | 查询个人提醒列表及状态历史；基于已确认复盘生成个人提醒草稿（费用计入日常账本） |
| | `POST /api/profiles/{profile_version_id}/decision` | 支持 `action = confirm | edit | reject | revoke`（确认生效、修订另存新版、拒收草稿或撤回已生效提醒） |
| 执行与对账 | `POST /api/plans/{plan_id}/executions` | 登记四类最终决定、`decision_at / order_submitted_at / filled_at`（未知可空）、均价/股数、原因、提醒影响与偏差标签 |
| | `PATCH /api/executions/{execution_id}` | 事后补充业务时间戳、成交均价/股数、复盘自述与下次改进（不改原计划与原审查） |
| | `POST /api/executions/{execution_id}/publish-review` | 用户确认复盘并发布至 `review_versions`；若必需交易/决定时间缺失则拒绝发布（`422`）并保留原执行草稿 |
| | `POST /api/reconciliations` / `GET /api/reconciliations` | 券商挂单总数周期对账与漏记统计 |
| 预算管理 | `GET /api/budget/current` | 当月双账本配额、已花、在途预留、`unknown_after_crash` 与 `conflict_needs_manual` 待核销列表 |
| | `PATCH /api/budget/current` | 手动调整日常/评测配额（事务校验下限与 ≤ \$5 上限） |
| | `POST /api/budget/calls/{call_id}/reconcile` | 人工核销 `unknown_after_crash` 或 `conflict_needs_manual` 调用（凭供应商账单结清或保守按预留入账） |
| 离线评测 | `GET /api/evals/runs` / `GET /api/evals/runs/{run_id}` | 查看评测运行列表、逐题详情与下载 Markdown/HTML 报告 |
| | `POST /api/evals/runs` | 触发指定实验（走评测账本与 `historical_eval` / `replay` 模式） |

### 6.2 SSE 事件协议（`GET /api/reviews/{job_id}/stream`）

每条事件遵循标准 `event: <type>\ndata: <json>\n\n`，前端断线重连通过 `GET /api/reviews/{job_id}` 对齐最新快照：

- `job_status`：`{"job_id", "status", "turns_used", "tool_calls_used", "updated_at"}`
- `evidence_ready`：`{"manifest_id", "cutoff_ts", "bars_count", "latest_bar_status"}`
- `tool_call`：`{"stage", "tool_name", "status", "gap_reason", "latency_ms"}`
- `stage_saved`：`{"stage", "validation_status", "is_published", "payload"}`
- `clarification_requested`：`{"clarification_id", "question_text", "expires_at"}`
- `budget_update`：`{"ledger_type", "reserved_micro_usd", "actual_micro_usd", "remaining_micro_usd"}`
- `terminal`：`{"job_id", "final_status", "is_published", "failure_reason"}`
