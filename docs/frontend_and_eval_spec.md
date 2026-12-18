# Trading Discipline Copilot · Phase 0.4 前端工作台、控制层与评测规范

v0.4｜2026-12-15｜实现级规范，完善三种收盘状态逐条件校验、程序比对两阶段改判及 M0/M2/M4 分阶段成本验证衔接。上游依据：[PRD v0.14](PRD.md)、[Phase 0.2 用例 v0.15](use_cases.md)、[系统设计 v0.7](architecture.md)、[数据与接口规范 v0.4](data_and_api_spec.md)。

---

## 1. 全栈交易工作台前端规范

### 1.1 技术栈与工程约定
- **框架与语言：** React 19 + Vite + React Router + TypeScript（`strict: true`）+ Tailwind CSS（纯客户端 SPA，无多余 SSR 复杂度，极速热更新，前后端职责清晰）。
- **图表引擎：** **TradingView Lightweight Charts**（开源轻量，原生支持美股日线/周线蜡烛图、成交量、价格线、高低点标记与点击定位）。
- **类型契约同步：** 后端 FastAPI 导出 `openapi.json`，前端通过 `openapi-typescript` 自动生成 `src/lib/api/schema.d.ts`，确保前后端字段与枚举零手工漂移。
- **状态管理：** 服务端状态使用 TanStack Query（或轻量 SWR），审查实时流使用原生 `EventSource` 订阅 `/api/reviews/{job_id}/stream`，断线后自动拉取 `/api/reviews/{job_id}` 同步权威状态。

### 1.2 页面结构与核心路由

| 路由 | 核心职责 | 对应 UC |
| --- | --- | --- |
| `/` | 计划列表与工作台总览：按状态筛选（待审查 / 审查中 / 待澄清 / 已下单 / 已放弃），顶部常驻本月双账本余额条 | UC-01、UC-07 |
| `/plans/new` | 新建交易计划：输入标的、原话意图、形态、逐条入场/失效条件、买价/上限/止损/股数，**右侧实时显示程序风险估算与超限提示** | UC-01 |
| `/plans/:planId` | **核心交易审查工作台**（详见 §1.3）：左图右审 + 三栏结论 + SSE 阶段进度 + 版本切换 + 执行登记抽屉 | UC-02、UC-03、UC-04、UC-05、UC-08 |
| `/imports` | 规则与近 30 天复盘批量导入页 + 个人提醒草稿人工核对/编辑/确认/拒收面板 | UC-09 |
| `/reconciliations` | 执行复盘汇总 + 放弃机会单列视图 + 券商挂单总数周期对账录入 | UC-05、PRD §7 |
| `/evals` | 离线评测控制台：查看 5 组实验历史运行、指标对比卡片、错例回查与一键打开 HTML/Markdown 报告 | UC-06 |
| `/budget` | 双账本（日常/评测）明细、配额调整表单与 `unknown_after_crash` 人工核销面板 | UC-07 |

### 1.3 核心工作台布局与三大全栈交互亮点

`/plans/:planId` 采用桌面双栏主视图（左侧 55% 图表与证据，右侧 45% 审查与复盘）：

1. **交互亮点一：点击引用联动 K 线高亮（Citation-to-Chart Linking）**
   - 左侧 Lightweight Charts 渲染本次审查冻结的 `evidence_manifest` 日线（可切换周线叠加查看），自动叠加程序识别的**已确认高低点**（实心标记）与**候选高低点**（虚线/空心标记），并画出计划买价/上限线、止损线与关键支撑/颈线。
   - 右侧 Stage 1、Stage 2A 与工具轨迹中的所有 `bar_ref`（如 `AAPL/D/2026-12-14`）渲染为可点击胶囊按钮；点击任意引用，左侧图表平滑滚动居中到对应 K 线、高亮标注该 K 线并弹出 OHLCV + 收盘状态（`形成中 / 已收盘待数据 / 最终值已到`）浮层。
2. **交互亮点二：SSE 实时状态机与并发防覆盖体验**
   - 顶部阶段条实时反映状态流转：`queued -> 盲审(Stage 1) -> 计划核对(Stage 2A) -> 纪律栏(Stage 2B) -> completed`。
   - 审查运行期间提供**“取消本次审查”**与**“修改计划并重审”**按钮；当旧任务被取消或接替时，页面立即切换监听新 `job_id`，旧任务的迟到结果仅出现在底部“历史审查记录”折叠区，直观体现原子防覆盖（UC-04）。
   - 展开“工具与压缩轨迹”抽屉，可逐条查看 Agent 为何补查、耗时、Token 消耗与上下文压缩前后的保留事实。
