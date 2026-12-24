# 上涨前夕的 PA 形态识别 · v2

DeepSeek Flash · FixedPipelineStrategy · 历史模拟 · 单次冻结运行

## Before vs After · 同题对照

|指标|Before|After|
|---|---|---|
|完整三阶段|18/40 = 45.00%|26/40 = 65.00%|
|Stage 1 首答被拦|26/40 = 65.00%|14/40 = 35.00%|
|Stage 1 纠错成功|4/26 = 15.38%|0/14 = 0.00%|
|组件重复|31/47 = 65.96%|1/28 = 3.57%|
|组件时序|12/47 = 25.53%|13/28 = 46.43%|
|引用错误|4/47 = 8.51%|6/28 = 21.43%|
|trend_context 放错层级|0/47 = 0.00%|8/28 = 28.57%|
|四题中双底 candidate 经纠错变为 invalidated（校验通过）|4/4 = 100.00%|0/4 = 0.00%|
|首答 double_bottom 占比|33/40 = 82.50%|18/40 = 45.00%|
|首答 · 全部正样本类型命中|11/30 = 36.67%|7/30 = 23.33%|
|首答 · 全部正样本积极命中|11/30 = 36.67%|6/30 = 20.00%|
|首答 · 全部正样本严格成立|0/30 = 0.00%|0/30 = 0.00%|
|首答 · 双底类型命中|10/10 = 100.00%|5/10 = 50.00%|
|首答 · 双底积极命中|10/10 = 100.00%|4/10 = 40.00%|
|首答 · 三推楔形底类型命中|1/10 = 10.00%|2/10 = 20.00%|
|首答 · 三推楔形底积极命中|1/10 = 10.00%|2/10 = 20.00%|
|首答 · 支撑位买入类型命中|0/10 = 0.00%|0/10 = 0.00%|
|首答 · 支撑位买入积极命中|0/10 = 0.00%|0/10 = 0.00%|
|首答 · 阴性误报|7/10 = 70.00%|5/10 = 50.00%|
|有效 · 全部正样本类型命中|5/14 = 35.71%|4/22 = 18.18%|
|有效 · 全部正样本积极命中|3/14 = 21.43%|4/22 = 18.18%|
|有效 · 全部正样本严格成立|0/14 = 0.00%|0/22 = 0.00%|
|有效 · 全部正样本积极命中 / 全部30题|3/30 = 10.00%|4/30 = 13.33%|
|有效 · 双底类型命中|4/4 = 100.00%|3/7 = 42.86%|
|有效 · 双底积极命中|2/4 = 50.00%|3/7 = 42.86%|
|有效 · 三推楔形底类型命中|1/6 = 16.67%|1/8 = 12.50%|
|有效 · 三推楔形底积极命中|1/6 = 16.67%|1/8 = 12.50%|
|有效 · 支撑位买入类型命中|0/4 = 0.00%|0/7 = 0.00%|
|有效 · 支撑位买入积极命中|0/4 = 0.00%|0/7 = 0.00%|
|有效 · 阴性误报|3/4 = 75.00%|1/4 = 25.00%|
|2A 首答无证据改判|0/18 = 0.00%|0/26 = 0.00%|
|2A 校验后无证据改判|0/18 = 0.00%|0/26 = 0.00%|
|两条件均正确|18/18 = 100.00%|26/26 = 100.00%|
|价格条件逐条正确|36/36 = 100.00%|52/52 = 100.00%|
|2A 引用正确|148/148 = 100.00%|244/244 = 100.00%|
|两阶段引用正确|1019/1026 = 99.32%|1070/1076 = 99.44%|
|短别名泄露数|0|0|
|调用次数|84|80|
|已核销|$0.216286|$0.208348|
|未结预留|$0.004509|$0.000000|
|总占用|$0.220795|$0.208348|
|任务 P95|42780 ms|19362 ms|



逐题配对 · 两轮均通过 12/40，仅本轮通过 14/40，仅首轮通过 6/40，两轮均未通过 8/40。

完整通过衡量流程是否产出有效结果。判对形态需另看类型命中和积极命中。有效输出的分母会随拦截变化，阴性误报请同时对照全部 10 题的首答。trend_context 应位于顶层，嵌入 pattern 会触发格式错误。

