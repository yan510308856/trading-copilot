import {
  act,
  render,
  screen,
  fireEvent,
  within,
  cleanup,
  renderHook,
  waitFor,
} from '@testing-library/react'
import { describe, it, expect, vi, afterEach } from 'vitest'
import { Chart } from './Chart'
import { createChart } from 'lightweight-charts'
import { Workbench } from './Workbench'
import { Reconciliations } from './Library'
import { MemoryRouter, Routes, Route } from 'react-router'
import { QueryClientProvider } from '@tanstack/react-query'
import { Refs, Alerts, Results, Discipline } from './Results'
import { PlanForm, estimate } from './PlanForm'
import { api, cache, useStream, events, type S } from './lib/api'

vi.mock('lightweight-charts', () => ({
  createChart: vi.fn(),
  createSeriesMarkers: vi.fn(),
  CandlestickSeries: {},
  HistogramSeries: {},
  LineStyle: { Dashed: 2 },
}))

afterEach(() => {
  cleanup()
  cache.clear()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})
const ref = 'AAPL/D/2026-12-14'
const version: S['Version'] = {
  id: 'v1',
  version_no: 1,
  original_intent_text: '原始计划',
  buy_reason: '买入原因',
  entry_conditions_json: [],
  invalidation_conditions_json: [],
  created_at: '2026-12-14',
  risk_status: 'exceeded',
  estimated_loss_amount: '250',
  estimated_loss_pct: '2.5',
  risk_notes: '',
  account_equity_snapshot: '10000',
  max_risk_pct_snapshot: '1',
}
const snapshot: S['Snapshot'] = {
  job: {
    id: 'j',
    strategy_mode: 'fixed',
    status: 'partial_stage1_only',
    failure_reason: '分类或总预算不足',
    failure_stage: 'stage2',
    created_at: '',
    cutoff_ts: '',
    turns_used: 1,
    tool_calls_used: 1,
    plan_version_id: 'v1',
    model_name: 'offline',
    model_provider: 'offline',
  },
  evidence: { bars: [], swings: [], weekly_swings: [], events: [] },
  outputs: [],
  tools: [],
  calls: [],
  clarifications: [],
  stages: {
    stage1: {
      schema_version: '1.0',
      trend_context: { summary: '独立盲审内容', regime: 'range', evidence_refs: [ref] },
      pattern: {
        name: 'double_bottom',
        structure_status: 'candidate',
        components: [],
        key_level_behavior: '',
        supporting_reasons: [],
        counter_reasons: [],
        rule_version_ids: [],
        data_gaps: [],
      },
      references: [],
    },
  },
}

