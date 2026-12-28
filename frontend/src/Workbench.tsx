import { useEffect, useRef, useState } from 'react'
import { useParams, Link } from 'react-router'
import { useQuery } from '@tanstack/react-query'
import { ClipboardPen, History, Play, Square, Workflow, Pencil } from 'lucide-react'
import {
  api,
  cache,
  path,
  jobPath,
  getPlan,
  read,
  running,
  useAction,
  useReview,
  useStream,
  useBudget,
  type S,
} from './lib/api'
import { Heading, ErrorBox, Badge, label, time, ConfirmCost } from './ui'
import { PlanForm } from './PlanForm'
import { Chart } from './Chart'
import { Alerts, Results, Trace } from './Results'
import { Execution, decisions } from './Execution'

function Clarify({
  question,
  jid,
  edit,
}: {
  question: S['Clarification']
  jid: string
  edit: (answer: S['Answer']) => void
}) {
  const [answer, set] = useState(''),
    [now, tick] = useState(Date.now())
  useEffect(() => {
    const timer = setInterval(() => tick(Date.now()), 1000)
    return () => clearInterval(timer)
  }, [])
  const remaining = Math.max(0, Math.ceil((Date.parse(question.expires_at) - now) / 1000))
  const body = { answer_text: answer, clarification_id: question.id, modifies_plan: false }
  const resume = useAction(() => read(api.POST('/api/reviews/{job_id}/clarify', { ...jobPath(jid), body })))
  return (
    <section className="panel stack">
      <h2>
        待澄清 ·{' '}
        {remaining
          ? Math.floor(remaining / 3600) +
            ' 时 ' +
            (Math.floor(remaining / 60) % 60) +
            ' 分 ' +
            (remaining % 60) +
            ' 秒'
          : '已过期'}
      </h2>
      <b>{question.question_text}</b>
      <textarea
        placeholder="说明原意，或填写需要修改的条件"
        value={answer}
        onChange={(e) => set(e.target.value)}
      />
      <div className="actions">
        <button
          className="primary"
          disabled={!answer.trim() || !remaining || resume.isPending}
          onClick={() => resume.mutate()}
        >
          仅澄清继续
        </button>
        <button
          disabled={!remaining || resume.isPending}
          onClick={() =>
            edit({ ...body, modifies_plan: true, answer_text: answer.trim() || '修改计划条件' })
          }
        >
          改版计划重审
        </button>
        <ConfirmCost>继续审查</ConfirmCost>
      </div>
      <ErrorBox error={resume.error} />
    </section>
  )
}
export function Workbench() {
  const id = useParams().planId!
  return <Desk key={id} id={id} />
}
function Desk({ id }: { id: string }) {
  const query = useQuery({
    queryKey: ['plan', id],
    queryFn: () => getPlan(id),
    refetchInterval: (q) => {
      const detail = q.state.data
      const status = detail?.reviews.find((r) => r.id === detail.plan.active_review_job_id)?.status
      return running(status) || status === 'awaiting_clarification' ? 5000 : false
    },
  })
  const detail = query.data
  const latest = detail?.versions[0]
  const [history, view] = useState<string>(),
    [versionId, select] = useState<string>()
  const activeId = detail?.plan.active_review_job_id ?? undefined
  const active = useReview(activeId)
  const pubId = detail?.plan.published_review_job_id
  const past = useReview(history ?? (pubId !== activeId ? pubId : null))
  const job = active.data?.job
  const live = running(job?.status)
  useStream(activeId, !!activeId && (!job || live))
  const [focus, setFocus] = useState<{ ref: string }>()
  const [modal, show] = useState(''),
    [record, setRecord] = useState<S['Recorded']>(),
    [editing, edit] = useState(false)
  const [question, ask] = useState<S['Answer']>()
  const [options, set] = useState<S['Start']>({ model_provider: 'deepseek', strategy_mode: 'fixed' })
  const budget = useBudget()
  const [inspectJob, inspect] = useState<string>()
  const savedRevision = useRef<{ body: string; id: string } | null>(null)
  const reset = () => {
    savedRevision.current = null
    inspect(undefined)
    view(undefined)
    select(undefined)
    setFocus(undefined)
    show('')
  }
  const launch = () => read(api.POST('/api/plans/{plan_id}/reviews', { ...path(id), body: options }))
  const start = useAction(launch, reset)
  const cancel = useAction(() => read(api.POST('/api/reviews/{job_id}/cancel', jobPath(activeId!))))
  const version = detail?.versions.find((v) => v.id === versionId) ?? latest
  if (!detail || !version) return query.error ? <ErrorBox error={query.error} /> : <p>正在读取计划…</p>
  const archived = !!history || version !== latest
  const pending = active.data?.clarifications.find((c) => c.status === 'pending')
  const previous =
    !archived && pubId && pubId !== activeId && past.data?.job.id === pubId ? past.data : undefined
  const current = archived ? (history ? past.data : undefined) : active.data

  const showingPrior =
    previous && !pending && current?.job.status !== 'partial_stage1_only' && inspectJob !== activeId
  const shown = showingPrior ? previous : current

  const jump = (ref: string) => {
    setFocus({ ref })
    show('')
  }
  const progress = current?.job.status
  const index =
    progress === 'completed'
      ? 4
      : current?.stages.stage2a
        ? 3
        : progress === 'stage2'
          ? 2
          : progress === 'stage1'
            ? 1
            : 0
  const blocked = start.isPending || (!!budget.data && budget.data.daily.remaining_micro_usd <= 0)
  if (editing)
    return (
      <PlanForm
        detail={detail}
        onClose={() => {
          reset()
          edit(false)
          ask(undefined)
        }}
        onSave={
          modal === 'restart'
            ? async (plan) => {
                if (question)
                  await read(
                    api.POST('/api/reviews/{job_id}/clarify', {
                      ...jobPath(activeId!),
                      body: { ...question, plan_version: plan },
                    }),
                  )
                else {
                  const body = JSON.stringify(plan)
                  if (savedRevision.current?.body !== body) {
                    const saved = await read(
                      api.POST('/api/plans/{plan_id}/versions', { ...path(id), body: plan }),
                    )
                    savedRevision.current = { body, id: saved.plan_version.id }
                  } else if (savedRevision.current.id !== detail.plan.current_version_id) {
                    throw new Error('当前计划版本已变化，请返回工作台核对后重审。')
                  }
                  try {
                    await launch()
                  } catch (error) {
                    await cache.invalidateQueries({ queryKey: ['plan', id] })
                    throw new Error(
                      '新版本已保存，审查启动失败。' +
                        (error instanceof Error ? error.message : '请检查任务状态。'),
                    )
                  }
                }
                reset()
                ask(undefined)
                edit(false)
              }
            : undefined
        }
      />
    )
  return (
    <>
      <Link to="/">← 计划总览</Link>
      <Heading
        title={detail.plan.symbol + '  /  v' + version.version_no}
        sub={label(version.claimed_pattern) + ' · ' + time(version.created_at)}
      >
        {archived ? (
          <button onClick={reset}>返回当前版本</button>
        ) : (
          <>
            <button
              onClick={() => {
                show('')
                edit(true)
              }}
            >
              <Pencil />
              修改计划
            </button>
            <button
              onClick={() => {
                setRecord(undefined)
                show('execution')
              }}
            >
              <ClipboardPen />
              执行登记
            </button>
          </>
        )}
      </Heading>
      <section className="panel stack">
        <div className="between">
          <b>{version.original_intent_text}</b>
          <div className="actions">
            {progress && <Badge value={progress} />}{' '}
            {shown && (
              <button onClick={() => show('trace')}>
                <Workflow />
                工具与压缩轨迹
              </button>
            )}
          </div>
        </div>
        <details>
          <summary>查看原始计划及条件</summary>
          <p>{version.buy_reason}</p>买价 {version.planned_entry_price ?? '—'} · 上限{' '}
          {version.max_entry_price ?? '—'} · 止损 {version.stop_loss_price ?? '—'} ·{' '}
          {version.planned_shares ?? '—'} 股
          {[
            version.entry_conditions_json,
            version.invalidation_conditions_json,
            version.exit_conditions_json,
          ].map((group, i) => (
            <p key={i}>
              {['入场', '失效', '退出'][i]} ·{' '}
              {group
                ?.map((c) =>
                  [c.text, c.requires_close ? '收盘确认' : '', c.operator, c.threshold_price].join(' '),
                )
                .join('；') || '未填写'}
            </p>
          ))}
        </details>
        {!archived && (
          <div className="actions">
            <select
              aria-label="模型"
              value={options.model_provider}
              onChange={(e) =>
                set({ ...options, model_provider: e.target.value as S['Start']['model_provider'] })
              }
            >
              <option value="deepseek">DeepSeek Flash</option>
              <option value="openai">GPT-4o-mini</option>
            </select>
            <select
              aria-label="策略"
              value={options.strategy_mode}
              onChange={(e) =>
                set({ ...options, strategy_mode: e.target.value as S['Start']['strategy_mode'] })
              }
            >
              <option value="fixed">固定流程</option>
              <option value="agent">Agent 自主</option>
              <option value="native_agent">原生工具调用</option>
            </select>
            <button className="primary" disabled={blocked} onClick={() => start.mutate()}>
              <Play />
              {start.isPending ? '预拉取行情…' : activeId ? '同版重审' : '发起审查'}
            </button>
            {(live || pending) && (
              <button className="danger" disabled={cancel.isPending} onClick={() => cancel.mutate()}>
                <Square />
                取消本次审查
              </button>
            )}
            <button
              disabled={blocked}
              onClick={() => {
                show('restart')
                edit(true)
              }}
            >
              修改计划并重审
            </button>
            <ConfirmCost>审查</ConfirmCost>
          </div>
        )}
        {current && (
          <div className="progress">
            {['排队', '独立盲审', '计划核对', '纪律栏', '完成'].map((t, i) => (
              <span key={t} className={i <= index ? 'done' : ''}>
                {i + 1} {t}
              </span>
            ))}
          </div>
        )}
        <ErrorBox error={query.error ?? active.error ?? past.error ?? start.error ?? cancel.error} />
      </section>
      {!archived && pending && activeId && (
        <Clarify
          key={pending.id}
          jid={activeId}
          question={pending}
          edit={(body) => {
            ask(body)
            show('restart')
            edit(true)
          }}
        />
      )}
      {previous && (
        <div className="alert">
          {live || pending ? '同版重审中' : '重审未完成'}，保留上次完整结论。
          <button
            onClick={() => {
              setFocus(undefined)
              if (pending || progress === 'partial_stage1_only') view(previous.job.id)
              else inspect(showingPrior ? activeId : undefined)
            }}
          >
            {showingPrior ? '查看本次进度与轨迹' : '查看上次完整结论'}
          </button>
        </div>
      )}
      {current && (
        <Alerts
          snapshot={current}
          jump={(ref) => {
            inspect(activeId)
            jump(ref)
          }}
        />
      )}
      <div className="desk">
        <div className="stickyBox">
          <Chart key={shown?.job.id} snapshot={shown} version={version} focus={focus} />
        </div>
        <div className="stack">
          {shown && (
            <small>
              {shown === previous ? '上次已发布审查' : archived ? '历史审查' : '本次审查'} ·{' '}
              {shown.job.model_name} · {time(shown.job.created_at)}
            </small>
          )}
          <Results snapshot={shown} version={version} jump={jump} />
        </div>
      </div>
      <section className="panel stack">
        <h2>
          <History />
          版本与历史审查
        </h2>
        {detail.versions.map((v) => (
          <details key={v.id}>
            <summary>
              v{v.version_no} · {time(v.created_at)} · {v.original_intent_text}
            </summary>
            <button
              onClick={() => {
                reset()
                select(v.id)
                window.scrollTo(0, 0)
              }}
            >
              查看版本
            </button>
            {detail.reviews
              .filter((r) => r.plan_version_id === v.id)
              .map((r) => (
                <div className="between" key={r.id}>
                  {time(r.created_at)} · {r.model_name} <Badge value={r.status} />
                  <button
                    onClick={() => {
                      reset()
                      select(v.id)
                      view(r.id)
                      window.scrollTo(0, 0)
                    }}
                  >
                    查看审查
                  </button>
                </div>
              ))}
          </details>
        ))}
        <h3>执行记录</h3>
        {detail.executions.map((r) => (
          <div className="between" key={r.id}>
            {time(r.created_at)} · {decisions[r.decision_type as keyof typeof decisions]}
            <button
              onClick={() => {
                setRecord(r)
                show('execution')
              }}
            >
              补充 / 发布复盘
            </button>
          </div>
        ))}
      </section>
      {modal === 'trace' && shown && (
        <Trace
          snapshot={current ?? shown}
          jump={(ref) => {
            inspect(activeId)
            jump(ref)
          }}
          close={() => show('')}
        />
      )}
      {modal === 'execution' && (
        <Execution
          id={id}
          version={version.id}
          review={shown?.job.id}
          record={record}
          close={() => show('')}
        />
      )}
    </>
  )
}