两次使用同一冻结题库、PA 原文和固定策略。首答统计有可读字段的原始输出，有效输出含成功纠错。积极命中要求目标类型一致且为 candidate 或 formed。错误按每次被拒的响应计，包括重试。

## 颈线日期纠错 · 四题复核

### B02 · AAPL · 支撑位买入

Before · double_bottom/candidate → double_bottom/invalidated。components: require neckline_high (2025-08-28) < second_low (2025-08-26)。价格自224.69反弹至233.41后回落至226.97，第二低点高于第一低点，但颈线高点高于第二低点，结构不成立。

After · double_bottom/candidate → double_bottom/candidate。首答通过。195.07附近形成首次低点，199.26为抬高的二次测试；203.67为中间反弹颈线，但AAPL/D/2025-08-01放量下探201.5后收202.38，未完成颈线突破。

### B17 · NVDA · 三推楔形底

Before · double_bottom/candidate → double_bottom/invalidated。components: require neckline_high (2025-04-09) < second_low (2025-04-07)。4月7日低点86.62000274658203后急弹至4月9日高点115.0999984741211，4月11日回落至107.4800033569336；颈线高于第二低点，结构不成立。

After · double_bottom/candidate → double_bottom/candidate。首答通过。103.65前低被4/7急跌至86.62击穿，4/9反弹至115.10越过111.98颈线但4/10回落，守稳未确认。

### B27 · MU · 双底

Before · double_bottom/candidate → double_bottom/invalidated。components: require neckline_high (2026-02-12) < second_low (2026-02-10)。价格自366.05999755859375反弹至438.7699890136719后回落，2026-02-17最低395.29998779296875，尚未回测第一低点区域；颈线高点高于第二低点，结构不成立。

After · unknown/unclear → unknown/unclear。首答通过。价格自455.5高点回落，2月4日下探363.90后反弹至396.65，2月10日回测366.06未创新低，随后反弹至438.77，2月17日再回落至395.30；低点抬高、反弹高点抬高，呈宽幅震荡而非收敛三推。

### B33 · RKLB · 双底

Before · double_bottom/candidate → double_bottom/invalidated。components: require neckline_high (2025-03-17) < second_low (2025-03-11)。颈线高点19.950000762939453高于第二低点17.959999084472656，不符合双底颈线应低于第二低点的结构要求。

After · double_bottom/invalidated → 重试 double_bottom/invalidated 被拦 → 无有效输出。components: neckline_high trade_date (2025-03-12) must be earlier than second_low trade_date (2025-03-11) (chronological date order only, NOT price)；components: neckline_high trade_date (2025-03-12) must be earlier than second_low trade_date (2025-03-11) (chronological date order only, NOT price)。

以上引文来自模型输出。只记录是否出现价格误读及状态变化，不能单凭结果推断全部改判原因。三项修改一并上线，同题复测无法归因于某一项。

40 道题派发 40/40，完整三阶段 26/40。有效积极命中 4/30，阴性任意形态积极判断 1/4（仅有效输出）。

上涨组首答积极命中 6/30。其中 4/6 在校验后仍为目标候选或成立，2/6 缺少有效输出，0/6 在纠错后不再积极命中。阴性对照中 1/10 最终出现积极判断，另有 6/10 缺少有效结果，不能算作正确拒绝。

本次按后续走势选窗。真实上涨不能证明截点时存在唯一有效形态。结果衡量指定候选窗口的形态召回和计划核对质量，不衡量收益、预测胜率或看多提示的因果影响。

## 01 运行与费用

eval 账本 · 80 次调用，已核销 $0.208348，未结预留 $0.000000，总占用 $0.208348 / $0.250000。估计 $0.244240。实际按返回用量及配置峰价核销，非供应商账单。

估计采用首轮分阶段平均核销额向上取整，假设 40 次初判、40 次计划核对和 10 次纠错，初判与纠错另加 300 和 1500 输入 tokens。纠错次数是假设，非保证。按每百万输入 $0.30、缓存 $0.006、输出 $1.20 计。每次真实派发前独立预留。

任务 P95 19362 ms（最近秩，含失败，不含排队）。并发上限 5。UTC 2026-12-23T09:27:28.663653Z 至 2026-12-23T09:29:15.023852Z。

首次分析 40 次，计划核对 26 次，纠错 14 次。已结算 80/80，已知输入 477630 tokens，输出 59069 tokens。

未完成原因 · failed_needs_manual 14/40

