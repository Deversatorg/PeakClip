import { afterEach, expect, it, vi } from 'vitest'
import type { ActiveReply, StateReply } from '../../shared/api/jobs'
import type { ActiveJob, JobStatus } from '../../shared/api/jobTypes'
import { rememberRun, WATCH_KEY } from '../../shared/storage/runMark'
import { READ_TIMEOUT_MS } from '../../shared/api/jobs'
import { browserDeps, RunStore } from './runStore'

const deferred = <T>() => {
  let resolve!: (value: T) => void
  const promise = new Promise<T>(r => { resolve = r })
  return { promise, resolve }
}
const account = { email: 'a@example.com' }
const job = { job_id: 'job-1', kind: 'run', status: 'running', queued_at: '2026-10-21T00:00:00Z',
  started_at: null, params: {} } as const
const active: ActiveReply = { kind: 'job', job: job as ActiveJob }
const state = (status: JobStatus['status'], log_total = 0): StateReply => ({
  kind: 'snapshot', data: { status, log_total, progress: { percent: 37 }, log_lines: [] } as unknown as JobStatus,
})

const stores: RunStore[] = []
const cleanup: Array<() => void> = []
const items = new Map<string, string>()
const storage = {
  getItem: (key: string) => items.get(key) ?? null,
  setItem: (key: string, value: string) => { items.set(key, value) },
  removeItem: (key: string) => { items.delete(key) },
  clear: () => items.clear(),
  key: (index: number) => [...items.keys()][index] ?? null,
  get length() { return items.size },
} satisfies Storage
afterEach(() => {
  cleanup.forEach(unsubscribe => unsubscribe())
  cleanup.length = 0
  stores.forEach(store => store.stopWatching())
  stores.length = 0
  storage.clear()
  vi.useRealTimers()
})

function makeStore(options: {
  active?: (signal: AbortSignal) => Promise<ActiveReply>
  job?: (id: string, from: number, signal: AbortSignal) => Promise<StateReply>
  account?: () => Promise<typeof account | null>
  signedOut?: () => void
} = {}) {
  const store = new RunStore({
    active: options.active ?? (async () => ({ kind: 'none' })),
    job: options.job ?? (async () => state('running')),
    account: options.account ?? (async () => account),
    signedOut: options.signedOut ?? (() => undefined),
    hidden: () => false,
    storage: () => storage,
    events: () => window,
    page: () => document,
  })
  stores.push(store)
  return store
}

it('две подписки делят один запрос активного задания', async () => {
  const answer = deferred<ActiveReply>()
  const get = vi.fn(() => answer.promise)
  const store = makeStore({ active: get })
  cleanup.push(store.subscribe(() => undefined), store.subscribe(() => undefined))
  await vi.waitFor(() => expect(get).toHaveBeenCalledOnce())
  answer.resolve(active)
  await vi.waitFor(() => expect(store.getSnapshot()).toMatchObject({ active: true, jobId: 'job-1' }))
  expect(get).toHaveBeenCalledOnce()
})

it('восстановление использует недавний ответ шапки до планового перезапроса', async () => {
  const get = vi.fn(async (): Promise<ActiveReply> => active)
  const store = makeStore({ active: get })
  const clock = vi.spyOn(Date, 'now').mockReturnValue(100_000)
  try {
    await store.discover()
    clock.mockReturnValue(106_000)
    expect(await store.recover()).toEqual({ kind: 'active', job })
    expect(get).toHaveBeenCalledOnce()
  } finally {
    clock.mockRestore()
  }
})

it('повторный монтаж подписчика не копит слушателей и запросы', async () => {
  const addWindow = vi.spyOn(window, 'addEventListener')
  const removeWindow = vi.spyOn(window, 'removeEventListener')
  const addDocument = vi.spyOn(document, 'addEventListener')
  const removeDocument = vi.spyOn(document, 'removeEventListener')
  try {
    const get = vi.fn(async (): Promise<ActiveReply> => ({ kind: 'none' }))
    const store = makeStore({ active: get })
    const first = store.subscribe(() => undefined)
    first()
    const second = store.subscribe(() => undefined)
    await vi.waitFor(() => expect(get).toHaveBeenCalledOnce())
    second()
    for (const name of ['peakclip:run', 'peakclip:account']) {
      expect(addWindow.mock.calls.filter(([event]) => event === name)).toHaveLength(2)
      expect(removeWindow.mock.calls.filter(([event]) => event === name)).toHaveLength(2)
    }
    expect(addDocument.mock.calls.filter(([event]) => event === 'visibilitychange')).toHaveLength(2)
    expect(removeDocument.mock.calls.filter(([event]) => event === 'visibilitychange')).toHaveLength(2)
  } finally {
    addWindow.mockRestore()
    removeWindow.mockRestore()
    addDocument.mockRestore()
    removeDocument.mockRestore()
  }
})

it('восстановление формы использует свежий ответ шапки', async () => {
  const get = vi.fn(async () => active)
  const store = makeStore({ active: get })
  cleanup.push(store.subscribe(() => undefined))
  await vi.waitFor(() => expect(store.getSnapshot().jobId).toBe('job-1'))
  expect(await store.recover()).toEqual({ kind: 'active', job: active.job })
  expect(get).toHaveBeenCalledOnce()
})

