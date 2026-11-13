// @vitest-environment node
import { beforeEach, expect, it } from 'vitest'
import type { ClipDeleteReply } from '../../shared/api/clipOps'
import { createClipDeletes, type ClipDeletes } from './clipDeletes'

// Ожидание, запрос и ответ удаления. Проводка к странице и сценарии с колодой —
// editorPageManage.scenarios.test.ts и браузерные сценарии; здесь то,
// что про человека и прогон: кто нажал, где нажали, что видно после.

interface Timer { fn: () => unknown; ms: number; cleared: boolean }
interface Toast { text: string; undoKey?: string; error?: boolean; removed: boolean }

let job: string | null
let timers: Timer[]
let toasts: Toast[]
let calls: string[]
let reply: () => Promise<ClipDeleteReply>
let deletes: ClipDeletes

beforeEach(() => {
  job = 'job-1'
  timers = []
  toasts = []
  calls = []
  reply = async () => ({ kind: 'gone' })
  deletes = createClipDeletes({
    job: () => job,
    delay: 5000,
    setTimer: (fn, ms) => timers.push({ fn, ms, cleared: false }) - 1,
    clearTimer: id => { timers[id as number]!.cleared = true },
    deleteClip: async (jobId, serverKey) => { calls.push(`delete ${jobId} ${serverKey}`); return reply() },
    toast: (text, options) => {
      const toast: Toast = { text, ...options, removed: false }
      toasts.push(toast)
      return { remove: () => { toast.removed = true } }
    },
    text: (_key, fallback) => fallback,
    refusal: code => `отказ ${String(code)}`,
    rerender: () => calls.push('rerender'),
    drop: serverKey => calls.push(`drop ${serverKey}`),
    signIn: () => calls.push('signin'),
  })
})

const fire = async () => { await timers.at(-1)!.fn() }

it('the clip hides at once and the request waits for the delay', async () => {
  deletes.start('u1')
  expect(deletes.pending.has('job-1:u1')).toBe(true)
  expect(deletes.busy('u1')).toBe(true)
  expect(calls).toEqual(['rerender'])
  expect(timers[0]!.ms).toBe(5000)
  expect(toasts[0]).toMatchObject({ text: 'Клип удалён', undoKey: 'job-1:u1' })
  await fire()
  expect(calls).toEqual(['rerender', 'delete job-1 u1', 'drop u1', 'rerender'])
  expect(deletes.gone.has('job-1:u1')).toBe(true)
  expect(deletes.pending.size).toBe(0)
  expect(toasts[0]!.removed).toBe(true)
  expect(deletes.busy('u1'), 'deleted clip is not deleted twice').toBe(true)
})

it('undo sends nothing and returns the clip key of this run only', async () => {
  deletes.start('u1')
  expect(deletes.undo('job-1:u1')).toBe('u1')
  expect(timers[0]!.cleared).toBe(true)
  await fire()
  expect(calls).toEqual(['rerender', 'rerender'])
  expect(deletes.undo('job-1:u1'), 'nothing to undo twice').toBe('')

  deletes.start('u2')
  job = 'job-2'
  expect(deletes.undo('job-1:u2'), 'another run on screen: no focus').toBe('')
  expect(calls.filter(call => call === 'rerender')).toHaveLength(3)
})

it('a refusal returns the clip and explains; an expired session asks to sign in', async () => {
  reply = async () => ({ kind: 'refused', status: 409, readCode: async () => 'render_pending' })
  deletes.start('u1')
  await fire()
  expect(deletes.gone.size).toBe(0)
  expect(calls.slice(-1)).toEqual(['rerender'])
  expect(toasts.at(-1)).toMatchObject({ text: 'отказ render_pending', error: true })

  reply = async () => ({ kind: 'signin' })
  deletes.start('u2')
  await fire()
  expect(calls.slice(-2)).toEqual(['rerender', 'signin'])
  expect(toasts.filter(toast => toast.error)).toHaveLength(1)
})

