// @vitest-environment node
import { describe, expect, it, vi } from 'vitest'
import type { ActiveJob } from '../../shared/api/jobTypes'
import type { ActiveReply, StartReply } from '../../shared/api/jobs'
import { ownerTag } from '../../shared/storage/runMark'
import { jobAttemptKey } from '../../shared/storage/jobAttempt'
import { DEFAULT_FORM, type RunFormState } from './formModel'
import { startRun, type LaunchDeps } from './startRun'

const ready: RunFormState = {
  ...DEFAULT_FORM, platform: 'youtube', mode: 'sequential', url: 'https://youtu.be/example',
  resolution: '720p', cutQuality: 'deep', vertical: 'off', seqStartText: '01:23', seqStart: 0,
}
const job = { job_id: 'job-1' } as ActiveJob
const accepted: StartReply = { kind: 'accepted', jobId: 'job-1' }
const lost: StartReply = { kind: 'lost', reason: 'body', status: 202 }

function deps(patch: Partial<LaunchDeps> = {}) {
  const submit = vi.fn<NonNullable<LaunchDeps['submit']>>().mockResolvedValue(accepted)
  const recover = vi.fn<NonNullable<LaunchDeps['recover']>>().mockResolvedValue({ kind: 'none' } as ActiveReply)
  const checkAccount = vi.fn<NonNullable<LaunchDeps['checkAccount']>>().mockResolvedValue({ status: 200 })
  return { epoch: 3, currentEpoch: () => 3, actor: 'user@example.com', quotaBlock: '', devMode: false,
    staged: null, submit, recover, checkAccount, ...patch } satisfies LaunchDeps
}

