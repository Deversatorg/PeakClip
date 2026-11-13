import { describe, expect, it } from 'vitest'
import type { FreeMoment, MomentsReply } from '../../shared/api/moments'
import { createMomentsPanel, type MomentsBox, type MomentsPanelPorts, type MomentsRow } from './momentsPanelState'

interface Deferred { resolve(reply: MomentsReply): void; promise: Promise<MomentsReply> }

function deferred(): Deferred {
  let resolve!: (reply: MomentsReply) => void
  const promise = new Promise<MomentsReply>(r => { resolve = r })
  return { resolve, promise }
}

const M = (id: string): FreeMoment => ({ candidate_id: id })

function setup(opts: { box?: MomentsBox | null } = {}) {
  const log: unknown[][] = []
  const box: MomentsBox | null = opts.box === undefined ? { hidden: true } : opts.box
  const button = { expanded: '', setAttribute: (_name: string, value: string) => { button.expanded = value } }
  const replies: Deferred[] = []
  const world = { job: 'job-1' as string | null, lang: 'ru', answer: 'ok' as unknown }
  const ports: MomentsPanelPorts<{ ids: string[] }> = {
    box: () => box,
    button: () => button,
    job: () => world.job,
    fetch: (jobId) => {
      log.push(['fetch', jobId])
      const next = deferred()
      replies.push(next)
      return next.promise
    },
    draw: (_box, view) => { log.push(['draw', view]) },
    clear: () => { log.push(['clear']) },
    texts: () => {
      const lang = world.lang
      return (key, fallback) => `${lang}:${key}:${fallback.length > 0 ? 'f' : ''}`
    },
    showList: (list) => { log.push(['showList', list.map(m => m.candidate_id)]); panel.show(list) },
    listView: (list) => ({ ids: list.map(m => m.candidate_id) }),
    signIn: () => { log.push(['signIn']) },
    replace: async (target, candidate) => { log.push(['replace', target, candidate]); return world.answer },
    add: async (candidate) => { log.push(['add', candidate]); return world.answer },
    added: () => { log.push(['added']) },
  }
  const panel = createMomentsPanel(ports)
  return { panel, log, box, button, replies, world }
}

function row(candidateId: string, target?: string) {
  const controls = [{ disabled: false }, { disabled: false }]
  const field = target === undefined ? null : { value: target, disabled: false, focused: false, focus() { field!.focused = true } }
  const node: MomentsRow = {
    dataset: { candidateId },
    querySelector: () => field,
    querySelectorAll: () => controls,
  }
  return { button: { closest: () => node }, controls, field }
}

