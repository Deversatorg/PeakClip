import { afterEach, describe, expect, it, vi } from 'vitest'
import { HealthStore, type RawHealth } from './healthStore'

const ready: RawHealth = { ok: true, status: 200, data: { ok: true, auth: true, pilotPaused: false } }

afterEach(() => vi.useRealTimers())

describe('HealthStore', () => {
  it('unites concurrent readers and retains the validated result', async () => {
    let resolve!: (value: RawHealth) => void
    const request = vi.fn(() => new Promise<RawHealth>(done => { resolve = done }))
    const store = new HealthStore(request, null)
    const first = store.load()
    const second = store.load()
    expect(request).toHaveBeenCalledTimes(1)
    resolve(ready)
    expect(await first).toBe(ready)
    expect(await second).toBe(ready)
    expect(store.getSnapshot()).toEqual({ status: 'ready', data: { ok: true, auth: true, pilotPaused: false } })
    await store.load()
    expect(request).toHaveBeenCalledTimes(1)
  })

  it('keeps the form closed on invalid and paused replies', async () => {
    const request = vi.fn().mockResolvedValueOnce({ ok: true, status: 200, data: {} })
      .mockResolvedValueOnce({ ok: true, status: 200, data: { ok: true } })
      .mockResolvedValueOnce({ ok: true, status: 200, data: { ok: true, pilotPaused: true } })
    const store = new HealthStore(request, null)
    await store.load()
    expect(store.getSnapshot().status).toBe('unconfirmed')
    // P 542d7c5: без pilotPaused запуск не подтверждён, но флаги (вход, лаборатория) читаются.
    await store.refresh()
    expect(store.getSnapshot()).toEqual({ status: 'unconfirmed', data: { ok: true, pilotPaused: false } })
    await store.refresh()
    expect(store.getSnapshot().status).toBe('paused')
  })

  it('an unconfirmed reply keeps the last confirmed pause or failure', async () => {
    const request = vi.fn()
      .mockResolvedValueOnce({ ok: true, status: 200, data: { ok: true, pilotPaused: true } })
      .mockResolvedValueOnce({ ok: true, status: 200, data: { ok: 'yes' } })
      .mockRejectedValueOnce(new Error('offline'))
      .mockResolvedValueOnce({ ok: true, status: 200, data: { ok: false, pilotPaused: false } })
      .mockResolvedValueOnce({ ok: false, status: 502, data: null })
      .mockResolvedValueOnce(ready)
    const store = new HealthStore(request, null)
    await store.load()
    expect(store.getSnapshot().status).toBe('paused')
    await store.refresh()
    expect(store.getSnapshot().status).toBe('paused')
    await store.refresh().catch(() => {})
    expect(store.getSnapshot().status).toBe('paused')
    await store.refresh()
    expect(store.getSnapshot().status).toBe('unavailable')
    await store.refresh()
    expect(store.getSnapshot().status).toBe('unavailable')
    await store.refresh()
    expect(store.getSnapshot().status).toBe('ready')
  })

  it('retries a failure after 30 seconds and removes its timer on unsubscribe', async () => {
    vi.useFakeTimers()
    const request = vi.fn().mockRejectedValueOnce(new Error('offline')).mockResolvedValue(ready)
    const store = new HealthStore(request, document)
    const unsubscribe = store.subscribe(() => {})
    await vi.waitFor(() => expect(store.getSnapshot().status).toBe('unconfirmed'))
    await vi.advanceTimersByTimeAsync(30_000)
    expect(store.getSnapshot().status).toBe('ready')
    expect(request).toHaveBeenCalledTimes(2)
    unsubscribe()
    expect(vi.getTimerCount()).toBe(0)
  })

  it('checks immediately when the tab returns, with one request in flight', async () => {
    let hidden = false
    const page = document
    const original = Object.getOwnPropertyDescriptor(page, 'hidden')
    Object.defineProperty(page, 'hidden', { configurable: true, get: () => hidden })
    try {
      const request = vi.fn().mockResolvedValueOnce({ ok: true, status: 200, data: { ok: false, pilotPaused: false } })
        .mockResolvedValue(ready)
      const store = new HealthStore(request, page)
      const unsubscribe = store.subscribe(() => {})
      await vi.waitFor(() => expect(store.getSnapshot().status).toBe('unavailable'))
      hidden = true
      page.dispatchEvent(new Event('visibilitychange'))
      hidden = false
      page.dispatchEvent(new Event('visibilitychange'))
      await vi.waitFor(() => expect(store.getSnapshot().status).toBe('ready'))
      expect(request).toHaveBeenCalledTimes(2)
      unsubscribe()
    } finally {
      if (original) Object.defineProperty(page, 'hidden', original)
      else Reflect.deleteProperty(page, 'hidden')
    }
  })
})
