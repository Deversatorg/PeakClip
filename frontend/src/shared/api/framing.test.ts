import { afterEach, describe, expect, it, vi } from 'vitest'
import { rerenderFraming } from './framing'

const payload = {
  clip_url: 'https://example.test/clip.mp4',
  vertical_url: null,
  subtitle_url: null,
  mode: 'auto',
  manual_crop: null,
  color_grade: null,
}

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

afterEach(() => sessionStorage.clear())

describe('rerenderFraming', () => {
  it('posts the legacy request shape and returns a synchronous result', async () => {
    const result = { version_id: 'v2', mode: 'auto' }
    const fetchImpl = vi.fn<typeof fetch>().mockResolvedValue(json(result))
    const waitForRender = vi.fn()

    await expect(rerenderFraming(payload, waitForRender, fetchImpl, 'tester')).resolves.toEqual(result)
    expect(fetchImpl).toHaveBeenCalledOnce()
    expect(fetchImpl).toHaveBeenCalledWith('/api/clips/rerender-framing', {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', 'Idempotency-Key': expect.any(String) },
      body: JSON.stringify(payload),
      signal: expect.any(AbortSignal),
    })
    expect(waitForRender).not.toHaveBeenCalled()
  })

  it('waits for a 202 render and returns the completed result', async () => {
    const completed = { version_id: 'v3', template: 'smart' }
    const fetchImpl = vi.fn<typeof fetch>().mockResolvedValue(json({ render_id: 'render-7' }, 202))
    const waitForRender = vi.fn().mockResolvedValue(completed)

    await expect(rerenderFraming(payload, waitForRender, fetchImpl, 'tester')).resolves.toEqual(completed)
    expect(waitForRender).toHaveBeenCalledOnce()
    expect(waitForRender).toHaveBeenCalledWith('render-7')
  })

  it('throws a refusal error for status 400 using detail', async () => {
    const fetchImpl = vi.fn<typeof fetch>().mockResolvedValue(json({ detail: 'invalid_crop' }, 400))

    await expect(rerenderFraming(payload, vi.fn(), fetchImpl, 'tester')).rejects.toMatchObject({
      message: 'invalid_crop',
      status: 400,
      errorType: 'refusal',
    })
  })

  it('throws an error for other failed statuses and falls back to the HTTP status', async () => {
    const fetchImpl = vi.fn<typeof fetch>().mockResolvedValue(json({}, 503))

    await expect(rerenderFraming(payload, vi.fn(), fetchImpl, 'tester')).rejects.toMatchObject({
      message: 'HTTP 503',
      status: 503,
      errorType: 'render-failed',
    })
  })

  it('preserves malformed-body and network errors', async () => {
    const malformed = vi.fn<typeof fetch>().mockResolvedValue(new Response('<html>bad gateway</html>', { status: 200 }))
    await expect(rerenderFraming(payload, vi.fn(), malformed, 'tester')).rejects.toMatchObject({ errorType: 'invalid-response' })

    const networkError = new TypeError('Failed to fetch')
    const disconnected = vi.fn<typeof fetch>().mockRejectedValue(networkError)
    await expect(rerenderFraming(payload, vi.fn(), disconnected, 'tester')).rejects.toMatchObject({
      errorType: 'network', message: networkError.message,
    })
  })
})