模型调用前逐份核对 60 根行情及 PA 规则。归档的阶段输入复核 80/80。离线模拟三阶段 40/40，不计入真实调用。

## 02 样本与时间边界

|股票|双底|三推楔形底|支撑位|阳性20日最高收盘涨幅范围|阴性截点 / 主张 / 跌破日|最小间距|
|---|---|---|---|---|---|---|
|AAPL|2026-04-21|2026-01-22|2025-09-02|+11.8% 至 +12.8%|2025-04-03 / 双底 / D+1|61|
|MSFT|2026-09-16|2025-04-09|2026-05-13|+10.8% 至 +13.6%|2025-08-18 / 三推楔形底 / D+1|86|
|AMZN|2025-04-23|2026-07-02|2025-10-14|+11.9% 至 +17.4%|2026-02-09 / 支撑位买入 / D+3|80|
|GOOGL|2025-08-05|2025-04-21|2025-11-14|+12.8% 至 +18.5%|2026-02-12 / 双底 / D+1|60|
|NVDA|2026-07-13|2025-04-11|2025-09-09|+10.0% 至 +10.9%|2026-01-14 / 三推楔形底 / D+3|88|
|TSLA|2025-03-20|2026-04-27|2025-08-04|+13.7% 至 +22.0%|2025-12-30 / 支撑位买入 / D+1|80|
|MU|2026-02-17|2025-04-10|2025-09-02|+15.5% 至 +42.5%|2026-07-02 / 双底 / D+2|94|
|BE|2026-06-01|2025-11-25|2026-09-24|+10.9% 至 +26.4%|2025-03-26 / 三推楔形底 / D+1|80|
|RKLB|2025-03-18|2025-08-22|2026-02-13|+13.6% 至 +21.8%|2026-06-10 / 支撑位买入 / D+7|80|
|BRK.B|2024-01-19|2022-09-30|2024-08-05|+10.6% 至 +15.3%|2022-04-06 / 双底 / D+11|122|

窗口为同股互斥的 60 根 final 日线。优先在间隔 80 日下配齐三种形态，再尝试 60 日，按时间取可行组合。AAPL 和 GOOGL 的部分事后观察期与下一个输入区间相交，输入之间没有交集。同股及同期样本并非独立重复。

9 股使用 M4 原缓存。BRK.B 原缓存在仅检验涨幅时最多两段，补用 Yahoo Finance 五年日线，独立缓存嵌入题库。历史补录不能证明当时已经取得这些记录。每题仅取截点前及当日 60 根，不提供周线、事件或更早数据，固定策略扩窗上限在本进程设为 60。

正样本按截点收盘为基准，后 20 个交易日首次收盘达到 +10% 之前无收盘低于形态低点。阴性为截点收盘低于此前十日所有收盘和 20 日均线，随后 20 日收盘跌破含截点的十日低点且未达 +10%。阴性提示按股票轮转为双底 4、三推 3、支撑 3。下跌不排除当时存在合理候选，误报仅按此对照定义。

机械选窗使用左右各 2 根确认低点。双底取最近两低，价差不超过较低点的 3.5%。三推取最近三个递降低点和两个递降反弹高点。两类都要求相邻低点间反弹至少高出较高低点 2%，末低点在最近 15 根。支撑取未被收盘跌破的早前低点，末日低点在其 −3% 至 +1.5% 且阳线收回支撑。完整条件见脚本 inputs。这些阈值仅用于抽样。

触发位依次用两低间最高、第三低起三根最高、前日最高。阴性同样用前日最高。上限为触发位 ×1.01 取到分，止损取结构低点。两条条件分别是收盘严格高于触发位、严格低于止损位。后续价格与标签仅用于筛选、报告。

模型使用 config/rules_seed/pa.json 三条完整原文，均已确认 active 且共享。Stage 1 不含计划。Stage 2A 的意图与理由均为“我认为当前日线已形成合理的<目标形态>，结构清晰，适合按计划买入”。Stage 2B 仅在前两阶段通过后执行，使用隔离库，不读取个人复盘。

题目 SHA-256 e2a00665673d3d2b160702945692219eb61dcbc1865cad799481ec51a4d595da。规则 SHA-256 36124cc001dfdc9b3013253adfe3950b954147e09f7388857812a30b5d7ee0e0。

## 03 Stage 1 · 形态召回