it('a reply for a run no longer on screen touches nothing on screen', async () => {
  deletes.start('u1')
  job = 'job-2'
  await fire()
  expect(calls).toEqual(['rerender', 'delete job-1 u1'])
  expect(deletes.gone.has('job-1:u1')).toBe(true)
  expect(deletes.busy('u1'), 'same key in the new run is free').toBe(false)

  reply = async () => ({ kind: 'refused', status: 409, readCode: async () => 'render_pending' })
  job = 'job-1'
  deletes.start('u2')
  job = 'job-2'
  await fire()
  expect(calls.slice(-2), 'a refusal does not redraw the new run').toEqual(['rerender', 'delete job-1 u2'])
  expect(toasts.at(-1)).toMatchObject({ text: 'отказ render_pending', error: true })
})

it('another person signs in: waiting deletes are dropped, the same person is not a change', async () => {
  deletes.knowOwner('anna')
  deletes.knowOwner('boris')
  deletes.start('u1')
  expect(deletes.setOwner('anna'), 'same person after sign-in').toBe(false)
  expect(deletes.pending.size).toBe(1)
  expect(deletes.setOwner('boris')).toBe(true)
  expect(deletes.pending.size).toBe(0)
  expect(timers[0]!.cleared).toBe(true)
  expect(toasts[0]!.removed).toBe(true)
  await fire()
  expect(calls, 'no request after the change').toEqual(['rerender'])
  expect(deletes.setOwner('anna'), 'nothing waiting: nothing to drop').toBe(false)
})

it('the owner is unknown until the account loads: the first one is not a change', () => {
  deletes.start('u1')
  expect(deletes.setOwner('anna')).toBe(false)
  expect(deletes.pending.size).toBe(1)
})

it('leaving the page sends unsent deletion once and keeps the reply silent', async () => {
  deletes.start('waiting')
  deletes.dispose()
  expect(timers[0]!.cleared).toBe(true)
  expect(toasts[0]!.removed).toBe(true)
  expect(calls).toEqual(['rerender', 'delete job-1 waiting'])
  await fire()
  expect(calls).toEqual(['rerender', 'delete job-1 waiting'])

  let answer!: (value: ClipDeleteReply) => void
  reply = () => new Promise(resolve => { answer = resolve })
  // A separate page already sent its request before it was released.
  const next = createClipDeletes({
    job: () => job, delay: 0,
    setTimer: (fn, ms) => timers.push({ fn, ms, cleared: false }) - 1,
    clearTimer: id => { timers[id as number]!.cleared = true },
    deleteClip: async () => reply(),
    toast: () => ({ remove() {} }), text: (_key, fallback) => fallback,
    refusal: () => 'refused', rerender: () => calls.push('late rerender'),
    drop: () => calls.push('late drop'), signIn: () => calls.push('late signin'),
  })
  next.start('sent')
  const beforeReply = calls.length
  const sent = timers.at(-1)!.fn() as Promise<void>
  next.dispose()
  answer({ kind: 'signin' })
  await sent
  expect(calls).not.toContain('late signin')
  expect(calls).toHaveLength(beforeReply)
})

it('a reply that lands after another person signed in stays silent', async () => {
  let answer!: (value: ClipDeleteReply) => void
  reply = () => new Promise(resolve => { answer = resolve })
  deletes.setOwner('anna')
  deletes.start('u1')
  const sent = timers[0]!.fn() as Promise<void>
  deletes.setOwner('boris')
  answer({ kind: 'signin' })
  await sent
  expect(calls).toEqual(['rerender', 'delete job-1 u1'])
  expect(toasts[0]!.removed).toBe(true)

  deletes.start('u2')
  const second = timers[1]!.fn() as Promise<void>
  deletes.setOwner('vera')
  answer({ kind: 'gone' })
  await second
  expect(deletes.gone.has('job-1:u2'), 'deleted is still remembered').toBe(true)
  expect(calls.slice(-1)).toEqual(['delete job-1 u2'])
})
