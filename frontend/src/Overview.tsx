import { useState } from 'react'
import { Link } from 'react-router'
import {
  Plus,
  Search,
  Files,
  MessageCircleQuestion,
  ScanLine,
  CheckCheck,
  ArrowUpRight,
  RotateCw,
  ArrowRight,
} from 'lucide-react'
import { running, usePlans } from './lib/api'
import { Heading, ErrorBox, Badge, time, label } from './ui'

function Illustration() {
  return (
    <svg viewBox="0 0 300 142" width="260" aria-hidden="true">
      <defs>
        <linearGradient id="fade" x1="0" y1="0" x2="0" y2="1">
          <stop stopColor="#26b59f" stopOpacity=".16" />
          <stop offset="1" stopColor="#26b59f" stopOpacity="0" />
        </linearGradient>
      </defs>
      {[25, 55, 85, 115].map((y) => (
        <path key={y} d={'M15 ' + y + 'h270'} stroke="#dce7eb" strokeDasharray="3 5" />
      ))}
      <path d="M20 113Q60 66 105 87T194 62T280 24V137H20Z" fill="url(#fade)" />
      <path d="M20 113Q60 66 105 87T194 62T280 24" fill="none" stroke="#74cfc2" strokeWidth="2" />
      {[96, 81, 65, 79, 92, 80, 61, 47, 53, 35].map((y, i) => (
        <g
          key={i}
          transform={'translate(' + (42 + i * 24) + ' ' + y + ')'}
          fill={[3, 4, 8].includes(i) ? '#ee887c' : '#159d89'}
        >
          <rect x="-1" y="-23" width="2" height="46" />
          <rect x="-6" y="-12" width="12" height="24" rx="2" />
        </g>
      ))}
    </svg>
  )
}
export function Overview() {
  const { data: plans = [], isLoading, error, refetch, isFetching } = usePlans()
  const [symbol, search] = useState(''),
    [filter, set] = useState('')
  const matches = (s: string, f: string) => !f || s === f || (f === 'running' && running(s))
  const items = plans.filter(
    (p) => p.symbol.includes(symbol.toUpperCase().trim()) && matches(p.status, filter),
  )
  return (
    <>
      <Heading title="交易计划" sub="管理交易意图，跟踪审查与执行进度。">
        <Link className="primary btn" to="/plans/new">
          <Plus />
          新建计划
        </Link>
      </Heading>
      <div className="stats">
        {(
          [
            ['', '全部计划', Files],
            ['running', '审查中', ScanLine],
            ['awaiting_clarification', '待澄清', MessageCircleQuestion],
            ['ordered', '已下单', CheckCheck],
          ] as const
        ).map(([f, title, Icon]) => (
          <button key={title} className={'stat ' + (filter === f ? 'chosen' : '')} onClick={() => set(f)}>
            <i>
              <Icon />
            </i>
            <div>
              {title}
              <strong>{isLoading || error ? '—' : plans.filter((p) => matches(p.status, f)).length}</strong>
            </div>
            <ArrowUpRight size={16} />
          </button>
        ))}
      </div>
      <section className="panel flush">
        <div className="toolbar">
          <div className="tabs">
            {Object.entries({
              '': '全部',
              pending: '待审查',
              running: '审查中',
              awaiting_clarification: '待澄清',
              completed: '已完成',
              ordered: '已下单',
              abandoned: '已放弃',
            }).map(([k, v]) => (
              <button key={k} className={filter === k ? 'selected' : ''} onClick={() => set(k)}>
                {v}
              </button>
            ))}
          </div>
          <div className="actions">
            <select
              aria-label="其他审查状态"
              value={
                ['partial_stage1_only', 'failed', 'cancelled', 'superseded', 'expired'].includes(filter)
                  ? filter
                  : ''
              }
              onChange={(e) => set(e.target.value)}
            >
              <option value="">其他状态</option>
              {['partial_stage1_only', 'failed', 'cancelled', 'superseded', 'expired'].map((k) => (
                <option key={k} value={k}>
                  {label(k)}
                </option>
              ))}
            </select>
            <label className="search">
              <Search size={16} />
              <input placeholder="搜索标的代码" value={symbol} onChange={(e) => search(e.target.value)} />
            </label>
            <button title="刷新计划" onClick={() => refetch()}>
              <RotateCw className={isFetching ? 'animate-spin' : ''} />
            </button>
          </div>
        </div>
        <ErrorBox error={error} />
        <div className="scroll">
          <table>
            <thead>
              <tr>
                {['标的 / 版本', '计划意图', '计划买价', '预计风险', '状态', '更新时间', ''].map((x) => (
                  <th key={x}>{x}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {items.map((p) => (
                <tr key={p.id}>
                  <td>
                    <Link to={'/plans/' + p.id}>
                      <b>{p.symbol}</b> <small>v{p.version_no}</small>
                    </Link>
                  </td>
                  <td className="max-w-xs truncate">{p.original_intent_text}</td>
                  <td>{p.planned_entry_price || '—'}</td>
                  <td className={p.risk_status === 'exceeded' ? 'danger' : ''}>
                    {p.estimated_loss_pct ? Number(p.estimated_loss_pct).toFixed(2) + '%' : '—'}
                  </td>
                  <td>
                    <Badge value={p.status} />
                  </td>
                  <td>{time(p.updated_at)}</td>
                  <td>
                    <Link className="inline-flex items-center gap-1" to={'/plans/' + p.id}>
                      工作台 <ArrowRight size={15} />
                    </Link>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {!items.length && !error && (
          <div className="welcome">
            {isLoading ? (
              '正在读取计划…'
            ) : plans.length ? (
              <>
                <h2>没有匹配的计划</h2>
                <button
                  onClick={() => {
                    set('')
                    search('')
                  }}
                >
                  清除筛选
                </button>
              </>
            ) : (
              <>
                <Illustration />
                <h2>创建第一份交易计划</h2>
                <p>记录买入理由和入场条件，保存前即可查看风险估算。</p>
                <Link className="btn" to="/plans/new">
                  开始制定计划 <ArrowRight />
                </Link>
              </>
            )}
          </div>
        )}
        <footer>
          共 {items.length} 份计划<span>按更新时间倒序</span>
        </footer>
      </section>
    </>
  )
}
