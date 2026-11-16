import { afterEach, expect, it, vi } from 'vitest'
import { restoreClipTitle } from '../../shared/api/restoreTitle'
import { switchClipVersion } from '../../shared/api/versionSwitch'
import type { StateReply } from '../../shared/api/jobs'
import { RestoreStore } from './restoreStore'
import { createVersionActions, type Reconciled, type VersionActionDeps } from './versionActions'
import * as versionStore from './versionStore'

// Переключение версии и «Вернуть исходное видео» (P 37301d4, 20e58ec, 6478259,
// P08, P fee811e). Перенесено из legacy.versionSwitch.test.ts и
// legacy.restoreTitle.test.ts (порция 5.6.3); на странице —
// test_versions_restore_browser.cjs и сценарии редактора.

afterEach(() => {
  versionStore.clearAll()
  vi.unstubAllGlobals()
  document.body.innerHTML = ''
})

function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>(yes => { resolve = yes })
  return { promise, resolve }
}

const response = (body: object, status = 200) => new Response(JSON.stringify(body), { status })

function setup({ job = 'job-a', run = null as StateReply | null, source = '/files/job-a/a.mp4', twin = false } = {}) {
  let pageAlive = true
  document.body.innerHTML = `<article class="clip" data-clip-key="clip-a" data-server-key="uid-a">
    <div class="clip__title-status"></div></article>
    <article class="clip" data-clip-key="ml-a"></article>`
  const card = document.querySelector<HTMLElement>('.clip')!
  const status = card.querySelector('.clip__title-status')!
  const answer = deferred<Response>()
  const fetch = vi.fn((_url: string, _init?: RequestInit) => answer.promise)
  vi.stubGlobal('fetch', fetch)
  const restores = new RestoreStore()
  const calls: string[] = []
  const deps: VersionActionDeps = {
    alive: () => pageAlive,
    job: () => job,
    versions: versionStore,
    restores,
    links: () => ({ wideUrl: source, verticalUrl: '/files/job-a/a_vertical.mp4' }),
    recover: () => { calls.push('recover'); return null },
    validUrl: url => typeof url === 'string' && url.startsWith('/files/'),
    switchVersion: switchClipVersion,
    restoreTitle: restoreClipTitle,
    fetchJob: async () => { calls.push('fetchJob'); return run ?? { kind: 'failed', reason: 'network' } as StateReply },
    serverKey: clip => (clip as { uid?: string }).uid ?? '',
    twins: () => twin ? [document.querySelector<HTMLElement>('[data-clip-key="ml-a"]')!] : [],
    title: () => 'Draft title',
    applySwitched: (target, data, title) =>
      calls.push(`switched ${target.dataset.clipKey} ${title} ${data.version_id ?? ''}${data.restored ? ' restored' : ''}`),
    applyRestored: (target, _data, title) => calls.push(`restored ${target.dataset.clipKey} ${title}`),
    sessionExpired: () => calls.push('signin'),
    t: (_tr, _key, fallback) => fallback,
  }
  const actions = createVersionActions(deps)
  restores.reset('clip-a', true)
  return { actions, card, status, answer, fetch, restores, calls,
    leavePage: () => { pageAlive = false }, setJob: (next: string) => { job = next } }
}

/* ---------- переключение версии ---------- */

it('posts one switch request, blocks concurrent switches and applies the server title', async () => {
  const { actions, card, answer, fetch, calls } = setup()
  const first = actions.switchTo(card, 'v2', {})
  await actions.switchTo(card, 'v3', {})
  expect(fetch).toHaveBeenCalledOnce()
  expect(JSON.parse(fetch.mock.calls[0]![1]!.body as string)).toEqual({ clip_url: '/files/job-a/a.mp4', version_id: 'v2' })
  expect(versionStore.getSnapshot('clip-a')).toMatchObject({ busy: true, status: 'Переключаю…' })
  answer.resolve(response({ title: '  Saved title ', title_style: { mode: 'intro' } }))
  await first
  expect(calls).toEqual(['switched clip-a Saved title '])
  expect(versionStore.getSnapshot('clip-a')).toMatchObject({ busy: false, error: null, status: '' })
})

it('a version without a title keeps the typed one; a burning card is not switched', async () => {
  const { actions, card, answer, fetch, calls } = setup()
  card.dataset.burning = '1'
  await actions.switchTo(card, 'v2', {})
  expect(fetch).not.toHaveBeenCalled()
  delete card.dataset.burning
  const pending = actions.switchTo(card, 'v2', {})
  answer.resolve(response({ title: '   ' }))
  await pending
  expect(calls).toEqual(['switched clip-a Draft title '])
})

