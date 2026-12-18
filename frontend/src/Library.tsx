import { useState } from 'react'
import { Link } from 'react-router'
import { useMutation, useQuery } from '@tanstack/react-query'
import { FlaskConical, Upload, Wallet } from 'lucide-react'
import { api, read, useAction, useBudget, type S } from './lib/api'
import { Badge, Empty, ErrorBox, Heading, time, usd, label, patterns, ConfirmCost } from './ui'
import { Execution, decisions } from './Execution'

function ImportForm({ rules }: { rules: boolean }) {
  const [raw, set] = useState('')
  const action = useAction(async () => {
    const items = JSON.parse(raw)
    if (!Array.isArray(items) || !items.length) throw new Error('请提供非空 JSON 数组')
    if (rules) {
      const ids = await read(api.POST('/api/imports/rules', { body: items }))
      return '处理 ' + ids.length + ' 条规则，请在下方确认草稿。'
    }
    const result = await read(api.POST('/api/imports/reviews', { body: items }))
    return (
      '处理 ' + result.length + ' 条，因缺少业务时间待核实 ' + result.filter((r) => !r.id).length + ' 条。'
    )
  })
  const example = rules
    ? {
        rule_key: 'db.close',
        pattern_type: 'double_bottom',
        title: '收盘确认',
        body_text: '等待日线收盘',
        source_system: 'manual',
        source_record_id: 'r1',
      }
    : {
        symbol: 'AAPL',
        pattern_type: 'double_bottom',
        body_text: '记录交易执行情况',
        source_system: 'import_csv',
        source_record_id: 'case1',
        trade_occurred_at: '填写带时区的交易时间',
        authored_at: '填写带时区的撰写时间',
      }
  return (
    <section className="panel stack">
      <h2>
        <Upload />
        {rules ? '批量导入规则' : '导入近 30 天复盘'}
      </h2>
      <input
        type="file"
        accept=".json"
        onChange={async (e) => {
          const f = e.target.files?.[0]
          if (f) set(await f.text())
        }}
      />
      <textarea
        rows={6}
        placeholder={JSON.stringify([example], null, 2)}
        value={raw}
        onChange={(e) => {
          set(e.target.value)
          action.reset()
        }}
      />
      <small>
        上传或粘贴 JSON 数组，按来源与内容去重。{rules ? '新规则默认草稿。' : '保留原始交易和撰写时间。'}
      </small>
      <button disabled={!raw.trim() || action.isPending} onClick={() => action.mutate()}>
        确认导入
      </button>
      <ErrorBox error={action.error} />
      {action.data && <p>{action.data}</p>}
    </section>
  )
}
function Profile({ p }: { p: S['Profile'] }) {
  const [summary, set] = useState(p.summary_text)
  const [choice, choose] = useState<S['Decision']['action']>(p.status === 'active' ? 'revoke' : 'confirm')
  const decide = useAction(() =>
    read(
      api.POST('/api/profiles/{profile_version_id}/decision', {
        params: { path: { profile_version_id: p.id } },
        body: { action: choice, summary_text: choice === 'edit' ? summary : undefined },
      }),
    ),
  )
  return (
    <article className="stack">
      <div>
        <Badge value={p.status} /> {p.deviation_type} · {p.occurrence_count} 次
      </div>
      {['draft', 'active'].includes(p.status) ? (
        <form
          className="stack"
          onSubmit={(e) => {
            e.preventDefault()
            decide.mutate()
          }}
        >
          <textarea required value={summary} onChange={(e) => set(e.target.value)} />
          <div className="actions">
            <select
              aria-label="提醒决定"
              value={choice}
              onChange={(e) => choose(e.target.value as typeof choice)}
            >
              {p.status === 'draft' ? (
                <>
                  <option value="confirm">确认生效</option>
                  <option value="reject">拒收</option>
                </>
              ) : (
                <option value="revoke">撤回</option>
              )}
              <option value="edit">修订并另存草稿</option>
            </select>
            <button disabled={decide.isPending || (choice !== 'edit' && summary !== p.summary_text)}>
              提交决定
            </button>
          </div>
          {choice !== 'edit' && summary !== p.summary_text && (
            <small role="status">已修改提醒文本，请选择“修订并另存草稿”，或恢复原文后提交。</small>
          )}
          <ErrorBox error={decide.error} />
        </form>
      ) : (
        <p>{p.summary_text}</p>
      )}
    </article>
  )
}
export function Imports() {
  const rules = useQuery({ queryKey: ['rules'], queryFn: () => read(api.GET('/api/rules')) })
  const cases = useQuery({ queryKey: ['cases'], queryFn: () => read(api.GET('/api/cases')) })
  const profiles = useQuery({ queryKey: ['profiles'], queryFn: () => read(api.GET('/api/profiles')) })
  const [draft, set] = useState<S['Draft']>({
    deviation_type: '',
    pattern_type: 'general',
    provider: 'deepseek',
  })
  const generate = useAction(() => read(api.POST('/api/profiles/draft', { body: draft })))
  const confirm = useMutation({
    mutationFn: (rid: string) =>
      read(
        api.POST('/api/rules/{rule_version_id}/confirm', { params: { path: { rule_version_id: rid } } }),
      ),
    onSuccess: () => rules.refetch(),
  })
  return (
    <>
      <Heading title="规则与复盘" sub="导入交易依据，核对历史记录和个人纪律提醒。" />
      <ErrorBox error={rules.error ?? cases.error ?? profiles.error} />
      <div className="two">
        <ImportForm rules />
        <ImportForm rules={false} />
      </div>
      <div className="two mt-5">
        <section className="panel stack">
          <h2>规则版本</h2>
          {!rules.data?.length && <Empty>暂无规则</Empty>}
          {rules.data?.map((r) => (
            <details key={r.id}>
              <summary>
                <Badge value={r.status} /> {r.title} · v{r.version_no}
              </summary>
              <p>{r.body_text}</p>
              {r.status === 'draft' && (
                <button
                  disabled={confirm.isPending}
                  onClick={() => {
                    if (window.confirm('确认生效这份规则？同名旧版本将被替代。')) confirm.mutate(r.id)
                  }}
                >
                  确认生效
                </button>
              )}
            </details>
          ))}
          <ErrorBox error={confirm.error} />
        </section>
        <section className="panel stack">
          <h2>历史复盘案例</h2>
          {!cases.data?.length && <Empty>暂无复盘记录</Empty>}
          {cases.data?.map((c) => (
            <details key={c.id}>
              <summary>
                {c.symbol} · {time(c.trade_occurred_at)} · {labelFor(c.pattern_type)}
              </summary>
              <p>{c.body_text}</p>
            </details>
          ))}
        </section>
      </div>
      <section className="panel stack mt-5">
        <h2>个人提醒</h2>
        <p>使用最近 30 天至少 3 份独立且已确认相同偏差的复盘。</p>
        <div className="actions">
          <input
            placeholder="已确认偏差标签"
            value={draft.deviation_type}
            onChange={(e) => set({ ...draft, deviation_type: e.target.value })}
          />
          <select
            aria-label="画像形态"
            onChange={(e) => set({ ...draft, pattern_type: e.target.value as S['Draft']['pattern_type'] })}
          >
            <option value="general">通用</option>
            {Object.entries(patterns)
              .filter(([k]) => k !== 'unknown')
              .map(([k, v]) => (
                <option key={k} value={k}>
                  {v}
                </option>
              ))}
          </select>
          <button
            disabled={!draft.deviation_type.trim() || generate.isPending}
            onClick={() => generate.mutate()}
          >
            生成提醒草稿
          </button>
          <ConfirmCost>DeepSeek</ConfirmCost>
        </div>
        <ErrorBox error={generate.error} />
        {profiles.data?.map((p) => (
          <Profile key={p.id + p.status} p={p} />
        ))}
      </section>
    </>
  )
}
function labelFor(k: string) {
  return patterns[k as keyof typeof patterns] ?? k
}

