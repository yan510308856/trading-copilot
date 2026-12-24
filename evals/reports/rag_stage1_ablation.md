# Stage 1 盲审 · 英文知识检索对照实验

同批次 2026-12-24T12:43:49.605654Z 至 2026-12-24T12:46:28.189420Z（UTC）。DeepSeek Flash，固定策略，温度 0。真实调用 103 次，含定向纠错，按峰价上界核销 $0.261452，未结 $0.000000，占用上限 $0.350000。

任务 83 个，首答通过 63/83，最终通过 67/83，纠错成功 4/20。每次输入保留 60 根日线 103/103，有效输出卡片引用合法 24/24。未用额度 $0.088548。

## 离线检索体检

两版查询共用本地 ONNX、全量 RRF、偏移 60 和前三名。共 60 个位置。最高频按出现题数计。相同 20 个窗口曾用于观察并改进模板，以下是描述性结果，没有独立相关性标注。

|模板|平均英文词数|不同卡片 / 语料|最高频卡片|出现题数|
|---|---|---|---|---|
|v1|2382/20 = 119.1|14/125|PA-SG-005|18/20|
|v2|857/20 = 42.9|23/125|PA-WG-006|9/20|

D 在余弦严格超过 0.775 时才允许替换。实测差异 3/20（B19, B20, B27）。只额外派发有差异的题，其他 17/20 直接复用 C。
多样性上升并不保证相关性。BE 的两个窗口都不再共同召回 SG-005、SG-001，但价格下探与收回仍可能引向不匹配的结构卡。

|题号|标的|v1 Top-3|v2 / C Top-3|D 不同则列出|O 独立选卡|
|---|---|---|---|---|---|
|B10|AMZN|PA-SB-005, PA-DB-003, PA-SG-005|PA-DB-001, PA-WG-006, PA-DB-003|复用 C|PA-SB-009, PA-DB-003, PA-CP-003|
|B08|MSFT|PA-SG-005, PA-DB-003, PA-SG-001|PA-SB-011, PA-WG-017, PA-CE-019|复用 C|PA-SB-001, PA-MC-002, PA-CP-003|
|B26|MU|PA-SG-005, PA-SB-006, PA-DB-006|PA-CE-007, PA-DB-002, PA-CE-008|复用 C|PA-SB-017, PA-DB-002, PA-CP-012|
|B36|RKLB|PA-DB-003, PA-DB-006, PA-SG-005|PA-CE-020, PA-SB-006, PA-WG-004|复用 C|PA-MC-009, PA-MC-005, PA-CE-021|
|B05|MSFT|PA-SB-006, PA-SB-019, PA-SG-001|PA-WG-006, PA-WG-008, PA-WG-014|复用 C|PA-WG-008, PA-SG-002, PA-CP-010|
|B38|BRK.B|PA-SG-005, PA-CE-020, PA-WG-004|PA-WG-006, PA-DB-002, PA-DB-001|复用 C|PA-WG-002, PA-WG-015, PA-CP-006|
|B16|GOOGL|PA-SB-019, PA-DB-003, PA-WG-006|PA-MC-015, PA-WG-007, PA-WG-011|复用 C|PA-SB-001, PA-SB-015, PA-CE-002|
|B20|NVDA|PA-SG-005, PA-SB-019, PA-SB-006|PA-WG-006, PA-SB-011, PA-SB-019|PA-WG-006, PA-SB-011, PA-CE-019|PA-DB-001, PA-DB-004, PA-CE-007|
|B03|AAPL|PA-SG-005, PA-SB-005, PA-DB-004|PA-MC-015, PA-DB-002, PA-WG-016|复用 C|PA-WG-006, PA-WG-015, PA-CP-002|
|B27|MU|PA-SB-006, PA-SG-005, PA-SG-001|PA-DB-004, PA-WG-006, PA-SB-011|PA-DB-004, PA-WG-006, PA-CE-019|PA-DB-005, PA-DB-004, PA-CE-007|
|B29|BE|PA-DB-016, PA-SG-005, PA-SG-001|PA-DB-004, PA-CE-007, PA-SB-006|复用 C|PA-SB-001, PA-MC-005, PA-CE-006|
|B13|GOOGL|PA-SB-019, PA-WG-006, PA-SG-005|PA-SB-007, PA-MC-015, PA-DB-002|复用 C|PA-WG-002, PA-WG-004, PA-CP-007|
|B02|AAPL|PA-DB-003, PA-SB-005, PA-SG-005|PA-SB-006, PA-DB-004, PA-DB-002|复用 C|PA-DB-005, PA-DB-008, PA-CP-005|
|B21|TSLA|PA-DB-003, PA-SG-005, PA-SB-006|PA-DB-003, PA-WG-006, PA-SB-006|复用 C|PA-DB-002, PA-DB-017, PA-CE-001|
|B23|TSLA|PA-DB-003, PA-SG-005, PA-SB-006|PA-CE-007, PA-SB-006, PA-DB-004|复用 C|PA-MC-009, PA-MC-005, PA-CP-010|
|B19|NVDA|PA-SB-019, PA-SB-007, PA-SG-005|PA-WG-006, PA-SB-019, PA-DB-004|PA-WG-006, PA-SB-019, PA-CE-020|PA-DB-001, PA-DB-018, PA-CE-020|
|B12|AMZN|PA-SB-006, PA-SB-005, PA-SG-005|PA-WG-006, PA-WG-008, PA-CE-019|复用 C|PA-DB-003, PA-DB-016, PA-CP-001|
|B40|BRK.B|PA-SB-006, PA-SG-005, PA-MC-005|PA-CE-020, PA-WG-017, PA-CE-002|复用 C|PA-MC-013, PA-MC-010, PA-CE-012|
|B33|RKLB|PA-SG-005, PA-DB-016, PA-SB-006|PA-WG-006, PA-WG-008, PA-MC-015|复用 C|PA-DB-001, PA-DB-003, PA-CE-001|
|B32|BE|PA-DB-003, PA-SG-005, PA-SG-001|PA-DB-007, PA-DB-002, PA-WG-017|复用 C|PA-SB-017, PA-SB-014, PA-CP-003|