describe('momentsPanelState', () => {
  it('opens, loads with a loading note, draws the list and closes again', async () => {
    const { panel, log, box, button, replies } = setup()
    panel.toggle()
    expect(box!.hidden).toBe(false)
    expect(button.expanded).toBe('true')
    expect(log).toEqual([
      ['draw', { kind: 'loading', text: 'ru:js_moments_loading:f' }],
      ['fetch', 'job-1'],
    ])
    replies[0]!.resolve({ kind: 'ok', moments: [M('a'), M('b')] })
    await Promise.resolve(); await Promise.resolve()
    expect(log.slice(2)).toEqual([['showList', ['a', 'b']], ['draw', { ids: ['a', 'b'] }]])
    expect(panel.list?.map(m => m.candidate_id)).toEqual(['a', 'b'])

    panel.toggle()
    expect(box!.hidden).toBe(true)
    expect(button.expanded).toBe('false')
    expect(panel.list).toBeNull()
    expect(log.at(-1)).toEqual(['clear'])
  })

  it('reloading an open list skips the loading note', async () => {
    const { panel, log, replies } = setup({ box: { hidden: false } })
    panel.show([M('a')])
    log.length = 0
    void panel.load()
    expect(log).toEqual([['fetch', 'job-1']])
    replies[0]!.resolve({ kind: 'ok', moments: [] })
    await Promise.resolve(); await Promise.resolve()
    expect(log.at(-1)).toEqual(['draw', { ids: [] }])
  })

  it('a late answer after closing, a newer load or a job change is dropped', async () => {
    const { panel, log, box, replies, world } = setup()
    panel.toggle()
    panel.close()
    replies[0]!.resolve({ kind: 'ok', moments: [M('late')] })
    await Promise.resolve(); await Promise.resolve()
    expect(log.some(e => e[0] === 'showList')).toBe(false)

    box!.hidden = false
    void panel.load()
    void panel.load()
    replies[1]!.resolve({ kind: 'ok', moments: [M('old')] })
    await Promise.resolve(); await Promise.resolve()
    expect(log.some(e => e[0] === 'showList')).toBe(false)
    world.job = 'job-2'
    replies[2]!.resolve({ kind: 'ok', moments: [M('other job')] })
    await Promise.resolve(); await Promise.resolve()
    expect(log.some(e => e[0] === 'showList')).toBe(false)
  })

  it('a late answer after page disposal leaves the next page panel alone', async () => {
    const { panel, log, replies, box } = setup()
    panel.toggle()
    const before = log.length
    panel.dispose()
    replies[0]!.resolve({ kind: 'ok', moments: [M('late')] })
    await Promise.resolve(); await Promise.resolve()
    expect(log).toHaveLength(before)
    expect(box!.hidden, 'dispose must not hide a panel now owned by another page').toBe(false)
  })

  it('answers sign-in by closing and asking to sign in; failure keeps the language of the request', async () => {
    const { panel, log, box, replies, world } = setup()
    panel.toggle()
    replies[0]!.resolve({ kind: 'signin' })
    await Promise.resolve(); await Promise.resolve()
    expect(box!.hidden).toBe(true)
    expect(log.slice(-2)).toEqual([['clear'], ['signIn']])

    panel.toggle()
    world.lang = 'en'
    replies[1]!.resolve({ kind: 'failed', status: 500 })
    await Promise.resolve(); await Promise.resolve()
    expect(log.at(-1)).toEqual(['draw', { kind: 'error', text: 'ru:js_moments_err:f' }])
  })

  it('does nothing without the panel node', async () => {
    const { panel, log } = setup({ box: null })
    panel.toggle()
    await panel.load()
    panel.show([M('a')])
    panel.close()
    expect(log).toEqual([])
    expect(panel.list).toBeNull()
  })

  it('adding a moment disables the row, says where the clip goes and drops the moment from the list', async () => {
    const { panel, log } = setup({ box: { hidden: false } })
    panel.show([M('a'), M('b')])
    log.length = 0
    const { button, controls } = row('a')
    const done = panel.pick(button, 'add')
    expect(controls.map(c => c.disabled)).toEqual([true, true])
    await done
    expect(log).toEqual([['add', 'a'], ['added'], ['showList', ['b']], ['draw', { ids: ['b'] }]])
    expect(controls.map(c => c.disabled)).toEqual([true, true])
  })

  it('replacing needs a target clip; a refusal re-enables the row', async () => {
    const { panel, log, world } = setup({ box: { hidden: false } })
    panel.show([M('a')])
    log.length = 0
    const empty = row('a', '')
    await panel.pick(empty.button, 'replace')
    expect(empty.field!.focused).toBe(true)
    expect(log).toEqual([])

    world.answer = null
    const refused = row('a', 'u7')
    await panel.pick(refused.button, 'replace')
    expect(log).toEqual([['replace', 'u7', 'a']])
    expect(refused.controls.map(c => c.disabled)).toEqual([false, false])

    world.answer = { accepted: true }
    const ok = row('a', 'u7')
    await panel.pick(ok.button, 'replace')
    expect(log.slice(1)).toEqual([['replace', 'u7', 'a'], ['showList', []], ['draw', { ids: [] }]])
  })

  it('an accepted pick with the panel closed meanwhile leaves the row enabled', async () => {
    const { panel, log } = setup({ box: { hidden: false } })
    const { button, controls } = row('a')
    await panel.pick(button, 'add')
    expect(log).toEqual([['add', 'a'], ['added']])
    expect(controls.map(c => c.disabled)).toEqual([false, false])
  })
})
