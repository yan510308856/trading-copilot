import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { api, read, type S } from './lib/api'
import { Risk } from './PlanForm'
import { Badge, Drawer, Empty, label, parse } from './ui'

type Jump = { jump: (ref: string) => void }
const refPattern = /([A-Z][A-Z0-9.-]*\/[DW]\/\d{4}-\d{2}-\d{2})/g
export function Refs({ text, jump }: Jump & { text?: string | null }) {
  return text?.split(refPattern).map((t, i) =>
    i % 2 ? (
      <button className="ref" key={i} onClick={() => jump(t)}>
        {t}
      </button>
    ) : (
      t
    ),
  )
}
function citations(refs: string[], jump: Jump['jump']) {
  return (
    <div className="citations">
      {[...new Set(refs)].map((r) => (
        <Refs key={r} text={r} jump={jump} />
      ))}
    </div>
  )
}
function verificationBars(bars: S['Bar'][], o: S['OutputRow']) {
  const { record_map } = parse(o.sanitized_input_json, { record_map: {} as Record<string, string> })
  const ids = new Set(
    Object.entries(record_map ?? {})
      .filter(([alias]) => o.raw_output_json?.includes('"' + alias + '"'))
      .map(([, id]) => id),
  )
  const daily = bars.filter((b) => b.timeframe === 'D').at(-1)
  return bars.filter((b) => b === daily || ids.has(b.id) || o.raw_output_json?.includes(b.bar_ref))
}
export function Alerts({ snapshot, jump }: { jump?: Jump['jump']; snapshot: S['Snapshot'] }) {
  const { job, outputs } = snapshot
  return (
    <>
      {(job.status === 'partial_stage1_only' || job.status === 'failed') && (
        <div className="alert bad">
          {job.status === 'partial_stage1_only' ? '仅完成盲审' : '审查中断'} · {label(job.failure_stage)} ·{' '}
          {job.failure_reason}
        </div>
      )}
      {outputs
        .filter((o) => o.validation_status === 'failed_needs_manual')
        .map((o) => (
          <div key={o.id} className="alert warn">
            <strong>校验未通过，需人工核对</strong>
            <div className="two">
              <div>
                模型原文
                <pre>{jump ? <Refs text={o.raw_output_json} jump={jump} /> : o.raw_output_json}</pre>
              </div>
              <div>
                程序复算与收盘状态<pre>{o.validation_errors_json}</pre>
                {verificationBars(snapshot.evidence.bars, o).map((b) => (
                  <p key={b.id}>
                    {jump ? <Refs text={b.bar_ref} jump={jump} /> : b.bar_ref} · 开 {b.open_price} 高{' '}
                    {b.high_price} 低 {b.low_price} 收 {b.close_price} · {label(b.bar_status)}
                  </p>
                ))}
              </div>
            </div>
          </div>
        ))}
    </>
  )
}
function Source({ id }: { id: string }) {
  const cases = useQuery({ queryKey: ['cases'], queryFn: () => read(api.GET('/api/cases')) })
  return (
    <p>
      {cases.data?.find((c) => c.id === id)?.body_text ?? (cases.isPending ? '读取中…' : '来源版本不可用')}
    </p>
  )
}
function CaseLink({ id, title }: { id: string; title: string }) {
  const [open, set] = useState(false)
  return (
    <details onToggle={(e) => set(e.currentTarget.open)}>
      <summary>{title}</summary>
      {open && <Source id={id} />}
    </details>
  )
}
export function Discipline({ value }: { value?: S['Stage2BOutput'] | null }) {
  return (
    <section className="panel stack">
      <h2>
        <i>02</i>纪律与习惯提醒
      </h2>
      {!value ? (
        <p>等待计划核对完成</p>
      ) : value.retrieval_status === 'error' ? (
        <div className="alert bad">历史案例/提醒查询失败（不影响形态判断）{value.error_message}</div>
      ) : value.retrieval_status === 'empty' ? (
        <p>暂无相关提醒</p>
      ) : (
        <>
          {value.reminders.map((r) => (
            <div key={r.profile_version_id}>
              <b>{r.template_text}</b>
              <p>
                {r.occurrence_count} 次 · {r.window_start.slice(0, 10)} 至 {r.window_end.slice(0, 10)}
              </p>
              {r.source_review_refs.map((s) => (
                <CaseLink
                  key={s.review_version_id}
                  id={s.review_version_id}
                  title={s.symbol + ' · ' + s.trade_date}
                />
              ))}
            </div>
          ))}
          {value.similar_cases.map((c) => (
            <CaseLink
              key={c.review_version_id}
              id={c.review_version_id}
              title={c.symbol + ' · ' + label(c.pattern_type) + ' · ' + c.match_reasons.join('，')}
            />
          ))}
        </>
      )}
    </section>
  )
}
export function Results({
  snapshot,
  version,
  jump,
}: Jump & { snapshot?: S['Snapshot']; version: S['Version'] }) {
  const combined = snapshot?.stages.stage2_combined
  const blind = snapshot?.stages.stage1,
    a = snapshot?.stages.stage2a_clarified ?? snapshot?.stages.stage2a ?? combined
  const text = (t?: string | null) => <Refs text={t} jump={jump} />
  return (
    <div className="stack">
      <section className="panel stack">
        <h2>
          <i>01</i>形态与计划核对
        </h2>
        {!blind && <Empty>暂无已验证的盲审结果</Empty>}
        {blind && (
          <>
            <details open={!a}>
              <summary>查看独立盲审（Stage 1）</summary>
              <b>
                {label(blind.pattern.name)} · {label(blind.pattern.structure_status)} ·{' '}
                {label(blind.trend_context.regime)}
              </b>
              <p>{text(blind.trend_context.summary)}</p>
              {citations(blind.trend_context.evidence_refs, jump)}
              {blind.pattern.components.map((c, i) => (
                <div key={i}>
                  {label(c.label)} {c.price} {text(c.bar_ref)}
                </div>
              ))}
              <p>{text(blind.pattern.key_level_behavior)}</p>
              {blind.pattern.data_gaps.map((g) => (
                <p key={g}>{text(g)}</p>
              ))}
              {citations(
                blind.references.map((r) => r.ref_id),
                jump,
              )}
            </details>
          </>
        )}
        {a && (
          <div>
            <h3>PA 形态结论</h3>
            <strong>
              {label(a.pattern_verdict.final_pattern_name)} ·{' '}
              {label(a.pattern_verdict.final_structure_status)}
            </strong>
            <p>{text(a.pattern_verdict.objective_delta_reason)}</p>
            {citations(a.pattern_verdict.new_evidence_or_rule_refs, jump)}
          </div>
        )}
        {blind && (
          <>
            {(
              [
                ['盲审支持依据', blind.pattern.supporting_reasons],
                ['盲审反对依据', blind.pattern.counter_reasons],
              ] as const
            ).map(([title, items]) => (
              <div key={title}>
                <h3>{title}</h3>
                {!items.length && <p>暂无</p>}
                {items.map((item, i) => (
                  <div key={i}>
                    {text(item.text)}
                    {citations(item.evidence_refs, jump)}
                  </div>
                ))}
              </div>
            ))}
          </>
        )}
        {a && (
          <>
            <h3>逐条计划条件</h3>
            <table>
              <tbody>
                {a.conditions.map((c) => (
                  <tr key={c.condition_id}>
                    <td>
                      <b>{text(c.description)}</b>
                      <p>{text(c.explanation)}</p>
                      <small>程序复算 · {text(c.program_fact_check)}</small>
                      {citations(c.evidence_refs, jump)}
                    </td>
                    <td>
                      <Badge value={c.status} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            <h3>
              行动建议 <small>非计划硬条件</small>
            </h3>
            {!a.advice.length && <p>暂无附加建议</p>}
            {a.advice.map((item, i) => (
              <div key={i}>
                {text(item.text)}
                {citations(item.evidence_refs, jump)}
              </div>
            ))}
            {citations(
              a.references.map((r) => r.ref_id),
              jump,
            )}
          </>
        )}
      </section>
      <Discipline value={snapshot?.stages.stage2b ?? combined?.discipline} />
      <section className="panel stack">
        <h2>
          <i>03</i>程序风险参考
        </h2>
        <Risk value={version} />
        <small>
          版本资金快照 {version.account_equity_snapshot ?? '—'} USD · 风险上限{' '}
          {version.max_risk_pct_snapshot ?? '—'}%
        </small>
      </section>
    </div>
  )
}
export function Trace({ snapshot, jump, close }: Jump & { snapshot: S['Snapshot']; close: () => void }) {
  return (
    <Drawer title="工具与压缩轨迹" close={close}>
      {snapshot.tools.map((t) => (
        <article key={t.id}>
          <b>
            {label(t.stage)} · {label(t.tool_name)}
          </b>{' '}
          <Badge value={t.status} />
          <p>
            {t.latency_ms} ms · <Refs text={t.gap_reason} jump={jump} />
          </p>
          <Refs text={t.args_json} jump={jump} />
          <p>
            <Refs text={t.impact_note} jump={jump} />
          </p>
          {citations(
            parse<string[]>(t.result_refs_json, []).map(
              (r) => snapshot.evidence.bars.find((b) => b.id === r)?.bar_ref ?? r,
            ),
            jump,
          )}
        </article>
      ))}
      <h3>模型用量</h3>
      {snapshot.calls.map((c) => (
        <p key={c.call_id}>
          {c.purpose} · 输入 {c.actual_input_tokens ?? '—'} / 输出 {c.actual_output_tokens ?? '—'} Token ·{' '}
          {c.status}
        </p>
      ))}
      <h3>保留事实</h3>
      {snapshot.outputs.map((o) => {
        const data = parse(o.sanitized_input_json, {
          estimated_input_tokens: 0,
          folded: false,
          kept: 0,
          messages: [] as { content: string }[],
          record_map: {},
        })
        return (
          <details key={o.id}>
            <summary>
              {label(o.stage)} · {o.validation_status}
            </summary>
            {o.raw_output_json && (
              <details>
                <summary>查看模型原始输出</summary>
                <pre>
                  <Refs text={o.raw_output_json} jump={jump} />
                </pre>
              </details>
            )}
            {data.messages && (
              <>
                <p>
                  估算 {data.estimated_input_tokens} Token · {Object.keys(data.record_map ?? {}).length}{' '}
                  根输入 · 最近保留 {data.kept} 根 · {data.folded ? '已折叠工具原文' : '未折叠'}
                </p>
                <pre>
                  <Refs text={data.messages[1]?.content} jump={jump} />
                </pre>
              </>
            )}
          </details>
        )
      })}
    </Drawer>
  )
}
