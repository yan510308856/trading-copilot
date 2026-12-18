import createClient from 'openapi-fetch'
import { useEffect } from 'react'
import { QueryClient, useMutation, useQuery } from '@tanstack/react-query'
import type { paths, components } from './schema'

export type S = components['schemas']
export const api = createClient<paths>()
api.use({
  async onResponse({ response }) {
    if (!response.ok) {
      const body = await response.json().catch(() => null)
      const d = body?.detail
      throw new Error(
        response.status +
          ' · ' +
          (Array.isArray(d) ? d.map((x) => x.loc.join('.') + ' ' + x.msg).join(' · ') : d || '请求失败'),
      )
    }
  },
})
export async function read<T>(req: Promise<{ data?: T }>) {
  const { data } = await req
  if (data === undefined) throw new Error('接口未返回数据')
  return data
}
export const cache = new QueryClient({
  defaultOptions: { queries: { retry: 1, staleTime: 5000 }, mutations: { retry: false } },
})
export function useAction<T>(fn: () => Promise<T>, done?: (result: T) => void) {
  return useMutation({
    mutationFn: fn,
    onSuccess: async (data) => {
      await cache.invalidateQueries()
      done?.(data)
    },
  })
}
export const path = (plan_id: string) => ({ params: { path: { plan_id } } })
export const jobPath = (job_id: string) => ({ params: { path: { job_id } } })
export function usePlans() {
  return useQuery({
    queryKey: ['plans'],
    queryFn: () => read(api.GET('/api/plans')),
    refetchInterval: 15000,
  })
}
export function useBudget() {
  return useQuery({
    queryKey: ['budget'],
    queryFn: () => read(api.GET('/api/budget/current')),
    refetchInterval: 30000,
  })
}
export function getPlan(id: string) {
  return read(api.GET('/api/plans/{plan_id}', path(id)))
}
export function useReview(id?: string | null) {
  return useQuery({
    queryKey: ['review', id],
    enabled: !!id,
    refetchInterval: (q) => (q.state.data?.job.status === 'awaiting_clarification' ? 5000 : false),
    queryFn: () => read(api.GET('/api/reviews/{job_id}', jobPath(id!))),
  })
}
export const running = (status?: string) => ['queued', 'stage1', 'stage2'].includes(status ?? '')
export const events = [
  'job_status',
  'evidence_ready',
  'tool_call',
  'stage_saved',
  'clarification_requested',
  'budget_update',
  'terminal',
] as const
export function useStream(id: string | undefined, active: boolean) {
  useEffect(() => {
    if (!id || !active) return
    const source = new EventSource('/api/reviews/' + encodeURIComponent(id) + '/stream')
    const sync = () => {
      void cache.invalidateQueries({ queryKey: ['review', id] })
      void cache.invalidateQueries({ queryKey: ['plan'] })
      void cache.invalidateQueries({ queryKey: ['budget'] })
    }
    source.onopen = sync
    source.onerror = sync
    for (const event of events)
      source.addEventListener(event, () => {
        if (event === 'terminal' || event === 'clarification_requested') source.close()
        sync()
      })
    return () => source.close()
  }, [id, active])
}
