// @vitest-environment node
import { describe, expect, it, vi } from 'vitest'
import { EditorSession } from './editorSession'

describe('EditorSession', () => {
  it('steps in either direction and wraps around the ordered clips', () => {
    const session = new EditorSession(['a', 'b', 'c'])
    expect(session.open('c')).toBe(true)
    session.step(1)
    expect(session.getSnapshot().selectedKey).toBe('a')
    session.step(-1)
    expect(session.getSnapshot().selectedKey).toBe('c')
  })

  it('preserves the selected key when replacing clips and closes when it is removed', () => {
    const session = new EditorSession(['a', 'b', 'c'])
    session.open('b')
    session.replaceClips(['c', 'b', 'd', 'e'])
    expect(session.getSnapshot()).toEqual({ clipKeys: ['c', 'b', 'd', 'e'], selectedKey: 'b', count: 4, tab: null })

    session.replaceClips(['c', 'd'])
    expect(session.getSnapshot()).toEqual({ clipKeys: ['c', 'd'], selectedKey: null, count: 2, tab: null })
  })

  it('follows a replaced clip to its new key together with the new order', () => {
    const session = new EditorSession(['a', 'old'])
    session.open('old')
    const notify = vi.fn()
    session.subscribe(notify)
    session.replaceClips(['a', 'new'], 'new')
    expect(session.getSnapshot()).toEqual({ clipKeys: ['a', 'new'], selectedKey: 'new', count: 2, tab: null })
    expect(notify, 'one change for order and selection').toHaveBeenCalledTimes(1)

    session.replaceClips(['a', 'new'], 'a')
    expect(session.getSnapshot().selectedKey, 'same order, other card').toBe('a')
    session.replaceClips(['a'], 'gone')
    expect(session.getSnapshot().selectedKey, 'a follow key outside the order is ignored').toBe('a')
  })

  it('returns cached immutable snapshots and avoids redundant notifications', () => {
    const session = new EditorSession(['a', 'b'])
    const notify = vi.fn()
    session.subscribe(notify)
    const initial = session.getSnapshot()
    expect(session.getSnapshot()).toBe(initial)

    session.open('a')
    const opened = session.getSnapshot()
    expect(session.getSnapshot()).toBe(opened)
    expect(Object.isFrozen(opened)).toBe(true)
    expect(Object.isFrozen(opened.clipKeys)).toBe(true)

    session.open('a')
    session.close()
    session.close()
    session.replaceClips(['a', 'b'])
    expect(notify).toHaveBeenCalledTimes(2)
  })

  it('reports the clip count and ignores invalid opens', () => {
    const session = new EditorSession(['one', 'two'])
    const notify = vi.fn()
    session.subscribe(notify)

    expect(session.getSnapshot().count).toBe(2)
    expect(session.open('missing')).toBe(false)
    expect(session.getSnapshot().selectedKey).toBeNull()
    expect(notify).not.toHaveBeenCalled()
  })

  it('keeps one open tab for the window: a second click collapses it, clips and closing keep it', () => {
    const session = new EditorSession(['a', 'b'])
    const notify = vi.fn()
    session.subscribe(notify)

    session.toggleTab('color')
    expect(session.getSnapshot().tab).toBe('color')
    session.open('a')
    session.step(1)
    session.close()
    session.replaceClips(['b', 'c'])
    expect(session.getSnapshot().tab, 'the tab outlives clips and the window').toBe('color')
    session.toggleTab('color')
    expect(session.getSnapshot().tab).toBeNull()
    session.selectTab('frame')
    const snapshot = session.getSnapshot()
    session.selectTab('frame')
    expect(session.getSnapshot()).toBe(snapshot)
    expect(notify).toHaveBeenCalledTimes(7)
  })
})
