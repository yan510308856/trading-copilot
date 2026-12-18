# Trading Discipline Copilot · Phase 0.4 工程结构与分阶段实施计划

v0.4｜2026-12-15｜编码启动蓝图，理顺 M0/M2/M4 分阶段成本验证依赖并统一评测分层交付验收口径。上游依据：[PRD v0.14](PRD.md)、[Phase 0.2 用例 v0.15](use_cases.md)、[系统设计 v0.7](architecture.md)、[数据与接口规范 v0.4](data_and_api_spec.md)、[前端与评测规范 v0.4](frontend_and_eval_spec.md)。

---

## 1. Monorepo 目录结构

```text
trading-discipline-copilot/
├── docs/                                # 需求、用例、系统设计与 Phase 0.4 规范文档
├── config/
│   ├── models.yaml                      # DeepSeek / OpenAI 能力声明与带版本号价格表
│   ├── harness_defaults.yaml            # 初始运行护栏、窗口与压缩配置（随评测校准）
│   └── rules_seed/                      # 初始三类 PA 通用规则条文（JSON/Markdown）
├── backend/
│   ├── pyproject.toml                   # Python 3.12, FastAPI, Pydantic v2, httpx, pytest
│   ├── alembic_or_migrations/           # SQLite 顺序 SQL 迁移脚本 (001_init.sql ...)
│   ├── app/
│   │   ├── main.py                      # FastAPI 入口、启动崩溃恢复扫描、CORS/OpenAPI
│   │   ├── config.py                    # 环境变量加载（API Key 仅存内存，严禁入库/入日志）
│   │   ├── db/
│   │   │   ├── connection.py            # SQLite WAL / busy_timeout / BEGIN IMMEDIATE 封装
│   │   │   └── repositories/            # plans, market, rules, reviews, profiles, jobs, budget, evals
│   │   ├── domain/
│   │   │   ├── risk.py                  # Decimal 风险估算引擎 (UC-01)
│   │   │   ├── swings.py                # 严格无前视偏差的拐点与候选高低点计算
│   │   │   ├── schemas.py               # Stage1 / Stage2A / Stage2B Pydantic v2 extra='forbid'
│   │   │   └── state_machine.py         # 任务状态机合法转移校验
│   │   ├── market/
│   │   │   ├── provider.py              # 只读行情与事件抽象接口（无券商写接口）
│   │   │   ├── yahoo_or_polygon.py      # 候选美股只读数据源适配器
│   │   │   └── snapshot.py              # 冻结 evidence_manifests 与稳定 bar_ref 管理
│   │   ├── retrieval/
│   │   │   ├── hybrid.py                # cutoff_ts 前置过滤 + FTS5 + 形态结构特征打分
│   │   │   └── importer.py              # 规则与复盘批量导入、去重版本化、time_verified 校验
│   │   ├── harness/
│   │   │   ├── engine.py                # 三阶段执行主控 (Stage 1 -> 2A -> 2B)、护栏与发布事务
│   │   │   ├── strategies.py            # ReviewStrategy, FixedPipelineStrategy, AgentLoopStrategy
│   │   │   ├── tools.py                 # 阶段工具白名单与执行审计记录
│   │   │   ├── compactor.py             # UC-10 确定性上下文压缩与 Token 计数
│   │   │   ├── validator.py             # 5 项确定性后置校验与单次定向纠错
│   │   │   ├── budget.py                # 双账本并发悲观预留、幂等核销与崩溃恢复
│   │   │   └── llm_adapter.py           # DeepSeek / OpenAI 统一适配器（含计费上界校验）
│   │   ├── services/
│   │   │   ├── job_runner.py            # 后台异步任务管理与 SSE 事件总线
│   │   │   └── profile_service.py       # 提醒草稿生成（日常账本）与确认状态事件
│   │   └── api/
│   │       └── routes/                  # plans, reviews, sse, imports, executions, budget, evals
│   └── tests/
│       ├── unit/                        # 风险计算、拐点识别、压缩、打分单元测试
│       ├── api/                         # FastAPI 路由与 SSE 集成测试
│       └── invariants/                  # 8 项核心工程不变量自动化测试套件
├── evals/
│   ├── datasets/                        # dev.json / final.json（真实美股日线案例 + 冻结快照）
│   ├── runner.py                        # 五组实验统一 CLI（强制走 eval 账本）
│   ├── metrics.py                       # 错误确认率、无证据改判率、引用准确率、P95、分子分母
│   └── report_generator.py              # Markdown 与独立可浏览 HTML 报告生成
├── frontend/
│   ├── package.json                     # React 19, Vite, React Router, TypeScript, Tailwind, lightweight-charts
│   ├── src/
│   │   ├── lib/api/                     # openapi-typescript 自动生成类型 + SSE client
│   │   ├── components/
│   │   │   ├── chart/                   # Lightweight Charts K 线、高低点叠加与引用联动高亮
│   │   │   ├── audit/                   # 三栏审查视图、Stage 1 盲审对比、待澄清卡片、工具轨迹
│   │   │   ├── plan/                    # 计划录入与实时风险计算器
│   │   │   └── budget/                  # 双账本进度条与配额管理
│   │   └── pages/                       # /, /plans/new, /plans/:planId, /imports, /reconciliations, /evals, /budget
├── data/                                # 本地 SQLite 文件与离线演示种子数据（.gitignore 忽略真实库）
├── docker-compose.yml                   # 一键拉起 backend + frontend
└── .github/workflows/ci.yml             # 后端单测 + 8 项不变量测试 + 前端类型检查与构建
```

