import { createRoot } from 'react-dom/client'
import { BrowserRouter, Routes, Route, NavLink, Link, Navigate } from 'react-router'
import { QueryClientProvider } from '@tanstack/react-query'
import {
  ChartNoAxesCombined,
  Wallet,
  LayoutGrid,
  NotebookTabs,
  ListChecks,
  FlaskConical,
} from 'lucide-react'
import { cache, useBudget } from './lib/api'
import { Overview } from './Overview'
import { PlanForm } from './PlanForm'
import { lazy, Suspense } from 'react'
const Workbench = lazy(() => import('./Workbench').then((m) => ({ default: m.Workbench })))
import { Imports, Budget, Reconciliations, Evaluations } from './Library'
import './style.css'

function Shell() {
  const { data: b, error } = useBudget()
  return (
    <>
      <header>
        <div className="top">
          <Link className="brand" to="/">
            <span>
              <ChartNoAxesCombined size={23} />
            </span>
            交易纪律助手
          </Link>
          <nav>
            {(
              [
                ['/', '计划总览', LayoutGrid],
                ['/imports', '规则与复盘', NotebookTabs],
                ['/reconciliations', '执行对账', ListChecks],
                ['/budget', '预算管理', Wallet],
                ['/evals', '离线评测', FlaskConical],
              ] as const
            ).map(([url, text, Icon]) => (
              <NavLink key={url} to={url}>
                <Icon size={16} />
                {text}
              </NavLink>
            ))}
          </nav>
          <Link
            to="/budget"
            className="balances"
            title={error?.message || b?.billing_month + ' 当月可用额度'}
          >
            {(['daily', 'eval'] as const).map((k) => (
              <div key={k}>
                <span>
                  {k === 'daily' ? '日常' : '评测'}可用{' '}
                  <b>{b ? '$' + (b[k].remaining_micro_usd / 1e6).toFixed(4) : '—'}</b>
                </span>
                <meter
                  min={0}
                  max={(k === 'daily' ? b?.daily_cap_micro_usd : b?.eval_cap_micro_usd) || 1}
                  value={b?.[k].remaining_micro_usd || 0}
                />
              </div>
            ))}
          </Link>
        </div>
      </header>
      <main>
        {b && b.daily.remaining_micro_usd <= 0 && (
          <div className="alert bad">
            日常预算已耗尽，仍可编辑计划、查看历史及登记执行。<Link to="/budget">管理预算</Link>
          </div>
        )}
        <Routes>
          <Route path="/" element={<Overview />} />
          <Route path="/plans/new" element={<PlanForm />} />
          <Route
            path="/plans/:planId"
            element={
              <Suspense fallback={<p>读取工作台…</p>}>
                <Workbench />
              </Suspense>
            }
          />
          <Route path="/imports" element={<Imports />} />
          <Route path="/reconciliations" element={<Reconciliations />} />
          <Route path="/budget" element={<Budget />} />
          <Route path="/evals" element={<Evaluations />} />
          <Route path="*" element={<Navigate to="/" />} />
        </Routes>
      </main>
    </>
  )
}
createRoot(document.getElementById('root')!).render(
  <QueryClientProvider client={cache}>
    <BrowserRouter>
      <Shell />
    </BrowserRouter>
  </QueryClientProvider>,
)