it('время запуска приходит из первого снимка, если POST не вернул дату', async () => {
  const started = '2026-10-22T12:34:00Z'
  const reply = state('running')
  if (reply.kind !== 'snapshot') throw new Error('expected snapshot')
  reply.data.job = { ...job, started_at: started } as ActiveJob
  const store = makeStore({ job: async () => reply })
  store.watch('job-1', null, () => undefined)
  await store.tick()
  expect(store.getSnapshot().startedAt).toBe(started)
})

it('после размонтирования и нового подписчика прерванный поиск запускается снова', async () => {
  const first = deferred<ActiveReply>()
  const get = vi.fn()
    .mockImplementationOnce(() => first.promise)
    .mockResolvedValueOnce(active)
  const store = makeStore({ active: get })
  const unsubscribe = store.subscribe(() => undefined)
  await vi.waitFor(() => expect(get).toHaveBeenCalledOnce())
  unsubscribe()
  cleanup.push(store.subscribe(() => undefined))
  await vi.waitFor(() => expect(get).toHaveBeenCalledTimes(2))
  first.resolve({ kind: 'none' })
  await vi.waitFor(() => expect(store.getSnapshot().jobId).toBe('job-1'))
})

it('поиск задания после смены аккаунта использует новый ответ', async () => {
  let current = account
  const get = vi.fn(async () => active)
  const store = makeStore({ active: get, account: async () => current })
  store.setOwner({ email: 'old@example.com' })
  current = account
  cleanup.push(store.subscribe(() => undefined))
  await vi.waitFor(() => expect(store.getSnapshot()).toMatchObject({ active: true, jobId: 'job-1', epoch: 1 }))
  expect(get).toHaveBeenCalledOnce()
})

it('наблюдение главной заменяет поиск задания для шапки', async () => {
  const get = vi.fn(async () => active)
  const read = vi.fn(async () => state('running', 3))
  const store = makeStore({ active: get, job: read })
  cleanup.push(store.subscribe(() => undefined), store.subscribe(() => undefined))
  await vi.waitFor(() => expect(get).toHaveBeenCalledOnce())
  store.watch('job-1', null, () => undefined)
  await store.tick()
  expect(read).toHaveBeenCalledOnce()
  expect(store.getSnapshot()).toMatchObject({ active: true, jobId: 'job-1', percent: 37, logFrom: 3 })
  expect(get).toHaveBeenCalledOnce()
})

it('смена владельца отменяет запрос и поздний ответ не возвращает чужой прогон', async () => {
  const answer = deferred<StateReply>()
  let signal!: AbortSignal
  const events = vi.fn()
  const store = makeStore({ job: async (_id, _from, s) => { signal = s; return answer.promise } })
  store.setOwner(account)
  store.watch('job-1', null, events)
  const pending = store.tick()
  store.setOwner({ email: 'b@example.com' })
  expect(signal.aborted).toBe(true)
  answer.resolve(state('done'))
  await pending
  expect(events).not.toHaveBeenCalled()
  expect(store.getSnapshot()).toMatchObject({ active: false, jobId: null })
  expect(store.getSnapshot().epoch).toBe(1)
})

it('повторный вход того же владельца сохраняет наблюдение', () => {
  const store = makeStore()
  store.setOwner(account)
  store.watch('job-1', null, () => undefined)
  store.setOwner({ email: account.email })
  expect(store.getSnapshot()).toMatchObject({ active: true, jobId: 'job-1', epoch: 0 })
})

it('событие другого прогона из профиля не меняет наблюдение главной', async () => {
  const get = vi.fn(async (): Promise<ActiveReply> => ({ kind: 'none' }))
  const store = makeStore({ active: get })
  store.setOwner(account)
  cleanup.push(store.subscribe(() => undefined))
  store.watch('job-1', null, () => undefined)
  window.dispatchEvent(new CustomEvent('peakclip:run', { detail: { jobId: 'other', active: false } }))
  window.dispatchEvent(new CustomEvent('peakclip:account', { detail: { account } }))
  await Promise.resolve()
  expect(store.getSnapshot()).toMatchObject({ active: true, jobId: 'job-1', epoch: 0 })
  expect(get).not.toHaveBeenCalled()
})

it('чужая метка стирается; свой законченный прогон восстанавливается один раз', async () => {
  const store = makeStore()
  store.setOwner(account)
  rememberRun(storage, 'foreign', 'someone-else')
  expect(await store.recover()).toEqual({ kind: 'none' })
  expect(storage.getItem(WATCH_KEY)).toBeNull()
  rememberRun(storage, 'finished', store.getSnapshot().owner)
  expect(await store.recover()).toEqual({ kind: 'finished', jobId: 'finished' })
  store.forget('finished')
  expect(await store.recover()).toEqual({ kind: 'none' })
})

