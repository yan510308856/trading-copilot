import { useState } from 'react'
import { api, path, read, useAction, type S } from './lib/api'
import { Drawer, ErrorBox, time } from './ui'
export const decisions = {
  ordered_as_planned: '按计划下单',
  ordered_deviated_after_review: '审查后偏离计划下单',
  ordered_bypassed_review: '跳过审查下单',
  abandoned: '放弃交易',
}
const influences = {
  waited: '等待确认',
  modified_plan: '修改计划',
  abandoned_due_to_reminder: '因提醒放弃',
  no_effect: '没有影响',
  not_applicable: '不适用',
}
const local = (s?: string | null) =>
  s
    ? new Date(new Date(s).getTime() - new Date(s).getTimezoneOffset() * 60000).toISOString().slice(0, 19)
    : ''
export function Execution({
  id,
  version,
  review,
  record,
  close,
}: {
  id: string
  version: string
  review?: string
  record?: S['Recorded']
  close: () => void
}) {
  const [row, set] = useState(record),
    [published, finish] = useState(false)
  const [decision, choose] = useState<S['Execution']['decision_type']>(
    review ? 'ordered_as_planned' : 'ordered_bypassed_review',
  )
  const [form, setForm] = useState<HTMLFormElement | null>(null)
  async function persist() {
    const fd = new FormData(form!)
    const val = (k: string) => String(fd.get(k) ?? '').trim()
    const dt = (k: string) => (val(k) ? new Date(val(k)).toISOString() : null)
    const patch: S['ExecutionPatch'] = {
      decision_at: dt('decision_at'),
      order_submitted_at: dt('order_submitted_at'),
      filled_at: dt('filled_at'),
      actual_avg_price: val('price') || null,
      actual_shares: Number(val('shares')) || null,
      post_trade_notes: val('notes'),
      next_time_action: val('next'),
      user_confirmed_deviations_json: val('tags')
        .split(/[,，]/)
        .map((x) => x.trim())
        .filter(Boolean),
    }
    if (
      row &&
      JSON.stringify(patch.user_confirmed_deviations_json) ===
        JSON.stringify(JSON.parse(row.user_confirmed_deviations_json))
    )
      delete patch.user_confirmed_deviations_json
    const result = row
      ? await read(
          api.PATCH('/api/executions/{execution_id}', {
            params: { path: { execution_id: row.id } },
            body: patch,
          }),
        )
      : await read(
          api.POST('/api/plans/{plan_id}/executions', {
            ...path(id),
            body: {
              ...patch,
              decision_type: decision,
              decision_reason: val('reason'),
              reminder_influence: val('influence') as S['Execution']['reminder_influence'],
              plan_version_id: version,
              viewed_review_job_id: decision === 'ordered_bypassed_review' ? null : review,
            },
          }),
        )
    set(result)
    return result
  }
  const save = useAction(persist)
  const publish = useAction(
    async () => {
      const r = await persist()
      return read(
        api.POST('/api/executions/{execution_id}/publish-review', {
          params: { path: { execution_id: r.id } },
        }),
      )
    },
    () => finish(true),
  )
  const busy = save.isPending || publish.isPending
  return (
    <Drawer title={row ? '执行记录与复盘' : '登记执行决定'} close={close}>
      <form
        ref={setForm}
        className="stack"
        onSubmit={(e) => {
          e.preventDefault()
          finish(false)
          publish.reset()
          save.mutate()
        }}
      >
        {row ? (
          <article>
            <b>{decisions[row.decision_type as keyof typeof decisions]}</b> · {time(row.created_at)}
            <p>{row.decision_reason}</p>
          </article>
        ) : (
          <>
            <label>
              最终决定
              <select value={decision} onChange={(e) => choose(e.target.value as typeof decision)}>
                {Object.entries(decisions).map(([k, v]) => (
                  <option key={k} value={k}>
                    {v}
                  </option>
                ))}
              </select>
            </label>
            <label>
              决定原因
              <textarea name="reason" required />
            </label>
            <label>
              提醒影响
              <select name="influence" defaultValue="not_applicable">
                {Object.entries(influences).map(([k, v]) => (
                  <option key={k} value={k}>
                    {v}
                  </option>
                ))}
              </select>
            </label>
          </>
        )}
        {(
          [
            ['decision_at', '决定时间'],
            ['order_submitted_at', '挂单时间'],
            ['filled_at', '成交时间'],
          ] as const
        ).map(([k, title]) => (
          <label key={k}>
            {title}（本地时间）
            <input name={k} type="datetime-local" step="1" defaultValue={local(row?.[k])} />
          </label>
        ))}
        <div className="two">
          <label>
            成交均价
            <input
              type="number"
              step="any"
              min="0"
              name="price"
              defaultValue={row?.actual_avg_price ?? ''}
            />
          </label>
          <label>
            实际股数
            <input name="shares" type="number" min="1" defaultValue={row?.actual_shares ?? ''} />
          </label>
        </div>
        <label>
          已确认偏差标签（逗号分隔）
          <input
            name="tags"
            defaultValue={JSON.parse(row?.user_confirmed_deviations_json ?? '[]').join(', ')}
          />
        </label>
        <label>
          复盘自述
          <textarea name="notes" defaultValue={row?.post_trade_notes ?? ''} />
        </label>
        <label>
          下次改进
          <input name="next" defaultValue={row?.next_time_action ?? ''} />
        </label>
        <small>可先保存草稿。发布放弃记录需决定时间，下单记录需挂单或成交时间。</small>
        <ErrorBox error={save.error ?? publish.error} />
        {published ? (
          <div className="alert">已发布至历史复盘库</div>
        ) : (
          save.isSuccess && <small>执行记录已保存</small>
        )}
        <button disabled={busy}>保存执行记录</button>
        <button
          type="button"
          className="primary"
          disabled={busy}
          onClick={() => {
            if (form?.reportValidity()) {
              save.reset()
              publish.mutate()
            }
          }}
        >
          确认发布至历史复盘库
        </button>
      </form>
    </Drawer>
  )
}
