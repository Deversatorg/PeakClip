import { renderHook, waitFor } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import type { StateReply } from '../../shared/api/jobs'
import type { JobStatus } from '../../shared/api/jobTypes'
import { DEFAULT_FORM } from './formModel'
import type { Recovery } from './runStore'
import { useRetryRestore, type RetryDeps } from './useRetryRestore'

const params = { url: 'https://www.twitch.tv/videos/1', platform: 'twitch', top: 3, refine: true,
  vertical: 'off', resolution: '720p' }
const failed: StateReply = { kind: 'snapshot',
  data: { status: 'error', job: { retry_params: params } } as unknown as JobStatus }

function setup(patch: Partial<RetryDeps> = {}, search = '?retryRun=run-7') {
  const href = `https://peakclip.test/${search}#run`
  const deps: RetryDeps = {
    location: () => ({ search, href }) as Location,
    replaceUrl: vi.fn(),
    recover: vi.fn(async (): Promise<Recovery> => ({ kind: 'none' })),
    job: vi.fn(async () => failed),
    epoch: () => 1,
    forget: vi.fn(),
    ...patch,
  }
  const apply = vi.fn()
  const hook = renderHook(({ epoch }) => useRetryRestore(epoch, () => DEFAULT_FORM, false, apply, deps),
    { initialProps: { epoch: 1 } })
  return { deps, apply, hook }
}

it('restores the form, forgets the run mark and drops retryRun from the address', async () => {
  const { deps, apply, hook } = setup()
  await waitFor(() => expect(hook.result.current).toEqual({ kind: 'ready' }))
  expect(deps.job).toHaveBeenCalledWith('run-7')
  expect(apply).toHaveBeenCalledWith(expect.objectContaining({ url: params.url, platform: 'twitch',
    top: 3, cutQuality: 'deep', vertical: 'off', resolution: '720p' }))
  expect(deps.forget).toHaveBeenCalledWith('run-7')
  expect(deps.replaceUrl).toHaveBeenCalledWith('/#run')
})

it('an active job wins: nothing is fetched or filled', async () => {
  const recover = vi.fn(async (): Promise<Recovery> => ({ kind: 'active', job: { job_id: 'j' } as never }))
  const { deps, apply, hook } = setup({ recover })
  await waitFor(() => expect(recover).toHaveBeenCalled())
  await Promise.resolve()
  expect(deps.job).not.toHaveBeenCalled()
  expect(apply).not.toHaveBeenCalled()
  expect(hook.result.current).toBeNull()
})

it('asks to sign in on 401 and retries in the next account epoch', async () => {
  const replies: StateReply[] = [{ kind: 'signin' }, failed]
  const need = vi.fn()
  window.addEventListener('peakclip:need-account', need)
  try {
    let epoch = 1
    const { apply, hook } = setup({ job: vi.fn(async () => replies.shift()!), epoch: () => epoch })
    await waitFor(() => expect(need).toHaveBeenCalledOnce())
    expect(apply).not.toHaveBeenCalled()
    epoch = 2
    hook.rerender({ epoch: 2 })
    await waitFor(() => expect(hook.result.current).toEqual({ kind: 'ready' }))
    expect(apply).toHaveBeenCalledOnce()
  } finally { window.removeEventListener('peakclip:need-account', need) }
})

it.each([
  ['the run is gone', { kind: 'gone' } as StateReply],
  ['the run has no saved settings', { kind: 'snapshot', data: { status: 'error', job: {} } as unknown as JobStatus } as StateReply],
  ['the server failed', { kind: 'failed', reason: 'network', status: 0 } as StateReply],
])('explains when %s, keeping the address', async (_name, reply) => {
  const { deps, apply, hook } = setup({ job: vi.fn(async () => reply) })
  await waitFor(() => expect(hook.result.current).toEqual({ kind: 'unavailable' }))
  expect(apply).not.toHaveBeenCalled()
  expect(deps.replaceUrl).not.toHaveBeenCalled()
})

it('a late reply after an account change is ignored', async () => {
  let epoch = 1
  let release!: (reply: StateReply) => void
  const { apply, hook } = setup({ job: vi.fn(() => new Promise<StateReply>(resolve => { release = resolve })),
    epoch: () => epoch })
  await waitFor(() => expect(release).toBeTypeOf('function'))
  epoch = 2
  release(failed)
  await Promise.resolve(); await Promise.resolve()
  expect(apply).not.toHaveBeenCalled()
  expect(hook.result.current).toBeNull()
})

it('does nothing without retryRun', async () => {
  const { deps } = setup({}, '')
  await Promise.resolve()
  expect(deps.recover).not.toHaveBeenCalled()
})