describe('工作台', () => {
  it('盲审知识卡引用以文本展示，只有行情引用触发图表定位', () => {
    const jump = vi.fn()
    const s: S['Snapshot'] = {
      ...snapshot,
      stages: {
        stage1: {
          ...snapshot.stages.stage1!,
          references: [{ item_kind: 'kb_chunk', ref_id: 'PA-DB-004', record_id: 'a'.repeat(64) }],
        },
      },
    }
    render(<Results snapshot={s} version={version} jump={jump} />)
    fireEvent.click(screen.getByText('PA-DB-004'))
    expect(jump).not.toHaveBeenCalled()
    fireEvent.click(screen.getByText(ref))
    expect(jump.mock.calls).toEqual([[ref]])
  })
  it('正文中每个引用都能重复触发相应定位', () => {
    const jump = vi.fn()
    render(<Refs text={'证据 ' + ref + ' 对比 MSFT/W/2026-12-11'} jump={jump} />)
    fireEvent.click(screen.getByText(ref))
    fireEvent.click(screen.getByText('MSFT/W/2026-12-11'))
    expect(jump.mock.calls).toEqual([[ref], ['MSFT/W/2026-12-11']])
  })
  it('纪律空态和错误有独立展示', () => {
    const value: S['Stage2BOutput'] = {
      schema_version: '1.0',
      retrieval_status: 'empty',
      error_message: null,
      similar_cases: [],
      reminders: [],
    }
    const { rerender } = render(<Discipline value={value} />)
    expect(screen.getByText('暂无相关提醒')).toBeTruthy()
    rerender(<Discipline value={{ ...value, retrieval_status: 'error', error_message: '离线失败' }} />)
    expect(screen.queryByText('暂无相关提醒')).toBeNull()
    expect(screen.getByText(/查询失败/).classList.contains('bad')).toBe(true)
  })
  it('三栏隔离，盲审可用且风险独立', () => {
    const s: S['Snapshot'] = {
      ...snapshot,
      stages: {
        ...snapshot.stages,
        stage2b: {
          schema_version: '1.0',
          retrieval_status: 'ok',
          error_message: null,
          similar_cases: [],
          reminders: [
            {
              profile_version_id: 'p',
              template_text: '纪律专属内容',
              occurrence_count: 3,
              source_review_refs: [],
              window_start: '2026-12-01T12:01:00Z',
              window_end: '2026-12-30T12:01:00Z',
              deviation_type: '提前',
            },
          ],
        },
      },
    }
    const { container } = render(<Results snapshot={s} version={version} jump={() => {}} />)
    const sections = container.querySelectorAll('section')
    expect(sections).toHaveLength(3)
    expect(within(sections[0]).getByText('独立盲审内容')).toBeTruthy()
    expect(sections[0].textContent).not.toContain('纪律专属内容')
    expect(sections[1].textContent).toContain('纪律专属内容')
    expect(sections[1].textContent).toContain('2026-12-01 至 2026-12-30')
    expect(sections[2].textContent).toContain('预计风险超过账户上限')
  })
  it('降级保留中断原因，并列原文和程序事实', () => {
    render(
      <Alerts
        snapshot={{
          ...snapshot,
          outputs: [
            {
              id: 'o',
              stage: 'stage2a',
              validation_status: 'failed_needs_manual',
              raw_output_json: '模型误判',
              validation_errors_json: '形成中不得确认',
              sanitized_input_json: '{}',
            },
          ],
        }}
      />,
    )
    for (const t of [/仅完成盲审.*预算不足/, /人工核对/, /模型误判/, /形成中不得确认/])
      expect(screen.getByText(t)).toBeTruthy()
    expect(screen.queryByText('已完成')).toBeNull()
  })
  it('修改股数和买价上限实时更新风险，保存不触发审查', async () => {
    const post = vi
      .spyOn((await import('./lib/api')).api, 'POST')
      .mockResolvedValue({ data: { plan: { id: 'demo' } }, response: new Response() })
    cache.setQueryData(['account'], { account_equity: '10000', default_max_risk_pct: '1' })
    render(
      <QueryClientProvider client={cache}>
        <MemoryRouter>
          <PlanForm />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    for (const [key, value] of [
      ['计划买价', '50'],
      ['止损价', '49'],
      ['计划股数', '100'],
    ])
      fireEvent.change(screen.getByLabelText(key), { target: { value } })
    expect(screen.getByText('$100.00')).toBeTruthy()
    expect(screen.queryByText(/超过账户上限/)).toBeNull()
    fireEvent.change(screen.getByLabelText(/买价上限/), { target: { value: '51.50' } })
    expect(screen.getByText('$250.00')).toBeTruthy()
    expect(screen.getByText('2.50%')).toBeTruthy()
    expect(screen.getByText(/超过账户上限/)).toBeTruthy()
    for (const [key, value] of [
      ['标的代码', 'AAPL'],
      ['原话意图', '等收盘'],
      ['买入理由', '测试'],
    ])
      fireEvent.change(screen.getByLabelText(key), { target: { value } })
    fireEvent.click(screen.getByText('保存交易计划'))
    await waitFor(() => expect(post).toHaveBeenCalledTimes(1))
    expect(post.mock.calls[0][0]).toBe('/api/plans')
    expect(
      estimate({ ...version, planned_entry_price: '12', stop_loss_price: '13', planned_shares: 10 })
        .risk_status,
    ).toBe('uncalculable')
  })
  it('SSE 监听七类事件，断开/恢复时同步快照，切换任务关闭旧连接', async () => {
    const sources: Fake[] = []
    class Fake extends EventTarget {
      onerror?: () => void
      onopen?: () => void
      close = vi.fn()
      constructor() {
        super()
        sources.push(this)
      }
    }
    vi.stubGlobal('EventSource', Fake)
    const spy = vi.spyOn(cache, 'invalidateQueries')
    const { rerender } = renderHook((id: string) => useStream(id, true), { initialProps: 'one' })
    expect(events).toHaveLength(7)
    sources[0].onerror?.()
    sources[0].onopen?.()
    await waitFor(() =>
      expect(spy.mock.calls.filter(([f]) => f?.queryKey?.[0] === 'review')).toHaveLength(2),
    )
    rerender('two')
    expect(sources[0].close).toHaveBeenCalled()
    sources[1].dispatchEvent(new Event('terminal'))
    expect(sources[1].close).toHaveBeenCalled()
  })
})

it.each(['abc', '-', 'NaN', 'Infinity', '1e'])('非法价格 %s 不会中断预览', (price) => {
  const plan = { ...version, planned_entry_price: '50', stop_loss_price: '49', planned_shares: 100 }
  for (const field of ['planned_entry_price', 'stop_loss_price', 'max_entry_price']) {
    expect(estimate({ ...plan, [field]: price })).toEqual({
      estimated_loss_amount: null,
      estimated_loss_pct: null,
      risk_status: 'uncalculable',
    })
  }
  expect(estimate(plan, { account_equity: price, default_max_risk_pct: '1' }).risk_status).toBe(
    'uncalculable',
  )
})

it('合并结果回退展示核对和纪律栏', () => {
  const combined: S['CombinedOutput'] = {
    schema_version: '1.0',
    pattern_verdict: {
      final_pattern_name: 'double_bottom',
      final_structure_status: 'candidate',
      unchanged_from_stage1: true,
      objective_delta_reason: '合并核对结果',
      new_evidence_or_rule_refs: [],
    },
    conditions: [],
    advice: [],
    references: [],
    clarification_question: null,
    discipline: {
      schema_version: '1.0',
      retrieval_status: 'empty',
      error_message: null,
      reminders: [],
      similar_cases: [],
    },
  }
  render(
    <Results
      snapshot={{ ...snapshot, stages: { stage2_combined: combined } }}
      version={version}
      jump={() => {}}
    />,
  )
  expect(screen.getByText('合并核对结果')).toBeTruthy()
  expect(screen.getByText('暂无相关提醒')).toBeTruthy()
})

it('轮询与两种选中方式复用图表，平移保持缩放，卸载时释放', () => {
  const scale = {
    fitContent: vi.fn(),
    getVisibleLogicalRange: () => ({ from: 3, to: 15 }),
    setVisibleLogicalRange: vi.fn(),
  }
  const series = { setData: vi.fn(), update: vi.fn(), priceScale: () => ({ applyOptions: vi.fn() }) }
  const chart = {
    addSeries: () => series,
    subscribeClick: vi.fn(),
    timeScale: () => scale,
    remove: vi.fn(),
    setCrosshairPosition: vi.fn(),
    clearCrosshairPosition: vi.fn(),
  }
  vi.mocked(createChart).mockReturnValue(chart as unknown as ReturnType<typeof createChart>)
  vi.stubGlobal('requestAnimationFrame', (fn: FrameRequestCallback) => {
    fn(performance.now() + 300)
    return 1
  })
  vi.stubGlobal('cancelAnimationFrame', vi.fn())
  const bar: S['Bar'] = {
    id: 'a',
    bar_ref: ref,
    timeframe: 'D',
    trade_date: '2026-12-14',
    open_price: '9',
    high_price: '11',
    low_price: '8',
    close_price: '10',
    volume: 1,
    bar_status: 'final',
  }
  const s = {
    ...snapshot,
    evidence: {
      ...snapshot.evidence,
      bars: [bar, { ...bar, id: 'b', trade_date: '2026-12-15', bar_ref: 'AAPL/D/2026-12-15' }],
    },
  }
  const { rerender, unmount, container } = render(<Chart snapshot={s} version={version} />)
  const holder = container.querySelector('.chart')!
  holder.scrollIntoView = vi.fn()
  rerender(<Chart snapshot={structuredClone(s)} version={{ ...version }} focus={{ ref }} />)
  expect(scale.setVisibleLogicalRange).toHaveBeenLastCalledWith({ from: -6, to: 6 })
  expect(chart.setCrosshairPosition).toHaveBeenCalledWith(10, bar.trade_date, series)
  act(() => chart.subscribeClick.mock.calls[0][0]({ time: '2026-12-15' }))
  expect(screen.getByText('AAPL/D/2026-12-15')).toBeTruthy()
  fireEvent.click(screen.getByLabelText('关闭行情浮层'))
  expect(createChart).toHaveBeenCalledTimes(1)
  expect(scale.fitContent).toHaveBeenCalledTimes(1)
  expect(chart.remove).not.toHaveBeenCalled()
  unmount()
  expect(chart.remove).toHaveBeenCalledTimes(1)
})

it('改版后启动失败保留表单，再次提交相同内容只重试审查', async () => {
  const plan = {
    id: 'p',
    symbol: 'AAPL',
    current_version_id: 'v1',
    active_review_job_id: null,
    published_review_job_id: null,
    updated_at: '',
  }
  const detail = { plan, versions: [version], reviews: [], executions: [], published_review: null }
  cache.setQueryData(['plan', 'p'], detail)
  cache.setQueryData(['account'], { account_equity: '10000', default_max_risk_pct: '1' })
  cache.setQueryData(['budget'], { daily: { remaining_micro_usd: 100 } })
  const saved = { ...version, id: 'v2', version_no: 2 }
  vi.spyOn(api, 'GET').mockResolvedValue({
    data: { ...detail, plan: { ...plan, current_version_id: 'v2' }, versions: [saved, version] },
    response: new Response(),
  })
  const post = vi
    .spyOn(api, 'POST')
    .mockResolvedValueOnce({ data: { plan_version: saved }, response: new Response() })
    .mockRejectedValue(new Error('离线模拟失败'))
  render(
    <QueryClientProvider client={cache}>
      <MemoryRouter initialEntries={['/plans/p']}>
        <Routes>
          <Route path="/plans/:planId" element={<Workbench />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  fireEvent.click(screen.getByText('修改计划并重审'))
  fireEvent.click(screen.getByText('保存新版并重审'))
  expect(await screen.findByText(/新版本已保存，审查启动失败/)).toBeTruthy()
  fireEvent.click(screen.getByText('保存新版并重审'))
  await waitFor(() =>
    expect(post.mock.calls.map((call) => call[0])).toEqual([
      '/api/plans/{plan_id}/versions',
      '/api/plans/{plan_id}/reviews',
      '/api/plans/{plan_id}/reviews',
    ]),
  )
  await screen.findByText(/新版本已保存，审查启动失败/)
})

it('对账页一次读取执行清单，显示正负股数差异', async () => {
  const get = vi
    .spyOn(api, 'GET')
    .mockImplementation(async (url) => ({
      data:
        url === '/api/executions'
          ? [20, -10].map((delta) => ({
              id: String(delta),
              plan_id: 'p',
              symbol: 'AAPL',
              decision_type: 'ordered_as_planned',
              planned_shares: 100,
              actual_shares: 100 + delta,
              shares_delta: delta,
            }))
          : [],
      response: new Response(),
    }))
  render(
    <QueryClientProvider client={cache}>
      <MemoryRouter>
        <Reconciliations />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  expect(await screen.findByText(/多 20 股/)).toBeTruthy()
  expect(screen.getByText(/少 10 股/)).toBeTruthy()
  expect(get.mock.calls.map((call) => call[0]).sort()).toEqual(['/api/executions', '/api/reconciliations'])
})
