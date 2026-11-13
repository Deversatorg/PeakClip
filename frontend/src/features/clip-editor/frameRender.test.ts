// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest'
import { waitForRender } from '../../shared/api/renderPolling'
import { runFrameRender, type FrameRenderOptions, type FrameRenderStatus } from './frameRender'
import queuedPost from '../../../test/fixtures/api/m/renders/post__clips.rerender-framing__queued.json'
import unauthorizedPost from '../../../test/fixtures/api/m/renders/post__clips.rerender-framing__unauthorized.json'
import queuedPoll from '../../../test/fixtures/api/m/renders/get__renders.render_id__queued.json'
import donePoll from '../../../test/fixtures/api/m/renders/get__renders.render_id__done.json'
import refusalPoll from '../../../test/fixtures/api/m/renders/get__renders.render_id__done_refusal.json'
import errorPoll from '../../../test/fixtures/api/m/renders/get__renders.render_id__error.json'

type Reply = { response: { status: number; body: unknown } }

function response(fixture: Reply): Response {
  return new Response(JSON.stringify(fixture.response.body), {
    status: fixture.response.status,
    headers: { 'content-type': 'application/json' },
  })
}

function setup(post: Reply, polls: Reply[]) {
  const card = document.createElement('div')
  card.dataset.clipKey = 'chat-c1'
  const twin = document.createElement('div')
  twin.dataset.clipKey = 'ml-c1'
  document.body.append(card, twin)
  let activeCard = card
  let jobId = 'run-a'
  let generation = 1
  let status: FrameRenderStatus | null = null
  let pollIndex = 0
  const fetchImpl = vi.fn<typeof fetch>(async (url, init) => {
    if (init?.method === 'POST') return response(post)
    if (String(url).startsWith('/api/renders/')) {
      const answer = polls[Math.min(pollIndex, polls.length - 1)]
      if (!answer) throw new Error('unexpected poll')
      pollIndex += 1
      return response(answer)
    }
    throw new Error(`unexpected request: ${url}`)
  })
  const setUi = vi.fn((next: FrameRenderStatus | null) => { status = next })
  const applyResult = vi.fn()
  const askToSignIn = vi.fn()
  const options: FrameRenderOptions = {
    card, jobId, generation,
    currentJob: () => jobId,
    currentGeneration: () => generation,
    cardForKey: key => key === 'chat-c1' ? activeCard : null,
    twinCards: () => [twin],
    payload: { clip_url: '/files/run-a/clip.mp4', mode: 'manual' },
    waitForRender: (id, onStatus) => waitForRender(id, { stuckMessage: 'stuck', fetchImpl, onStatus,
      delay: async () => undefined, now: () => 0 }),
    applyResult,
    setUi,
    hasState: () => true,
    currentStatus: () => status,
    askToSignIn,
    messages: { processing: 'Rendering', queued: 'Queued', queueFull: 'Queue full',
      alreadyQueued: 'Already queued', queueUnavailable: 'Queue unavailable',
      resultUnavailable: 'Result unavailable', done: 'Done {version} ({mode})',
      sessionExpired: 'Session expired', error: 'Error' },
    fetchImpl,
    actor: 'owner',
  }
  return { options, fetchImpl, setUi, applyResult, askToSignIn,
    changeJob: () => { jobId = 'run-b' }, changeGeneration: () => { generation += 1 },
    replaceCard: () => { activeCard = document.createElement('div') }, card, twin }
}

afterEach(() => { document.body.replaceChildren() })

