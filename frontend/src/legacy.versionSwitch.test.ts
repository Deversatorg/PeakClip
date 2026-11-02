// @vitest-environment node
import { afterEach, expect, it, vi } from 'vitest'
import * as versionStore from './features/clip-editor/versionStore'
import { switchClipVersion } from './shared/api/versionSwitch'
import { sliceLegacy } from './test/legacySlice'

afterEach(() => {
  versionStore.clearAll()
  vi.unstubAllGlobals()
})

interface Card {
  dataset: { burning: string; clipKey: string }
  isConnected: boolean
  querySelector: () => { dataset: { clipId: string; url: string }; value: string }
}

function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>(yes => { resolve = yes })
  return { promise, resolve }
}

function setup() {
  const answer = deferred<Response>()
  const fetch = vi.fn((_url: string, _init?: RequestInit) => answer.promise)
  // The request module runs outside the slice's sandbox and uses the real global fetch.
  vi.stubGlobal('fetch', fetch)
  const apply = vi.fn()
  const restoreTitle = vi.fn()
  const restoreGrade = vi.fn()
  const reconcile = vi.fn(async () => ({ checked: true, matched: false }))
  const input = { dataset: { clipId: 'clip-a', url: '/files/original.mp4' }, value: 'Draft title' }
  // The card key and the title field id are the same domKey (clipCardShellHost).
  const card: Card = { dataset: { burning: '', clipKey: 'clip-a' }, isConnected: true, querySelector: () => input }
  const scope = sliceLegacy<{ switchCardVersion: (card: Card, id: string, tr: object) => Promise<void>; workRefusalText: unknown }>(
    ['workRefusalText', 'switchCardVersion'], {
      versionStore, switchClipVersion, isValidClipUrl: () => true, CURRENT_JOB: 'job-a',
      clipFileLinks: (current: Card) => ({ wideUrl: current.querySelector().dataset.url }),
      recoverClipUrl: () => '', t: (_tr: object, _key: string, fallback: string) => fallback,
      twinCards: () => [], restoreVersionTitleStyle: restoreTitle,
      restoreVersionColorGrade: restoreGrade, applyFramingResult: apply,
      reconcileClipVersion: reconcile,
    },
  )
  return { scope, card, answer, fetch, apply, restoreTitle, restoreGrade, reconcile }
}

const response = (body: object, status = 200) => new Response(JSON.stringify(body), { status })

it('posts one switch request, blocks concurrent switches and applies the server title', async () => {
  const { scope, card, answer, fetch, apply, restoreTitle, restoreGrade } = setup()
  const first = scope.switchCardVersion(card, 'v2', {})
  await scope.switchCardVersion(card, 'v3', {})
  expect(fetch).toHaveBeenCalledOnce()
  expect(JSON.parse(fetch.mock.calls[0]![1]!.body as string)).toEqual({
    clip_url: '/files/original.mp4', version_id: 'v2',
  })
  expect(versionStore.getSnapshot('clip-a')?.busy).toBe(true)

  answer.resolve(response({ title: 'Saved title', title_style: { mode: 'intro' } }))
  await first
  expect(restoreTitle).toHaveBeenCalledOnce()
  expect(restoreGrade).toHaveBeenCalledOnce()
  expect(apply).toHaveBeenCalledWith(card, expect.anything(), 'Saved title', {})
  expect(versionStore.getSnapshot('clip-a')).toMatchObject({ busy: false, error: null })
})

it('shows a failed switch and clears busy; ignores an answer after run reset', async () => {
  const { scope, card, answer, apply } = setup()
  const failed = scope.switchCardVersion(card, 'v2', {})
  answer.resolve(response({ detail: 'missing version' }, 404))
  await failed
  expect(versionStore.getSnapshot('clip-a')?.error).toContain('missing version')
  expect(versionStore.getSnapshot('clip-a')?.busy).toBe(false)

  const next = setup()
  const pending = next.scope.switchCardVersion(next.card, 'v3', {})
  versionStore.clearAll()
  next.answer.resolve(response({ title: 'Old run' }))
  await pending
  expect(next.apply).not.toHaveBeenCalled()
  expect(apply).not.toHaveBeenCalled()
  expect(versionStore.getSnapshot('clip-a')).toBeUndefined()
})

it('P fee811e: a rate-limited or paused switch says why', async () => {
  for (const [status, detail, text] of [[429, 'rate', 'Слишком часто'], [503, 'pilot_paused', 'временно приостановлены']] as const) {
    const { scope, card, answer, reconcile } = setup()
    const failed = scope.switchCardVersion(card, 'v2', {})
    answer.resolve(response({ detail }, status))
    await failed
    // 5xx — потерянный ответ: сначала сверка с прогоном; не переключилось — причина (P).
    if (status === 503) expect(reconcile).toHaveBeenCalledWith(card, 'v2', 'job-a', expect.any(Function), {})
    expect(versionStore.getSnapshot('clip-a')?.error).toContain(text)
    versionStore.clearAll()
  }
})

it('clears busy when the card disappears before the switch response', async () => {
  const { scope, card, answer, apply } = setup()
  const pending = scope.switchCardVersion(card, 'v2', {})
  card.isConnected = false
  answer.resolve(response({ title: 'Detached' }))
  await pending
  expect(apply).not.toHaveBeenCalled()
  expect(versionStore.getSnapshot('clip-a')?.busy).toBe(false)
})

it('ignores a switch response after retain removes the old card key', async () => {
  const { scope, card, answer, apply } = setup()
  versionStore.ensure('clip-a', [{ version_id: 'v1', active: true }], 'v1')
  const pending = scope.switchCardVersion(card, 'v2', {})
  const epoch = versionStore.generation()
  versionStore.retain(new Set())
  const replacement = versionStore.reset('clip-a', [{ version_id: 'v3', active: true }], 'v3')
  card.isConnected = false
  answer.resolve(response({ title: 'Old card' }))
  await pending
  expect(versionStore.generation()).toBe(epoch)
  expect(versionStore.getSnapshot('clip-a')).toBe(replacement)
  expect(apply).not.toHaveBeenCalled()
})

it('ignores a switch response after a fresh card replaces the same key', async () => {
  const { scope, card, answer, apply } = setup()
  versionStore.ensure('clip-a', [{ version_id: 'v1', active: true }], 'v1')
  const pending = scope.switchCardVersion(card, 'v2', {})
  const replacement = versionStore.reset('clip-a', [{ version_id: 'v3', active: true }], 'v3')
  card.isConnected = false
  answer.resolve(response({ title: 'Old card' }))
  await pending
  expect(versionStore.getSnapshot('clip-a')).toBe(replacement)
  expect(apply).not.toHaveBeenCalled()
})