## 实验边界

A 只用三条 pa.json 原文，B 加固定 DB-004、WG-005、SB-001，C 加 v2 全量 RRF，O 加按匿名截点前价格摘要逐题选定的三张卡，D 为门槛重排。三张卡共用 12,000 输入上限，篇幅有差异。各题轮换四组派发顺序，最多四个并发任务。只调用 Stage 1，成功后以 partial_stage1_only 结束，未请求任何下游阶段。每个任务至多一次定向纠错。

breakout_cases.json 按股票和结构代理分层，确定性抽取每股两题、每层五题。历史补录不能证明截点时已取得该版本。原题库按后 20 日表现筛选，阳性含先达 +10% 的条件，阴性含跌破且未达 +10% 的条件。阴性仍可能存在合理候选。分类、积极命中与误报均相对该机械定义，不能外推交易收益。

O 组使用截点前 60 根日线及已确认拐点摘要，由本轮助手逐题选卡并在调用前冻结，未向模型传入抽样层、选卡理由、用户观点或未来价格。卡片标题与内容本身可能引导分类。O 是受限参考组，不能视作专家金标准或理论上限。

## 校验、预算与知识引用

通过按任务计，纠错成功分母为实际触发纠错的任务。除标注 D 合并外，D 只计新增任务。错误按每次被拒输出的首个校验错误计，同题可能被拒两次。

|组|首答通过|最终通过|纠错触发|纠错成功|拒绝输出/调用|
|---|---|---|---|---|---|
|A|16/20|17/20|4/20|1/4|7/24|
|B|12/20|13/20|8/20|1/8|15/28|
|C|15/20|17/20|5/20|2/5|8/25|
|O|18/20|18/20|2/20|0/2|4/22|
|D|2/3|2/3|1/3|0/1|2/4|


|组|duplicate|chronology|trend_context|kb_chunk|other_ref|price|other|
|---|---|---|---|---|---|---|---|
|A|0/24|2/24|2/24|0/24|2/24|1/24|0/24|
|B|0/28|8/28|1/28|0/28|6/28|0/28|0/28|
|C|0/25|6/25|0/25|0/25|2/25|0/25|0/25|
|O|0/22|2/22|0/22|0/22|2/22|0/22|0/22|
|D|0/4|0/4|0/4|0/4|2/4|0/4|0/4|

K 线与 Token 按调用计，包含纠错。知识卡保留与裁剪按所有请求的卡片次数汇总。合法率逐条核对有效输出 references 中的卡片 ID 和当次正文哈希。引用率按有至少一条正式卡片引用的有效输出计。零引用的合法率无定义。

|组|完整60根|平均输入 Token|kb_kept|kb_trimmed|合法引用|引用率|
|---|---|---|---|---|---|---|
|A|24/24|133423/24 = 5559.3|0|0|N/A (0/0)|0/17|
|B|28/28|183085/28 = 6538.8|84|0|10/10|10/13|
|C|25/25|161856/25 = 6474.2|75|0|7/7|7/17|
|O|22/22|140498/22 = 6386.3|66|0|6/6|5/18|
|D|4/4|25909/4 = 6477.2|12|0|1/1|1/2|

## 形态表现