---

## 2. v1.0 首版与 v1.1 范围边界

| 能力模块 | v1.0（编码首版，直接用于求职简历与演示） | v1.1（后续迭代） |
| --- | --- | --- |
| 计划、风险与版本 | 完整支持（审查前意图原文、入场/止损/可选退出计划、可重建状态与缺失原因、资金/风险快照、改版清发布指针） | 多币种或资金自动同步 |
| 三阶段 Harness 与双模式 | 完整支持（Stage 1/2A/2B、Fixed vs Agent、确定性压缩、校验纠错） | 可选接入编号 K 线图多模态对比实验 |
| 时间边界、并发与双账本 | 完整支持（`live / replay / historical_eval`、`cutoff_ts`、WAL `BEGIN IMMEDIATE`、崩溃保守锁额） | 多用户迁移至 PostgreSQL + 独立 Worker |
| 全栈交互工作台 | 完整支持（Lightweight Charts、点击引用联动高亮、SSE 进度流、导入确认、复盘入库） | 券商只读 CSV / API 同步 |
| 执行登记与对账 | 四类互斥决定、`decision_at / order_submitted_at / filled_at` 业务时间、手动成交摘要、时间齐备后发布至 `review_versions`、放弃单列与券商笔数对账 | **券商成交邮件自动解析** |
| 盈亏对比验证 | 保存退出计划（可空）并标记能否重建及缺失原因 | **原计划反事实模拟盈亏引擎与实际减模拟净差额**（含同 K 线止盈止损先后口径） |
| 测试与五组评测 | 8 项核心不变量 CI 测试 + 五组实验设计与运行入口（P0 三组必完成实测，P1/P2 按 M2 实测成本与预算执行，目标 35–50 题）+ MD/HTML 报告 | 扩充至更多 PA 形态与微调评估 |

---

## 3. 初始开发配置（解决 PRD §8 / 用例 §7 参数待定项）

为避免编码卡在参数未定上，以下数值作为 `config/harness_defaults.yaml` 的 **v0.1 初始配置** 启动开发，并在 M4 评测阶段按实测案例校准（所有阈值外置配置，不写死代码）：

