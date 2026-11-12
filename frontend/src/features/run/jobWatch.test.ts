// @vitest-environment node
import { afterEach, expect, it, vi } from 'vitest'
import type { StateReply } from '../../shared/api/jobs'
import type { JobStatus } from '../../shared/api/jobTypes'
import { JobWatch, type WatchEvent } from './jobWatch'

const snapshot = (status: JobStatus['status'], log_total = 0): StateReply => ({
  kind: 'snapshot', data: { status, log_total, progress: { percent: 37 }, log_lines: [] } as unknown as JobStatus,
})
const failed: StateReply = { kind: 'failed', reason: 'status', status: 503 }
const deferred = <T>() => {
  let resolve!: (value: T) => void
  const promise = new Promise<T>(r => { resolve = r })
  return { promise, resolve }
}

let watches: JobWatch[] = []
afterEach(() => { watches.forEach(w => w.stop()); watches = []; vi.useRealTimers() })

function watch(fetch: (id: string, from: number, signal: AbortSignal) => Promise<StateReply>,
  emit: (event: WatchEvent) => void, hidden = () => false, current = () => true) {
  const w = new JobWatch({ fetch, emit, hidden, current })
  watches.push(w)
  return w
}

it('держит один запрос в полёте и передаёт следующий курсор журнала', async () => {
  vi.useFakeTimers()
  const first = deferred<StateReply>()
  const calls: number[] = []
  const emit = vi.fn()
  const w = watch(async (_id, from) => {
    calls.push(from)
    return calls.length === 1 ? first.promise : snapshot('running', 8)
  }, emit)
  w.start('job-1', 0)
  w.start('job-1', 0) // повторная подписка не создаёт второй интервал
  const tick = w.tick()
  await vi.advanceTimersByTimeAsync(3600)
  expect(calls).toEqual([0])
  first.resolve(snapshot('running', 4))
  await tick
  await w.tick()
  expect(calls).toEqual([0, 4])
  expect(w.cursor).toBe(8)
  expect(emit).toHaveBeenCalledTimes(2)
})

it('один цикл задания даёт ровно один GET за каждый такт после повторного start', async () => {
  vi.useFakeTimers()
  const fetch = vi.fn(async () => snapshot('running'))
  const w = watch(fetch, () => undefined)
  w.start('job-1', 0)
  w.start('job-1', 0)
  const perTick: number[] = []
  for (let i = 0; i < 3; i++) {
    const before = fetch.mock.calls.length
    await vi.advanceTimersByTimeAsync(1200)
    perTick.push(fetch.mock.calls.length - before)
  }
  expect(perTick).toEqual([1, 1, 1])
})

it('в фоне пропускает три такта, а возврат спрашивает сразу', async () => {
  vi.useFakeTimers()
  let hidden = true
  const fetch = vi.fn(async () => snapshot('running'))
  const w = watch(fetch, () => undefined, () => hidden)
  w.start('job-1', 0)
  await vi.advanceTimersByTimeAsync(3600)
  expect(fetch).not.toHaveBeenCalled()
  await vi.advanceTimersByTimeAsync(1200)
  expect(fetch).toHaveBeenCalledOnce()
  hidden = false
  await w.tick(true)
  expect(fetch).toHaveBeenCalledTimes(2)
})

it('три сбоя дают «нет связи», 401 предлагает вход один раз, успех оживляет', async () => {
  const replies: StateReply[] = [failed, failed, failed, { kind: 'signin' },
    { kind: 'signin' }, snapshot('running', 2), { kind: 'signin' }, { kind: 'gone' }]
  const events: WatchEvent[] = []
  const w = watch(async () => replies.shift()!, e => events.push(e))
  w.start('job-1', 0)
  for (let i = 0; i < 8; i++) await w.tick()
  expect(events.map(e => e.kind)).toEqual(['offline', 'signin', 'signin', 'snapshot', 'signin', 'gone'])
  expect(events.filter(e => e.kind === 'signin').map(e => e.first)).toEqual([true, false, true])
  expect(events.find(e => e.kind === 'snapshot')).toMatchObject({ recovered: true })
  expect(w.id).toBeNull()
})

it('отменяет запрос при остановке и отбрасывает запоздавший ответ другого владельца', async () => {
  const response = deferred<StateReply>()
  let signal!: AbortSignal
  const emit = vi.fn()
  let current = true
  const w = watch(async (_id, _from, s) => { signal = s; return response.promise }, emit,
    () => false, () => current)
  w.start('old', 1)
  const pending = w.tick()
  w.stop()
  expect(signal.aborted).toBe(true)
  response.resolve(snapshot('done'))
  await pending
  expect(emit).not.toHaveBeenCalled()

  const later = deferred<StateReply>()
  const next = watch(async () => later.promise, emit, () => false, () => current)
  next.start('old', 1)
  const second = next.tick()
  current = false
  later.resolve(snapshot('running'))
  await second
  expect(emit).not.toHaveBeenCalled()
})

it('publishing остаётся активным, окончательный статус останавливает таймер', async () => {
  const replies = [snapshot('publishing', 5), snapshot('done', 6)]
  const emit = vi.fn()
  const w = watch(async () => replies.shift()!, emit)
  w.start('job-1', 0)
  await w.tick()
  expect(w.id).toBe('job-1')
  await w.tick()
  expect(w.id).toBeNull()
  expect(emit).toHaveBeenCalledTimes(2)
})