首答读原始可解析的名称与状态，即使其他字段未通过。有效列取最终通过校验的结果。类型只比名称，积极命中还要求 candidate 或 formed。分形态列依次为类型命中与积极命中。双底占比包括阴性，误报为阴性中任意积极判断。缺失单列，不能当作正确拒绝。D 合并使用对应 C 的结果，无独立性。

|组|输出|阳性类型|阳性积极|积极/全部阳性|双底|三推|支撑|双底占比|阴性误报|阴性缺失|
|---|---|---|---|---|---|---|---|---|---|---|
|A|首答|3/15|3/15|3/15|3/5 · 3/5|0/5 · 0/5|0/5 · 0/5|14/20|4/5|0|
|A|有效|2/14|2/14|2/15|2/4 · 2/4|0/5 · 0/5|0/5 · 0/5|11/17|2/3|2|
|B|首答|5/15|4/15|4/15|5/5 · 4/5|0/5 · 0/5|0/5 · 0/5|17/20|4/5|0|
|B|有效|2/10|2/10|2/15|2/2 · 2/2|0/4 · 0/4|0/4 · 0/4|11/13|2/3|2|
|C|首答|5/15|4/15|4/15|3/5 · 2/5|1/5 · 1/5|1/5 · 1/5|8/20|4/5|0|
|C|有效|3/13|3/13|3/15|1/3 · 1/3|1/5 · 1/5|1/5 · 1/5|6/17|3/4|1|
|O|首答|6/15|6/15|6/15|3/5 · 3/5|2/5 · 2/5|1/5 · 1/5|12/20|5/5|0|
|O|有效|5/14|5/14|5/15|2/4 · 2/4|2/5 · 2/5|1/5 · 1/5|10/18|4/4|1|
|D|首答|1/2|1/2|1/2|1/2 · 1/2|N/A (0/0) · N/A (0/0)|N/A (0/0) · N/A (0/0)|1/3|0/1|0|
|D|有效|1/2|1/2|1/2|1/2 · 1/2|N/A (0/0) · N/A (0/0)|N/A (0/0) · N/A (0/0)|1/2|N/A (0/0)|1|
|D合并|首答|5/15|4/15|4/15|3/5 · 2/5|1/5 · 1/5|1/5 · 1/5|8/20|3/5|0|
|D合并|有效|3/13|3/13|3/15|1/3 · 1/3|1/5 · 1/5|1/5 · 1/5|6/17|3/4|1|

以下只比较双方均有有效结果的同一道阳性题。新增与丢失均以左组相对右组计。

|对照|共同阳性|左积极|右积极|新增|丢失|
|---|---|---|---|---|---|
|B 对 A|10/15|2/10|2/10|无|无|
|C 对 B|10/15|3/10|2/10|B02, B12|B21|
|O 对 C|13/15|5/13|3/13|B05, B13, B21|B12|
|C 对 A|13/15|3/13|2/13|B02, B12|B21|

## 费用与延迟

按每次真实 usage 与配置峰价上界向上取整，区分缓存命中。金额是本地保守核销，未经供应商账单核对。P95 使用最近秩，计入检索、工具、校验与纠错。D 仅列新增开销。

|组|调用|缓存命中/输入 Token|已核销|未结预留|总占用|任务 P95 秒|
|---|---|---|---|---|---|---|
|A|24|97920/133423|$0.035290|$0.000000|$0.035290|9.167|
|B|28|11392/183085|$0.080472|$0.000000|$0.080472|11.879|
|C|25|9216/161856|$0.072720|$0.000000|$0.072720|8.053|
|O|22|9088/140498|$0.062133|$0.000000|$0.062133|8.733|
|D|4|3456/25909|$0.010837|$0.000000|$0.010837|8.129|
|总计|103|131072/644771|$0.261452|$0.000000|$0.261452|9.977|

缓存比例明显不同，尤其是 A。实际成本同时受到缓存、纠错和输出长度影响，不能把费用差全归于知识卡。

## 引用忠实度复算

对所有正式引用 PA-DB-004 的有效输出，按该卡 Criteria 检查所选两低严格之间的最高价及其日期。10/12 具备三组件，其中 6/10 同时符合。按未取整原价比较，表格保留两位小数。此项为事后诊断，只覆盖这一条规则，不计入原校验。