it('shows a failed switch and clears busy; ignores an answer after run reset', async () => {
  const { actions, card, answer, calls } = setup()
  const failed = actions.switchTo(card, 'v2', {})
  answer.resolve(response({ detail: 'missing version' }, 404))
  await failed
  expect(versionStore.getSnapshot('clip-a')).toMatchObject({ busy: false, error: 'Не удалось переключить: missing version' })

  const next = setup()
  const pending = next.actions.switchTo(next.card, 'v3', {})
  versionStore.clearAll()
  next.answer.resolve(response({ title: 'Old run' }))
  await pending
  expect(next.calls).toEqual([])
  expect(calls).toEqual([])
  expect(versionStore.getSnapshot('clip-a')).toBeUndefined()
})

it('P fee811e: a rate-limited switch says why; 401 asks to sign in', async () => {
  let ctx = setup()
  let pending = ctx.actions.switchTo(ctx.card, 'v2', {})
  ctx.answer.resolve(response({ detail: 'rate' }, 429))
  await pending
  expect(versionStore.getSnapshot('clip-a')?.error).toBe('Не удалось переключить: Слишком часто — попробуйте через несколько минут.')
  versionStore.clearAll()
  ctx = setup()
  pending = ctx.actions.switchTo(ctx.card, 'v2', {})
  ctx.answer.resolve(response({ detail: 'Нужно войти' }, 401))
  await pending
  expect(ctx.calls).toContain('signin')
})

it('a lost link to the source is said without a request', async () => {
  const { actions, card, status, fetch, calls, restores } = setup({ source: 'undefined' })
  await actions.switchTo(card, 'v2', {})
  expect(versionStore.getSnapshot('clip-a')).toMatchObject({ busy: false, error: expect.stringMatching(/Ссылка на исходный клип утеряна/) })
  restores.arm('clip-a')
  await actions.restore(card, {})
  expect(status.textContent).toMatch(/Ссылка на исходный клип утеряна/)
  expect(restores.getSnapshot('clip-a')).toMatchObject({ armed: false, busy: false })
  expect(fetch).not.toHaveBeenCalled()
  expect(calls).toEqual(['recover', 'recover'])
})

it('clears busy when the card disappears before the switch response', async () => {
  const { actions, card, answer, calls } = setup()
  const pending = actions.switchTo(card, 'v2', {})
  card.remove()
  answer.resolve(response({ title: 'Detached' }))
  await pending
  expect(calls).toEqual([])
  expect(versionStore.getSnapshot('clip-a')?.busy).toBe(false)
})

it('ignores a switch response after a fresh card replaces the same key', async () => {
  const { actions, card, answer, calls } = setup()
  versionStore.ensure('clip-a', [{ version_id: 'v1', active: true }], 'v1')
  const pending = actions.switchTo(card, 'v2', {})
  const replacement = versionStore.reset('clip-a', [{ version_id: 'v3', active: true }], 'v3')
  answer.resolve(response({ title: 'Old card' }))
  await pending
  expect(versionStore.getSnapshot('clip-a')).toBe(replacement)
  expect(calls).toEqual([])
})

it('a reply from a disposed page cannot change a still connected card or shared version UI', async () => {
  const { actions, card, answer, calls, leavePage } = setup()
  const pending = actions.switchTo(card, 'v2', {})
  leavePage()
  versionStore.setUi('clip-a', { busy: true, status: 'new page', error: null })
  const next = versionStore.getSnapshot('clip-a')
  answer.resolve(response({ title: 'Old page' }))
  await pending
  expect(card.isConnected).toBe(true)
  expect(calls).toEqual([])
  expect(versionStore.getSnapshot('clip-a')).toBe(next)
})

/* ---------- потерянный ответ и сверка с прогоном ---------- */

const snapshot = (clip: object): StateReply => ({ kind: 'snapshot', data: { clips: [clip] } } as never)

