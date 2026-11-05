import { expect, it, vi } from 'vitest'
import { createHistoryOpen } from './historyOpen'
import type { JobStatus } from '../../shared/api/jobTypes'
import type { StateReply } from '../../shared/api/jobs'

const snapshot = (run: string): StateReply => ({ kind: 'snapshot', data: {
  status: 'done', run_id: run, clips: [{ candidate_id: 'c1' }], progress: {},
  log_lines: [], log_total: 0, plot_url: null, error: null, run_status: null,
  degradation_reason: '', comparison: null, ranking_groups: null,
  candidates: {}, feedback_submitted: false, extension: null, sequential: false,
  job: { job_id: run, kind: 'run', parent_id: null, status: 'done', title: run,
    queued_at: '', started_at: '', finished_at: '', params: {} },
} satisfies JobStatus })

function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (error: Error) => void
  const promise = new Promise<T>((done, fail) => { resolve = done; reject = fail })
  return { promise, resolve, reject }
}

type Outcome = 'ok' | 'empty' | 'signin' | 'failed' | 'network'

async function twoClicks(old: Outcome, latest: Outcome, first: 'A' | 'B') {
  const { history, deps, calls } = setup()
  const a = history.open('run-a', 'c1', 'edit')
  const b = history.open('run-b', 'c2', 'burn')
  const finish = (which: 'A' | 'B', outcome: Outcome) => {
    const id = which === 'A' ? 'run-a' : 'run-b'
    const call = calls.get(id)!
    if (outcome === 'network') { call.reject(new TypeError('offline')); return }
    if (outcome === 'signin') { call.resolve({ kind: 'signin' }); return }
    if (outcome === 'failed') { call.resolve({ kind: 'failed', reason: 'network', status: 500 }); return }
    const reply = snapshot(id)
    if (reply.kind === 'snapshot' && outcome === 'empty') reply.data.clips = []
    call.resolve(reply)
  }
  for (const which of first === 'A' ? (['A', 'B'] as const) : (['B', 'A'] as const)) {
    finish(which, which === 'A' ? old : latest)
    await (which === 'A' ? a : b)
  }
  return deps
}

for (const first of ['A', 'B'] as const) {
  for (const old of ['ok', 'empty', 'signin', 'failed', 'network'] as const) {
    it(`ignores old ${old} after B was clicked, with ${first} replying first`, async () => {
      const deps = await twoClicks(old, 'ok', first)
      expect(deps.apply).toHaveBeenCalledOnce()
      expect(deps.apply).toHaveBeenCalledWith('run-b', 'c2', 'burn', expect.any(Object))
      expect(deps.signIn).not.toHaveBeenCalled()
      expect(deps.unavailable).not.toHaveBeenCalled()
      expect(deps.empty).not.toHaveBeenCalled()
    })
  }
  for (const latest of ['signin', 'failed', 'network', 'empty'] as const) {
    it(`only reports current ${latest} with ${first} replying first`, async () => {
      const deps = await twoClicks('ok', latest, first)
      expect(deps.apply).not.toHaveBeenCalled()
      expect(deps.signIn).toHaveBeenCalledTimes(latest === 'signin' ? 1 : 0)
      expect(deps.unavailable).toHaveBeenCalledTimes(latest === 'failed' || latest === 'network' ? 1 : 0)
      expect(deps.empty).toHaveBeenCalledTimes(latest === 'empty' ? 1 : 0)
    })
  }
}

it('only the last click may apply after both replies wait for title metadata', async () => {
  const { history, deps, calls } = setup()
  const meta = deferred<void>()
  deps.titleMetaReady.mockReturnValue(meta.promise)
  const a = history.open('run-a', 'c1')
  calls.get('run-a')!.resolve(snapshot('run-a'))
  await Promise.resolve()
  const b = history.open('run-b', 'c2')
  calls.get('run-b')!.resolve(snapshot('run-b'))
  await Promise.resolve()
  expect(deps.apply).not.toHaveBeenCalled()
  meta.resolve()
  await Promise.all([a, b])
  expect(deps.apply).toHaveBeenCalledOnce()
  expect(deps.apply).toHaveBeenCalledWith('run-b', 'c2', null, expect.any(Object))
})

function setup() {
  let epoch = 1
  const calls = new Map<string, ReturnType<typeof deferred<StateReply>>>()
  const deps = {
    fetchJob: vi.fn((jobId: string) => {
      const call = deferred<StateReply>()
      calls.set(jobId, call)
      return call.promise
    }),
    epoch: () => epoch,
    titleMetaReady: vi.fn(async () => {}),
    signIn: vi.fn(),
    unavailable: vi.fn(),
    empty: vi.fn(),
    apply: vi.fn(),
  }
  return { history: createHistoryOpen(deps), deps, calls, switchAccount: () => { epoch++ } }
}

it('uses the last history click even when an earlier fetch resolves last', async () => {
  const { history, deps, calls } = setup()
  const a = history.open('run-a', 'c1', 'edit')
  const b = history.open('run-b', 'c2', 'burn')
  calls.get('run-b')!.resolve(snapshot('run-b'))
  await b
  calls.get('run-a')!.resolve(snapshot('run-a'))
  await a
  expect(deps.apply).toHaveBeenCalledOnce()
  expect(deps.apply).toHaveBeenCalledWith('run-b', 'c2', 'burn', expect.objectContaining({ run_id: 'run-b' }))
})

it('drops a pending burn after the history page is disposed', async () => {
  const { history, deps, calls } = setup()
  const opening = history.open('run-a', 'c1', 'burn')
  history.dispose()
  calls.get('run-a')!.resolve(snapshot('run-a'))
  await opening
  expect(deps.apply).not.toHaveBeenCalled()
  expect(deps.signIn).not.toHaveBeenCalled()
  expect(deps.unavailable).not.toHaveBeenCalled()
})

it('drops a response from a prior account and one delayed by title metadata', async () => {
  const first = setup()
  const opening = first.history.open('run-a', 'c1', 'burn')
  first.switchAccount()
  first.calls.get('run-a')!.resolve(snapshot('run-a'))
  await opening
  expect(first.deps.apply).not.toHaveBeenCalled()

  const second = setup()
  const meta = deferred<void>()
  second.deps.titleMetaReady.mockReturnValue(meta.promise)
  const delayed = second.history.open('run-b', 'c1', 'edit')
  second.calls.get('run-b')!.resolve(snapshot('run-b'))
  await Promise.resolve()
  second.history.dispose()
  meta.resolve()
  await delayed
  expect(second.deps.apply).not.toHaveBeenCalled()
})

it('keeps the current sign-in, unavailable and empty-run messages', async () => {
  const { history, deps, calls } = setup()
  const signin = history.open('signin', null)
  calls.get('signin')!.resolve({ kind: 'signin' })
  await signin
  expect(deps.signIn).toHaveBeenCalledOnce()

  const failed = history.open('failed', null)
  calls.get('failed')!.resolve({ kind: 'failed', reason: 'network', status: 0 })
  await failed
  expect(deps.unavailable).toHaveBeenCalledOnce()

  const empty = history.open('empty', null)
  const reply = snapshot('empty')
  if (reply.kind === 'snapshot') reply.data.clips = []
  calls.get('empty')!.resolve(reply)
  await empty
  expect(deps.empty).toHaveBeenCalledOnce()
  expect(deps.apply).not.toHaveBeenCalled()
})