|题|组|两低日期|模型颈线|区间最高|判断|
|---|---|---|---|---|---|
|B36|B|2026-03-24 至 2026-03-30|2026-03-25 · 75.06|2026-03-25 · 75.06|符合|
|B38|B|2022-07-14 至 2022-09-06|2022-07-22 · 289.40|2022-08-16 · 308.15|不符|
|B16|B|2025-12-17 至 2026-02-05|2026-01-13 · 340.49|2026-02-03 · 349.00|不符|
|B27|O|—|—|—|组件不全|
|B29|C|2025-02-25 至 2025-03-04|2025-03-03 · 25.31|2025-03-03 · 25.31|符合|
|B13|B|2025-04-07 至 2025-04-21|2025-04-09 · 159.55|2025-04-14 · 161.72|不符|
|B21|B|—|—|—|组件不全|
|B23|B|2025-11-14 至 2025-11-21|2025-11-20 · 428.94|2025-11-20 · 428.94|符合|
|B23|C|2025-11-14 至 2025-11-21|2025-11-20 · 428.94|2025-11-20 · 428.94|符合|
|B12|B|2026-06-12 至 2026-06-25|2026-06-17 · 245.91|2026-06-16 · 249.51|不符|
|B40|B|2024-06-13 至 2024-07-01|2024-06-24 · 417.00|2024-06-24 · 417.00|符合|
|B32|B|2026-07-29 至 2026-08-24|2026-08-13 · 253.31|2026-08-13 · 253.31|符合|

## 结果解读

B 对 A。首答积极命中从 3/15 到 4/15，但最终按全部阳性计均为 2/15，共同有效 10 题中各中 2 题。B 最终通过从 17/20 降到 13/20，新增文本未显示稳定收益。

C 对 B。共同有效阳性 10 题中，C 新增 B02、B12，丢失 B21，净增一题。首答双底占比从 17/20 降到 8/20。C 的有效阴性误报为 3/4，B 为 2/3，两个分母不同。两组共同有效的三道阴性均误报 B16 和 B23。D 的三道替换题中，两题保留相同名称与状态。B19 的首答从积极变为非积极，两组最终均因引用错误被拒，不能计作有效避险。

O 对 C。在 13 道共同有效阳性中多中两题，但首答阴性误报由 4/5 升至 5/5。O 的卡也可能诱导某种解释。仅凭本批无法区分更强的召回、标签暗示与随机波动。

自动检索有改善空间。更直接的限制是模型能否选择合适的时间区间，按卡片计算并保持引用对齐。B33 四个主组均把第二底（3 月 11 日）之后的 3 月 12 日高点错标为颈线，纠错无效。B19 四组及 D 均引用错版 K 线，例如 A 用 b26 指代 11 月 26 日，实际应为 b27。检索无法独自解决这些问题。

建议生产仍默认 off。C 可保留为实验配置，先用程序确定两低之间的最高价，校验转折与引用版本，再用新窗口验证。20 题只覆盖 10 只股票，每题每组仅一次独立首答，纠错不算重复实验，不能据此断定某种策略优胜或改善交易结果。

## 配对原话与引用抽查

以下为完成后目的抽样，由助手逐条对照知识卡和行情核查，未由独立专家复标。引文逐字摘自通过校验的原始响应，失败时取首答并标注。b0 至 b59 为按时间排列的行情别名。正式引用列出 ID，未引用无法判断是否使用。
### B08 · MSFT · 2026-09-16

A · support_buy/unclear · 有效 · 无有效卡片引用

“477.1499938964844附近曾两次获得承接，但当前价格已远离该支撑区，9月16日回落至487.2300109863281，未形成对该支撑区的有效回测守稳。”

B · double_bottom/invalidated · 首答未通过 · 无有效卡片引用

“477.15与478.53构成近似双低，但反弹颈线497.40未被收盘突破，随后b59跌破前低，支撑失效。”

C · double_bottom/unclear · 首答未通过 · 无有效卡片引用

“477.15与478.53构成近似双低支撑区；506.48为中间反弹颈线。价格曾上破颈线至517.78，但随后回落并在9月16日收于490.30，接近并低于双低区域，支撑守稳证据不足。”

O · support_buy/candidate · 有效 · PA-SB-001, PA-CP-003

“价格回落至486.00前期低点附近，9月16日最低487.23，仅属接近/触及支撑区，尚未显示明确守稳。”

B 的首答虽列 DB-004，却把 8 月 26 日高点放进 8 月 18 至 21 日之间。C 也用了区间外的 27 日。两者纠错后仍被拒，区间内最高实际为 19 日 489.30。O 引 SB-001 与 CP-003，明确区分接近与守稳，符合两卡的区分原则，但没给出完整支撑带，也未命中双底标签。A 同样关注更早支撑，未给出积极结论。

### B12 · AMZN · 2026-07-02

A · double_bottom/candidate · 有效 · 无有效卡片引用

“225.55为前低支撑区，6/25下探后6/26放量长下影收回，6/29盘中上冲249.71但收盘240.14未站上颈线249.51，突破未确认。”

B · double_bottom/candidate · 有效 · PA-DB-004

“价格在225.55附近形成二次低点后快速反弹，6月29日盘中上探249.71并收于240.14，尚未以收盘有效站上245.91颈线。”

