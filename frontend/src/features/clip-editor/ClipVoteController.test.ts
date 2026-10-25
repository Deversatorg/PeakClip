import { afterEach, describe, expect, it, vi } from 'vitest'
import { ClipVoteController, type ClipRating, type ClipVoteResult } from './ClipVoteController'

afterEach(() => vi.useRealTimers())

const rating = (grade: number): ClipRating => ({ grade, reasons: [], note: '' })

describe('ClipVoteController', () => {
  it('shares immutable snapshots with twin subscribers', async () => {
    let resolve!: (value: ClipVoteResult) => void
    const controller = new ClipVoteController(null, () => new Promise((done) => { resolve = done }))
    let a = 0, b = 0
    controller.subscribe(() => a++)
    controller.subscribe(() => b++)
    const saved = rating(1)
    const action = controller.act('run', 'clip', () => saved)
    await Promise.resolve()
    expect(controller.getSnapshot()).toMatchObject({ shown: saved, busy: true })
    expect(controller.getSnapshot()).toBe(controller.getSnapshot())
    expect(Object.isFrozen(controller.getSnapshot())).toBe(true)
    resolve({ ok: true, rating: saved, problem: '' })
    await action
    expect(a).toBeGreaterThan(0)
    expect(b).toBe(a)
    expect(controller.getSnapshot().saved).toEqual(saved)
    controller.dispose()
  })

  it('builds queued actions from the last confirmed rating', async () => {
    const sent: (ClipRating | null)[] = []
    const controller = new ClipVoteController(null, async (_run, _clip, value) => {
      sent.push(value)
      return { ok: true, rating: value, problem: '' }
    })
    const first = controller.act('r', 'c', () => rating(1))
    const second = controller.act('r', 'c', (previous) => rating((previous?.grade ?? 0) + 1))
    await Promise.all([first, second])
    expect(sent).toEqual([rating(1), rating(2)])
    expect(controller.getSnapshot().saved).toEqual(rating(2))
    controller.dispose()
  })

  it('rolls a failed action back to confirmed state before applying the next queued action', async () => {
    const sent: (ClipRating | null)[] = []
    const controller = new ClipVoteController(rating(0), async (_run, _clip, value) => {
      sent.push(value)
      return sent.length === 1
        ? { ok: false, rating: null, problem: 'offline' }
        : { ok: true, rating: value, problem: '' }
    })
    await controller.act('r', 'c', () => rating(1))
    expect(controller.getSnapshot()).toMatchObject({ saved: rating(0), shown: rating(0), status: { kind: 'error', problem: 'offline' } })
    await controller.act('r', 'c', (previous) => rating((previous?.grade ?? 0) + 1))
    expect(sent).toEqual([rating(1), rating(1)])
    expect(controller.getSnapshot().saved).toEqual(rating(1))
    controller.dispose()
  })

  it('reconciles only changed server values while idle', () => {
    const controller = new ClipVoteController(rating(1))
    let calls = 0
    controller.subscribe(() => calls++)
    controller.reconcile(rating(1))
    expect(calls).toBe(0)
    controller.reconcile(rating(2))
    expect(controller.getSnapshot()).toMatchObject({ saved: rating(2), shown: rating(2) })
    expect(calls).toBe(1)
    controller.dispose()
  })

  it('settles state and timer if onSaved throws, and clears timer on disposal', async () => {
    vi.useFakeTimers()
    const controller = new ClipVoteController(null,
      async (_run, _clip, value) => ({ ok: true, rating: value, problem: '' }),
      () => { throw new Error('callback failure') })
    const listener = vi.fn()
    controller.subscribe(listener)
    await controller.act('r', 'c', () => rating(1))
    expect(controller.getSnapshot()).toMatchObject({ saved: rating(1), busy: false, status: { kind: 'saved' } })
    const updates = listener.mock.calls.length
    controller.dispose()
    await vi.advanceTimersByTimeAsync(5000)
    expect(listener).toHaveBeenCalledTimes(updates)
  })
})