describe('runFrameRender with captured API responses', () => {
  it('waits through queued, applies done to both cards and clears busy', async () => {
    const h = setup(queuedPost, [queuedPoll, donePoll])
    await runFrameRender(h.options)
    expect(h.fetchImpl).toHaveBeenCalledTimes(3)
    expect(h.setUi).toHaveBeenCalledWith({ kind: 'busy', text: 'Queued' }, true)
    expect(h.applyResult).toHaveBeenCalledTimes(2)
    expect(h.applyResult.mock.calls.map(([card]) => card)).toEqual([h.card, h.twin])
    expect(h.setUi).toHaveBeenLastCalledWith({ kind: 'success', text: 'Done v2 (manual)' }, false)
  })

  it('shows temporary queue outage and a lost accepted result in the current card', async () => {
    const unavailable = { response: { status: 503, body: { detail: 'render_queue_unavailable' } } }
    const recovered = setup(queuedPost, [unavailable, donePoll])
    await runFrameRender(recovered.options)
    expect(recovered.setUi).toHaveBeenCalledWith({ kind: 'busy', text: 'Queue unavailable' }, true)

    const lost = setup(queuedPost, [{ response: { status: 404, body: { detail: 'missing' } } }])
    await runFrameRender(lost.options)
    expect(lost.setUi).toHaveBeenLastCalledWith({ kind: 'error',
      text: 'Error: Result unavailable' }, false)
  })

  it.each([
    ['render_queue_full', 'Queue full'],
    ['render_already_queued', 'Already queued'],
    ['render_queue_unavailable', 'Queue unavailable'],
  ])('explains rejected render admission: %s', async (code, message) => {
    const h = setup({ response: { status: 503, body: { detail: code } } }, [])
    await runFrameRender(h.options)
    expect(h.setUi).toHaveBeenLastCalledWith({ kind: 'error', text: `Error: ${message}` }, false)
  })

  it('shows the real 400 done response as a refusal despite error_type=error', async () => {
    const h = setup(queuedPost, [refusalPoll])
    await runFrameRender(h.options)
    expect(h.applyResult).not.toHaveBeenCalled()
    expect(h.setUi).toHaveBeenLastCalledWith(expect.objectContaining({ kind: 'refusal',
      text: expect.stringContaining('Чистый исходный клип не найден') }), false)
  })

  it('shows an RQ error without applying a version', async () => {
    const h = setup(queuedPost, [errorPoll])
    await runFrameRender(h.options)
    expect(h.applyResult).not.toHaveBeenCalled()
    expect(h.setUi).toHaveBeenLastCalledWith({ kind: 'error',
      text: 'Error: Перерисовка не завершилась. Попробуйте ещё раз.' }, false)
  })

  it('opens sign-in on POST 401', async () => {
    const h = setup(unauthorizedPost, [])
    await runFrameRender(h.options)
    expect(h.askToSignIn).toHaveBeenCalledOnce()
    expect(h.setUi).toHaveBeenLastCalledWith({ kind: 'refusal', text: 'Session expired' }, false)
  })

  it('clears busy while a retained framing state has no status', async () => {
    const h = setup(queuedPost, [donePoll])
    h.options.currentStatus = () => null
    await runFrameRender(h.options)
    expect(h.setUi).toHaveBeenLastCalledWith(null, false)
  })

  it('ignores a late result after a job change', async () => {
    let release: (answer: Response) => void = () => undefined
    const h = setup(queuedPost, [donePoll])
    h.options.fetchImpl = vi.fn<typeof fetch>(() => new Promise(resolve => { release = resolve }))
    const pending = runFrameRender(h.options)
    h.changeJob()
    release(response(queuedPost))
    await pending
    expect(h.applyResult).not.toHaveBeenCalled()
    expect(h.setUi).toHaveBeenCalledTimes(1)
  })

  it('ignores a render reply after its page leaves while the card remains connected', async () => {
    let release: (answer: Response) => void = () => undefined
    let pageAlive = true
    const h = setup(queuedPost, [donePoll])
    h.options.alive = () => pageAlive
    h.options.fetchImpl = vi.fn<typeof fetch>(() => new Promise(resolve => { release = resolve }))
    const pending = runFrameRender(h.options)
    pageAlive = false
    release(response(queuedPost))
    await pending
    expect(h.card.isConnected).toBe(true)
    expect(h.applyResult).not.toHaveBeenCalled()
    expect(h.setUi).toHaveBeenCalledTimes(1)
  })

  it.each([
    ['card replacement', (h: ReturnType<typeof setup>) => h.replaceCard()],
    ['framing generation change', (h: ReturnType<typeof setup>) => h.changeGeneration()],
  ])('ignores a late result after %s', async (_name, invalidate) => {
    let release: (answer: Response) => void = () => undefined
    const h = setup(queuedPost, [donePoll])
    h.options.fetchImpl = vi.fn<typeof fetch>(() => new Promise(resolve => { release = resolve }))
    const pending = runFrameRender(h.options)
    invalidate(h)
    release(response(queuedPost))
    await pending
    expect(h.applyResult).not.toHaveBeenCalled()
    expect(h.setUi).toHaveBeenCalledTimes(1)
  })
})