C · three_push_wedge/candidate · 有效 · 无有效卡片引用

“225.55附近出现第三推低点后，6月26日放量长下影收回，6月29日冲高至249.71；但随后回落，尚未持续站稳颈线/前反弹高点249.51上方。”

O · double_bottom/candidate · 有效 · PA-CP-001

“225.55附近出现长下影与放量反弹，但249.51-249.71颈线区仅盘中触及，收盘未站稳，属于弱确认。”

A 与 O 的局部两低之间实际最高为 6 月 16 日 249.51。B 引 DB-004 却取次日 245.91，日期顺序正确仍不满足卡片的最大值要求。O 引 CP-001，但没有像卡片要求的那样完整列举两种分段。C 列出 233.59、249.51、232.24、242.42、225.55 五个转折，命中三推且指出末段跌幅扩大。C 未正式引卡，不能把命中归因于使用了某一张卡。

### B13 · GOOGL · 2025-04-21

A · double_bottom/candidate · 有效 · 无有效卡片引用

“140.53附近出现长下影反弹，随后回测146.10未破前低，但颈线159.55尚未被收盘突破。”

B · double_bottom/candidate · 有效 · PA-DB-004

“价格自140.53反弹至159.55后回落，4月21日低点146.10未测试前低，颈线159.55未被收盘突破。”

C · double_bottom/candidate · 有效 · PA-DB-002

“价格自140.53反弹至159.55后回落，4月21日低点146.10未跌破前低，但尚未收复颈线，支撑测试仍待确认。”

O · three_push_wedge/candidate · 有效 · PA-CP-007

“价格自159.55反弹高点回落，b58低点148.50后b59再探146.10，尚未出现收盘站上反弹高点或明确反转信号。”

A、B、C 均用 4 月 7 日与 21 日为两端。B 引 DB-004、C 引 DB-002，均要求取区间最高价，但模型都取了 9 日 159.55，漏掉 14 日的 161.72。O 引 CP-007，并在反证中承认 17 日与 21 日之间缺乏独立反弹。这两根在窗口中相邻，O 虽命中三推类型，分段依据不足。

### B29 · BE · 2025-03-26

A · double_bottom/candidate · 首答未通过 · 无有效卡片引用

“20.25-20.69构成前期低点支撑区，3月4日下探20.25后收回，但3月26日收22.28仍处于颈线25.31下方，支撑测试尚未转化为反转确认。”

B · double_bottom/candidate · 首答未通过 · 无有效卡片引用

“价格在20.69与20.25两次测试20-21区域后反弹，但反弹高点26.53后回落，当前22.28位于颈线下方，结构仍待确认。”

C · double_bottom/candidate · 有效 · PA-DB-004

“价格在20.69与20.25形成两次测试，中间反弹至25.31后回落；最新低点22.065未跌破前低，但未收盘站上颈线。”

O · double_bottom/candidate · 有效 · 无有效卡片引用

“价格自20.25反弹至25.86后回落，3月26日低点22.065未跌破前低，但收盘22.28仍弱，未确认守稳或突破颈线。”

阴性对照。A 缺失顶层 trend_context。B 首答列 DB-004 却把 3 月 20 日高点 26.53 放在 2 月 25 日与 3 月 4 日之间。C 引同卡，3 月 3 日 25.31 确为两端间最高，局部用卡正确，仍给出积极候选。O 换成 3 月 4 日与 26 日两端，但漏掉了此时在区间内的 26.53。局部引用忠实与阴性误报可以同时发生。

### B36 · RKLB · 2026-06-10

A · unknown/invalidated · 有效 · 无有效卡片引用

“64.46与56.13为两个下探低点，但第二低点大幅下破，未形成守稳；75.06颈线未被收盘突破。”

B · double_bottom/invalidated · 有效 · PA-DB-004

“价格自64.46反弹至75.06后再度下破至56.13，颈线75.06未被收盘突破，支撑测试失败。”

C · unknown/unclear · 有效 · PA-CE-020

“价格自151.0急跌后于101.2首次触及前低区域，次日低点104.41略高但无有效反弹腿，支撑测试尚不充分。”

O · double_bottom/candidate · 有效 · 无有效卡片引用

“64.46与56.13构成两次下探，但第二低点显著更低；75.06颈线未被有效收复，随后价格先反弹后大幅回落。”

A、B、O 都依赖 3 月的低点。B 引 DB-004 且 75.06 是区间最高，但引用正确不能确保旧锚点能解释 6 月行情。C 引 CE-020，该卡要求评估收盘跌破前低的幅度与次数。6 月 10 日收 105.05 仍高于 9 日低点 101.20，模型强调的是两日间没有反弹，未展示该卡的核心检验。O 收到了旧拐点反例，仍对过往结构给出积极候选。