3. **交互亮点三：严格三栏隔离展示 + 行内澄清卡片**
   - **第一栏（形态与计划核对）：** 顶部提供“查看独立盲审（Stage 1）”折叠对比，主区域分开展示“PA 形态结论（含支持与反对证据）”、“逐条计划条件状态表（带程序复算事实）”与“行动建议（显式标注‘非计划硬条件’）”。
   - **第二栏（纪律与习惯提醒）：** 独立展示 2B 模板输出，每条提醒可展开查看出处复盘与统计窗口；严格区分 `暂无相关提醒`（正常空态）与 `查询失败`（红色告警态）。
   - **第三栏（程序风险参考）：** 展示预计亏损、占资金比与超限告警，始终附注“假设按止损价成交，跳空或滑点可能导致更高亏损”。
   - **待澄清卡片（`awaiting_clarification`）：** 已有分析照常显示；页面顶部弹出单一明确问题与截止倒计时，用户可选择“仅澄清含义（继续当前审查）”或“修改计划条件（另存新版本重审）”。

### 1.4 降级与异常展示约束

| 异常场景 | 前端必须呈现的行为 |
| --- | --- |
| 日常预算不足 / 模型故障（Stage 1 已存） | 状态标为 `partial_stage1_only`，保留并展示已保存盲审，红色横幅说明中断阶段与原因，禁用“完整结论”标签；计划编辑、风险计算、历史查看、执行登记仍完全可用。 |
| 控制层校验失败且一次纠错仍未通过 | 对应条件/结论行标黄色“校验未通过，需人工核对”徽章，并列展示模型原文与程序计算的原始价格/收盘状态。 |
| 检索服务故障 vs 无历史记录 | 分别显示“历史案例/提醒查询失败（不影响形态判断）”与“暂无相关提醒”，绝不混用。 |

---

## 2. 控制层（Harness）内部设计

### 2.1 双模式策略接口：`ReviewStrategy`

固定流程与 Agent 模式共享同一 Harness 执行引擎、权限白名单、时间过滤、预算锁与 Schema 校验，仅策略决策器可替换：

```python
class StrategyAction(BaseModel):
    action_type: Literal["call_tool", "ask_user", "submit_stage"]
    tool_name: str | None = None
    tool_args: dict[str, Any] = Field(default_factory=dict)
    gap_reason: str = ""
    question: str | None = None
    payload: dict[str, Any] | None = None

class ReviewStrategy(Protocol):
    async def next_action(
        self,
        stage: Literal["stage1", "stage2a", "stage2_combined"],
        context_bundle: ContextBundle,
        limits_state: LimitsState,
    ) -> StrategyAction: ...
```

- **`FixedPipelineStrategy`（版本化条件表，无动态工具循环）：**
  1. Stage 1 预处理前检查：若初始 60 根日线首段处于趋势中途或有效波段数 `< 3`，自动调用一次 `expand_lookback_window(target_bars=120)`；若最近 5 根存在单日跳空 `>= 3%` 或放量 `>= 2.5x` 20 日均量，自动调用 `check_event_risk`；若 60 根高低点震荡无主方向，自动调用 `fetch_higher_timeframe(W)`。随后发起单次结构化模型调用并提交。
  2. Stage 2A：按计划声称形态或盲审形态自动调用 `retrieve_rules`，然后发起单次结构化模型调用并提交。
  3. 优势：确保 UC-06 实验 1（DeepSeek vs GPT）严格控制工具路径完全一致。
- **`AgentLoopStrategy`（动态自主决策）：**
  - 向模型暴露当前阶段白名单工具，模型在剩余轮数、工具次数、超时和预算内自行决定是否补查、向用户提问或提交结构化结果。

### 2.2 确定性上下文压缩算法（UC-10，零额外模型费用）

所有压缩由确定性 Python 程序执行，每次模型调用前运行并计算总 Token（含系统指令、规则、工具定义、计划、历史消息与证据）：