| 配置项 | 初始开发值 | 校准阶段 |
| --- | --- | --- |
| 初始日线窗口 / 最大扩窗上限 | `60` 根 / 最多 `250` 根 | M4（`strategy` 实验） |
| 压缩保留完整 K 线数 `N` / 最低保留下限 | `20` 根 / 最低 `5` 根（且强制保留关键拐点 K 线） | M4（UC-10 压测） |
| 上下文压缩阈值 / 单次输入 Token 硬上限 | `8,000` Token / `12,000` Token | M4（250 根日线+周线实测） |
| 每次审查运行护栏 | 最多 `6` 轮模型调用、`6` 次工具调用、单次 HTTP 超时 `45s`、自动执行总超时 `180s` | M4 |
| 澄清回答默认期限 | `24h`（可配置） | M3 |
| 历史相似案例返回条数 / 习惯提醒触发阈值 | 最多 `3` 条 / 近 `30` 天同类已确认偏差 `>= 3` 次 | M4（`retrieval` / `profile` 实验） |
| 月预算初始配额（合计 ≤ \$5） | 日常 `\$3.00`（`3_000_000` micro-USD）、评测 `\$2.00`（`2_000_000` micro-USD） | 用户可在页面随时调整 |
| 首版测试模型组合 | DeepSeek（如 `deepseek-chat`） vs OpenAI（如 `gpt-4.1-mini` / `gpt-5-mini`，按开工时可用与计费确认） | M0 开工验证 |
| 首版离线评测样本量 | **目标 35–50 题（实际规模由 M2 完整流程 5 题真实单题成本摸底决定）**：`dev` 15–20 题 + `final` 20–30 题；`profile` 抽 15–20 道分层代表题；`strategy` 复用 `model` Fixed 基线 | M2 摸底 + M4 |

---

## 4. 分阶段开发计划（M0–M5）

### M0：工程脚手架、数据库迁移与基础接口验证（第 1–2 天）
- **交付物：** 初始化 `backend/`、`frontend/`、`evals/`、`docker-compose.yml` 与 GitHub Actions CI；编写 SQLite 建表迁移脚本（完整落实 [data_and_api_spec.md](data_and_api_spec.md)）；整理首批 3 类 PA 规则的正反例条文（`config/rules_seed/`）；选定只读美股数据源并验证 `observed_at`/`first_seen_at` 口径；**验证 DeepSeek 与 OpenAI 的模型可用性、基础单次调用费用与 `max_output` 计费上界**。
- **验收标准：** `pytest` 与 `vite build`（含 `tsc --noEmit`）在 CI 跑绿；完成两家模型的基础可用性与计费上界核对。

### M1：确定性数据底座与核心不变量（第 3–5 天）
- **交付物：** 实现计划与 Decimal 风险引擎（UC-01）、冻结行情快照与无前视偏差拐点算法、规则/复盘/画像 append-only 版本库、批量导入与去重逻辑（UC-09）、混合检索（`cutoff_ts` 前置过滤 + FTS5 + 结构特征打分，UC-08）、SQLite `BEGIN IMMEDIATE` 原子防覆盖与双账本预算引擎（UC-04、UC-07）。
- **验收标准：** `tests/invariants/` 中 **不变量测试 02、03、04、05、06 全部通过**（使用 mock/固定数据，零模型费）。

### M2：三阶段 Harness、双模式策略、FastAPI/SSE 与真实单题成本摸底（第 6–8 天）
- **交付物：** 实现 `ModelAdapter`（DeepSeek/OpenAI）、`FixedPipelineStrategy`、`AgentLoopStrategy`、确定性 UC-10 压缩器、5 项后置校验（含三态收盘与程序化改判比对）与单次定向纠错、Stage 1 -> 2A -> 2B（程序模板）执行引擎、后台异步任务运行器与全部 REST + SSE 接口；**在完整审查流程与压缩器就绪后，用 5 道代表题实测 DeepSeek 与 OpenAI 的真实单题 Token、费用与耗时**。
- **验收标准：** **全部 8 项不变量测试在 CI 100% 通过**；用 1 个真实盘中双底案例端到端跑通 `创建计划 -> 盲审 -> 计划核对 -> 纪律提醒 -> 执行登记`；产出 M2 5 题真实单题成本基线供 M4 定容。

