import { useEffect, useRef, useState } from 'react'
import {
  CandlestickSeries,
  HistogramSeries,
  createChart,
  createSeriesMarkers,
  LineStyle,
  type IChartApi,
  type ISeriesApi,
  type Time,
  type SeriesMarker,
} from 'lightweight-charts'
import { CandlestickChart, X } from 'lucide-react'
import type { S } from './lib/api'
import { Badge, Empty, label, time } from './ui'

function candle(b: S['Candle']) {
  return {
    time: b.trade_date,
    open: +b.open_price,
    close: +b.close_price,
    high: +b.high_price,
    low: +b.low_price,
  }
}

export function Chart({
  snapshot,
  version,
  focus,
}: {
  snapshot?: S['Snapshot']
  version: S['Version']
  focus?: { ref: string }
}) {
  const holder = useRef<HTMLDivElement>(null)
  const instance = useRef<{ chart: IChartApi; candles: ISeriesApi<'Candlestick'> } | null>(null)
  const [frame, setFrame] = useState('D')
  const [selected, pick] = useState<S['Candle']>()
  const e = snapshot?.evidence
  const bars =
    frame === 'W' && e?.derived_weeks ? e.derived_weeks : e?.bars.filter((b) => b.timeframe === frame)
  // 冻结数据具有稳定 ID，轮询产生的新对象不应重置视口。
  const dataKey = JSON.stringify([
    snapshot?.job.id,
    version.id,
    frame,
    bars?.map((b) => b.id ?? b),
    snapshot?.stages.stage1?.pattern.components,
  ])
  const target = e?.bars.find((b) => b.bar_ref === focus?.ref)
  useEffect(() => {
    pick(target)
    if (target) {
      setFrame(target.timeframe)
      holder.current?.scrollIntoView({ behavior: 'smooth', block: 'nearest' })
    }
  }, [target?.id, focus])
  useEffect(() => {
    if (!e || !holder.current) return
    if (!bars?.length) return
    const chart = createChart(holder.current, {
      autoSize: true,
      layout: { textColor: '#65758b', fontSize: 11 },
      grid: { vertLines: { color: '#f2f5f8' }, horzLines: { color: '#edf1f6' } },
      rightPriceScale: { borderVisible: false, scaleMargins: { top: 0.14, bottom: 0.26 } },
      timeScale: { borderColor: '#e7edf3', minBarSpacing: 2 },
    })
    const up = '#089881',
      down = '#df605c'
    const candles = chart.addSeries(CandlestickSeries, {
      upColor: up,
      downColor: down,
      wickUpColor: up,
      wickDownColor: down,
      borderVisible: false,
    })
    const volume = chart.addSeries(HistogramSeries, {
      priceFormat: { type: 'volume' },
      priceScaleId: 'volume',
      lastValueVisible: false,
      priceLineVisible: false,
    })
    volume.priceScale().applyOptions({ scaleMargins: { top: 0.84, bottom: 0 } })
    instance.current = { chart, candles }
    candles.setData(bars.map(candle))
    volume.setData(
      bars.map((b) => ({
        time: b.trade_date,
        value: b.volume,
        color: (+b.close_price >= +b.open_price ? up : down) + '55',
      })),
    )
    const points = frame === 'D' ? (e.expanded_swings ?? e.swings) : e.weekly_swings
    const marks: SeriesMarker<Time>[] = points.map((p) => ({
      time: p.trade_date,
      position: p.kind === 'high' ? 'aboveBar' : 'belowBar',
      shape: 'circle',
      size: p.status === 'confirmed' ? 0.55 : 0,
      color: p.kind === 'high' ? down : up,
      text: (p.status === 'candidate' ? '○ ' : '') + (p.kind === 'high' ? '高' : '低'),
    }))
    createSeriesMarkers(candles, marks)
    const line = (p: string | null | undefined, title: string, color: string) => {
      if (p) candles.createPriceLine({ price: +p, title, color, lineWidth: 1, lineStyle: LineStyle.Dashed })
    }
    line(version.planned_entry_price, '买价', '#4268d5')
    line(version.max_entry_price, '上限', '#a472d6')
    line(version.stop_loss_price, '止损', down)
    for (const c of snapshot.stages.stage1?.pattern.components ?? [])
      if (['neckline_high', 'support_level', 'support_touch'].includes(c.label))
        line(c.price, label(c.label), '#c38518')
    chart.timeScale().fitContent()
    chart.subscribeClick((p) => {
      if (p.time) pick(bars.find((b) => b.trade_date === p.time))
    })
    return () => {
      instance.current = null
      chart.remove()
    }
  }, [dataKey])

  useEffect(() => {
    if (!instance.current || !bars || !selected) return
    const { chart, candles } = instance.current
    const index = bars.findIndex((b) => b.trade_date === selected.trade_date)
    if (index < 0) return
    const bar = candle(bars[index])
    candles.update({ ...bar, color: '#3465fa', wickColor: '#3465fa' }, true)
    const scale = chart.timeScale()
    const range = scale.getVisibleLogicalRange() ?? { from: 0, to: bars.length }
    const offset = index - (range.from + range.to) / 2
    const start = performance.now()
    let animation = 0
    const center = (now: number) => {
      const t = 1 - Math.pow(1 - Math.min(1, Math.max(0, now - start) / 210), 3)
      scale.setVisibleLogicalRange({ from: range.from + offset * t, to: range.to + offset * t })
      if (t < 1) animation = requestAnimationFrame(center)
      else chart.setCrosshairPosition(bar.close, bar.time, candles)
    }
    animation = requestAnimationFrame(center)
    return () => {
      cancelAnimationFrame(animation)
      if (instance.current?.chart === chart) {
        candles.update(bar, true)
        chart.clearCrosshairPosition()
      }
    }
  }, [dataKey, selected, focus])
  return (
    <section className="panel stack chartPanel">
      <div className="between">
        <h2>
          <CandlestickChart />
          冻结行情
        </h2>
        <div className="tabs">
          {['D', 'W'].map((k) => (
            <button
              key={k}
              className={frame === k ? 'selected' : ''}
              onClick={() => {
                pick(undefined)
                setFrame(k)
              }}
            >
              {k === 'D' ? '日线' : '周线'}
            </button>
          ))}
        </div>
      </div>
      {snapshot && (
        <small>
          截止 {time(snapshot.job.cutoff_ts)} · {bars?.length} 根 · 原始价
          {frame === 'W' && e?.derived_weeks && ' · 冻结日线汇总（首尾周可能不完整，仅供查看）'}
        </small>
      )}
      <div className="relative">
        <div ref={holder} className="chart" hidden={!bars?.length} />
        {!bars?.length && (
          <Empty>
            {snapshot
              ? '本次冻结清单未包含该周期，未补入事后行情。'
              : '发起审查后，在此查看冻结行情与引用。'}
          </Empty>
        )}
        {selected && (
          <div className="quote">
            <div className="between">
              <b>{String(selected.bar_ref ?? '汇总至 ' + selected.trade_date)}</b>
              <button aria-label="关闭行情浮层" onClick={() => pick(undefined)}>
                <X />
              </button>
            </div>
            <Badge value={selected.bar_status} />
            <div className="two">
              开 {selected.open_price}
              <span>高 {selected.high_price}</span>
              <span>低 {selected.low_price}</span>
              <span>收 {selected.close_price}</span>
            </div>
            成交量 {selected.volume.toLocaleString()}
          </div>
        )}
      </div>
      {focus && !target && <small>当前清单中找不到该引用。</small>}
      <small>
        ● 已确认高低点　○ 候选高低点　<span className="text-blue-600">● 选中 K 线</span>
      </small>
      {e?.events.map((event) => (
        <details key={event.id}>
          <summary>{event.title}</summary>
          {event.summary}
          <p>
            {event.source_name} · {time(event.published_at)} {event.uncertainty_note}
          </p>
        </details>
      ))}
      <small>
        <a href="https://www.tradingview.com/" target="_blank" rel="noreferrer">
          TradingView Lightweight Charts™
        </a>{' '}
        © 2026 TradingView, Inc.
      </small>
    </section>
  )
}