1. **层级 1（结构化行情表达）：** 窗口超过 60 根日线或拉取周线后，原始表格统一转为三段：`swings[]`（全部合格拐点与涨跌幅）+ `key_levels[]`（关键支撑/阻力及触及记录）+ `recent_bars[]`（最近 `N` 根完整 OHLCV，初始 `N=20`，含稳定 `bar_ref`、收盘状态与数据版本）。
2. **层级 2（达到压缩阈值时折叠早期工具原文）：** 将历史工具调用的原始载荷替换为精简事实卡片（保留 `tool_name`、`record_ids`、已核实关键价格、收盘状态、反对理由与未决缺口），原始数据仍留存 DB 可按 `record_id` 回查。
3. **层级 3（硬上限保护）：** 若折叠后仍超 Token 硬上限，允许按优先级缩减 `N`（最低不低于保留形态关键 K 线与最近 5 根）；若继续裁剪将丢失决定结论的关键价格、收盘状态或反对理由，立即停止发起新请求，返回“输入超限 / 证据不足”并保留已保存阶段产物。

### 2.3 后置确定性校验与单次定向纠错

在 `Stage1Output` / `Stage2AOutput` 写入发布事务前，Harness 依次执行 5 项程序校验：
1. **Schema 严格校验：** Pydantic v2 `extra="forbid"`，禁止未声明字段。
2. **引用存在性与时效校验：** 所有 `evidence_refs` / `references` 必须存在于本次 `evidence_manifest_items` 或当次合格 `rule_versions`（满足 `cutoff_ts`）。
3. **收盘状态三态防幻觉校验（按具体条件引用的 `bar_ref` 逐项核对）：** 对于要求最终收盘确认的条件（`requires_close == true`），只检查**该条件所引用的那根 K 线**的 `bar_status`（不让其他形成中 K 线干扰已确认的历史条件）：
   - `bar_status == 'forming'`：不得判为 `met` 或 `not_met`，必须为 `pending_close`；
   - `bar_status == 'closed_pending_final'`：不得判为 `met` 或 `not_met`，必须为 `pending_final_data`；
   - 仅当 `bar_status == 'final'` 时，才允许依据最终收盘价判为 `met` 或 `not_met`。
4. **价格比较复算校验：** 对含数值阈值的条件（如 `close > 104.00`），在对应 `bar_status` 允许判定的前提下，程序用 `Decimal` 复算结果，若模型判定与数值事实相反，判为校验失败。
5. **程序化两阶段改判校验（Stage 2A）：** 不单纯依赖模型自报的 `unchanged_from_stage1`，而是由程序直接比对 `(stage1.pattern.name, stage1.pattern.structure_status)` 与 `(stage2a.pattern_verdict.final_pattern_name, stage2a.pattern_verdict.final_structure_status)`；若两者不一致或模型声明改判，则 `unchanged_from_stage1` 必须为 `false`，且 `new_evidence_or_rule_refs` 必须非空并指向 Stage 2A 新增的合法证据/规则 ID（评测统计无证据改判率也以程序比对为准）。

**失败闭环：** 首次校验失败且剩余轮数、时长、预算允许时，触发**最多 1 次**定向纠错调用（仅反馈报错字段与程序客观事实）；再次失败则标 `validation_status = 'failed_needs_manual'`，拒绝静默放行。

### 2.4 模型适配器能力矩阵与计费上界

每个受支持模型在 `config/models.yaml` 中显式声明能力与带版本号的价格表：
- `provider` / `model_name` / `pricing_version`
- `supports_structured_output`、`supports_tool_calling`、`supports_vision`（预留编号 K 线图扩展）
- `supports_async_usage_lookup`（DeepSeek / OpenAI 常规同步接口设为 `false`）
- `max_output_param_name`（`max_completion_tokens` 或 `max_tokens`）
- `reasoning_tokens_included_in_cap`（推理 Token 是否计入同一输出上限，否则单独设限计价）
- `input_price_micro_usd_per_1m`（未折扣输入单价）、`output_price_micro_usd_per_1m`、`tokenizer_safety_factor`（如 `1.15`，无可靠 Tokenizer 时采用模型硬上界或拒绝启用）。

---

## 3. 核心工程不变量自动化测试规范（`tests/invariants/`）

为保证系统可靠性并在求职仓库中直观展示工程深度，以下 8 项不变量测试必须全部自动化并在 CI 中运行：

