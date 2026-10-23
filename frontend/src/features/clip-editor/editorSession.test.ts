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
    expect(session.getSnapshot()).toEqual({ clipKeys: ['c', 'b', 'd', 'e'], selectedKey: 'b', count: 4 })

    session.replaceClips(['c', 'd'])
    expect(session.getSnapshot()).toEqual({ clipKeys: ['c', 'd'], selectedKey: null, count: 2 })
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
})