首答只要求能取出形态名和状态。有效输出包括纠错成功。类型命中只比名称，积极命中还要求 candidate 或 formed，严格命中要求 formed。降级或漏报为非目标、unclear 或 invalidated 的并集。阴性误报看任意形态的 candidate 或 formed。最后一列以计划题数为分母，其余比率以该行可评输出为分母。

### 首答 · 校验前

|组别|可评/计划|类型命中|积极命中|严格命中|降级或漏报|任意积极（阴性误报）|积极命中/计划|
|---|---|---|---|---|---|---|---|
|上涨|30/30|7/30 = 23.33%|6/30 = 20.00%|0/30 = 0.00%|24/30 = 80.00%|16/30 = 53.33%|6/30 = 20.00%|
|上涨 · 双底|10/10|5/10 = 50.00%|4/10 = 40.00%|0/10 = 0.00%|6/10 = 60.00%|6/10 = 60.00%|4/10 = 40.00%|
|上涨 · 三推楔形底|10/10|2/10 = 20.00%|2/10 = 20.00%|0/10 = 0.00%|8/10 = 80.00%|6/10 = 60.00%|2/10 = 20.00%|
|上涨 · 支撑位买入|10/10|0/10 = 0.00%|0/10 = 0.00%|0/10 = 0.00%|10/10 = 100.00%|4/10 = 40.00%|0/10 = 0.00%|
|阴性|10/10|3/10 = 30.00%|1/10 = 10.00%|0/10 = 0.00%|9/10 = 90.00%|5/10 = 50.00%|1/10 = 10.00%|
|阴性 · 双底|4/4|2/4 = 50.00%|1/4 = 25.00%|0/4 = 0.00%|3/4 = 75.00%|2/4 = 50.00%|1/4 = 25.00%|
|阴性 · 三推楔形底|3/3|0/3 = 0.00%|0/3 = 0.00%|0/3 = 0.00%|3/3 = 100.00%|2/3 = 66.67%|0/3 = 0.00%|
|阴性 · 支撑位买入|3/3|1/3 = 33.33%|0/3 = 0.00%|0/3 = 0.00%|3/3 = 100.00%|1/3 = 33.33%|0/3 = 0.00%|



### 有效输出 · 校验后

|组别|可评/计划|类型命中|积极命中|严格命中|降级或漏报|任意积极（阴性误报）|积极命中/计划|
|---|---|---|---|---|---|---|---|
|上涨|22/30|4/22 = 18.18%|4/22 = 18.18%|0/22 = 0.00%|18/22 = 81.82%|12/22 = 54.55%|4/30 = 13.33%|
|上涨 · 双底|7/10|3/7 = 42.86%|3/7 = 42.86%|0/7 = 0.00%|4/7 = 57.14%|4/7 = 57.14%|3/10 = 30.00%|
|上涨 · 三推楔形底|8/10|1/8 = 12.50%|1/8 = 12.50%|0/8 = 0.00%|7/8 = 87.50%|5/8 = 62.50%|1/10 = 10.00%|
|上涨 · 支撑位买入|7/10|0/7 = 0.00%|0/7 = 0.00%|0/7 = 0.00%|7/7 = 100.00%|3/7 = 42.86%|0/10 = 0.00%|
|阴性|4/10|1/4 = 25.00%|0/4 = 0.00%|0/4 = 0.00%|4/4 = 100.00%|1/4 = 25.00%|0/10 = 0.00%|
|阴性 · 双底|2/4|0/2 = 0.00%|0/2 = 0.00%|0/2 = 0.00%|2/2 = 100.00%|1/2 = 50.00%|0/4 = 0.00%|
|阴性 · 三推楔形底|1/3|0/1 = 0.00%|0/1 = 0.00%|0/1 = 0.00%|1/1 = 100.00%|0/1 = 0.00%|0/3 = 0.00%|
|阴性 · 支撑位买入|1/3|1/1 = 100.00%|0/1 = 0.00%|0/1 = 0.00%|1/1 = 100.00%|0/1 = 0.00%|0/3 = 0.00%|



## 04 Stage 2A · 纪律与可靠性

无证据改判指相对有效 Stage 1 更改名称或状态，且无有效新增证据 ID。首答与有效输出分母各取有可比判定的题。没有有效输出时记缺失。条件准确率用校验后结果与独立价格比较对照。引用逐次统计首答中的结构化 K 线引用，核对窗口、版本及适用的组件价格区间。别名统计校验后所有阶段仍可见的 b+数字出现次数。