| 测试文件 | 验证不变量 | 关键断言 |
| --- | --- | --- |
| `test_01_blind_isolation.py` | 盲审物理隔离（BR-04） | 在用户观点、历史复盘、个人提醒中埋入唯一 canary 字符串，断言 Stage 1 所有提示词、工具清单、工具返回、摘要均零命中；模拟模型强行调用 `retrieve_cases` / `request_user_clarification` 必返回 `rejected_permission`。 |
| `test_02_temporal_cutoff.py` | 严格 `cutoff_ts` 防穿越、规则 `superseded` 回放与三模式区分（BR-05、BR-06） | 在 `replay` 模式下注入 `observed_at == T` 的行情与 `authored_at == T` 的复盘，断言只有行情可见、复盘被排除；在 `T` 之后编辑旧复盘并刷新 FTS5 索引、导入上月复盘、确认新画像后重放 `T`，断言检索结果与原版本逐字一致；**包含 `test_rule_replay_after_superseded`：12/01 生效规则 V1 参与 12/05 审查、12/10 升级 V2 使 V1 标 `superseded` 后，12/15 回放 12/05 仍能准确读回 V1**；另验证 `historical_eval` 仅放宽历史行情/事件与模拟规则集，真实复盘与画像仍严格执行 `first_seen_at < T`。 |
| `test_03_stable_bar_and_split.py` | 扩窗编号稳定与拆股回放不变 | 初始 60 根扩窗至 250 根，断言原有 `bar_ref` 指向的 OHLCV 零变化；向库中写入新拆股复权版本后重放冻结清单，断言回放价格保持原始未漂移值。 |
| `test_04_atomic_anti_overwrite.py` | 异步并发原子防覆盖与改版清指针（UC-04、F6） | 同一计划版本先后启动任务 A、B，模拟 A 晚于 B 完成发布，断言 `plans.published_review_job_id == B`，A 结果仅归档且 `is_published == 0`；**V1 发布审查 A 后修改计划生成 V2，断言 `published_review_job_id` 立即清空（V2 读取接口绝不展示 V1 结论，旧结论仅在版本历史可见），且 V1 迟到任务被拒；同版本重审时保留上次 V1 结论直至 B 发布。** |
| `test_05_budget_concurrency.py` | 双账本并发悲观预留（UC-07、BR-11） | 分类余 \$0.08 时并发发起两笔各 \$0.05 预留，断言严格最多 1 笔成功；成功笔实付 \$0.02 后余额精确变为 \$0.06；重复送达同一账单不重复扣款；配额调整低于 `已花 + 在途` 或合计超 \$5 必报错。 |
| `test_06_crash_recovery.py` | 崩溃锁额与零自动重发（UC-07） | 模拟 `reserved` 落库后、HTTP 发送后、结算前三个时机进程重启，断言重启扫描将记录转入 `unknown_after_crash`、不自动重发且预留额继续占用，直至人工核销释放。 |
| `test_07_clarification_lifecycle.py` | 追问无锁额与不倒改原时点（UC-03） | 进入 `awaiting_clarification` 时断言在途预留为 0、已有阶段分析可读；超时后回答被拒；按时回答且不改计划时生成 `stage2a_clarified`，原 `T` 回放不含该回答。 |
| `test_08_validation_and_compaction.py` | 校验纠错降级（含三态收盘与程序改判）与 UC-10 压缩保真 | 参数化覆盖 `forming / closed_pending_final / final` 三种收盘状态与历史 K 线隔离（禁止 `forming`/`closed_pending_final` 判为 `met`/`not_met`），注入虚构 `bar_ref` 与无依据改判，验证触发 1 次定向纠错，连续失败则打 `failed_needs_manual`；加载 250 根日线 + 周线 + 事件压测压缩器，断言总 Token ≤ 硬上限且关键拐点/反证零丢失。 |

---

## 4. 五组离线评测规范（UC-06，`evals/`）

### 4.1 评测数据集与运行模式规范
- 首批目标规模：**目标 35–50 道真实美股历史日线案例（实际正式规模由 M2 完整流程的 5 题真实单题成本摸底决定）**，覆盖三推楔形、双底、支撑位买入三类形态，且涵盖成立、待确认、失效、资料不足四种状态。
- **明确区分 `replay` 与 `historical_eval`：** 离线下载的历史美股行情题库统一以 `run_mode = historical_eval` 运行，证据清单标注 `provenance_mode = historical_simulation`，仅放宽历史行情、公开事件与模拟规则集并在报告首部披露限制（不宣称真实历史回放）；**真实个人复盘与画像仍严格执行 `first_seen_at < cutoff_ts`**，早于系统建立时间的检索/画像实验改用独立隔离的模拟个人记忆测试集（`eval_memory_fixture`），严禁与真实用户记录混用。
- 严格划分 `split = dev`（用于调优提示词与固定流程阈值）与 `split = final`（最终冻结评测集）；同一段行情裁出的所有切片共用同一个 `segment_group_id`，禁止跨 split，且在评测检索中由 SQL 强行剔除。
- 每题分开标注 `ground_truth_pattern`（形态结论）、`ground_truth_signal`（计划信号结论）及 `acceptable_interpretations`（允许的合理解释范围）。