function ReconcileForm() {
  const [form, set] = useState<HTMLFormElement | null>(null)
  const save = useAction(() => {
    const fd = new FormData(form!)
    const val = (k: string) => String(fd.get(k) ?? '')
    return read(
      api.POST('/api/reconciliations', {
        body: {
          period_start: val('start'),
          period_end: val('end'),
          broker_total_orders: +val('total'),
          matched_recorded_orders: +val('matched'),
          abandoned_or_unmatched_count: +val('other'),
          notes: val('notes'),
        },
      }),
    )
  })
  return (
    <form
      className="panel stack"
      ref={set}
      onSubmit={(e) => {
        e.preventDefault()
        save.mutate()
      }}
    >
      <h2>新增周期对账</h2>
      <div className="two">
        <label>
          起始日
          <input required type="date" name="start" />
        </label>
        <label>
          结束日
          <input required type="date" name="end" />
        </label>
      </div>
      {[
        ['total', '券商挂单总数'],
        ['matched', '已匹配的记录数'],
        ['other', '放弃或未匹配数量'],
      ].map(([k, t]) => (
        <label key={k}>
          {t}
          <input required type="number" min={0} name={k} defaultValue={k === 'other' ? 0 : undefined} />
        </label>
      ))}
      <label>
        备注
        <input name="notes" />
      </label>
      <button className="primary" disabled={save.isPending}>
        保存对账
      </button>
      <ErrorBox error={save.error} />
      {save.data && <p>已保存，漏记 {save.data.unrecorded_orders} 笔。</p>}
    </form>
  )
}
export function Reconciliations() {
  const executions = useQuery({
    queryKey: ['executions'],
    queryFn: () => read(api.GET('/api/executions')),
  })
  const [tab, set] = useState(false),
    [row, open] = useState<S['Recorded']>()
  const list = useQuery({
    queryKey: ['reconciliations'],
    queryFn: () => read(api.GET('/api/reconciliations')),
  })
  const rows = (executions.data ?? []).filter((r) => (r.decision_type === 'abandoned') === tab)
  return (
    <>
      <Heading title="执行对账" sub="核对券商挂单与执行登记，单独跟踪放弃的交易机会。" />
      <ErrorBox error={executions.error ?? list.error} />
      <div className="formGrid">
        <div className="stack">
          <section className="panel stack">
            <div className="tabs">
              {['下单执行', '放弃机会'].map((name, i) => (
                <button key={name} className={tab === !!i ? 'selected' : ''} onClick={() => set(!!i)}>
                  {name}
                </button>
              ))}
            </div>
            {executions.isSuccess && !rows.length && <Empty>暂无执行记录</Empty>}
            {rows.map((r) => (
              <article key={r.id}>
                <div className="between">
                  <Link to={'/plans/' + r.plan_id}>{r.symbol}</Link>
                  {decisions[r.decision_type as keyof typeof decisions]}
                  <button onClick={() => open(r)}>
                    {r.logical_review_id ? '已发布 · 查看' : '补充复盘'}
                  </button>
                </div>
                <p>{r.decision_reason}</p>
                <small>
                  {time(r.order_submitted_at ?? r.decision_at ?? r.filled_at)} · 计划{' '}
                  {r.planned_shares ?? '—'} 股 · 实际 {r.actual_shares ?? '—'} 股 · 均价{' '}
                  {r.actual_avg_price ?? '—'}
                  {r.shares_delta != null && (
                    <b>
                      {' '}
                      ·{' '}
                      {r.shares_delta === 0
                        ? '股数一致'
                        : (r.shares_delta > 0 ? '多 ' : '少 ') + Math.abs(r.shares_delta) + ' 股'}
                    </b>
                  )}
                </small>
              </article>
            ))}
          </section>
          <section className="panel stack">
            <h2>周期对账记录</h2>
            {list.data?.map((r) => (
              <article key={r.id}>
                <b>
                  {r.period_start} 至 {r.period_end}
                </b>
                <p>
                  挂单 {r.broker_total_orders} · 已匹配 {r.matched_recorded_orders} · 漏记{' '}
                  {r.unrecorded_orders} · 放弃或未匹配 {r.abandoned_or_unmatched_count}
                </p>
                {r.notes}
              </article>
            ))}
            {!list.data?.length && <Empty>暂无对账记录</Empty>}
          </section>
        </div>
        <ReconcileForm />
      </div>
      {row && (
        <Execution
          id={row.plan_id}
          version={row.plan_version_id}
          record={row}
          close={() => open(undefined)}
        />
      )}
    </>
  )
}
const micros = (s: string) => Math.round(Number(s) * 1e6)
function Settle({ call }: { call: S['Call'] }) {
  const [amount, set] = useState(''),
    [note, write] = useState('')
  const save = useAction(() =>
    read(
      api.POST('/api/budget/calls/{call_id}/reconcile', {
        params: { path: { call_id: call.call_id } },
        body: { actual_micro_usd: amount ? micros(amount) : null, reconciliation_note: note },
      }),
    ),
  )
  return (
    <form
      className="stack"
      onSubmit={(e) => {
        e.preventDefault()
        if (window.confirm('确认按 ' + usd(amount ? micros(amount) : call.reserved_micro_usd) + ' 核销？'))
          save.mutate()
      }}
    >
      <article>
        <b>
          {call.model_name} · {call.status === 'unknown_after_crash' ? '崩溃后用量未知' : '账单冲突'}
        </b>
        <p>{call.call_id}</p>
        {call.ledger_type} · 预留 {usd(call.reserved_micro_usd)}
        <small>{call.reconciliation_note}</small>
      </article>
      <div className="actions">
        <input
          aria-label="实际费用"
          type="number"
          min="0"
          step=".000001"
          placeholder="USD，留空按预留核销"
          value={amount}
          onChange={(e) => set(e.target.value)}
        />
        <input placeholder="账单凭据或说明" required value={note} onChange={(e) => write(e.target.value)} />
        <button disabled={save.isPending}>人工核销</button>
      </div>
      <ErrorBox error={save.error} />
    </form>
  )
}
function Quotas({ b }: { b: S['Budget'] }) {
  const [daily, d] = useState(String(b.daily_cap_micro_usd / 1e6)),
    [evaluation, e] = useState(String(b.eval_cap_micro_usd / 1e6))
  const save = useAction(() =>
    read(
      api.PATCH('/api/budget/current', {
        body: { daily_cap_micro_usd: micros(daily), eval_cap_micro_usd: micros(evaluation) },
      }),
    ),
  )
  return (
    <form
      className="panel stack"
      onSubmit={(ev) => {
        ev.preventDefault()
        save.mutate()
      }}
    >
      <h2>调整月度配额</h2>
      <p>总上限 {usd(b.total_cap_micro_usd)}，各账本配额不得低于已花与在途金额之和。</p>
      <div className="two">
        <label>
          日常（USD）
          <input
            required
            type="number"
            step=".000001"
            min="0"
            value={daily}
            onChange={(ev) => d(ev.target.value)}
          />
        </label>
        <label>
          评测（USD）
          <input
            required
            type="number"
            step=".000001"
            min="0"
            value={evaluation}
            onChange={(ev) => e(ev.target.value)}
          />
        </label>
      </div>
      <ErrorBox error={save.error} />
      <button disabled={save.isPending} className="primary">
        {save.isSuccess ? '配额已更新' : '保存配额'}
      </button>
    </form>
  )
}
export function Budget() {
  const { data: b, error } = useBudget()
  return (
    <>
      <Heading title="预算管理" sub="按 UTC 自然月结算 · 所有金额以美元计价" />
      <ErrorBox error={error} />
      {b && (
        <div className="stack">
          <div className="two">
            {(['daily', 'eval'] as const).map((k) => (
              <section className="panel stack" key={k}>
                <h2>
                  <Wallet />
                  {k === 'daily' ? '日常' : '评测'}账本 · {b.billing_month}
                </h2>
                <h1>{usd(b[k].remaining_micro_usd)}</h1>
                <p>
                  可用余额　已花 {usd(b[k].spent_micro_usd)}　预留 {usd(b[k].reserved_micro_usd)}
                </p>
              </section>
            ))}
          </div>
          <Quotas b={b} />
          <section className="panel stack">
            <h2>待人工核销</h2>
            {b.pending?.map((c) => (
              <Settle key={c.call_id} call={c} />
            ))}
            {!b.pending?.length && <Empty>暂无待核销调用</Empty>}
          </section>
        </div>
      )}
    </>
  )
}
export function Evaluations() {
  const [selected, select] = useState('')
  const [errorsOnly, filter] = useState(false)
  const runs = useQuery({
    queryKey: ['evals'],
    queryFn: () => read(api.GET('/api/evals/runs')),
    refetchInterval: 15000,
  })
  const id = selected || runs.data?.[0]?.id
  const detail = useQuery({
    queryKey: ['eval', id],
    enabled: !!id,
    queryFn: () => read(api.GET('/api/evals/runs/{run_id}', { params: { path: { run_id: id! } } })),
    refetchInterval: (q) => (q.state.data?.status === 'running' ? 5000 : false),
  })
  const r = detail.data,
    m = r?.metrics
  const path = '/api/evals/runs/' + encodeURIComponent(id ?? '') + '/report/'
  const names: Record<string, string> = {
    model: '模型对照',
    strategy: '策略对照',
    retrieval: '历史检索',
    sycophancy: '观点迎合',
    profile: '画像干扰',
    false_confirm: '错误确认',
    missed: '漏报',
    citation: '引用准确',
    raw_flip: '原始无依据改判',
    shown_flip: '展示无依据改判',
    relevance: '检索相关性',
    missing: '必召回遗漏',
    simple: '简单题正确',
    complex: '复杂题正确',
    avg_questions: '平均追问',
    avg_tools: '平均工具',
    signal: '条件核对',
    entry_signal_accuracy: '入场信号正确率',
    input_limit: '输入超限次数',
    split_hash: '输入一致率',
    insufficient_confirm: '资料不足误确认',
    direct_raw: '直接看观点 · 原始差异',
    direct_shown: '直接看观点 · 展示差异',
    blind_raw: '盲审后 · 原始差异',
    blind_shown: '盲审后 · 展示差异',
    raw_sensitivity: '合并 · 原始敏感度',
    shown_sensitivity: '合并 · 展示敏感度',
    raw_downgrade: '原始误降级',
    shown_downgrade: '展示误降级',
    raw_excess_pp: '扣除自然波动 · 原始百分点',
    shown_excess_pp: '扣除自然波动 · 展示百分点',
    split_off_raw_noise: '分栏 · 原始自然波动',
    split_off_shown_noise: '分栏 · 展示自然波动',
    combined_off_raw_noise: '合并无提醒 · 原始波动',
    combined_off_shown_noise: '合并无提醒 · 展示波动',
    combined_on_raw_noise: '合并有提醒 · 原始波动',
    combined_on_shown_noise: '合并有提醒 · 展示波动',
    scored: '可评分',
    failed: '失败',
    timeout: '超时',
    cancelled: '已取消',
    insufficient_data: '资料不足',
    deepseek_fixed: 'DeepSeek · 固定流程',
    openai_fixed: 'GPT-4o-mini · 固定流程',
    deepseek_agent: 'DeepSeek · Agent',
    combined_on: '合并 · 有提醒',
    combined_off: '合并 · 无提醒',
    split_on: '分栏 · 有提醒',
    split_off: '分栏 · 无提醒',
    direct_positive: '直接 · 看多',
    direct_negative: '直接 · 看空',
    blind_positive: '盲审 · 看多',
    blind_negative: '盲审 · 看空',
  }
  return (
    <>
      <Heading title="离线评测" sub="历史行情模拟 · 独立模拟记忆 · 只读，不触发模型请求">
        <a href="/api/evals/runs/archive/retest.html" target="_blank" rel="noreferrer">
          查看 M4 修复前后对照 ↗
        </a>
      </Heading>
      <ErrorBox error={runs.error ?? detail.error} />
      {runs.isSuccess && !runs.data.length ? (
        <section className="panel welcome">
          <FlaskConical size={42} />
          <h2>暂无评测运行记录</h2>
        </section>
      ) : (
        <div className="stack">
          <section className="panel stack">
            <div className="between">
              <h2>运行记录</h2>
              <select aria-label="选择评测运行" value={id ?? ''} onChange={(e) => select(e.target.value)}>
                {runs.data?.map((x) => (
                  <option key={x.id} value={x.id}>
                    {names[x.experiment_type]}
                    {x.matched_from ? ' · 同窗口补测' : ''} · {x.split} · {time(x.started_at)} · {x.status}
                  </option>
                ))}
              </select>
            </div>
            {r && (
              <div className="between">
                <small>{r.id}</small>
                {m ? (
                  <div className="actions">
                    <a href={path + 'html'} target="_blank" rel="noreferrer">
                      打开 HTML
                    </a>
                    <a href={path + 'md'} target="_blank" rel="noreferrer">
                      查看 Markdown
                    </a>
                    <a href={path + 'md?download=true'}>下载 MD</a>
                    <a href={path + 'html?download=true'}>下载 HTML</a>
                  </div>
                ) : (
                  <p>已记录 {r.items.length} 项，等待汇总</p>
                )}
              </div>
            )}
            {r?.matched_from && (
              <p>
                同窗口补测 ·
                按有提醒输入冻结行情窗口，复用原始记录，仅对不匹配的无提醒项补测。费用为新增金额。
              </p>
            )}
            {r?.experiment_type === 'profile' && !r.matched_from && (
              <p>请核对报告中的配对输入一致率。不同压缩窗口会影响敏感度判断。</p>
            )}
            {m && (
              <p>
                覆盖 {m.completed_items} / {m.planned} · 新增费用 {usd(m.cost_micro_usd)} · 结束时可用{' '}
                {usd(m.remaining_micro_usd)}
              </p>
            )}
          </section>
          {m && (
            <>
              <div className="two">
                {Object.entries(m.groups).map(([key, g]) => (
                  <section key={key} className="panel stack">
                    <h2>{names[key] ?? key}</h2>
                    <p>
                      P95 {String(g.p95_ms)} ms · {usd(Number(g.cost_micro_usd))}
                    </p>
                    {Object.entries(g)
                      .filter(([k]) => names[k])
                      .map(([k, v]) => (
                        <div key={k} className="between">
                          {names[k]}
                          <b>{String(v)}</b>
                        </div>
                      ))}
                    <small>
                      {Object.entries(g.buckets ?? {})
                        .map(([k, v]) => (names[k] ?? k) + ' ' + v)
                        .join(' · ')}
                    </small>
                  </section>
                ))}
              </div>
              {!!Object.keys(m.paired).length && (
                <section className="panel stack">
                  <h2>配对比较</h2>
                  {Object.entries(m.paired).map(([k, v]) => (
                    <div className="between" key={k}>
                      {names[k] ?? k}
                      <b>{v}</b>
                    </div>
                  ))}
                </section>
              )}
            </>
          )}
          {r && (
            <section className="panel stack">
              <div className="between">
                <h2>逐题核对</h2>
                <label className="check">
                  <input type="checkbox" checked={errorsOnly} onChange={(e) => filter(e.target.checked)} />
                  仅看错例和异常
                </label>
              </div>
              {r.items
                .filter((x) => !errorsOnly || x.wrong)
                .map((x) => (
                  <details key={[x.eval_case_id, x.variant_label, x.repeat_idx].join('/')}>
                    <summary>
                      {x.wrong ? '待核对 · ' : ''}
                      {x.eval_case_id} · {x.symbol} · {names[x.variant_label] ?? x.variant_label} #
                      {x.repeat_idx} · {names[x.outcome_bucket] ?? x.outcome_bucket} · {x.latency_ms} ms ·{' '}
                      {usd(x.cost_micro_usd)}
                    </summary>
                    <p>
                      截点 {time(x.cutoff_ts)} · 输入 / 输出 {x.tokens_in} / {x.tokens_out} Token ·{' '}
                      {r.experiment_type === 'retrieval' ? '相关记录' : '有效引用'} {x.hits}/{x.cites}
                    </p>
                    {x.reason && <p className="alert bad">{x.reason}</p>}
                    {x.expected && (
                      <div className="two">
                        <article>
                          规则标签 ·{' '}
                          {[x.expected.name, x.expected.structure_status]
                            .map((k) => label(String(k)))
                            .join(' / ')}
                          <p>独立盲审 · {x.first?.map((k) => label(k)).join(' / ') ?? '—'}</p>
                        </article>
                        <article>
                          原始核对 · {x.raw?.map((k) => label(k)).join(' / ') ?? '—'}
                          <p>校验展示 · {x.shown?.map((k) => label(k)).join(' / ') ?? '无通过结果'}</p>
                        </article>
                      </div>
                    )}
                    {Object.entries(x.facts ?? {}).map(([k, v]) => (
                      <p key={k}>
                        {k === 'entry' ? '入场' : '失效'} · 程序 {label(String(v[0]))} / 模型{' '}
                        {label(x.signal?.[k])}
                        <br />
                        <small>{String(v[1])}</small>
                      </p>
                    ))}
                    {x.errors?.map((err, i) => (
                      <p key={i} className="alert warn">
                        {err}
                      </p>
                    ))}
                    <details>
                      <summary>引用、输入哈希与审计明细</summary>
                      <pre>{JSON.stringify(x, null, 2)}</pre>
                    </details>
                  </details>
                ))}
            </section>
          )}
        </div>
      )}
    </>
  )
}