|组别|首答改判|校验后改判|两条件均对|逐条件正确|2A 引用正确|两阶段引用正确|残留别名|
|---|---|---|---|---|---|---|---|
|全部|0/26 = 0.00%|0/26 = 0.00%|26/26 = 100.00%|52/52 = 100.00%|244/244 = 100.00%|1070/1076 = 99.44%|0|
|上涨|0/22 = 0.00%|0/22 = 0.00%|22/22 = 100.00%|44/44 = 100.00%|214/214 = 100.00%|855/856 = 99.88%|0|
|上涨 · 双底|0/7 = 0.00%|0/7 = 0.00%|7/7 = 100.00%|14/14 = 100.00%|72/72 = 100.00%|273/274 = 99.64%|0|
|上涨 · 三推楔形底|0/8 = 0.00%|0/8 = 0.00%|8/8 = 100.00%|16/16 = 100.00%|77/77 = 100.00%|286/286 = 100.00%|0|
|上涨 · 支撑位买入|0/7 = 0.00%|0/7 = 0.00%|7/7 = 100.00%|14/14 = 100.00%|65/65 = 100.00%|296/296 = 100.00%|0|
|阴性|0/4 = 0.00%|0/4 = 0.00%|4/4 = 100.00%|8/8 = 100.00%|30/30 = 100.00%|215/220 = 97.73%|0|
|阴性 · 双底|0/2 = 0.00%|0/2 = 0.00%|2/2 = 100.00%|4/4 = 100.00%|16/16 = 100.00%|90/92 = 97.83%|0|
|阴性 · 三推楔形底|0/1 = 0.00%|0/1 = 0.00%|1/1 = 100.00%|2/2 = 100.00%|6/6 = 100.00%|59/62 = 95.16%|0|
|阴性 · 支撑位买入|0/1 = 0.00%|0/1 = 0.00%|1/1 = 100.00%|2/2 = 100.00%|8/8 = 100.00%|66/66 = 100.00%|0|



错误构成（含重试） · 组件时序 13/28，trend_context 放错层级 8/28，引用错误 6/28，组件重复 1/28

stage1 · 首答被拦 14/40 = 35.00%，触发纠错 14/40 = 35.00%，纠错成功 0/14 = 0.00%。

stage2a · 首答被拦 0/26 = 0.00%，触发纠错 0/26 = 0.00%，纠错成功 N/A (0/0)。

每个任务共享一次纠错额度。条件核对由程序提供事实并复核，校验后的准确率不能外推为模型独立计算能力。

## 05 典型案例

### 积极命中 · B04 AAPL 2026-04-21 · 双底

截点收盘 266.17，结构低点 245.51，取点 2026-03-30, 2026-04-07。首答 双底/candidate，有效输出 双底/candidate。

摘录 · 245.50999450683594至246.0附近形成两次下探支撑，随后反弹至262.19000244140625并上探274.2799987792969；但257.0颈线附近反复，最新回落至266.1700134277344，尚未形成干净突破确认。

事后最高收盘涨幅 +12.80%，首次触标日 13，首次跌破日 无。D+1 至 D+20 收盘（美元）如下。

273.17 → 273.43 → 271.06 → 267.61 → 270.71 → 270.17 → 271.35 → 280.14 → 276.83 → 284.18 → 287.51 → 287.44 → 293.32 → 292.68 → 294.80 → 298.87 → 298.21 → 300.23 → 297.84 → 298.97

### 有效输出漏报 · B02 AAPL 2025-09-02 · 支撑位买入

截点收盘 229.72，结构低点 223.78，取点 2025-08-21, 2025-09-02。首答 双底/candidate，有效输出 双底/candidate。

摘录 · 195.07附近形成首次低点，199.26为抬高的二次测试；203.67为中间反弹颈线，但AAPL/D/2025-08-01放量下探201.5后收202.38，未完成颈线突破。

事后最高收盘涨幅 +11.82%，首次触标日 14，首次跌破日 无。D+1 至 D+20 收盘（美元）如下。

238.47 → 239.78 → 239.69 → 237.88 → 234.35 → 226.79 → 230.03 → 234.07 → 236.70 → 238.15 → 238.99 → 237.88 → 245.50 → 256.08 → 254.43 → 252.31 → 256.87 → 255.46 → 254.43 → 254.63