### B32 · BE · 2026-09-24

A · double_bottom/candidate · 有效 · 无有效卡片引用

“价格自194.60反弹至229.90后再度急跌至157.33，随后单日强反弹收207.12；第二低点低于第一低点，颈线229.90尚未被收盘突破，当前更像急跌后的首次反弹而非已确认双底。”

B · double_bottom/candidate · 有效 · PA-DB-004

“价格自157.33低点反弹至253.31后回落至185.93，随后再度上行并在9月24日盘中下探251.30后收回266.65；颈线253.31附近尚未出现明确收盘突破确认。”

C · unknown/unclear · 有效 · 无有效卡片引用

“价格自288.0高点回落至251.30，仍高于前期低点区域，未形成对同一支撑的二次测试。”

O · unknown/unclear · 有效 · 无有效卡片引用

“价格自194.60附近继续下破至157.33，随后反弹至215.74但未收复229.90颈线，显示支撑失守而非二次反转。”

A 和 O 聚焦 7 月，忽略 9 月回测。B 引 DB-004，253.31 是所选两端间最高，但末日收盘 266.65 已在其上，须区分单日收上与后续跟随。C 提到了最新 251.30，却没有讨论距离较近的 249.05。O 已有 SB-017 和 CP-003，仍未分析该次回测，也没有正式引卡。四组均未积极命中支撑位。

## 逐题原始明细

B、C、O 与 D 的选卡见上表。逐次输入、原始模型输出、校验错误和核销记录保存在独立 SQLite 中。