### M3：全栈交互式交易工作台（第 9–11 天）
- **交付物：** 基于 OpenAPI 生成前端 TypeScript 类型；完成 7 个核心页面，重点打磨 `/plans/:planId` 的 **Lightweight Charts K 线 + 高低点叠加 + 点击 `bar_ref` 联动高亮**、**SSE 实时阶段流与取消/重审防覆盖交互**、三栏结果与待澄清卡片、导入确认页与双账本管理页。
- **验收标准：** Docker Compose 一键启动前后端；手工走通 UC-01～UC-05、UC-07～UC-09 全链路及降级展示（预算不足、部分盲审、查询失败）。

### M4：真实评测题库构建与对照实验（第 12–13 天）
- **交付物：** 准备目标 35–50 道真实美股日线历史切片题库（实际正式规模依据 **M2 的 5 题真实单题成本摸底** 确定，含 `dev`/`final` 划分、`segment_group_id` 隔离及独立的 `eval_memory_fixture` 模拟记忆测试集），完成五组实验的设计、统一运行入口 `evals/runner.py` 与 Markdown/HTML 报告生成器；严格在月预算 \$5 硬上限内按优先级运行实测并校准配置参数：
  - **P0 必完成：** `model`（DeepSeek vs GPT）、`strategy`（Fixed vs Agent，复用 `model` 基线）、`retrieval`（检索质量，零模型费）；
  - **P1 优先完成：** `sycophancy`（防迎合正反观点对照）；
  - **P2 按剩余预算定容：** `profile`（画像干扰与重复波动实验）。
- **预算不足降级策略：** 若 M2 真实单题成本表明评测额度不足以覆盖全部预设题量或重复次数，**严禁突破月预算 \$5 上限**；按优先级缩减题量、降低 `repeat_k` 或分计费月完成，并在报告中明确披露实际覆盖范围与样本量。
- **验收标准：** 五组实验均具备完整可复现运行入口；P0 三组必完成实测，P1/P2 按实测预算完成对应覆盖，产出可公开浏览的 Markdown 与 HTML 报告，所有指标包含原始 `分子 / 分母`、P95 耗时、单题耗时、失败分桶、实际覆盖范围与真实 API 成本。

### M5：求职展示级打磨（第 14 天）
- **交付物：**
  - 编写高质量中英双语（或清晰中文）`README.md`：架构图、核心设计取舍、K 线引用联动与 SSE 演示 GIF/截图、**评测真实结果摘要表（P0 三组必含完整实测，P1/P2 如实注明已测规模与覆盖范围）**、8 项不变量测试一键运行说明；
  - 内置脱敏离线演示种子数据（无需配置 API Key 也可本地启动浏览完整工作台、回放历史审查与查看评测报告）；
  - 全量 CI 检查（后端 lint + unit + invariants、前端 typecheck + build、Docker 构建）。

---

## 5. 求职简历交付自检清单

编码完成准备写入简历前，逐项核对：
- [ ] **可复现运行：** `docker compose up` 或 2 条命令即可在全新环境跑起工作台与演示数据；
- [ ] **硬核测试可验证：** `pytest backend/tests/invariants` 一键通过，覆盖盲审隔离、防穿越、并发抢额、原子防覆盖、崩溃锁额；
- [ ] **真实量化数据：** 简历中每一项百分比与耗时指标（如错误确认率、无证据改判率、Fixed vs Agent 延迟与费用对比）均有仓库内 `evals/reports/` 原始报告与分子分母可查；
- [ ] **全栈交互有记忆点：** 录屏或截图清晰展示“点击 Agent 结论引用 -> 左侧 K 线图自动定位高亮”和“SSE 多阶段实时进度/取消防覆盖”。