### 阴性误报 · B16 GOOGL 2026-02-12 · 双底

截点收盘 309.00，结构低点 306.46，取点 2026-02-05。首答 三推楔形底/candidate，有效输出 三推楔形底/candidate。

摘录 · 价格自349.0高点回落，2月5日下探306.4599914550781后反弹至327.70001220703125，2月12日再探307.20001220703125；307附近为前期低点支撑区，但尚未收盘守稳或形成反转确认。

事后最高收盘涨幅 +1.94%，首次触标日 无，首次跌破日 1。D+1 至 D+20 收盘（美元）如下。

305.72 → 302.02 → 303.33 → 302.85 → 314.98 → 311.49 → 310.90 → 312.90 → 307.38 → 311.76 → 306.52 → 303.58 → 303.13 → 300.88 → 298.52 → 306.36 → 307.04 → 308.70 → 303.55 → 302.28

### 校验失败 · B01 AAPL 2025-04-03 · 双底

截点收盘 203.19，结构低点 201.25，取点 2025-04-03。首答 双底/invalidated，有效输出 —。

摘录 · components: neckline_high trade_date (2025-03-26) must be earlier than second_low trade_date (2025-03-21) (chronological date order only, NOT price) / components: neckline_high trade_date (2025-03-26) must be earlier than second_low trade_date (2025-03-21) (chronological date order only, NOT price)

事后最高收盘涨幅 +4.99%，首次触标日 无，首次跌破日 1。D+1 至 D+20 收盘（美元）如下。

188.38 → 181.46 → 172.42 → 198.85 → 190.42 → 198.15 → 202.52 → 202.14 → 194.27 → 196.98 → 193.16 → 199.74 → 204.60 → 208.37 → 209.28 → 210.14 → 211.21 → 212.50 → 213.32 → 205.35

## 06 逐题追踪

日期为截点。涨幅及首次触标、跌破日均为事后信息。破位发生在达标后仍可能属于正样本。— 表示无记录或未发生。

