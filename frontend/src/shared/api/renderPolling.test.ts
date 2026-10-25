// @vitest-environment node
import { expect, it, vi } from 'vitest'
import { waitForRender } from './renderPolling'

function response(status: number, body: unknown): Response {
  return { status, ok: status >= 200 && status < 300, json: async () => body } as Response
}

function harness(replies: Array<Response | Error>) {
  let time = 0
  const fetchImpl = vi.fn(async () => {
    const next = replies.shift()
    if (next instanceof Error) throw next
    if (!next) throw new Error('unexpected poll')
    return next
  }) as unknown as typeof fetch
  const delay = vi.fn(async (ms: number) => { time += ms })
  const now = () => time
  return { fetchImpl, delay, now }
}

const options = (h: ReturnType<typeof harness>) => ({ ...h, stuckMessage: 'localized stuck' })

it('polls the encoded render id and returns the first completed item', async () => {
  const item = { ok: true, url: '/render.mp4' }
  const h = harness([response(200, { status: 'queued' }), response(200, { status: 'done', results: [item, { ok: true }] })])
  await expect(waitForRender('id /?', options(h))).resolves.toEqual(item)
  expect(h.fetchImpl).toHaveBeenNthCalledWith(1, '/api/renders/id%20%2F%3F')
  expect(h.delay).toHaveBeenCalledTimes(2)
  expect(h.delay).toHaveBeenCalledWith(1_000)
})

it('stops a queued render after the queue limit and the overall wait after its limit', async () => {
  const queued = harness([response(200, { status: 'queued' })])
  const queuedClock = vi.fn().mockReturnValueOnce(0).mockReturnValue(15 * 60 * 1_000 + 1)
  await expect(waitForRender('r', { ...options(queued), now: queuedClock })).rejects.toMatchObject({
    message: 'localized stuck', status: 503, errorType: 'stuck', renderTerminal: false,
  })

  const overall = harness([])
  const overallClock = vi.fn().mockReturnValueOnce(0).mockReturnValue(35 * 60 * 1_000 + 1)
  await expect(waitForRender('r', { ...options(overall), now: overallClock })).rejects.toMatchObject({
    message: 'localized stuck', status: 503, errorType: 'stuck', renderTerminal: false,
  })
  expect(overall.fetchImpl).not.toHaveBeenCalled()
})

it('tolerates four transient 5xx replies and continues polling', async () => {
  const h = harness([
    response(503, {}), response(502, {}), response(500, {}), response(503, {}),
    response(200, { status: 'done', results: [{ ok: true, id: 'complete' }] }),
  ])
  await expect(waitForRender('r', options(h))).resolves.toEqual({ ok: true, id: 'complete' })
  expect(h.fetchImpl).toHaveBeenCalledTimes(5)
})

it('marks worker result failures terminal and retryable state errors nonterminal', async () => {
  const itemFailure = harness([response(200, {
    status: 'done', error_type: 'worker', http_status: 422,
    results: [{ ok: false, refusal: 'blocked', status: 400 }],
  })])
  await expect(waitForRender('r', options(itemFailure))).rejects.toMatchObject({
    message: 'blocked', status: 400, errorType: 'worker', renderTerminal: true,
  })

  const retryable = harness([response(200, { status: 'error', error: 'temporary', retryable: true })])
  await expect(waitForRender('r', options(retryable))).rejects.toMatchObject({
    message: 'temporary', status: 500, errorType: 'error', renderTerminal: false,
  })
  const terminal = harness([response(200, { status: 'error', error: 'failed', retryable: false })])
  await expect(waitForRender('r', options(terminal))).rejects.toMatchObject({ renderTerminal: true })
})

it('keeps network and 404 failures nonterminal with their status metadata', async () => {
  const network = new Error('offline')
  const offline = harness([network, network, network, network, network])
  await expect(waitForRender('r', options(offline))).rejects.toMatchObject({
    message: 'offline', status: 0, errorType: 'network', renderTerminal: false,
  })

  const missing = harness([response(404, { detail: 'missing', error_type: 'gone' })])
  await expect(waitForRender('r', options(missing))).rejects.toMatchObject({
    message: 'missing', status: 404, errorType: 'gone', renderTerminal: false,
  })
})
