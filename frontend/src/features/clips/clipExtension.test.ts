// @vitest-environment node
import { beforeEach, expect, it } from 'vitest'
import type { ClipOpsReply } from '../../shared/api/clipOps'
import type { StateReply } from '../../shared/api/jobs'
import { createClipExtension, openOpsOf, type ClipExtension, type ExtensionOp } from './clipExtension'

// Дорезка, какой её видит страница: операции, удержание принятых, что
// закончилось, опрос и замены в пути. Проводка к странице и сценарии с колодой
// — editorPageManage.scenarios.test.ts и test_clip_extension_browser.cjs.

const op = (id: string, kind: string, state: string, extra: Partial<ExtensionOp> = {}): ExtensionOp =>
  ({ id, op: kind, state, target: null, ...extra })

let job: string | null
let clock: number
let intervals: { fn: () => unknown; cleared: boolean }[]
let calls: string[]
let posts: ClipOpsReply[]
let gets: (StateReply | Promise<StateReply>)[]
let ext: ClipExtension

beforeEach(() => {
  job = 'job-1'
  clock = 1000
  intervals = []
  calls = []
  posts = []
  gets = []
  ext = createClipExtension({
    job: () => job,
    now: () => clock,
    holdMs: 15000,
    pollMs: 2000,
    setInterval: fn => intervals.push({ fn, cleared: false }),
    clearInterval: id => { intervals[(id as number) - 1]!.cleared = true },
    send: async (jobId, path) => { calls.push(`send ${jobId} ${path}`); return posts.shift()! },
    fetch: async jobId => { calls.push(`fetch ${jobId}`); return gets.shift()! },
    apply: data => calls.push('apply ' + JSON.stringify(data)),
    rerender: () => calls.push('rerender'),
    signIn: () => calls.push('signin'),
    refused: status => calls.push(`refused ${status}`),
  })
})

const accepted = (...ops: ExtensionOp[]): ClipOpsReply =>
  ({ kind: 'accepted', data: { extension_id: 'e1', ops: ops as never } })
const live = () => intervals.filter(i => !i.cleared).length

it('open operations are the pending and working ones', () => {
  expect(openOpsOf(null)).toEqual([])
  expect(openOpsOf({ ops: [op('a', 'add', 'pending'), op('b', 'add', 'done'), op('c', 'add', 'working')] })
    .map(o => o.id)).toEqual(['a', 'c'])
})

it('an accepted operation is held until the poll knows it, but not forever', () => {
  posts.push(accepted(op('a', 'add', 'pending')))
  return ext.send('/clips', { count: 1 }).then(() => {
    expect(calls).toEqual(['send job-1 /clips', 'rerender'])
    expect(live(), 'polling started').toBe(1)
    expect(ext.current).toMatchObject({ id: 'e1', status: 'queued' })
    // A poll that left before the operation was accepted does not know it.
    ext.adopt({ id: 'e0', status: 'done', ops: [] }, true)
    expect(ext.openOps().map(o => o.id), 'still held').toEqual(['a'])
    clock += 15000
    ext.adopt({ id: 'e0', status: 'done', ops: [] }, true)
    expect(ext.current, 'hold expired').toMatchObject({ ops: [] })
  })
})

it('only a change seen by this tab is news; the first look is not', () => {
  expect(ext.adopt({ status: 'running', ops: [op('a', 'add', 'failed'), op('b', 'add', 'working')] }, false))
    .toEqual({ done: [], failed: [] })
  const news = ext.adopt({ status: 'done', ops: [op('a', 'add', 'failed'), op('b', 'add', 'done')] }, true)
  expect(news.done.map(o => o.id)).toEqual(['b'])
  expect(news.failed).toEqual([])
  expect(ext.adopt(null, true)).toEqual({ done: [], failed: [] })
  expect(ext.current, 'no extension and nothing held').toBeNull()
})

it('an unchanged poll answer is not drawn again, a finished operation always is', () => {
  const clips = [{ uid: 'u1' }]
  expect(ext.update(clips, { status: 'running', ops: [op('a', 'add', 'working')] }).changed).toBe(true)
  expect(ext.update(clips, { status: 'running', ops: [op('a', 'add', 'working')] }).changed).toBe(false)
  expect(ext.update(clips, { status: 'done', ops: [op('a', 'add', 'done')] })).toMatchObject({ changed: true })
  expect(ext.update(clips, { status: 'done', ops: [op('a', 'add', 'done')] }).changed).toBe(false)
})

it('a reply for another run changes nothing here; refusals and sign-in are reported', async () => {
  posts.push(accepted(op('a', 'add', 'pending')))
  const sent = ext.send('/clips', {})
  job = 'job-2'
  expect(await sent).toMatchObject({ extension_id: 'e1' })
  expect(ext.current).toBeNull()
  expect(live()).toBe(0)
  posts.push({ kind: 'refused', status: 402, detail: null }, { kind: 'signin' })
  expect(await ext.send('/clips', {})).toBeNull()
  expect(await ext.send('/clips', {})).toBeNull()
  expect(calls.slice(-4)).toEqual(['send job-2 /clips', 'refused 402', 'send job-2 /clips', 'signin'])
})