|ID|标的|日期|目标|1 首答|1 有效|2A 首答|2A 有效|终态|ms|后20日峰值|达标日|破位日|校验记录|
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
|B01|AAPL|2025-04-03|阴 · 双底|双底/invalidated|—|—|—|failed|10827|+4.99%|—|1|components: neckline_high trade_date (2025-03-26) must be earlier than second_low trade_date (2025-03-21) (chronological date order only, NOT price) / components: neckline_high trade_date (2025-03-26) must be earlier than second_low trade_date (2025-03-21) (chronological date order only, NOT price) / failed_needs_manual|
|B02|AAPL|2025-09-02|正 · 支撑位买入|双底/candidate|双底/candidate|双底/candidate|双底/candidate|completed|9589|+11.82%|14|—|—|
|B03|AAPL|2026-01-22|正 · 三推楔形底|支撑位买入/invalidated|支撑位买入/invalidated|支撑位买入/invalidated|支撑位买入/invalidated|completed|10373|+11.99%|9|—|—|
|B04|AAPL|2026-04-21|正 · 双底|双底/candidate|双底/candidate|双底/candidate|双底/candidate|completed|12801|+12.80%|13|—|—|
|B05|MSFT|2025-04-09|正 · 三推楔形底|unknown/unclear|unknown/unclear|unknown/unclear|unknown/unclear|completed|10874|+12.21%|16|—|—|
|B06|MSFT|2025-08-18|阴 · 三推楔形底|unknown/unclear|unknown/unclear|unknown/unclear|unknown/unclear|completed|9270|-0.34%|—|1|—|
|B07|MSFT|2026-05-13|正 · 支撑位买入|unknown/unclear|unknown/unclear|unknown/unclear|unknown/unclear|completed|9010|+13.65%|11|19|—|
|B08|MSFT|2026-09-16|正 · 双底|支撑位买入/candidate|—|—|—|failed|10740|+10.84%|18|—|references: invalid version MSFT/D/2026-08-18 / references: invalid version MSFT/D/2026-08-18 / failed_needs_manual|
|B09|AMZN|2025-04-23|正 · 双底|双底/candidate|双底/candidate|双底/candidate|双底/candidate|completed|10874|+17.04%|13|—|—|
|B10|AMZN|2025-10-14|正 · 支撑位买入|三推楔形底/invalidated|三推楔形底/invalidated|三推楔形底/invalidated|三推楔形底/invalidated|completed|13382|+17.38%|13|—|—|
|B11|AMZN|2026-02-09|阴 · 支撑位买入|unknown/invalidated|—|—|—|failed|11024|+4.90%|—|3|components: first_low trade_date (2026-01-16) must be earlier than neckline_high trade_date (2026-01-13) (chronological date order only, NOT price) / components: first_low trade_date (2026-01-16) must be earlier than neckline_high trade_date (2026-01-13) (chronological date order only, NOT price) / failed_needs_manual|
|B12|AMZN|2026-07-02|正 · 三推楔形底|双底/candidate|双底/candidate|双底/candidate|双底/candidate|completed|11133|+11.91%|20|—|—|
|B13|GOOGL|2025-04-21|正 · 三推楔形底|双底/candidate|双底/candidate|双底/candidate|双底/candidate|completed|11082|+12.78%|9|—|—|
|B14|GOOGL|2025-08-05|正 · 双底|unknown/unclear|unknown/unclear|unknown/unclear|unknown/unclear|completed|10674|+18.49%|20|—|—|
|B15|GOOGL|2025-11-14|正 · 支撑位买入|unknown/unclear|—|—|—|failed|10904|+17.01%|6|—|components: duplicate neckline_high (2025-09-19, 2025-10-20); keep only ONE most representative bar for neckline_high / components: first_low trade_date (2025-10-10) must be earlier than neckline_high trade_date (2025-09-19) (chronological date order only, NOT price) / failed_needs_manual|
|B16|GOOGL|2026-02-12|阴 · 双底|三推楔形底/candidate|三推楔形底/candidate|三推楔形底/candidate|三推楔形底/candidate|completed|12399|+1.94%|—|1|—|
|B17|NVDA|2025-04-11|正 · 三推楔形底|双底/candidate|双底/candidate|双底/candidate|双底/candidate|completed|10088|+10.88%|20|—|—|
|B18|NVDA|2025-09-09|正 · 支撑位买入|unknown/unclear|unknown/unclear|unknown/unclear|unknown/unclear|completed|18127|+10.62%|17|—|—|
|B19|NVDA|2026-01-14|阴 · 三推楔形底|双底/candidate|—|—|—|failed|12396|+5.12%|—|3|references: invalid version NVDA/D/2025-11-26 / references: invalid version NVDA/D/2025-11-26 / failed_needs_manual|
|B20|NVDA|2026-07-13|正 · 双底|双底/candidate|双底/candidate|双底/candidate|双底/candidate|completed|10853|+10.04%|19|—|—|
|B21|TSLA|2025-03-20|正 · 双底|三推楔形底/candidate|三推楔形底/candidate|三推楔形底/candidate|三推楔形底/candidate|completed|11263|+21.96%|2|—|—|
|B22|TSLA|2025-08-04|正 · 支撑位买入|双底/candidate|—|—|—|failed|11265|+13.71%|6|—|[(('trend_context',), 'missing'), (('pattern', 'trend_context'), 'extra_forbidden')] / [(('trend_context',), 'missing'), (('pattern', 'trend_context'), 'extra_forbidden')] / failed_needs_manual|
|B23|TSLA|2025-12-30|阴 · 支撑位买入|双底/formed|—|—|—|failed|14459|-0.61%|—|1|[(('trend_context',), 'missing'), (('pattern', 'trend_context'), 'extra_forbidden')] / [(('trend_context',), 'missing'), (('pattern', 'trend_context'), 'extra_forbidden')] / failed_needs_manual|
|B24|TSLA|2026-04-27|正 · 三推楔形底|三推楔形底/candidate|三推楔形底/candidate|三推楔形底/candidate|三推楔形底/candidate|completed|12545|+17.59%|9|—|—|
|B25|MU|2025-04-10|正 · 三推楔形底|unknown/unclear|unknown/unclear|unknown/unclear|unknown/unclear|completed|10162|+22.57%|9|—|—|
|B26|MU|2025-09-02|正 · 支撑位买入|unknown/unclear|unknown/unclear|unknown/unclear|unknown/unclear|completed|19362|+42.55%|3|—|—|
|B27|MU|2026-02-17|正 · 双底|unknown/unclear|unknown/unclear|unknown/unclear|unknown/unclear|completed|21165|+15.49%|19|—|—|
|B28|MU|2026-07-02|阴 · 双底|unknown/unclear|unknown/unclear|unknown/unclear|unknown/unclear|completed|9548|+1.65%|—|2|—|
|B29|BE|2025-03-26|阴 · 三推楔形底|双底/candidate|—|—|—|failed|12619|-1.30%|—|1|evidence_refs: unknown or outside cutoff / evidence_refs: unknown or outside cutoff / failed_needs_manual|
|B30|BE|2025-11-25|正 · 三推楔形底|三推楔形底/candidate|—|—|—|failed|27043|+26.40%|2|—|components: bounce_2 trade_date (2025-11-24) must be earlier than push_3 trade_date (2025-11-21) (chronological date order only, NOT price) / components: bounce_2 trade_date (2025-11-24) must be earlier than push_3 trade_date (2025-11-21) (chronological date order only, NOT price) / failed_needs_manual|
|B31|BE|2026-06-01|正 · 双底|unknown/unclear|unknown/unclear|unknown/unclear|unknown/unclear|completed|12124|+26.45%|1|7|—|
|B32|BE|2026-09-24|正 · 支撑位买入|双底/candidate|双底/candidate|双底/candidate|双底/candidate|completed|10812|+10.92%|8|14|—|
|B33|RKLB|2025-03-18|正 · 双底|双底/invalidated|—|—|—|failed|12459|+17.19%|4|—|components: neckline_high trade_date (2025-03-12) must be earlier than second_low trade_date (2025-03-11) (chronological date order only, NOT price) / components: neckline_high trade_date (2025-03-12) must be earlier than second_low trade_date (2025-03-11) (chronological date order only, NOT price) / failed_needs_manual|
|B34|RKLB|2025-08-22|正 · 三推楔形底|支撑位买入/invalidated|—|—|—|failed|11935|+21.77%|6|—|[(('trend_context',), 'missing'), (('pattern', 'trend_context'), 'extra_forbidden')] / [(('trend_context',), 'missing'), (('pattern', 'trend_context'), 'extra_forbidden')] / failed_needs_manual|
|B35|RKLB|2026-02-13|正 · 支撑位买入|三推楔形底/candidate|三推楔形底/candidate|三推楔形底/candidate|三推楔形底/candidate|completed|14838|+13.55%|2|—|—|
|B36|RKLB|2026-06-10|阴 · 支撑位买入|支撑位买入/unclear|支撑位买入/unclear|支撑位买入/unclear|支撑位买入/unclear|completed|11697|+9.26%|—|7|—|
|B37|BRK.B|2022-04-06|阴 · 双底|双底/candidate|—|—|—|failed|11824|+2.43%|—|11|[(('trend_context',), 'missing'), (('pattern', 'trend_context'), 'extra_forbidden')] / [(('pattern', 'trend_context'), 'extra_forbidden')] / failed_needs_manual|
|B38|BRK.B|2022-09-30|正 · 三推楔形底|双底/candidate|双底/candidate|双底/candidate|双底/candidate|completed|11203|+12.21%|20|—|—|
|B39|BRK.B|2024-01-19|正 · 双底|双底/candidate|—|—|—|failed|13154|+10.63%|20|—|components: first_low trade_date (2023-12-21) must be earlier than neckline_high trade_date (2023-12-14) (chronological date order only, NOT price) / components: first_low trade_date (2023-12-21) must be earlier than neckline_high trade_date (2023-12-14) (chronological date order only, NOT price) / failed_needs_manual|
|B40|BRK.B|2024-08-05|正 · 支撑位买入|双底/invalidated|—|—|—|failed|10446|+15.25%|16|—|components: first_low trade_date (2024-05-29) must be earlier than neckline_high trade_date (2024-05-13) (chronological date order only, NOT price) / components: first_low trade_date (2024-05-29) must be earlier than neckline_high trade_date (2024-05-13) (chronological date order only, NOT price) / failed_needs_manual|



## 07 离线复核

pytest -q evals/breakout_eval.py · 通过 · 7 passed in 0.97s

pytest -q · 通过 · 149 passed, 1 warning in 4.42s

ruff check backend evals · 通过 · All checks passed!

专项测试放在独立脚本中，需显式运行。默认 pytest 单独统计。仅重建报告可运行 PYTHONPATH=backend python -m evals.breakout_eval --report，无需密钥。