it('поздний поиск пустого активного задания не стирает восстановленный итог', async () => {
  const answer = deferred<ActiveReply>()
  const store = makeStore({ active: () => answer.promise })
  store.setOwner(account)
  cleanup.push(store.subscribe(() => undefined))
  const recovered = state('done')
  if (recovered.kind !== 'snapshot') throw new Error('expected snapshot')
  store.adopt('finished', recovered.data)
  answer.resolve({ kind: 'none' })
  await store.discover()
  expect(store.getSnapshot()).toMatchObject({ jobId: 'finished', status: 'done', active: false })
})

it('позднее определение аккаунта не возвращает метку уже завершённого прогона', async () => {
  const response = deferred<typeof account>()
  const store = makeStore({ account: () => response.promise })
  store.watch('job-1', null, () => undefined)
  store.finish('job-1', 'done')
  response.resolve(account)
  await Promise.resolve()
  expect(storage.getItem(WATCH_KEY)).toBeNull()
})

it.each(['job', 'active'] as const)('P02: зависший GET (%s) кончается сроком, и опрос может идти дальше', async which => {
  vi.useFakeTimers()
  const seen: AbortSignal[] = []
  vi.stubGlobal('fetch', vi.fn((_url: string, init?: RequestInit) => new Promise((_, reject) => {
    const signal = init?.signal as AbortSignal
    seen.push(signal)
    signal.addEventListener('abort', () => reject(new DOMException('aborted', 'AbortError')))
  })))
  try {
    const outer = new AbortController()
    const reply = which === 'job' ? browserDeps.job('job-1', 0, outer.signal) : browserDeps.active(outer.signal)
    await vi.advanceTimersByTimeAsync(READ_TIMEOUT_MS - 1)
    expect(seen[0]?.aborted).toBe(false)
    await vi.advanceTimersByTimeAsync(2)
    await expect(reply).resolves.toEqual({ kind: 'failed', reason: 'timeout', status: 0 })
    expect(READ_TIMEOUT_MS).toBe(8_000)
  } finally { vi.unstubAllGlobals() }
})

it('баннер: конец прогона виден по «идущего нет», но не по отказу 401', async () => {
  const replies: ActiveReply[] = [{ kind: 'job', job: { ...job, title: 'Стрим' } as ActiveJob },
    { kind: 'none' }]
  const store = makeStore({ active: async () => replies.shift() ?? { kind: 'none' } })
  cleanup.push(store.subscribe(() => undefined))
  await store.discover()
  expect(store.getSnapshot()).toMatchObject({ active: true, jobId: 'job-1', title: 'Стрим', ended: null })
  await store.discover()
  expect(store.getSnapshot()).toMatchObject({ active: false, jobId: null, title: null, ended: 'job-1' })

  const refused = makeStore({ active: async () => replies.length ? replies.shift()!
    : { kind: 'failed', reason: 'status', status: 401 } })
  replies.push({ kind: 'job', job: job as ActiveJob })
  cleanup.push(refused.subscribe(() => undefined))
  await refused.discover()
  await refused.discover()
  expect(refused.getSnapshot()).toMatchObject({ active: false, ended: null })
})

it('баннер: конец наблюдаемого прогона и новая эпоха аккаунта', async () => {
  const store = makeStore({ job: async () => ({ kind: 'snapshot', data: { status: 'done', log_total: 0,
    progress: { percent: 100 }, log_lines: [], job: { title: 'Клипы' } } as unknown as JobStatus }) })
  cleanup.push(store.subscribe(() => undefined))
  cleanup.push(store.watch('job-2', null, () => undefined))
  await store.tick()
  expect(store.getSnapshot()).toMatchObject({ active: false, status: 'done', ended: 'job-2', title: 'Клипы' })
  store.setOwner({ email: 'b@example.com' })
  expect(store.getSnapshot()).toMatchObject({ ended: null, title: null, jobId: null })
})

it('P feaa8bb: 401 опроса или поиска просит перечитать аккаунт один раз за опрос', async () => {
  const signedOut = vi.fn()
  const store = makeStore({ signedOut, job: async () => ({ kind: 'signin' }),
    active: async () => ({ kind: 'failed', reason: 'status', status: 401 }) })
  cleanup.push(store.subscribe(() => undefined))
  await store.discover()
  expect(signedOut).toHaveBeenCalledTimes(1)
  cleanup.push(store.watch('job-1', null, () => undefined))
  await store.tick()
  await store.tick()
  expect(signedOut).toHaveBeenCalledTimes(2)
  // Пустой аккаунт после перечитывания — новая эпоха: опрос встаёт.
  store.setOwner(null, true)
  expect(store.getSnapshot()).toMatchObject({ active: false, jobId: null })
  await store.tick()
  expect(signedOut).toHaveBeenCalledTimes(2)
})

it('recovers a live job and retains its kind during the first poll', async () => {
  const live = { ...job, kind: 'stream' } as ActiveJob
  const store = makeStore({ active: async () => ({ kind: 'job', job: live }) })
  expect(await store.recover()).toEqual({ kind: 'active', job: live })
  expect(store.getSnapshot().jobKind).toBe('stream')
  store.watch(live.job_id, null, () => undefined, live.kind)
  await store.tick()
  expect(store.getSnapshot().jobKind).toBe('stream')
})