it('one replace in flight per clip and run', async () => {
  let finish!: (value: string) => void
  const first = ext.replaceOnce('u1', () => new Promise<string>(resolve => { finish = resolve }))
  expect(await ext.replaceOnce('u1', async () => 'second')).toBeNull()
  job = 'job-2'
  expect(await ext.replaceOnce('u1', async () => 'other run')).toBe('other run')
  job = 'job-1'
  finish('first')
  expect(await first).toBe('first')
  expect(await ext.replaceOnce('u1', async () => 'again')).toBe('again')
})

it('polling: one poller, no overlap, stops on another run, 404 and sign-in', async () => {
  ext.watch()
  ext.watch()
  expect(intervals).toHaveLength(1)
  let answer!: (reply: StateReply) => void
  gets.push(new Promise(resolve => { answer = resolve }))
  const slow = ext.poll('job-1')
  await ext.poll('job-1')
  expect(calls.filter(c => c.startsWith('fetch')), 'a slow answer is not overtaken').toHaveLength(1)
  answer({ kind: 'snapshot', data: { clips: [] } as never })
  await slow
  expect(calls.at(-1)).toBe('apply {"clips":[]}')

  gets.push({ kind: 'failed', reason: 'status', status: 500 } as StateReply)
  await ext.poll('job-1')
  expect(live(), 'a single failure keeps polling').toBe(1)
  gets.push({ kind: 'gone' })
  await ext.poll('job-1')
  expect(live()).toBe(0)

  ext.watch()
  gets.push({ kind: 'signin' })
  await ext.poll('job-1')
  expect(calls.at(-1)).toBe('signin')
  expect(live()).toBe(0)

  ext.watch()
  job = 'job-2'
  await ext.poll('job-1')
  expect(live(), 'the old run is not polled').toBe(0)
  expect(calls.filter(c => c.startsWith('fetch'))).toHaveLength(4)
})

it('a new run forgets the extension and stops polling', async () => {
  posts.push(accepted(op('r', 'replace', 'pending', { target: 'u1' })))
  await ext.send('/clips/u1/replace', {})
  expect([...ext.replacingTargets()]).toEqual(['u1'])
  expect(ext.busy()).toBe(true)
  ext.reset()
  expect(ext.current).toBeNull()
  expect(ext.busy()).toBe(false)
  expect(live()).toBe(0)
  // States are forgotten too: the same operation seen again is not news.
  expect(ext.adopt({ status: 'done', ops: [op('r', 'replace', 'done')] }, true).done).toEqual([])
})

it('an extension without a status is queued; a new operation keeps a running status', async () => {
  ext.adopt({ ops: [op('a', 'add', 'done')] }, false)
  expect(ext.current?.status).toBe('queued')
  expect(ext.busy(), 'queued counts as busy').toBe(true)
  ext.adopt({ status: 'running', ops: [] }, false)
  posts.push(accepted(op('b', 'add', 'pending')))
  await ext.send('/clips', {})
  expect(ext.current?.status).toBe('running')
  ext.adopt({ status: 'done', ops: [op('b', 'add', 'done')] }, false)
  posts.push(accepted(op('c', 'add', 'pending')))
  await ext.send('/clips', {})
  expect(ext.current?.status, 'a finished extension starts queued again').toBe('queued')
})

it('a poll answer that arrives after the run changed is not applied', async () => {
  let answer!: (reply: StateReply) => void
  gets.push(new Promise(resolve => { answer = resolve }))
  const poll = ext.poll('job-1')
  job = 'job-2'
  answer({ kind: 'snapshot', data: { clips: [] } as never })
  await poll
  expect(calls.filter(c => c.startsWith('apply'))).toEqual([])
})

it('a released page ignores late send and poll replies', async () => {
  posts.push({ kind: 'signin' })
  const send = ext.send('/clips', { count: 1 })
  ext.dispose()
  expect(await send).toBeNull()
  expect(calls).toEqual(['send job-1 /clips'])

  let answer!: (reply: StateReply) => void
  gets.push(new Promise(resolve => { answer = resolve }))
  const other = createClipExtension({
    job: () => job, now: () => clock, holdMs: 15000, pollMs: 2000,
    setInterval: fn => intervals.push({ fn, cleared: false }),
    clearInterval: id => { intervals[(id as number) - 1]!.cleared = true },
    send: async () => accepted(),
    fetch: async () => { calls.push('fetch'); return gets.shift()! },
    apply: () => calls.push('apply'), rerender: () => calls.push('rerender'),
    signIn: () => calls.push('signin'), refused: () => calls.push('refused'),
  })
  other.watch()
  const poll = other.poll('job-1')
  other.dispose()
  answer({ kind: 'signin' })
  await poll
  expect(calls).toEqual(['send job-1 /clips', 'fetch'])
  expect(intervals.at(-1)!.cleared).toBe(true)
})
