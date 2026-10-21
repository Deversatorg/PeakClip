import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'

// Точка «идёт нарезка» в шапке читает GET /api/jobs/active через shared/api/jobs.
// Что она делает с исходами, не должно было измениться при выносе запроса:
// ответ не-OK — «идущего нет», обрыв сети и тело не JSON — оставить как было.

type UseRunActive = (enabled?: boolean) => { active: boolean; jobId: string | null }
let useRunActive: UseRunActive
let answers: (Response | Error)[]

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status })

beforeEach(async () => {
  answers = []
  vi.resetModules()
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => {
      const next = answers.shift()
      if (!next) throw new Error('нет подготовленного ответа')
      if (next instanceof Error) throw next
      return next
    }),
  )
  Object.defineProperty(document, 'hidden', { configurable: true, get: () => false })
  ;({ useRunActive } = await import('./useRunActive'))
})

afterEach(() => {
  vi.unstubAllGlobals()
})

/** Вернулись во вкладку: шапка спрашивает сервер ещё раз. */
const recheck = () =>
  act(async () => {
    document.dispatchEvent(new Event('visibilitychange'))
  })

/** Дать цепочке промисов после ответа дойти до конца. */
const settle = () =>
  act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0))
  })

it('идущее задание: точка включена, номер прогона из job_id', async () => {
  answers.push(json({ job: { job_id: 'j1', kind: 'run' } }))
  const { result, unmount } = renderHook(() => useRunActive())
  await vi.waitFor(() => expect(result.current).toEqual({ active: true, jobId: 'j1' }))
  unmount()
})

it('идущего нет (в том числе у гостя) — точка выключена', async () => {
  answers.push(json({ job: { job_id: 'j1' } }), json({ job: null }))
  const { result, unmount } = renderHook(() => useRunActive())
  await vi.waitFor(() => expect(result.current.active).toBe(true))
  await recheck()
  await vi.waitFor(() => expect(result.current).toEqual({ active: false, jobId: null }))
  unmount()
})

it('ответ не-OK читается как «идущего нет»', async () => {
  answers.push(json({ job: { job_id: 'j1' } }), new Response('Internal Server Error', { status: 500 }))
  const { result, unmount } = renderHook(() => useRunActive())
  await vi.waitFor(() => expect(result.current.active).toBe(true))
  await recheck()
  await vi.waitFor(() => expect(result.current.active).toBe(false))
  unmount()
})

it('обрыв сети и тело не JSON оставляют прежнее', async () => {
  answers.push(json({ job: { job_id: 'j1' } }), new TypeError('Failed to fetch'), new Response('<html>Bad Gateway</html>', { status: 200 }))
  const { result, unmount } = renderHook(() => useRunActive())
  await vi.waitFor(() => expect(result.current.active).toBe(true))
  await recheck()
  await vi.waitFor(() => expect(fetch).toHaveBeenCalledTimes(2))
  await settle()
  expect(result.current).toEqual({ active: true, jobId: 'j1' })
  await recheck()
  await vi.waitFor(() => expect(fetch).toHaveBeenCalledTimes(3))
  await settle()
  expect(result.current).toEqual({ active: true, jobId: 'j1' })
  unmount()
})

it('два слушателя — один запрос', async () => {
  answers.push(json({ job: { job_id: 'j1' } }))
  const first = renderHook(() => useRunActive())
  const second = renderHook(() => useRunActive())
  await vi.waitFor(() => expect(second.result.current.active).toBe(true))
  expect(fetch).toHaveBeenCalledTimes(1)
  first.unmount()
  second.unmount()
})