it.each([
  ['switched', snapshot({ uid: 'uid-a', active_version: 'v2', title: ' Версия два ', versions: [{ version_id: 'v2', kind: 'burn' }] }),
    { busy: false, error: null, status: '✓ Активна версия v2' }, ['fetchJob', 'switched clip-a Версия два v2']],
  ['unchanged', snapshot({ uid: 'uid-a', active_version: 'v1' }),
    { busy: false, error: 'Не удалось переключить: HTTP 503' }, ['fetchJob', 'switched clip-a Draft title v1']],
  ['unknown', null, { busy: false, error: 'Не удалось проверить результат. Обновите страницу.' }, ['fetchJob']],
  ['signin', { kind: 'signin' } as StateReply, { busy: false, error: null }, ['fetchJob', 'signin']],
] as const)('a lost switch reply is checked against the run: %s', async (_name, run, ui, calls) => {
  const ctx = setup({ run: run as StateReply | null })
  const pending = ctx.actions.switchTo(ctx.card, 'v2', {})
  ctx.answer.resolve(response({ detail: 'busy' }, 503))
  await pending
  expect(ctx.fetch).toHaveBeenCalledOnce()
  expect(versionStore.getSnapshot('clip-a')).toMatchObject(ui)
  expect(ctx.calls).toEqual(calls)
})

// P: 503 с кодом (пауза пилота, мало места) — потерянный ответ; после сверки с
// прогоном причина называется, а не «HTTP 503» (ревью порций 4–7, 315e0c6).
it.each([
  ['pilot_paused', 'временно приостановлены'],
  ['disk_space_low', 'мало свободного места'],
])('a 503 %s switch is checked against the run, then the reason is named', async (detail, text) => {
  const ctx = setup({ run: snapshot({ uid: 'uid-a', active_version: 'v1' }) })
  const pending = ctx.actions.switchTo(ctx.card, 'v2', {})
  ctx.answer.resolve(response({ detail }, 503))
  await pending
  expect(ctx.calls[0]).toBe('fetchJob')
  const error = versionStore.getSnapshot('clip-a')?.error ?? ''
  expect(error).toContain('Не удалось переключить')
  expect(error).toContain(text)
  expect(error).not.toContain('HTTP 503')
})

it.each([
  ['pilot_paused', 'временно приостановлены'],
  ['disk_space_low', 'мало свободного места'],
])('a 503 %s restore is checked against the run, then the reason is named', async (detail, text) => {
  const ctx = setup({ run: snapshot({ uid: 'uid-a', active_version: 'v2' }) })
  const pending = ctx.actions.restore(ctx.card, {})
  ctx.answer.resolve(response({ detail }, 503))
  await pending
  expect(ctx.calls).toEqual(['fetchJob', 'switched clip-a Draft title v2'])
  expect(ctx.status.textContent).toContain(text)
  expect(ctx.status.className).toBe('clip__title-status is-error')
  expect(ctx.restores.getSnapshot('clip-a').visible).toBe(true)
})

it('the check is stale when the run changed meanwhile; without a job or server key it is not checked', async () => {
  const ctx = setup({ run: snapshot({ uid: 'uid-a', active_version: 'v2' }) })
  const still = () => true
  ctx.setJob('job-b')
  expect(await ctx.actions.reconcile(ctx.card, 'v2', 'job-a', still, {})).toEqual({ stale: true } satisfies Reconciled)
  expect(await ctx.actions.reconcile(ctx.card, 'v2', null, still, {})).toEqual({ checked: false })
  delete ctx.card.dataset.serverKey
  expect(await ctx.actions.reconcile(ctx.card, 'v2', 'job-b', still, {})).toEqual({ checked: false })
  expect(ctx.calls.filter(c => c === 'fetchJob'), 'no server key — the run is not even read').toHaveLength(1)
})

it('the version already shown is not applied again; going back to the original is marked restored', async () => {
  const shown = setup({ run: snapshot({ uid: 'uid-a', active_version: 'v2' }) })
  versionStore.ensure('clip-a', [{ version_id: 'v2', active: true }], 'v2')
  expect(await shown.actions.reconcile(shown.card, 'v2', 'job-a', () => true, {})).toEqual({ checked: true, matched: true })
  expect(shown.calls).toEqual(['fetchJob'])
  versionStore.clearAll()
  const back = setup({ run: snapshot({ uid: 'uid-a', active_version: 'v1', title: 'Исходник',
    versions: [{ id: 'v1', kind: 'original' }, { version_id: 'v2', kind: 'burn' }] }), twin: true })
  await back.actions.reconcile(back.card, 'v1', 'job-a', () => true, {})
  expect(back.calls).toEqual(['fetchJob', 'switched clip-a Исходник v1 restored', 'switched ml-a Исходник v1 restored'])
})

/* ---------- «Вернуть исходное видео» ---------- */