|题号|层|组|首答|最终|错误|有效引用|调用|秒|已核销|未结|
|---|---|---|---|---|---|---|---|---|---|---|
|B10|support_buy|A|three_push_wedge/invalidated|three_push_wedge/invalidated|—|—|1|6.108|$0.001392|$0.000000|
|B10|support_buy|B|double_bottom/invalidated|double_bottom/invalidated|—|—|1|2.777|$0.002863|$0.000000|
|B10|support_buy|C|unknown/unclear|unknown/unclear|—|—|1|6.463|$0.003107|$0.000000|
|B10|support_buy|O|double_bottom/invalidated|double_bottom/invalidated|—|—|1|5.232|$0.002794|$0.000000|
|B08|double_bottom|B|double_bottom/invalidated|无输出|chronology, chronology|—|2|7.677|$0.005695|$0.000000|
|B08|double_bottom|C|double_bottom/unclear|无输出|chronology, chronology|—|2|6.045|$0.005786|$0.000000|
|B08|double_bottom|O|support_buy/candidate|support_buy/candidate|—|PA-SB-001, PA-CP-003|1|2.924|$0.002675|$0.000000|
|B08|double_bottom|A|support_buy/unclear|support_buy/unclear|—|—|1|3.137|$0.001257|$0.000000|
|B26|support_buy|C|three_push_wedge/candidate|three_push_wedge/candidate|—|—|1|6.791|$0.003047|$0.000000|
|B26|support_buy|O|unknown/unclear|unknown/unclear|—|—|1|5.599|$0.002767|$0.000000|
|B26|support_buy|A|three_push_wedge/candidate|three_push_wedge/candidate|price|—|2|8.242|$0.004196|$0.000000|
|B26|support_buy|B|three_push_wedge/candidate|无输出|other_ref, other_ref|—|2|12.014|$0.006191|$0.000000|
|B36|control|O|double_bottom/candidate|double_bottom/candidate|—|—|1|2.903|$0.002651|$0.000000|
|B36|control|A|unknown/invalidated|unknown/invalidated|—|—|1|4.773|$0.001052|$0.000000|
|B36|control|B|double_bottom/invalidated|double_bottom/invalidated|—|PA-DB-004|1|5.432|$0.002699|$0.000000|
|B36|control|C|unknown/unclear|unknown/unclear|chronology|PA-CE-020|2|7.418|$0.005434|$0.000000|
|B05|three_push_wedge|A|double_bottom/candidate|double_bottom/candidate|—|—|1|4.059|$0.001412|$0.000000|
|B05|three_push_wedge|B|unknown/unclear|unknown/unclear|—|—|1|4.063|$0.002971|$0.000000|
|B05|three_push_wedge|C|unknown/unclear|unknown/unclear|—|—|1|7.217|$0.002946|$0.000000|
|B05|three_push_wedge|O|three_push_wedge/candidate|three_push_wedge/candidate|—|—|1|6.913|$0.002948|$0.000000|
|B38|three_push_wedge|B|double_bottom/invalidated|double_bottom/invalidated|—|PA-DB-004|1|3.147|$0.002905|$0.000000|
|B38|three_push_wedge|C|double_bottom/invalidated|double_bottom/invalidated|—|—|1|3.081|$0.002688|$0.000000|
|B38|three_push_wedge|O|unknown/invalidated|unknown/invalidated|—|—|1|3.037|$0.002736|$0.000000|
|B38|three_push_wedge|A|double_bottom/candidate|double_bottom/candidate|—|—|1|2.892|$0.001315|$0.000000|
|B16|control|C|three_push_wedge/candidate|three_push_wedge/candidate|chronology|PA-WG-007|2|6.485|$0.006282|$0.000000|
|B16|control|O|double_bottom/candidate|double_bottom/candidate|—|—|1|5.686|$0.002791|$0.000000|
|B16|control|A|double_bottom/candidate|double_bottom/candidate|—|—|1|3.238|$0.001335|$0.000000|
|B16|control|B|double_bottom/candidate|double_bottom/candidate|trend_context|PA-DB-004|2|6.108|$0.006011|$0.000000|
|B20|double_bottom|O|double_bottom/candidate|double_bottom/candidate|—|—|1|6.845|$0.002801|$0.000000|
|B20|double_bottom|A|double_bottom/candidate|double_bottom/candidate|—|—|1|6.141|$0.001359|$0.000000|
|B20|double_bottom|B|double_bottom/candidate|double_bottom/candidate|—|—|1|3.463|$0.002842|$0.000000|
|B20|double_bottom|C|double_bottom/candidate|double_bottom/candidate|—|—|1|3.255|$0.002861|$0.000000|
|B20|double_bottom|D|double_bottom/candidate|double_bottom/candidate|—|—|1|5.885|$0.002605|$0.000000|
|B03|three_push_wedge|A|support_buy/invalidated|support_buy/invalidated|—|—|1|5.622|$0.001288|$0.000000|
|B03|three_push_wedge|B|double_bottom/candidate|无输出|other_ref, other_ref|—|2|4.554|$0.005597|$0.000000|
|B03|three_push_wedge|C|unknown/invalidated|unknown/invalidated|—|—|1|3.119|$0.002719|$0.000000|
|B03|three_push_wedge|O|double_bottom/invalidated|double_bottom/invalidated|—|—|1|3.369|$0.002770|$0.000000|
|B27|double_bottom|B|double_bottom/candidate|无输出|chronology, chronology|—|2|8.078|$0.005684|$0.000000|
|B27|double_bottom|C|unknown/unclear|unknown/unclear|—|PA-WG-006|1|3.573|$0.002805|$0.000000|
|B27|double_bottom|O|unknown/unclear|unknown/unclear|—|PA-DB-004|1|3.323|$0.002703|$0.000000|
|B27|double_bottom|A|three_push_wedge/candidate|three_push_wedge/candidate|—|—|1|3.260|$0.001379|$0.000000|
|B27|double_bottom|D|unknown/unclear|unknown/unclear|—|PA-WG-006|1|6.008|$0.002470|$0.000000|
|B29|control|C|double_bottom/candidate|double_bottom/candidate|—|PA-DB-004|1|6.238|$0.002945|$0.000000|
|B29|control|O|double_bottom/candidate|double_bottom/candidate|—|—|1|6.020|$0.002887|$0.000000|
|B29|control|A|double_bottom/candidate|无输出|trend_context, trend_context|—|2|9.977|$0.004073|$0.000000|
|B29|control|B|double_bottom/candidate|无输出|chronology, chronology|—|2|10.719|$0.005682|$0.000000|
|B13|three_push_wedge|O|three_push_wedge/candidate|three_push_wedge/candidate|—|PA-CP-007|1|3.261|$0.002872|$0.000000|
|B13|three_push_wedge|A|double_bottom/candidate|double_bottom/candidate|—|—|1|5.670|$0.001268|$0.000000|
|B13|three_push_wedge|B|double_bottom/candidate|double_bottom/candidate|—|PA-DB-004|1|4.670|$0.002845|$0.000000|
|B13|three_push_wedge|C|double_bottom/candidate|double_bottom/candidate|—|PA-DB-002|1|3.399|$0.002834|$0.000000|
|B02|support_buy|A|double_bottom/candidate|double_bottom/candidate|—|—|1|5.223|$0.001199|$0.000000|
|B02|support_buy|B|unknown/unclear|unknown/unclear|—|PA-SB-001|1|5.145|$0.002623|$0.000000|
|B02|support_buy|C|support_buy/candidate|support_buy/candidate|—|—|1|5.651|$0.002734|$0.000000|
|B02|support_buy|O|support_buy/candidate|support_buy/candidate|—|—|1|5.726|$0.002691|$0.000000|
|B21|double_bottom|B|double_bottom/candidate|double_bottom/candidate|—|PA-DB-004|1|3.518|$0.002771|$0.000000|
|B21|double_bottom|C|three_push_wedge/candidate|three_push_wedge/candidate|—|—|1|3.440|$0.002872|$0.000000|
|B21|double_bottom|O|double_bottom/candidate|double_bottom/candidate|—|PA-DB-002|1|6.709|$0.002949|$0.000000|
|B21|double_bottom|A|double_bottom/candidate|double_bottom/candidate|—|—|1|2.857|$0.001185|$0.000000|
|B23|control|C|double_bottom/candidate|double_bottom/candidate|—|PA-DB-004|1|6.469|$0.002931|$0.000000|
|B23|control|O|double_bottom/candidate|double_bottom/candidate|—|—|1|5.556|$0.002718|$0.000000|
|B23|control|A|double_bottom/candidate|double_bottom/candidate|—|—|1|6.007|$0.001360|$0.000000|
|B23|control|B|double_bottom/candidate|double_bottom/candidate|—|PA-DB-004|1|5.367|$0.002731|$0.000000|
|B19|control|O|double_bottom/candidate|无输出|other_ref, other_ref|—|2|8.733|$0.006002|$0.000000|
|B19|control|A|double_bottom/candidate|无输出|other_ref, other_ref|—|2|9.167|$0.003154|$0.000000|
|B19|control|B|double_bottom/candidate|无输出|other_ref, other_ref|—|2|11.879|$0.006100|$0.000000|
|B19|control|C|three_push_wedge/candidate|无输出|other_ref, other_ref|—|2|8.940|$0.006207|$0.000000|
|B19|control|D|three_push_wedge/unclear|无输出|other_ref, other_ref|—|2|8.129|$0.005762|$0.000000|
|B12|three_push_wedge|A|double_bottom/candidate|double_bottom/candidate|—|—|1|6.022|$0.001406|$0.000000|
|B12|three_push_wedge|B|double_bottom/candidate|double_bottom/candidate|—|PA-DB-004|1|6.349|$0.002911|$0.000000|
|B12|three_push_wedge|C|three_push_wedge/candidate|three_push_wedge/candidate|—|—|1|3.622|$0.002972|$0.000000|
|B12|three_push_wedge|O|double_bottom/candidate|double_bottom/candidate|—|PA-CP-001|1|6.094|$0.002846|$0.000000|
|B40|support_buy|B|double_bottom/candidate|double_bottom/candidate|—|PA-DB-004|1|3.815|$0.003050|$0.000000|
|B40|support_buy|C|double_bottom/candidate|double_bottom/candidate|—|PA-CE-020|1|3.395|$0.002963|$0.000000|
|B40|support_buy|O|double_bottom/invalidated|double_bottom/invalidated|—|—|1|6.279|$0.002787|$0.000000|
|B40|support_buy|A|double_bottom/candidate|double_bottom/candidate|—|—|1|6.752|$0.001381|$0.000000|
|B33|double_bottom|C|double_bottom/candidate|无输出|chronology, chronology|—|2|8.053|$0.005944|$0.000000|
|B33|double_bottom|O|double_bottom/candidate|无输出|chronology, chronology|—|2|10.944|$0.005936|$0.000000|
|B33|double_bottom|A|double_bottom/candidate|无输出|chronology, chronology|—|2|7.898|$0.002960|$0.000000|
|B33|double_bottom|B|double_bottom/candidate|无输出|chronology, chronology|—|2|9.419|$0.005551|$0.000000|
|B32|support_buy|O|unknown/unclear|unknown/unclear|—|—|1|3.507|$0.002809|$0.000000|
|B32|support_buy|A|double_bottom/candidate|double_bottom/candidate|—|—|1|3.124|$0.001319|$0.000000|
|B32|support_buy|B|double_bottom/candidate|double_bottom/candidate|—|PA-DB-004|1|3.335|$0.002750|$0.000000|
|B32|support_buy|C|unknown/unclear|unknown/unclear|—|—|1|5.705|$0.002643|$0.000000|

## 冻结信息

子集与输入摘要 45bf537f012fbb84f7e9a9296a6744d75869a2d83fe847a7270f322a3633b23e

规则摘要 36124cc001dfdc9b3013253adfe3950b954147e09f7388857812a30b5d7ee0e0

语料 5f4cad6775979a623d3dabc7c7c0ad23e65db3f843cabea74a819250d79ff08a

嵌入 BAAI/bge-small-en-v1.5@aa8f8b060edb00e03bfdd08813a2949946c8ba55/onnx-Q/fastembed-0.10.0/query-instruction-v1

特征 v2 · 检索器 pa-rrf-v3 · 本地知识检索无付费调用。
