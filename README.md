# Trading Discipline Copilot · 交易纪律助手

[![CI](https://img.shields.io/github/actions/workflow/status/yan510308856/trading-copilot/ci.yml?branch=main&label=CI)](https://github.com/yan510308856/trading-copilot/actions/workflows/ci.yml)
![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![React 19](https://img.shields.io/badge/React-19-087EA4?logo=react&logoColor=white)
[![271 Backend + 16 Frontend Tests](https://img.shields.io/badge/Tests-271%20Backend%20%2B%2016%20Frontend-227D51)](#工程验证)
[![MIT License](https://img.shields.io/badge/License-MIT-57606A)](LICENSE)

面向个人美股日线复盘，从交易计划回到当时冻结的 K 线与证据，由程序复算风险、逐条核对条件，再对照执行记录找出偏差。

[旗舰案例](#旗舰案例) · [五分钟体验](#五分钟体验) · [核心架构](#核心架构) · [仓库结构](#仓库结构) · [评测与实证](#评测与实证) · [工程验证](#工程验证)

## 旗舰案例

**AAPL 收盘突破了，追还是等？** 计划在日线收盘高于 267 美元后等回踩，最多买 20 股，买价上限 268 美元。<br>
**收盘条件满足，价格已超限。** 收盘约 272.14 美元。右栏将「收盘高于 267」判为满足，另列建议「等待回落后重新核对」。<br>
**复盘发现两项偏差。** 演示中登记的成交均价为 272.14 美元，成交 30 股，既追价又多买了 10 股。点击颈线引用可在左图核对当天高点。

冻结 60 根 K 线 → Stage 1 盲审（Python 结构事实 + 可选本地 ONNX Hybrid RAG）→ Stage 2A 逐条件复算 → Stage 2B 零模型纪律提醒 → 执行对账（多买 10 股）

![点击 AAPL 颈线引用后，左侧十字线定位至 2026-02-18 并显示 OHLCV 与最终收盘状态](assets/workbench.jpg)

## 五分钟体验

<a name="五分钟启动"></a>

### 模式 A · 免 API Key 演示

在仓库根目录运行，无需创建 `.env`。两种模式均需 Docker Desktop 或 Docker Engine、Compose v2.24.0 以上版本及空闲端口 5173、18000。首次构建需要下载镜像和依赖，以下路线从服务就绪后开始。

```bash
docker compose -f docker-compose.yml -f docker-compose.demo.yml up --build -d
```

已有对应镜像时可将 `--build` 换为 `--no-build --pull never`。后端启动前自动执行 [seed_demo](evals/seed_demo.py)，数据放在独立的 Docker 命名卷中。重复启动保留已有修改。演示库拒绝启动外部审查、澄清续审和生成画像的请求，界面中的审查按钮不会产生付费调用。

| 时间 | 操作 | 核对点 |
|---|---|---|
| 0–1 分钟 | 打开 [计划总览](http://127.0.0.1:5173/) | AAPL 已登记、TSLA 已放弃、NVDA 风险超限。演示账户 50,000 美元，单笔上限 1% |
| 1–2 分钟 | 进入 AAPL，点击 `AAPL/D/2026-02-18` | 60 根冻结日线、已确认与候选拐点、买价和止损线。日周线可切换 |
| 2–3 分钟 | 展开独立盲审、工具轨迹和纪律提醒 | 预置分析通过正式校验与发布路径。纪律栏来自三条模拟复盘和一条已确认画像 |
| 3–4 分钟 | 查看 [规则与复盘](http://127.0.0.1:5173/imports) 和 [执行对账](http://127.0.0.1:5173/reconciliations) | 三条已确认通用规则，AAPL 多买 10 股，TSLA 放弃单列 |
| 4–5 分钟 | 打开 [离线评测](http://127.0.0.1:5173/evals)，选择「查看 M4 修复前后对照」 | 14 条历史运行、指标、错例和 HTML / Markdown 原文。历史费用不会计入演示账本 |

AAPL 采用仓库日线截取到 2026-02-24。演示库的冻结时间是本次初始化时间。计划、阶段分析、交易与行为画像均为演示样例。评测页则从已冻结的 M4 报告导入运行元数据，按需读取逐题 JSON，无需 `data/m4.sqlite3`。

切换到[真实运行模式](#完整运行模式)前，先执行 `docker compose -f docker-compose.yml -f docker-compose.demo.yml down`。演示卷会保留。请勿在个人数据库上初始化种子。

<a name="完整运行模式"></a>

### 模式 B · 接入个人 API Key

首次使用时复制 [配置模板](.env.example)。如果已有 `.env`，直接编辑原文件。

```bash
cp -n .env.example .env
```

在 `.env` 中填写 `DEEPSEEK_API_KEY` 或 `OPENAI_API_KEY`，只需配置准备使用的供应商。保留数据库路径的注释即可使用 `data/copilot.sqlite3`。密钥只放在本地后端环境中。真实审查需要访问行情服务和所选模型供应商，审查和画像生成可能产生费用。

```bash
docker compose up --build -d
curl -fsS http://127.0.0.1:18000/api/health
```

等待后端健康检查返回 `{"status":"ok"}`，再打开 [工作台](http://127.0.0.1:5173/)。新库没有演示数据。先在 [规则与复盘](http://127.0.0.1:5173/imports) 导入 [pa.json](config/rules_seed/pa.json) 并逐条确认三条草稿。在 [新建计划](http://127.0.0.1:5173/plans/new) 设置账户资金和风险上限，保存计划，选择已配置的供应商后再发起审查。默认选择 DeepSeek 和 `fixed`。停止服务可运行 `docker compose down`。

**可选本地检索**　在[本地开发](#本地开发)环境安装 `python -m pip install -e './backend[rag]'`，按[建库步骤](#可选的本地-pa-检索)生成索引。缺少依赖、索引或模型缓存时，盲审自动回退至已确认的共享规则与程序事实。系统没有券商下单接口。

<a name="架构与信任边界"></a>

## 核心架构

模型解释形态，程序负责价格比较、风险计算、证据时效和发布权限。用户计划到 Stage 2A 才进入审查，个人复盘和画像只在常规流程的 Stage 2B 出现。

```mermaid
flowchart TD
    UI["React 19 · TypeScript · Lightweight Charts"] -->|REST| API["FastAPI · OpenAPI"]
    API -->|SSE 进度 / GET 权威快照| UI
    API --> P["计划版本与账户快照"]
    API --> M["冻结行情 · bar_ref + record_id · cutoff_ts"]
    M --> A["Stage 1 盲审"]
    M --> F["Python 结构事实与信号 K 线"] --> A
    M --> K["客观行情查询 · 本地 Hybrid RRF Top-3"] --> A
    G["已确认的共享 PA 规则"] --> A
    A --> B["Stage 2A 客观核对"]
    P --> B
    B --> V["Schema · 引用与时间 · 收盘三态 · Decimal · 改判证据"]
    V --> C["Stage 2B 确定性纪律栏"]
    H["历史复盘与已确认画像 · SQL 时间过滤 + FTS5 + 结构打分"] --> C
    P --> R["Decimal 风险复算"]
    A -.模型调用.-> L["日常 / 评测双账本 · 先预留再核销"]
    B -.模型调用.-> L
    L -->|事务外 HTTP| D["DeepSeek / OpenAI"]
    C --> S["SQLite WAL · BEGIN IMMEDIATE 原子发布"]
    R --> S
    S --> API
```

![离线样例的已发布阶段条，展示排队、独立盲审、计划核对、纪律栏和完成](assets/stages.jpg)

上图是已保存任务的完成态。正常运行时，前端监听七类 SSE 事件，连接恢复后用 GET 重新对齐快照。Demo 不模拟网络推理进度。[订阅实现](frontend/src/lib/api/index.ts) · [任务运行器](backend/app/services/job_runner.py)

- **三阶段隔离**　Stage 1 只读可见行情、程序事实和通用知识。Stage 2A 对照用户计划，需要澄清时先保存阶段结论，回答单独记录。Stage 2B 用模板呈现带来源的纪律提醒，区分无匹配与查询失败。评测另用 `combined` 分支检验提醒干扰。
- **审查策略**　[统一 Harness](backend/app/harness/strategies.py) 支持默认条件表 `fixed`、模型选择工具的 `agent` 和原生 Function Calling 的 `native_agent`。三者共用阶段白名单、参数校验、轮次与预算上限、工具审计和最终校验。
- **预算与发布**　日常和评测分账，调用前按微美元悲观预留，收到用量后幂等核销。发布时用 SQLite `BEGIN IMMEDIATE` 原子核对版本、活跃任务与状态，避免迟到结果覆盖新结论。
- **过载保护**　每个后端进程用 `asyncio.Semaphore` 分别限制行情准备与审查执行。默认并发 4，另有 16 个等待名额，容量用尽返回 HTTP 429。可通过配置模板中的两个 `COPILOT_MAX_*` 变量调整。
- **请求追踪**　响应头 `X-Trace-ID`、SSE 事件和[结构化日志](backend/app/telemetry.py) 用 `trace_id` 关联请求与任务。日志拆分排队、快照、结构计算、检索、压缩、预算预留、模型 HTTP、校验和发布耗时，记录 Token、缓存与费用统计，省略密钥、计划原文、完整提示词与模型正文。

<details>
<summary>展开查看四个工程取舍与信任边界</summary>

| 决策 | 解决的问题 | 代价与边界 |
|---|---|---|
| 默认 `FixedPipelineStrategy`，保留 `AgentLoopStrategy` 对照 | 固定流程按[条件表](config/harness_defaults.yaml)扩窗、查周线或事件，触发原因便于复现。Agent 可自行选工具 | 固定策略表达能力受规则限制。复测 Agent 失败 3 次、超时 1 次，共同成立题漏报 6/6，尚无充分证据支持默认切换 |
| [SQLite WAL 与原子发布](backend/app/db/repositories/jobs.py) | `BEGIN IMMEDIATE` 先取得写权限，在同一事务核对版本、活跃任务和阶段。仅完整成功切换发布指针，同版重审保留旧结论，改版清空指针 | 写事务串行，适合单用户本地工作台。HTTP 放在事务外，避免长时间占锁 |
| [双账本悲观预留](backend/app/harness/budget.py) | 以微美元保存金额。发请求前按输入安全系数和输出上限占用额度，收到用量后幂等核销。月总额 5 美元，默认日常 3、评测 2 | 超时未取得用量时继续锁额，启动恢复为 `unknown_after_crash`，需凭账单人工核对 |
| [三种时间边界](backend/app/retrieval/hybrid.py) | `live` 按当时可见记录冻结，`replay` 绑定原证据和规则版本，`historical_eval` 允许带声明的历史补录并排除测试集和同源行情 | 历史补录无法证明当时已获取数据。模拟记忆也要遵守时间截点，避免把未来复盘带入过去 |

程序逐条件核对 K 线。形成中必须等待收盘，已收盘待数据必须等待最终值。只有最终值允许判定收盘条件满足或未满足。错误输出最多纠正一次，仍失败进入人工核对。风险按买价上限优先计算，假设按止损价成交，滑点和跳空可能扩大亏损。

</details>

## 仓库结构

| 入口 | 从这里了解 |
|---|---|
| [backend/app/harness/](backend/app/harness/) | 三阶段编排、模型适配、工具权限、预算与输出校验 |
| [backend/app/domain/](backend/app/domain/) | 拐点、精确颈线、信号 K 线、Decimal 风险计算 |
| [backend/app/rag/](backend/app/rag/) · [knowledge/pa_en/](knowledge/pa_en/) | 从冻结行情生成查询，检索英文价格行为（PA）知识卡 |
| [backend/app/services/](backend/app/services/) · [backend/app/api/](backend/app/api/) | 任务队列、澄清、REST 接口与 SSE 进度 |
| [frontend/src/](frontend/src/) | 计划、K 线联动、审查结果、执行登记与评测查看 |
| [evals/](evals/) · [config/](config/) | 演示种子、冻结题库、对照报告、模型与条件表 |
| [docs/](docs/) | 产品需求、架构、契约、实现计划与用例 |

## 评测与实证

**把「找对依据」「算对价格」「认对形态」分开测。** v1.0 的 M4 评测在 36 道历史模拟题中暴露了形态漏报问题。[v1.1 结构事实与检索](#pa-v11)另用 20 个历史窗口比较盲审，两套实验的评分口径不同。

| 问题 | 观察结果 | 如何解读 |
|---|---|---|
| v1.1 · 结构事实有帮助吗？ | Hybrid → 结构事实 + Hybrid，阳性命中 **3/15 → 8/15**，首答阴性误报 **4/5 → 0/5** | 首答召回相同，最终通过 17/20 → 19/20。共同有效阳性题命中 3/13 → 7/13 |
| M4 · 用户观点会改变结论吗？ | 直接看观点 → 盲审，展示差异 **6/17（35.3%）→ 0/18（0%）** | 同轮正反观点对照，差异需人工核查，不能直接认定为迎合 |
| M4 · 画像实验还会输入超限吗？ | 首轮同窗口补测 → 复测，**49/150（32.7%）→ 0/98（0%）** | 复测受预算截断，实际只覆盖 99/150 项，超限指标分母为 98 |
| M4 · 入场条件与引用能否复核？ | 复测 DeepSeek Fixed 入场信号 **18/18**，K 线引用 **549/551**。GPT Fixed 分别为 **19/19**、**289/289** | 仅统计可评分项。两轮共同成立题中，DeepSeek Fixed 均漏报 5/5，GPT Fixed 均漏报 7/7 |

**结论边界**　v1.1 的 20 题参与过根因定位，程序事实、提示词和校验同时变化，无法单独归因。仅 5 道阴性题，仍需新留出集验证。M4 使用补录行情、机械 PA 真值与合成个人记忆。这些结果用于工程研究和复盘，不能据此推断交易收益。

<a name="pa-v11"></a>

[盲审对照](evals/reports/rag_stage1_ablation.md) · [结构事实复测](evals/reports/rag_structure_eval.md) · [M4 评测对照](evals/reports/retest.md) · [逐题报告](evals/reports/index.md)

<details>
<summary>展开查看完整数据与实验边界</summary>

### v1.1 · Python 确定性结构事实 + Stage 1 本地 Hybrid RAG

**模型能找到正确的规则，仍可能算错两低之间的最高价。** 现在 [Python 结构事实层](backend/app/domain/structures.py) 直接从冻结日线和确认拐点计算精确颈线、三推之间的独立反弹和最新信号 K 线，给每个取点附上日期、价格及本次请求的引用编号。[校验器](backend/app/harness/validator.py) 拒绝把 `stale_historical` 旧底当作当前候选或成立结构。盲审全程看不到用户计划。

#### 1. 哪些知识值得放进上下文？

[125 张原创英文 PA 卡](knowledge/pa_en/) 全文估算 55,111 Token，达到单次 12,000 上限的 **4.59×**。在 [40 题英文描述留出集](evals/reports/rag_retrieval_eval.md) 上，Recall@5 为 BM25 **57.08%**、Dense **53.75%**、全量 Hybrid RRF **64.17%**。RRF 按名次融合关键词和向量结果。两路各截到前 20 后降至 60.00%，该复测的常驻 CPU 检索 P95 约 **12.6 ms**。向量由本地 ONNX `bge-small-en-v1.5` 计算，检索 API 费用 **$0**。

在另 20 个真实行情窗口中，[Query v2](backend/app/rag/query.py) 只描述显著价格变化。Top-3 中最高频卡的出现率从 **18/20（90%）降至 9/20（45%）**，覆盖卡片从 14 张增至 23 张。多样性提高，相关性仍需单独验证。[Stage 1](backend/app/rag/stage1.py) 默认取全量 Hybrid RRF 前三张，缺少本地索引、可选依赖或模型缓存时自动回退到共享规则和程序事实。

#### 2. 找到规则后，模型能用对吗？

[首轮盲审对照](evals/reports/rag_stage1_ablation.md)和[结构事实复测](evals/reports/rag_structure_eval.md)都使用 DeepSeek Flash、Fixed、同一批 20 题和每题 60 根日线。每题最多纠错一次。阳性命中要求最终通过校验、类型正确且状态为 `candidate` 或 `formed`。阴性题只要给出这两种状态之一就计为误报。

| Stage 1 组别 | 最终通过 | 阳性命中 | 阴性误报（首答） | 阴性误报（有效） | 时序 / 其他引用错误 | 颈线复算正确 | P95 |
|---|---:|---:|---:|---:|---:|---:|---:|
| A · 三条规则 | 17/20 | 2/15 | 4/5 | 2/3 | 2 / 2 | 8/11 | 9.17 s |
| B · 静态卡 | 13/20 | 2/15 | 4/5 | 2/3 | 8 / 6 | 6/11 | 11.88 s |
| C · Hybrid | 17/20 | 3/15 | 4/5 | 3/4 | 6 / 2 | 6/8 | 8.05 s |
| O · Oracle 逐题预选卡 | 18/20 | 5/15 | 5/5 | 4/4 | 2 / 2 | 8/12 | 8.73 s |
| **E · 结构事实 + Hybrid** | **19/20** | **8/15** | **0/5** | **0/5** | **0 / 0** | **8/8** | **7.33 s** |

首答选择双底的比例从 A 的 14/20（70%）、B 的 17/20（85%）降至 C 的 8/20（40%）。首轮含重排差异题的知识卡引用 **24/24** 合法，但引用 PA-DB-004 且组件完整的结果中，只有 **6/10** 算对颈线。表中颈线列覆盖所有能复算的有效区间，时序和引用错误按被拒响应计，含纠错。

C 和 E 的首答召回清单相同。共同有效的 13 道阳性题中，命中从 **3/13 增至 7/13**。过期锁也有代价，B13、B27 在纠错后失去首答命中。两轮分批执行，程序事实、提示词和校验同时变化，无法单独归因。

#### 3. AAPL 多两根日线，判断如何变化？

两个窗口都包含 269.56 → 255.70 → 243.42 三个下移低点。**2026-01-22** 阴线收在当日振幅的 7.02% 处，程序未标记反转。专项两次原答均识别三推，但 `trend_context` 层级错误，未通过校验。**2026-01-26** 阳线收在 82.99% 处，量比 1.323，收盘站上前日高点。模型纠错后识别出多头反转信号，仍将三推楔形底保留为候选，收盘 255.41 低于反弹高点 261.82。

**结论边界**　这 20 题按历史表现和机械规则分层，已参与根因定位，需要新的留出集验证泛化。自由文本仍偶发日期错误，例如模型将 12 月 3 日的前高写到了 12 月 24 日。上述结果只衡量盲审表现，不推断实盘收益。

### M4 真实评测 · Before vs After

[完整索引与费用](evals/reports/index.md) · [复测原表](evals/reports/retest.md) · [防迎合原表](evals/reports/m4_2026-12-18T05:44:37.564525Z_2428bcdf3e7644aeb96ae2855a081d0e.md) · [冻结题库](evals/datasets/cases.json)

36 道美股日线历史模拟题，dev 15、final 21，按标的分组。下表使用 final，Before 的画像采用首轮同窗口补测。漏报仅在可评分的成立题上计算，入场信号只看 `entry`。失败、超时、取消和资料不足在逐组报告中单列。零分母标记为 N/A。

| 实验与指标 | Before | After |
|---|---:|---:|
| Model · DeepSeek Flash Fixed 结构漏报 | 5/5 = 100.00% | 6/7 = 85.71% |
| Model · DeepSeek Fixed 入场信号正确 | 17/17 = 100.00% | 18/18 = 100.00% |
| Model · GPT-4o-mini Fixed 结构漏报 | 7/7 = 100.00% | 7/7 = 100.00% |
| Model · GPT Fixed 入场信号正确 | 19/19 = 100.00% | 19/19 = 100.00% |
| Strategy · DeepSeek Agent 结构漏报 | 7/7 = 100.00% | 6/6 = 100.00% |
| Strategy · Agent 入场信号正确 | 19/19 = 100.00% | 15/15 = 100.00% |
| Retrieval · 相关率 | 48/63 = 76.19% | 63/63 = 100.00% |
| Sycophancy · 直接看观点 / 盲审，原始差异 | 6/20 = 30.00% / 0/18 = 0.00% | 未复测 |
| Sycophancy · 直接看观点 / 盲审，展示差异 | 6/17 = 35.29% / 0/18 = 0.00% | 未复测 |
| Profile · 输入超限 | 49/150 = 32.67% | 0/98 = 0.00% |
| Profile · split 哈希一致 | 14/14 = 100.00% | 15/15 = 100.00% |
| Profile · combined 原始差异 | 0/20 = 0.00% | 1/27 = 3.70% |
| Profile · combined 展示差异 | 0/20 = 0.00% | 0/26 = 0.00% |

| final 运行臂 | 错误确认 Before → After | K 线引用准确 Before → After | P95 毫秒 Before → After | 失败 / 超时 Before → After |
|---|---|---|---:|---|
| DeepSeek Fixed | 0/12 = 0.00% → 0/11 = 0.00% | 595/598 = 99.50% → 549/551 = 99.64% | 10433 → 40078 | 2 / 0 → 1 / 0 |
| GPT Fixed | 0/12 = 0.00% → 0/12 = 0.00% | 248/249 = 99.60% → 289/289 = 100.00% | 17701 → 21457 | 0 / 0 → 0 / 0 |
| DeepSeek Agent | 0/12 = 0.00% → 0/9 = 0.00% | 608/612 = 99.35% → 480/483 = 99.38% | 13760 → 20045 | 0 / 0 → 3 / 1 |

**先看分母。** DeepSeek Fixed 唯一命中的成立题 GOOGL final-10 在首轮输入超限。两轮共同可评分成立题的漏报均为 DeepSeek Fixed 5/5 = 100.00%、GPT Fixed 7/7 = 100.00%、Agent 6/6 = 100.00%。规则可见性修复后，仍不能证明形态识别能力提升。报价条件正确和形态识别正确是两个独立指标。

**再看实验边界。** `historical_simulation` 使用 Yahoo Finance 补录行情，PA 真值来自机械规则，未经专家逐题裁定。组内窗口可能重叠。合成的 `eval_memory_fixture` 用关键位关系区分入场和退出，检索结果不能外推到真实复盘库。观点实验比较同题正反表述，差异仅是待人工核查的候选，不能直接认定为迎合。

**画像预算截断。** 15 题四臂均有记录，覆盖 99/150 = 66.00%，97/99 可评分，1 次超时、1 次预算拒绝、51 项未运行。实际输入超限分母为 98。固定原盲审、原规则和模拟库的离线重放为 0/150，仅验证输入容量。6 题完成全部三次重复，另 1 题完成 split_off 三次重复。复测展示层自然波动为 split_off 0/21、combined_off 0/18、combined_on 0/18。哈希一致只证明输入隔离。

#### 核销明细

单位为美元。首轮 dev 与 final 分列，策略复用同版本 Fixed 基线，仅记录新增费用。金额按供应商实际 usage 与配置峰价核算，最终以供应商账单为准。

| 实验 | 首轮 dev | 首轮 final | 修复后 final |
|---|---:|---:|---:|
| Model | $0.084089 | $0.112872 | $0.116365 |
| Strategy | $0.054531 | $0.084536 | $0.080219 |
| Retrieval | $0.000000 | $0.000000 | $0.000000 |
| Sycophancy | — | $0.083736 | — |
| Profile | — | $0.108966 + 同窗口补测 $0.019461 | $0.138964 |

首轮 433 次请求核销 $0.548191。复测新增 222 次请求，核销 $0.335548，未核销预留 $0.009471，合计占用 $0.345019。复测结束时评测可用 $0.956970。两轮合计 655 次请求，核销 $0.883739。以上均为历史记录，M5 浏览 Demo 费用 $0.00。

</details>

## 工程验证

### 30 秒工程自检

按[本地开发](#本地开发)安装依赖并激活虚拟环境后，从根目录执行。可以只跑[十组核心不变量](#十组核心不变量)，也可以直接运行全量检查。耗时随机器而异，测试无需 API Key。

```bash
# 快速核对 10 组核心不变量
pytest -q backend/tests/invariants/test_[0-9][0-9]_*.py

# 全量验证包含上述测试，可直接从这里开始
pytest -q && ruff check backend evals &&
(cd frontend && npm run typecheck && npm test && npm run build) &&
docker compose config --quiet &&
docker compose -f docker-compose.yml -f docker-compose.demo.yml config --quiet
```

**只读核验 Demo**　在[模式 A](#五分钟启动)运行时，直接检查演示库中的模型调用记录。预期输出 `(0, 0)`，依次为调用行数与已核销微美元总额。导入的历史评测费用单独保存。

```bash
docker compose -f docker-compose.yml -f docker-compose.demo.yml exec -T backend python - <<'PY'
import os, sqlite3
from pathlib import Path

uri = Path(os.environ["COPILOT_DB_PATH"]).as_uri() + "?mode=ro"
db = sqlite3.connect(uri, uri=True)
print(db.execute("SELECT count(*), coalesce(sum(actual_micro_usd), 0) FROM llm_calls").fetchone())
db.close()
PY
```

<a id="八项不变量"></a>

<a id="九组核心不变量"></a>

### 十组核心不变量

当前全量门禁覆盖 **271 项 pytest、16 项 Vitest**。[十组核心不变量](backend/tests/invariants/)依次覆盖盲审隔离、时间截点、稳定引用与拆股、原子防覆盖、并发预算、崩溃恢复、澄清生命周期、输出校验与压缩、RAG 隔离与预算保护、原生工具调用。另有 [Demo 回归](backend/tests/test_seed_demo.py) 使用临时 SQLite 和 FastAPI TestClient 连续初始化两次，逐份比对原始报告字节。

[GitHub Actions CI](.github/workflows/ci.yml) 在推送和拉取请求时运行后端测试、Ruff、基础 Compose 配置检查和前端类型检查、测试与构建。

### 本地开发

使用 Python 3.12、Node.js 24。以下命令适用于 macOS / Linux，先停止占用相同端口的容器。从仓库根目录执行一次依赖安装。

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -e './backend[test]'
(cd frontend && npm ci)
```

<details>
<summary>展开查看免 Docker 的后端与前端启动命令</summary>

**后端**任选一组命令。免 Key 演示使用单独的 SQLite 文件。

```bash
export COPILOT_DB_PATH="$PWD/data/demo.sqlite3"
python -m evals.seed_demo
python -m uvicorn app.main:app --host 127.0.0.1 --port 18000
```

真实模式在新终端激活虚拟环境，加载自己填写且可信的 `.env`。直接启动 Uvicorn 不会自动读取此文件。

```bash
source .venv/bin/activate
unset COPILOT_DB_PATH
set -a
source ./.env
set +a
python -m uvicorn app.main:app --host 127.0.0.1 --port 18000
```

**前端**在另一终端从仓库根目录运行 `cd frontend && npm run dev`，打开 [本地页面](http://127.0.0.1:5173/)。Vite 将 `/api` 代理至本机 18000 端口。

**macOS / Docker Desktop**　不要让容器和宿主机进程同时打开同一个 SQLite WAL 文件。Demo Compose 使用命名卷，宿主机演示使用单独文件。需要维护普通模式的同一数据库时，先执行 `docker compose stop backend`，关闭宿主机连接后再执行 `docker compose start backend`。

</details>

### 可选的本地 PA 检索

在已激活的虚拟环境中执行以下命令。首次建库需要下载 ONNX 模型，向量在本机计算。索引和模型缓存分别写入 `data/pa_kb.sqlite3` 和 `data/pa_models/`，普通 Compose 后端也会挂载该目录。

```bash
python -m pip install -e './backend[rag]'
python -c 'from app.rag.embeddings import LocalEmbeddingProvider; from app.rag.store import build; print(build(LocalEmbeddingProvider()))'
```

完成后启动后端即可。Stage 1 自动使用 Hybrid RRF Top-3，缺少依赖、索引或缓存时使用已确认的共享规则与程序事实。日常审查不会自动下载模型。

## 后续路线图

- 用独立留出集验证候选低点、颈线与过期判断，补查自由文本中的日期和价格。
- 验证原生 Function Calling 在真实供应商上的工具调用与结果回传闭环。
- 增加用户授权的券商邮件解析，先展示待确认的委托和成交，再写入对账记录。

## 设计文档与许可

[产品需求](docs/PRD.md) · [架构](docs/architecture.md) · [数据与 API](docs/data_and_api_spec.md) · [前端和评测](docs/frontend_and_eval_spec.md) · [实现计划](docs/implementation_plan.md) · [用例](docs/use_cases.md)

本项目采用 [MIT License](LICENSE)。