describe('React run start sequence', () => {
  it('checks account before form errors and never treats a network failure as guest', async () => {
    const first = deps({ checkAccount: async () => ({ status: 401 }) })
    expect(await startRun(DEFAULT_FORM, first)).toEqual({ kind: 'signin' })
    expect(first.submit).not.toHaveBeenCalled()
    const offline = deps({ checkAccount: async () => { throw new Error('offline') } })
    expect(await startRun(DEFAULT_FORM, offline)).toEqual({ kind: 'unconfirmed' })
    expect(offline.submit).not.toHaveBeenCalled()
    const serverError = deps({ checkAccount: async () => ({ status: 503 }) })
    expect(await startRun(ready, serverError)).toEqual({ kind: 'unconfirmed' })
    expect(serverError.submit).not.toHaveBeenCalled()
  })

  it('checks form and quota before POST, and derives sequential start from visible text', async () => {
    const invalid = deps()
    expect(await startRun({ ...ready, seqStartText: '1:99' }, invalid)).toMatchObject({ kind: 'invalid', issue: { field: 'seqStartText' } })
    expect(invalid.submit).not.toHaveBeenCalled()
    const blocked = deps({ quotaBlock: 'No minutes left' })
    expect(await startRun(ready, blocked)).toEqual({ kind: 'quota', message: 'No minutes left' })
    expect(blocked.submit).not.toHaveBeenCalled()
    const valid = deps()
    expect(await startRun(ready, valid)).toMatchObject({ kind: 'accepted', jobId: 'job-1', body: { seq_start: 83 } })
    expect(valid.submit).toHaveBeenCalledWith(expect.objectContaining({ seq_start: 83 }),
      expect.objectContaining({ actor: 'user@example.com', timeoutMs: expect.any(Number) }))
    expect(vi.mocked(valid.submit!).mock.calls[0]![1].timeoutMs).toBeGreaterThan(0)
    expect(vi.mocked(valid.submit!).mock.calls[0]![1].timeoutMs).toBeLessThanOrEqual(30_000)
    const identified = deps({ checkAccount: async () => ({ status: 200, data: { id: 'account-42', email: 'new@example.com' } }) })
    await startRun(ready, identified)
    expect(identified.submit).toHaveBeenCalledWith(expect.anything(), expect.objectContaining({ actor: 'account-42' }))
    const switched = deps({ owner: ownerTag({ email: 'old@example.com' }),
      checkAccount: async () => ({ status: 200, data: { email: 'new@example.com' } }) })
    expect(await startRun(ready, switched)).toEqual({ kind: 'stale' })
    expect(switched.submit).not.toHaveBeenCalled()
  })

  it('checks active job after a lost response or conflict without sending a second POST', async () => {
    const stored = new Map<string, string>()
    vi.stubGlobal('sessionStorage', {
      setItem: (key: string, value: string) => stored.set(key, value),
      getItem: (key: string) => stored.get(key) ?? null,
      removeItem: (key: string) => stored.delete(key),
    })
    try {
      stored.set(jobAttemptKey('user@example.com'), 'pending attempt')
      const recovery = deps({ submit: vi.fn().mockResolvedValue(lost),
        recover: vi.fn().mockResolvedValue({ kind: 'job', job }) })
      expect(await startRun(ready, recovery)).toEqual({ kind: 'existing', jobId: 'job-1' })
      expect(stored.has(jobAttemptKey('user@example.com'))).toBe(false)
      expect(recovery.submit).toHaveBeenCalledTimes(1)
      expect(recovery.recover).toHaveBeenCalledTimes(1)
      const unknown = deps({ submit: vi.fn().mockResolvedValue(lost) })
      expect(await startRun(ready, unknown)).toEqual({ kind: 'uncertain', reply: lost })
      expect(unknown.submit).toHaveBeenCalledTimes(1)
      const conflict: StartReply = { kind: 'refused', status: 409, code: null, detail: null, retryAfter: null }
      const concurrent = deps({ submit: vi.fn().mockResolvedValue(conflict),
        recover: vi.fn().mockResolvedValue({ kind: 'job', job }) })
      expect(await startRun(ready, concurrent)).toEqual({ kind: 'existing', jobId: 'job-1' })
      const unexplained = deps({ submit: vi.fn().mockResolvedValue(conflict) })
      expect(await startRun(ready, unexplained)).toEqual({ kind: 'uncertain', reply: conflict })
    } finally { vi.unstubAllGlobals() }
  })

  it('discards a response after the owner epoch changes', async () => {
    let epoch = 3
    const stale = deps({ currentEpoch: () => epoch,
      submit: vi.fn().mockImplementation(async () => { epoch++; return accepted }) })
    expect(await startRun(ready, stale)).toEqual({ kind: 'stale' })
    expect(stale.recover).not.toHaveBeenCalled()
  })

  it('bounds account discovery and never sends POST after its deadline', async () => {
    vi.useFakeTimers()
    try {
      const checkAccount = vi.fn((_signal: AbortSignal) => new Promise<never>(() => {}))
      const waiting = deps({ checkAccount })
      const result = startRun(ready, waiting)
      await vi.advanceTimersByTimeAsync(30_000)
      expect(await result).toEqual({ kind: 'unconfirmed' })
      expect(checkAccount.mock.calls[0]![0].aborted).toBe(true)
      expect(waiting.submit).not.toHaveBeenCalled()
    } finally { vi.useRealTimers() }
  })

  it('passes only the remaining launch budget to POST and body reading', async () => {
    vi.useFakeTimers()
    try {
      const checked = deps({ checkAccount: vi.fn(async () => {
        await new Promise(resolve => setTimeout(resolve, 12_000))
        return { status: 200 }
      }) })
      const result = startRun(ready, checked)
      await vi.advanceTimersByTimeAsync(12_000)
      expect(await result).toMatchObject({ kind: 'accepted', jobId: 'job-1' })
      expect(checked.submit).toHaveBeenCalledWith(expect.anything(),
        expect.objectContaining({ timeoutMs: 18_000 }))
    } finally { vi.useRealTimers() }
  })

  it('P02: a hanging active-job check after a lost reply ends in 8 s as uncertain', async () => {
    vi.useFakeTimers()
    vi.stubGlobal('fetch', vi.fn((_url: string, init?: RequestInit) => new Promise((_, reject) => {
      init?.signal?.addEventListener('abort', () => reject(new DOMException('aborted', 'AbortError')))
    })))
    try {
      const launch = deps({ submit: vi.fn().mockResolvedValue(lost), recover: undefined })
      let settled = false
      const result = startRun(ready, launch).finally(() => { settled = true })
      await vi.advanceTimersByTimeAsync(7_999)
      expect(settled).toBe(false)
      await vi.advanceTimersByTimeAsync(2)
      expect(await result).toEqual({ kind: 'uncertain', reply: lost })
    } finally { vi.unstubAllGlobals(); vi.useRealTimers() }
  })
})

it('shows stream refusals and hands off an active stream directly', async () => {
  const live: RunFormState = { ...DEFAULT_FORM, platform: 'twitch', mode: 'stream',
    url: 'https://www.twitch.tv/demo', resolution: '1080p', vertical: 'off' }
  const cases = [
    { code: 'stream_offline', status: 409, retryAfter: null, key: 'stream_offline' },
    { code: 'stream_host_busy', status: 409, retryAfter: null, key: 'stream_host_busy' },
    { code: 'stream_source_unavailable', status: 503, retryAfter: 10, key: 'stream_retry_after' },
  ]
  for (const { code, status, key, retryAfter } of cases) {
    const context = deps({ quotaBlock: 'VOD quota empty', submit: vi.fn().mockResolvedValue({
      kind: 'refused', code, status, detail: { code }, retryAfter,
    }) })
    expect(await startRun(live, context)).toMatchObject({ kind: 'refused', decision: { action: 'show', key } })
    expect(context.recover).not.toHaveBeenCalled()
  }
  const conflict = deps({ submit: vi.fn().mockResolvedValue({
    kind: 'refused', code: 'active_job', status: 409,
    detail: { job_id: 'live-1', kind: 'stream' }, retryAfter: null,
  }) })
  expect(await startRun(live, conflict)).toEqual({ kind: 'existing', jobId: 'live-1', jobKind: 'stream' })
  expect(conflict.recover).not.toHaveBeenCalled()
})
