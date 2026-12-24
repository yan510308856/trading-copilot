# Trading Discipline Copilot · 交易纪律助手

**从一条交易计划追溯到当时的 K 线、判断依据和最终执行。** 面向个人美股日线复盘，系统把形态解释交给模型，把价格比较、风险、证据时效和发布权限交给程序。没有券商下单接口。

[五分钟启动](#五分钟启动) · [v1.1 结构事实与检索](#pa-v11) · [评测对照](evals/reports/retest.md) · [逐题报告](evals/reports/index.md) · [九组核心不变量](#九组核心不变量)

> AAPL 演示中，收盘超过计划触发价 267，也超过了买价上限 268。右栏将「收盘条件满足」和「等待回落」分别展示。点击颈线引用即可核对当天高点。执行记录显示计划 20 股、实际 30 股，复盘保留超量和追价两项偏差。

![点击 AAPL 颈线引用后，左侧十字线定位至 2026-02-18 并显示 OHLCV 与最终收盘状态](assets/workbench.jpg)

**可验证的部分**包括三阶段输入隔离、冻结行情、逐条件复算、同版重审防覆盖、并发预算预留和带来源的纪律提醒。**v1.0 的主要问题**是形态结构漏报。M4 两轮共同可评分的成立题中，DeepSeek Fixed 两轮均漏报 5/5，GPT 两轮均漏报 7/7。v1.1 另用 20 个历史窗口检验盲审，题库和评分口径与 M4 不同。请把本项目用于工程研究和复盘，不能据此推断交易收益。

<a id="pa-v11"></a>

## v1.1 · Python 确定性结构事实 + Stage 1 本地 Hybrid RAG

**模型能找到正确的规则，仍可能算错两低之间的最高价。** 现在 [Python 结构事实层](backend/app/domain/structures.py) 直接从冻结日线和确认拐点计算精确颈线、三推之间的独立反弹和最新信号 K 线，给每个取点附上日期、价格及本次请求的引用编号。[校验器](backend/app/harness/validator.py) 拒绝把 `stale_historical` 旧底当作当前候选或成立结构。盲审全程看不到用户计划。

### 1. 哪些知识值得放进上下文？

[125 张原创英文 PA 卡](knowledge/pa_en/) 全文估算 55,111 Token，达到单次 12,000 上限的 **4.59×**。在 [40 题英文描述留出集](evals/reports/rag_retrieval_eval.md) 上，Recall@5 为 BM25 **57.08%**、Dense **53.75%**、全量 Hybrid RRF **64.17%**。RRF 按名次融合关键词和向量结果。两路各截到前 20 后降至 60.00%，该复测的常驻 CPU 检索 P95 约 **12.6 ms**。向量由本地 ONNX `bge-small-en-v1.5` 计算，检索 API 费用 **$0**。

在另 20 个真实行情窗口中，[Query v2](backend/app/rag/query.py) 只描述显著价格变化。Top-3 中最高频卡的出现率从 **18/20（90%）降至 9/20（45%）**，覆盖卡片从 14 张增至 23 张。多样性提高，相关性仍需单独验证。[Stage 1](backend/app/rag/stage1.py) 默认取全量 Hybrid RRF 前三张，缺少本地索引、可选依赖或模型缓存时自动回退到共享规则和程序事实。

### 2. 找到规则后，模型能用对吗？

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

### 3. AAPL 多两根日线，判断如何变化？

两个窗口都包含 269.56 → 255.70 → 243.42 三个下移低点。**2026-01-22** 阴线收在当日振幅的 7.02% 处，程序未标记反转。专项两次原答均识别三推，但 `trend_context` 层级错误，未通过校验。**2026-01-26** 阳线收在 82.99% 处，量比 1.323，收盘站上前日高点。模型纠错后识别出多头反转信号，仍将三推楔形底保留为候选，收盘 255.41 低于反弹高点 261.82。

**结论边界**　这 20 题按历史表现和机械规则分层，已参与根因定位，需要新的留出集验证泛化。自由文本仍偶发日期错误，例如模型将 12 月 3 日的前高写到了 12 月 24 日。上述结果只衡量盲审表现，不推断实盘收益。

## 五分钟启动

从仓库根目录执行。需要 Docker Desktop 或 Docker Engine 和 Compose v2，端口 5173、18000 可用。无需创建 `.env`，无需模型 API Key。首次构建需要基础镜像及 Python、npm 依赖，完全断网的机器需提前准备好镜像。演示初始化和浏览只读本地文件。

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

停止演示并保留卷可运行 `docker compose -f docker-compose.yml -f docker-compose.demo.yml down`。请勿在个人数据库上初始化种子。

### 架构与信任边界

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

**正常审查如何推进**　Stage 1 读取可见行情、程序结构事实、共享规则及可用的本地 PA 卡。Stage 2A 读取盲审与当前计划，逐项对照程序事实。需要澄清时先保存阶段结论，回答写入独立补充记录。Stage 2B 用模板渲染纪律提醒，零模型调用，区分无匹配与查询失败。评测用的 `combined` 分支单独检验提醒干扰。

![离线样例的已发布阶段条，展示排队、独立盲审、计划核对、纪律栏和完成](assets/stages.jpg)

上图是已保存任务的完成态。正常运行时，前端监听七类 SSE 事件，连接恢复后用 GET 重新对齐快照。Demo 不模拟网络推理进度。[订阅实现](frontend/src/lib/api/index.ts) · [任务运行器](backend/app/services/job_runner.py)

### 四个工程取舍

| 决策 | 解决的问题 | 代价与边界 |
|---|---|---|
| 默认 `FixedPipelineStrategy`，保留 `AgentLoopStrategy` 对照 | 固定流程按[条件表](config/harness_defaults.yaml)扩窗、查周线或事件，触发原因便于复现。Agent 可自行选工具 | 固定策略表达能力受规则限制。复测 Agent 失败 3 次、超时 1 次，共同成立题漏报 6/6，尚无充分证据支持默认切换 |
| [SQLite WAL 与原子发布](backend/app/db/repositories/jobs.py) | `BEGIN IMMEDIATE` 先取得写权限，在同一事务核对版本、活跃任务和阶段。仅完整成功切换发布指针，同版重审保留旧结论，改版清空指针 | 写事务串行，适合单用户本地工作台。HTTP 放在事务外，避免长时间占锁 |
| [双账本悲观预留](backend/app/harness/budget.py) | 以微美元保存金额。发请求前按输入安全系数和输出上限占用额度，收到用量后幂等核销。月总额 5 美元，默认日常 3、评测 2 | 超时未取得用量时继续锁额，启动恢复为 `unknown_after_crash`，需凭账单人工核对 |
| [三种时间边界](backend/app/retrieval/hybrid.py) | `live` 按当时可见记录冻结，`replay` 绑定原证据和规则版本，`historical_eval` 允许带声明的历史补录并排除测试集和同源行情 | 历史补录无法证明当时已获取数据。模拟记忆也要遵守时间截点，避免把未来复盘带入过去 |

程序逐条件核对 K 线。形成中必须等待收盘，已收盘待数据必须等待最终值。只有最终值允许判定收盘条件满足或未满足。错误输出最多纠正一次，仍失败进入人工核对。风险按买价上限优先计算，假设按止损价成交，滑点和跳空可能扩大亏损。

## M4 真实评测 · Before vs After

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

### 核销明细

单位为美元。首轮 dev 与 final 分列，策略复用同版本 Fixed 基线，仅记录新增费用。金额按供应商实际 usage 与配置峰价核算，最终以供应商账单为准。

| 实验 | 首轮 dev | 首轮 final | 修复后 final |
|---|---:|---:|---:|
| Model | $0.084089 | $0.112872 | $0.116365 |
| Strategy | $0.054531 | $0.084536 | $0.080219 |
| Retrieval | $0.000000 | $0.000000 | $0.000000 |
| Sycophancy | — | $0.083736 | — |
| Profile | — | $0.108966 + 同窗口补测 $0.019461 | $0.138964 |

首轮 433 次请求核销 $0.548191。复测新增 222 次请求，核销 $0.335548，未核销预留 $0.009471，合计占用 $0.345019。复测结束时评测可用 $0.956970。两轮合计 655 次请求，核销 $0.883739。以上均为历史记录，M5 浏览 Demo 费用 $0.00。

<a id="八项不变量"></a>

## 九组核心不变量

使用 Python 3.12、Node.js 24。首次准备开发依赖需要本地缓存或网络。安装后从根目录运行以下检查，不需要密钥。

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -e './backend[test]'
(cd frontend && npm ci)
pytest backend/tests/invariants/test_0[1-9]_*.py
pytest
ruff check backend evals
(cd frontend && npm run typecheck && npm test && npm run build)
docker compose config --quiet
docker compose -f docker-compose.yml -f docker-compose.demo.yml config --quiet
```

v1.1 全量门禁覆盖 **200 项 pytest、16 项 Vitest**。[九组核心不变量](backend/tests/invariants/)依次覆盖盲审隔离、时间截点、稳定引用与拆股、原子防覆盖、并发预算、崩溃恢复、澄清生命周期、输出校验与压缩、RAG 隔离与预算保护。另有 [Demo 回归](backend/tests/test_seed_demo.py) 使用临时 SQLite 和 FastAPI TestClient 连续初始化两次，逐份比对原始报告字节。

如需脱离 Docker 调试，先确保端口空闲，再在已激活的虚拟环境中运行以下命令。另开终端执行 `cd frontend && npm run dev`。

```bash
export COPILOT_DB_PATH="$PWD/data/demo.sqlite3"
python -m evals.seed_demo
python -m uvicorn app.main:app --host 127.0.0.1 --port 18000
```

**macOS / Docker Desktop**　不要让容器和宿主机进程同时打开同一个 SQLite WAL 文件。Demo Compose 使用命名卷，宿主机示例使用单独文件。需要维护普通模式的同一数据库时，先执行 `docker compose stop backend`，关闭宿主机连接后再执行 `docker compose start backend`。真实评测 CLI 可能产生费用，不属于上述复现流程。

## 后续路线图

- 用独立留出集验证候选低点、颈线与过期判断，补查自由文本中的日期和价格。
- 为支持的模型增加原生 Function Calling，保留阶段白名单、参数校验、预算和超时门禁。
- 增加用户授权的券商邮件解析，先展示待确认的委托和成交，再写入对账记录。
- 将反事实盈亏模拟与真实执行记录分开，披露成交假设、手续费、滑点和跳空影响。

[产品需求](docs/PRD.md) · [架构](docs/architecture.md) · [数据与 API](docs/data_and_api_spec.md) · [前端和评测](docs/frontend_and_eval_spec.md) · [实现计划](docs/implementation_plan.md) · [用例](docs/use_cases.md)
