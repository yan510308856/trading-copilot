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

- **三阶段隔离**　盲审只读行情、程序事实与通用知识。计划核对逐条复算条件，澄清单独记录。纪律栏用模板展示提醒和出处，区分无匹配与查询失败。
- **统一策略**　[Harness](backend/app/harness/strategies.py) 支持固定流程 `fixed`、模型选工具 `agent` 和原生函数调用 `native_agent`，共用阶段白名单、参数校验、轮次与预算上限、工具审计和最终校验。
- **预算与发布**　日常与评测分账，调用前悲观预留，收到用量后幂等核销。发布前原子核对版本、活跃任务和状态，防止迟到结果覆盖新结论。
- **过载保护**　每个进程用 `asyncio.Semaphore` 限制行情准备与审查执行。默认并发 4，另有 16 个等待名额，满载返回 HTTP 429。
- **链路追踪**　响应头 `X-Trace-ID`、SSE 事件与[脱敏日志](backend/app/telemetry.py)通过 `trace_id` 关联，可逐阶段查看耗时、Token、缓存命中与费用。

<details>
<summary>展开查看四个工程取舍与信任边界</summary>

| 决策 | 选择依据与边界 |
|---|---|
| 默认固定流程 | 按[条件表](config/harness_defaults.yaml)扩窗、查周线或事件，便于回放触发原因。需要动态选择工具时可切换 Agent 策略。 |
| [SQLite WAL 与原子发布](backend/app/db/repositories/jobs.py) | `BEGIN IMMEDIATE` 串行核对与发布，HTTP 在事务外执行。同版重审保留上次完整结论，改版清空发布指针。 |
| [双账本悲观预留](backend/app/harness/budget.py) | 按微美元记账，月额度 5 美元，默认日常 3、评测 2。用量未知时保留预留，崩溃恢复后凭账单核对。 |
| [三种时间边界](backend/app/retrieval/hybrid.py) | `live` 冻结当时可见记录，`replay` 绑定原证据与规则版本，`historical_eval` 标记补录行情并排除测试集和同源片段。 |

仅最终日线可判定收盘条件。输出校验失败最多纠错一次，仍未通过则转人工核对。风险优先按买价上限和止损价估算，滑点和跳空可能扩大亏损。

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

<a name="pa-v11"></a>

### 核心验证指标

| 验证项 | 实测结果 |
|---|---|
| 防迎合输入隔离 | 同题正反观点配对实验中，从直接读取观点改为三阶段盲审后，展示结论差异率由 **35.3%（6/17）降至 0%（0/18）**。 |
| 确定性条件与引用核对 | M4 固定流程复测中，可评分入场条件核对 **100%** 正确（DeepSeek 18/18、GPT 19/19）。K 线引用准确率 **99.6%–100%**（DeepSeek 549/551、GPT 289/289）。 |
| 上下文压缩与容量控制 | 用短别名压缩引用并保留拐点。同样本离线重放中，更新 Token 估算后，输入超限率从 **32.7%（49/150）降至 0%（0/150）**。 |
| 确定性结构事实与校验 | 在 Hybrid 检索上加入 [Python 结构事实](backend/app/domain/structures.py) 后，20 题最终校验通过 **19/20（95%）**，可复算颈线正确 **8/8（100%）**，时序与其他引用错误均为 **0**。首答阴性误报从 **4/5 降至 0/5**。 |
| 本地 Hybrid RAG 与历史检索 | 在 125 张 PA 卡与 40 道留出题上，Recall@5 从 BM25 的 **57.1%** 提至全量 Hybrid RRF 的 **64.2%**。两路各取前 20 条复测时，本地 ONNX 常驻 CPU 检索 P95 约 **12.6 ms**，检索费 **$0**。合成记忆库历史案例 Top-3 相关率从 **76.2%（48/63）提至 100%（63/63）**。 |
| 成本安全与工程质量 | M4 复测已核销请求中，**220/220（100%）** 的输入未超过悲观预留的 Token 上界。**271 项后端 + 16 项前端测试**，后端行覆盖率 **96.3%**、分支覆盖率 **88.9%**，涵盖 [10 组核心不变量](#十组核心不变量)。[GitHub Actions CI](.github/workflows/ci.yml) 执行全量测试与构建检查。 |

[评测索引](evals/reports/index.md) · [M4 复测对照](evals/reports/retest.md) · [结构事实复测](evals/reports/rag_structure_eval.md) · [检索消融](evals/reports/rag_retrieval_eval.md)

本项目面向个人美股日线复盘与工程研究，无券商下单接口，不构成投资建议或收益承诺。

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