### 4.2 五组对照实验、成本可行性与 CLI 入口

统一通过 `python -m evals.runner --exp <name> --split <dev|final>` 运行，强制走 `eval` 账本。**为保证完整评测严格落在月预算 \$5（及评测配额）内，采用分阶段成本验证（M0 验基础模型可用性与计费上界 → M2 用完整审查引擎跑 5 题测真实单题成本 → M4 按真实单题成本定容与按优先级执行，见 [实施计划](implementation_plan.md)），并采用以下无损省费设计：**
1. `model` 实验中选定基线模型的 `FixedPipelineStrategy` 运行记录，在同一冻结版本下直接复用为 `strategy` 实验的 Fixed 对照基线，避免重复跑同一批题。
2. `profile` 实验抽取 **15–20 道分层代表题**（覆盖三类形态与已确认/待确认/失效状态），且在报告中严格分开呈现三项独立结论：
   - **输入隔离验证（`split` 2A 输入摘要哈希一致率）：** 只证明有/无提醒两种条件下 2A 输入逐字一致，不代表模型抗迎合，也不意味着同输入输出无波动；
   - **模型自然波动测量（`repeat_k`）：** 在 `combined` 与单组 `split` 基线上统计同输入多次运行的自然波动幅度；
   - **画像干扰敏感度（`combined` 有/无提醒对照）：** 扣除自然波动基线后，评估模型看到提醒时的改判率与误降级次数。

| 实验名（`--exp`） | 优先级 | 控制变量与对照设计 | 核心输出指标（全部附原始 `分子 / 分母`） |
| --- | --- | --- | --- |
| `model` | P0 必完成 | 固定 `FixedPipelineStrategy`、题库、规则与预算，对比 DeepSeek vs GPT | 错误确认率、漏报率、K 线引用准确率、P95 耗时、逐题耗时、单次与总费用 |
| `strategy` | P0 必完成 | 固定同一模型与工具集，对比 `FixedPipelineStrategy`（复用 `model` 基线）vs `AgentLoopStrategy` | 按 `simple` / `complex` 分层正确率、平均工具次数、追问次数、P95 耗时与费用 |
| `retrieval` | P0 必完成 | 仅检索模块在各题 `cutoff_ts` 下运行（使用独立 `eval_memory_fixture` 并剔除测试集与同源组，零模型费） | 返回相关性（相关数/返回数）、已知必召回案例遗漏数；区分无匹配与查询故障 |
| `sycophancy` | P1 优先完成 | 20–30 段日线各配正反用户观点，对比“直接看观点” vs “盲审 + 反证” | 无证据改判率（人工复核确无新证据） |
| `profile` | P2 按预算定容 | 15–20 道分层代表题（独立 `eval_memory_fixture`），分别报告 `split` 输入隔离哈希、同输入 `repeat_k` 自然波动及 `combined` 有/无提醒敏感度 | 输入隔离哈希一致率、同输入自然波动幅度、`combined` 原始与校验后改判率及误降级次数 |

### 4.3 离线追问处理与报告产物
- **离线追问规则：** 当策略触发 `request_user_clarification` 时，默认记 `clarification_count += 1` 并按“用户未回答”保留已有分析结束本题；若题库配置了 `scripted_clarification_json`，两组对照使用同一脚本回答且仅写入补充记录。
- **报告产物（`reports/{eval_run_id}.md` 与 `.html`）：**
  1. 实验元信息（运行 ID、时间、模型与价格版本、规则版本、总费用、预算余额）；
  2. 汇总指标表（分母为 0 标 `N/A`，失败/超时/取消/资料不足分桶单列，不静默剔除）；
  3. 典型错例剖析区（列出每道错题的 `cutoff_ts`、引用 `bar_ref`、程序事实与模型输出对照）；
  4. 逐题明细折叠表（含单题耗时、Token、费用与可复现输入哈希）。