it('posts once and applies the original to the card and its twin; the button is busy while it waits', async () => {
  const { actions, card, status, answer, fetch, restores, calls } = setup({ twin: true })
  restores.arm('clip-a')
  const pending = actions.restore(card, {})
  expect(restores.getSnapshot('clip-a')).toEqual({ visible: true, armed: true, busy: true })
  await actions.restore(card, {})
  expect(fetch).toHaveBeenCalledOnce()
  expect(JSON.parse(fetch.mock.calls[0]![1]!.body as string)).toEqual({
    clip_url: '/files/job-a/a.mp4', vertical_url: '/files/job-a/a_vertical.mp4' })
  answer.resolve(response({ title: 'Исходное', restored: true, versions: [{ version_id: 'v1' }] }))
  await pending
  expect(calls).toEqual(['restored clip-a Исходное', 'restored ml-a Исходное'])
  expect(status.textContent).toBe('✓ Возвращено исходное видео')
  expect(status.className).toBe('clip__title-status is-success')
  expect(restores.getSnapshot('clip-a')).toEqual({ visible: true, armed: false, busy: false })
})

it('409: shows the server reason and hides the button', async () => {
  const { actions, card, status, answer, restores } = setup()
  const pending = actions.restore(card, {})
  answer.resolve(response({ detail: 'Точки возврата нет' }, 409))
  await pending
  expect(status.textContent).toBe('Не удалось вернуть: Точки возврата нет')
  expect(status.className).toBe('clip__title-status is-error')
  expect(status.getAttribute('title')).toBe('Точки возврата нет')
  expect(restores.getSnapshot('clip-a').visible).toBe(false)
})

it.each([
  [429, 'Слишком часто'],
  [402, 'Лимит хранения'],
])('%s refusal explains itself and keeps the button', async (code, text) => {
  const { actions, card, status, answer, restores } = setup()
  const pending = actions.restore(card, {})
  answer.resolve(response({ detail: 'x' }, code))
  await pending
  expect(status.textContent).toContain(text)
  expect(restores.getSnapshot('clip-a').visible).toBe(true)
})

it('401 asks to sign in', async () => {
  const { actions, card, answer, calls } = setup()
  const pending = actions.restore(card, {})
  answer.resolve(response({ detail: 'Нужно войти' }, 401))
  await pending
  expect(calls).toEqual(['signin'])
})

it.each([
  ['the server restored it', snapshot({ uid: 'uid-a', active_version: 'v1', versions: [{ version_id: 'v1', kind: 'original' }] }),
    '✓ Возвращено исходное видео', 'clip__title-status is-success'],
  ['the run could not be read', null, 'Не удалось проверить результат. Обновите страницу.', 'clip__title-status is-error'],
  ['the session expired', { kind: 'signin' }, '', 'clip__title-status'],
  ['the server kept the burn', snapshot({ uid: 'uid-a', active_version: 'v2' }),
    'Не удалось вернуть: сервер не смог перекодировать видео. Подробности — в журнале сервера.', 'clip__title-status is-error'],
])('a lost reply is checked against the run: %s', async (_name, run, text, className) => {
  const ctx = setup({ run: run as StateReply | null })
  ctx.status.setAttribute('title', 'прошлая причина')
  const pending = ctx.actions.restore(ctx.card, {})
  ctx.answer.resolve(response({ detail: 'boom' }, 500))
  await pending
  expect(ctx.fetch).toHaveBeenCalledOnce()
  expect(ctx.calls.filter(c => c.startsWith('restored'))).toEqual([])
  expect(ctx.status.textContent).toBe(text)
  expect(ctx.status.className).toBe(className)
  // Подсказка — только у отказа, и это его причина, а не прошлая: код 5xx-ответа,
  // если сервер его прислал (315e0c6); без кода — «HTTP 500».
  expect(ctx.status.getAttribute('title')).toBe(className.endsWith('is-error') && text.startsWith('Не удалось вернуть') ? 'boom' : null)
})

it('a reply after the run was reset changes nothing', async () => {
  const { actions, card, status, answer, calls } = setup()
  const pending = actions.restore(card, {})
  versionStore.clearAll()
  answer.resolve(response({ title: 'Старое', restored: true }))
  await pending
  expect(calls).toEqual([])
  expect(status.textContent).toBe('')
})

it('a burning card or a switch in progress is not restored', async () => {
  const { actions, card, fetch, restores } = setup()
  card.dataset.burning = '1'
  await actions.restore(card, {})
  delete card.dataset.burning
  versionStore.setUi('clip-a', { busy: true })
  await actions.restore(card, {})
  expect(fetch).not.toHaveBeenCalled()
  expect(restores.getSnapshot('clip-a').busy).toBe(false)
})
