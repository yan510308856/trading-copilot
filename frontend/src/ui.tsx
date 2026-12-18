import type { ReactNode } from 'react'
import { useEffect, useRef } from 'react'
import { X, AlertTriangle } from 'lucide-react'
export const patterns = {
  double_bottom: '双底',
  three_push_wedge: '三推楔形',
  support_buy: '支撑回测',
  unknown: '未确定',
}
export const labels: Record<string, string> = {
  ...patterns,
  queued: '排队中',
  stage1: '独立盲审',
  stage2: '计划核对',
  stage2a: '计划核对',
  stage2a_clarified: '澄清补充',
  stage2b: '纪律提醒',
  completed: '已完成',
  partial_stage1_only: '仅完成盲审',
  pending: '待审查',
  failed: '已中断',
  cancelled: '已取消',
  superseded: '已接替',
  expired: '已过期',
  awaiting_clarification: '待澄清',
  ordered: '已下单',
  abandoned: '已放弃',
  formed: '已形成',
  invalidated: '已失效',
  candidate: '候选',
  unclear: '不明确',
  met: '满足',
  not_met: '未满足',
  pending_close: '等待收盘',
  pending_final_data: '等待最终数据',
  insufficient_data: '证据不足',
  ambiguous: '有歧义',
  forming: '形成中',
  closed_pending_final: '已收盘待数据',
  final: '最终值已到',
  draft: '草稿',
  active: '已生效',
  revoked: '已撤回',
  rejected: '已拒收',
  general: '通用',
  ok: '成功',
  empty: '无匹配',
  error: '查询失败',
  downtrend: '下行',
  uptrend: '上行',
  range: '震荡',
  expand_lookback_window: '扩展日线',
  fetch_higher_timeframe: '查询周线',
  check_event_risk: '检查事件',
  retrieve_rules: '检索规则',
  retrieve_cases: '检索案例',
  request_user_clarification: '请求澄清',
  first_low: '第一低点',
  second_low: '第二低点',
  neckline_high: '颈线',
  support_level: '支撑位',
  support_touch: '支撑触及',
  push_1: '第一推',
  push_2: '第二推',
  push_3: '第三推',
  bounce_1: '首次反弹',
  bounce_2: '二次反弹',
  breakout_or_reversal_bar: '突破或反转',
}
export const label = (key?: string | null) => (key ? (labels[key] ?? key) : '—')
export const time = (v?: string | null) =>
  v ? new Date(v).toLocaleString('zh-CN', { hour12: false }) : '—'
export const usd = (v: number) => '$' + (v / 1e6).toFixed(6)
export function Badge({ value }: { value: string }) {
  return <span className={'badge ' + value}>{label(value)}</span>
}
export function ErrorBox({ error }: { error: Error | null }) {
  return error ? (
    <div role="alert" className="alert bad">
      <AlertTriangle size={17} />
      {error.message}
    </div>
  ) : null
}
export function Heading({ title, sub, children }: { title: string; sub?: string; children?: ReactNode }) {
  return (
    <div className="heading">
      <div>
        <h1>{title}</h1>
        {sub && <p>{sub}</p>}
      </div>
      <div className="actions">{children}</div>
    </div>
  )
}
export function Empty({ children }: { children: ReactNode }) {
  return <div className="empty">{children}</div>
}
export function Drawer({
  title,
  close,
  children,
}: {
  title: string
  close: () => void
  children: ReactNode
}) {
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const d = ref.current!
    d.showModal()
    return () => d.close()
  }, [])
  return (
    <dialog
      ref={ref}
      onCancel={close}
      onClick={(e) => {
        if (e.target === ref.current) close()
      }}
    >
      <div className="drawer">
        <div className="between">
          <h2>{title}</h2>
          <button aria-label="关闭" onClick={close}>
            <X size={18} />
          </button>
        </div>
        {children}
      </div>
    </dialog>
  )
}
export function parse<T>(raw: string | undefined | null, fallback: T): T {
  try {
    return raw ? JSON.parse(raw) : fallback
  } catch {
    return fallback
  }
}
export function ConfirmCost({ children }: { children: ReactNode }) {
  return <small>{children} · 将使用日常模型额度</small>
}
