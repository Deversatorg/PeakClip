import { afterEach, describe, expect, it, vi } from 'vitest'
import { submitRenderRequest } from './renderRequest'

const url = '/api/renders/clip'
const payload = { clip_id: 'one' }
const response = (status: number, body: unknown) => new Response(JSON.stringify(body), { status })

afterEach(() => { sessionStorage.clear(); vi.restoreAllMocks() })

describe('submitRenderRequest', () => {
  it('reuses an idempotency key after network failure and clears it after 200', async () => {
    const keys: string[] = []
    const fetcher = vi.fn(async (_url: RequestInfo | URL, init?: RequestInit) => {
      keys.push(new Headers(init?.headers).get('Idempotency-Key') || '')
      if (keys.length === 1) throw new Error('offline')
      return response(200, { ok: true })
    })
    await expect(submitRenderRequest('clip', url, payload, { actor: 'a', fetchImpl: fetcher })).rejects.toMatchObject({ errorType: 'network', status: 0 })
    await expect(submitRenderRequest('clip', url, payload, { actor: 'a', fetchImpl: fetcher })).resolves.toEqual({ ok: true })
    expect(keys[0]).toBeTruthy()
    expect(keys[1]).toBe(keys[0])
    expect(sessionStorage.length).toBe(0)
  })

  it('uses distinct keys for concurrent clip payloads', async () => {
    const keys: string[] = []
    const fetcher = vi.fn(async (_url: RequestInfo | URL, init?: RequestInit) => {
      keys.push(new Headers(init?.headers).get('Idempotency-Key') || '')
      throw new Error('offline')
    })
    for (const id of ['one', 'two']) await expect(submitRenderRequest('clip', url, { clip_id: id }, { actor: 'a', fetchImpl: fetcher })).rejects.toMatchObject({ errorType: 'network' })
    expect(keys[0]).not.toBe(keys[1])
  })

  it('resolves actor with same-origin auth lookup and posts same-origin', async () => {
    const fetcher = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      void init
      return input === '/api/auth/me' ? response(200, { email: 'user@example.com' }) : response(200, { ok: true })
    })
    await submitRenderRequest('clip', url, payload, { fetchImpl: fetcher })
    expect(fetcher.mock.calls[0]?.[1]).toMatchObject({ credentials: 'same-origin' })
    expect(fetcher.mock.calls[1]?.[1]).toMatchObject({ credentials: 'same-origin', method: 'POST' })
  })

  it('waits after 202 and only clears when polling succeeds', async () => {
    const fetcher = vi.fn(async () => response(202, { render_id: 'r1' }))
    const completed = { version_id: 'v2' }
    const wait = vi.fn().mockRejectedValueOnce(new Error('poll interrupted')).mockResolvedValueOnce(completed)
    await expect(submitRenderRequest('clip', url, payload, { actor: 'a', fetchImpl: fetcher, waitForRender: wait })).rejects.toThrow('poll interrupted')
    expect(sessionStorage.length).toBe(1)
    await expect(submitRenderRequest('clip', url, payload,
      { actor: 'a', fetchImpl: fetcher, waitForRender: wait })).resolves.toEqual(completed)
    expect(sessionStorage.length).toBe(0)
    expect(wait).toHaveBeenCalledWith('r1', { render_id: 'r1' })
  })

  it.each([429, 503])('preserves attempt after %s', async (status) => {
    const fetcher = vi.fn(async () => response(status, { detail: { code: 'busy' } }))
    await expect(submitRenderRequest('clip', url, payload, { actor: 'a', fetchImpl: fetcher })).rejects.toMatchObject({ status })
    expect(sessionStorage.length).toBe(1)
  })

  it('keeps the same attempt and asks for sign-in on a bodyless 401', async () => {
    const keys: string[] = []
    const fetcher = vi.fn(async (_url: RequestInfo | URL, init?: RequestInit) => {
      keys.push(new Headers(init?.headers).get('Idempotency-Key') || '')
      return new Response(null, { status: 401 })
    })
    for (let attempt = 0; attempt < 2; attempt++) {
      await expect(submitRenderRequest('clip', url, payload,
        { actor: 'a', fetchImpl: fetcher })).rejects.toMatchObject({ status: 401, errorType: 'signin' })
    }
    expect(keys[0]).toBeTruthy()
    expect(keys[1]).toBe(keys[0])
    expect(sessionStorage.length).toBe(1)
  })

  it('clears definitive 400 and marks queue admission errors', async () => {
    const fetcher = vi.fn(async () => response(400, { detail: { code: 'render_queue_full', message: 'Queue full' } }))
    await expect(submitRenderRequest('clip', url, payload, { actor: 'a', fetchImpl: fetcher })).rejects.toMatchObject({ status: 400, errorType: 'admission-busy', message: 'Queue full' })
    expect(sessionStorage.length).toBe(0)
  })

  it('clears attempt after terminal poll failure', async () => {
    const fetcher = vi.fn(async () => response(202, { render_id: 'r1' }))
    const waitForRender = vi.fn().mockRejectedValue(Object.assign(new Error('render failed'), { renderTerminal: true }))
    await expect(submitRenderRequest('clip', url, payload, { actor: 'a', fetchImpl: fetcher, waitForRender })).rejects.toThrow('render failed')
    expect(sessionStorage.length).toBe(0)
  })
})
