import { useState } from 'react'
import { useNavigate, Link } from 'react-router'
import { useQuery } from '@tanstack/react-query'
import Decimal from 'decimal.js'
import { Trash2, Plus, ShieldCheck, Save } from 'lucide-react'
import { api, path, read, useAction, type S } from './lib/api'
import { Heading, patterns, ErrorBox } from './ui'
type Condition = S['PlanVersion']['entry_conditions_json'][number]
type Plan = S['PlanVersion']
type RiskData = Pick<S['Version'], 'estimated_loss_amount' | 'estimated_loss_pct' | 'risk_status'>
export function estimate(plan: Plan, settings?: S['Settings']): RiskData {
  const price = plan.max_entry_price ?? plan.planned_entry_price,
    stop = plan.stop_loss_price,
    n = plan.planned_shares
  const empty = { estimated_loss_amount: null, estimated_loss_pct: null, risk_status: 'uncalculable' }
  if (price == null || stop == null || !n || n < 1 || !Number.isSafeInteger(n)) return empty
  try {
    const entry = new Decimal(price)
    const exit = new Decimal(stop)
    const equity = settings?.account_equity == null ? null : new Decimal(settings.account_equity)
    const limit = settings?.default_max_risk_pct == null ? null : new Decimal(settings.default_max_risk_pct)
    if (
      [entry, exit, equity, limit].some((v) => v && !v.isFinite()) ||
      exit.lte(0) ||
      entry.lte(exit) ||
      limit?.lt(0)
    )
      return empty
    const loss = entry.minus(exit).times(n)
    const pct = equity?.gt(0) ? loss.times(100).div(equity) : null
    if (!loss.isFinite() || (pct && !pct.isFinite())) return empty
    return {
      estimated_loss_amount: loss.toString(),
      estimated_loss_pct: pct?.toString() ?? null,
      risk_status: !pct ? 'partial_no_equity' : limit && pct.gt(limit) ? 'exceeded' : 'ok',
    }
  } catch {
    return empty
  }
}
export function Risk({ value }: { value: RiskData }) {
  return (
    <div className="risk">
      <div className="two">
        <div>
          预计亏损
          <strong>
            {value.estimated_loss_amount ? '$' + Number(value.estimated_loss_amount).toFixed(2) : '—'}
          </strong>
        </div>
        <div>
          占账户资金
          <strong>
            {value.estimated_loss_pct ? Number(value.estimated_loss_pct).toFixed(2) + '%' : '—'}
          </strong>
        </div>
      </div>
      {value.risk_status === 'exceeded' && <div className="alert bad">预计风险超过账户上限</div>}
      {value.risk_status === 'uncalculable' && <p>请填写有效买价、低于买价的止损价和正整数股数。</p>}
      {value.risk_status === 'partial_no_equity' && <p>缺少账户资金，暂时无法计算风险比例。</p>}
      <small>假设按止损价成交，跳空或滑点可能导致更高亏损。</small>
    </div>
  )
}
function Conditions({
  title,
  items,
  change,
}: {
  title: string
  items: Condition[]
  change: (rows: Condition[]) => void
}) {
  return (
    <div className="section">
      <div className="between">
        <h3>{title}</h3>
        <button
          type="button"
          onClick={() => change([...items, { id: crypto.randomUUID(), text: '', requires_close: false }])}
        >
          <Plus />
          添加条件
        </button>
      </div>
      {items.map((row, i) => {
        const update = (patch: Partial<Condition>) =>
          change(items.map((r, j) => (i === j ? { ...r, ...patch } : r)))
        return (
          <div className="condition" key={row.id ?? i}>
            <div className="flex gap-2">
              <input
                required
                aria-label={title + (i + 1)}
                placeholder="描述可核对的条件"
                value={row.text ?? ''}
                onChange={(e) => update({ text: e.target.value })}
              />
              <button
                type="button"
                aria-label="移除条件"
                onClick={() => change(items.filter((_, j) => j !== i))}
              >
                <Trash2 />
              </button>
            </div>
            <div className="actions">
              <label className="check">
                <input
                  type="checkbox"
                  checked={!!row.requires_close}
                  onChange={(e) => update({ requires_close: e.target.checked })}
                />
                等待收盘
              </label>
              <select
                aria-label="价格字段"
                disabled={row.requires_close}
                value={row.requires_close ? 'close' : (row.price_field ?? 'close')}
                onChange={(e) => update({ price_field: e.target.value })}
              >
                {Object.entries({ close: '收盘价', open: '开盘价', high: '最高价', low: '最低价' }).map(
                  ([k, v]) => (
                    <option key={k} value={k}>
                      {v}
                    </option>
                  ),
                )}
              </select>
              <select
                aria-label="比较符"
                value={row.operator ?? '>'}
                onChange={(e) => update({ operator: e.target.value as Condition['operator'] })}
              >
                {['>', '>=', '<', '<=', '=', '=='].map((op) => (
                  <option key={op}>{op}</option>
                ))}
              </select>
              <input
                aria-label="价格阈值"
                type="number"
                step="any"
                min="0"
                placeholder="阈值（选填）"
                value={row.threshold_price ?? ''}
                onChange={(e) =>
                  update({ threshold_price: e.target.value || undefined, operator: row.operator ?? '>' })
                }
              />
            </div>
            {row.bar_ref && <small>指定 K 线 · {row.bar_ref}</small>}
          </div>
        )
      })}
    </div>
  )
}
function Account({ settings }: { settings: S['Settings'] }) {
  const [capital, setCapital] = useState(settings.account_equity ?? ''),
    [limit, setLimit] = useState(settings.default_max_risk_pct ?? '')
  const save = useAction(() =>
    read(
      api.PATCH('/api/settings/account', {
        body: { account_equity: capital || null, default_max_risk_pct: limit || null },
      }),
    ),
  )
  return (
    <form
      className="panel stack"
      onSubmit={(e) => {
        e.preventDefault()
        save.mutate()
      }}
    >
      <h2>账户设置</h2>
      <label>
        账户资金（USD）
        <input
          type="number"
          min="0"
          step="any"
          value={capital}
          onChange={(e) => setCapital(e.target.value)}
        />
      </label>
      <label>
        默认单笔风险上限（%）
        <input type="number" min="0" step="any" value={limit} onChange={(e) => setLimit(e.target.value)} />
      </label>
      <small>保存后用于新计划和新版本，历史快照不变。</small>
      <ErrorBox error={save.error} />
      <button disabled={save.isPending}>{save.isSuccess ? '已保存账户设置' : '保存账户设置'}</button>
    </form>
  )
}
export function PlanForm({
  detail,
  onSave,
  onClose,
}: {
  detail?: S['Detail']
  onSave?: (body: Plan) => Promise<void>
  onClose?: () => void
}) {
  const nav = useNavigate()
  const v = detail?.versions[0]
  const [symbol, setSymbol] = useState(detail?.plan.symbol ?? '')
  const [plan, set] = useState<Plan>({
    original_intent_text: v?.original_intent_text ?? '',
    buy_reason: v?.buy_reason ?? '',
    claimed_pattern: v?.claimed_pattern ?? 'unknown',
    entry_conditions_json: v?.entry_conditions_json ?? [],
    invalidation_conditions_json: v?.invalidation_conditions_json ?? [],
    exit_conditions_json: v?.exit_conditions_json ?? [],
    planned_entry_price: v?.planned_entry_price,
    max_entry_price: v?.max_entry_price,
    stop_loss_price: v?.stop_loss_price,
    planned_shares: v?.planned_shares,
  })
  const account = useQuery({ queryKey: ['account'], queryFn: () => read(api.GET('/api/settings/account')) })
  const save = useAction(async () => {
    if (onSave) return onSave(plan)
    const result = detail
      ? await read(api.POST('/api/plans/{plan_id}/versions', { ...path(detail.plan.id), body: plan }))
      : await read(api.POST('/api/plans', { body: { ...plan, symbol } }))
    nav('/plans/' + result.plan.id)
    onClose?.()
  })
  return (
    <>
      <Heading
        title={v ? '修改交易计划' : '新建交易计划'}
        sub={v ? '保存为新版本，原审查将保留在历史中。' : '先写下原始意图，再补充可以逐条核对的条件。'}
      >
        {onClose ? (
          <button disabled={save.isPending} onClick={onClose}>
            取消修改
          </button>
        ) : (
          <Link to="/">返回计划总览</Link>
        )}
      </Heading>
      <div className="formGrid">
        <form
          className="panel stack"
          onSubmit={(e) => {
            e.preventDefault()
            save.mutate()
          }}
        >
          <h2>计划信息</h2>
          <div className="two">
            <label>
              标的代码
              <input
                required
                disabled={!!v}
                pattern="[A-Z][A-Z0-9.\-]*"
                placeholder="例如 AAPL"
                value={symbol}
                onChange={(e) => setSymbol(e.target.value.toUpperCase())}
              />
            </label>
            <label>
              预期形态
              <select
                value={plan.claimed_pattern ?? 'unknown'}
                onChange={(e) =>
                  set({ ...plan, claimed_pattern: e.target.value as Plan['claimed_pattern'] })
                }
              >
                {Object.entries(patterns).map(([k, v]) => (
                  <option key={k} value={k}>
                    {v}
                  </option>
                ))}
              </select>
            </label>
          </div>
          <label>
            原话意图
            <textarea
              required
              placeholder="按自己的说法记录这笔交易的想法"
              value={plan.original_intent_text}
              onChange={(e) => set({ ...plan, original_intent_text: e.target.value })}
            />
          </label>
          <label>
            买入理由
            <input
              required
              value={plan.buy_reason}
              onChange={(e) => set({ ...plan, buy_reason: e.target.value })}
            />
          </label>
          <div className="two">
            {(
              [
                ['planned_entry_price', '计划买价'],
                ['max_entry_price', '买价上限（选填）'],
                ['stop_loss_price', '止损价'],
                ['planned_shares', '计划股数'],
              ] as const
            ).map(([k, title]) => (
              <label key={k}>
                {title}
                <input
                  type="number"
                  min={k === 'planned_shares' ? 1 : 0}
                  step={k === 'planned_shares' ? 1 : 'any'}
                  value={plan[k] ?? ''}
                  onChange={(e) =>
                    set({
                      ...plan,
                      [k]: e.target.value
                        ? k === 'planned_shares'
                          ? Number(e.target.value)
                          : e.target.value
                        : null,
                    })
                  }
                />
              </label>
            ))}
          </div>
          {(
            [
              ['entry_conditions_json', '入场条件'],
              ['invalidation_conditions_json', '失效条件'],
              ['exit_conditions_json', '退出条件（选填）'],
            ] as const
          ).map(([k, t]) => (
            <Conditions
              key={k}
              title={t}
              items={plan[k] ?? []}
              change={(rows) => set({ ...plan, [k]: rows })}
            />
          ))}
          <ErrorBox error={save.error} />
          <button className="primary" disabled={save.isPending}>
            <Save />
            {save.isPending && onSave
              ? '正在保存并启动审查…'
              : onSave
                ? '保存新版并重审'
                : v
                  ? '保存为新版本'
                  : '保存交易计划'}
          </button>
        </form>
        <aside className="stack stickyBox">
          <section className="panel stack">
            <h2>
              <ShieldCheck />
              风险实时预览
            </h2>
            <small>优先按买价上限估算，否则使用计划买价。</small>
            <Risk value={estimate(plan, account.data)} />
          </section>
          <ErrorBox error={account.error} />
          {account.data && <Account settings={account.data} />}
        </aside>
      </div>
    </>
  )
}
