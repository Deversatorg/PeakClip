import { afterEach, expect, it, vi } from 'vitest'
import * as versionStore from './features/clip-editor/versionStore'
import { restoreClipTitle } from './shared/api/restoreTitle'
import { sliceLegacy } from './test/legacySlice'

// «Вернуть исходное видео» (P 37301d4, 20e58ec, 6478259; перенос 7д): два
// клика, один POST, успех применяется к карточке и её двойнику, потерянный
// ответ сверяется с прогоном, 409 прячет кнопку.

interface Scope {
  handleRestoreTitle: (event: { target: Element }) => Promise<void>
  syncRestore: (card: HTMLElement, data: Record<string, unknown>) => void
  disarmRestore: unknown
  workRefusalText: unknown
  burnErrorText: unknown
}

afterEach(() => {
  versionStore.clearAll()
  vi.unstubAllGlobals()
  document.body.innerHTML = ''
})

function setup(reconcile: Record<string, unknown> = { checked: true, matched: false }) {
  document.body.innerHTML = `<article class="clip" data-clip-key="clip-a">
    <div class="clip__title-status"></div>
    <button class="clip__restore">Вернуть исходное видео</button></article>`
  const card = document.querySelector('.clip') as HTMLElement
  const button = card.querySelector('.clip__restore') as HTMLButtonElement
  const status = card.querySelector('.clip__title-status') as HTMLElement
  const fetch = vi.fn()
  vi.stubGlobal('fetch', fetch)
  const apply = vi.fn()
  const reconcileClipVersion = vi.fn(async () => reconcile)
  const askToSignIn = vi.fn()
  const scope = sliceLegacy<Scope>(['syncRestore', 'disarmRestore', 'workRefusalText', 'burnErrorText', 'handleRestoreTitle'], {
    versionStore, restoreClipTitle, CURRENT_JOB: 'job-a', currentTr: () => ({}),
    t: (_tr: object, _key: string, fallback: string) => fallback,
    clipFileLinks: () => ({ wideUrl: '/files/job-a/a.mp4', verticalUrl: '/files/job-a/a_vertical.mp4' }),
    isValidClipUrl: (url: unknown) => typeof url === 'string' && url.startsWith('/files/'),
    recoverClipUrl: () => '', twinCards: () => [], applyBurnResult: apply,
    reconcileClipVersion, sessionExpired: askToSignIn,
  })
  const click = () => scope.handleRestoreTitle({ target: button })
  return { scope, card, button, status, fetch, apply, reconcileClipVersion, askToSignIn, click }
}

it('asks first, then posts once and applies the original to the card', async () => {
  const { button, status, fetch, apply, click, card } = setup()
  fetch.mockResolvedValue(Response.json({ title: 'Исходное', restored: true, versions: [{ version_id: 'v1' }] }))
  await click()
  expect(fetch).not.toHaveBeenCalled()
  expect(button.textContent).toMatch(/Вернуть\? Вшитый заголовок пропадёт/)
  await click()
  expect(fetch).toHaveBeenCalledOnce()
  expect(JSON.parse(fetch.mock.calls[0]![1].body)).toEqual({
    clip_url: '/files/job-a/a.mp4', vertical_url: '/files/job-a/a_vertical.mp4' })
  expect(apply).toHaveBeenCalledWith(card, expect.objectContaining({ restored: true }), 'Исходное', {})
  expect(status).toHaveTextContent('✓ Возвращено исходное видео')
  expect(button.disabled).toBe(false)
  expect(button.textContent).toBe('Вернуть исходное видео')
})

it('409: shows the server reason and hides the button', async () => {
  const { button, status, fetch, click } = setup()
  fetch.mockResolvedValue(Response.json({ detail: 'Точки возврата нет' }, { status: 409 }))
  await click(); await click()
  expect(status.textContent).toBe('Не удалось вернуть: Точки возврата нет')
  expect(status).toHaveClass('is-error')
  expect(button).toHaveClass('hidden')
})

it.each([
  [429, 'Слишком часто'],
  [402, 'Лимит хранения'],
])('%s refusal explains itself and keeps the button', async (code, text) => {
  const { button, status, fetch, click } = setup()
  fetch.mockResolvedValue(Response.json({ detail: 'x' }, { status: code }))
  await click(); await click()
  expect(status.textContent).toContain(text)
  expect(button).not.toHaveClass('hidden')
})

it.each([
  ['pilot_paused', 'временно приостановлены'],
  ['disk_space_low', 'мало свободного места'],
])('503 %s: checked against the run, then the reason is named (P)', async (detail, text) => {
  const { button, status, fetch, reconcileClipVersion, click } = setup()
  fetch.mockResolvedValue(Response.json({ detail }, { status: 503 }))
  await click(); await click()
  expect(reconcileClipVersion).toHaveBeenCalledOnce()
  expect(status.textContent).toContain(text)
  expect(status).toHaveClass('is-error')
  expect(button).not.toHaveClass('hidden')
})

it('401 asks to sign in', async () => {
  const { askToSignIn, fetch, click } = setup()
  fetch.mockResolvedValue(Response.json({ detail: 'Нужно войти' }, { status: 401 }))
  await click(); await click()
  expect(askToSignIn).toHaveBeenCalledOnce()
})

it.each([
  ['the server restored it', { checked: true, matched: true }, '✓ Возвращено исходное видео', 'is-success'],
  ['the run could not be read', { checked: false }, 'Не удалось проверить результат', 'is-error'],
  ['the session expired', { authExpired: true }, '', ''],
])('a lost reply is checked against the run: %s', async (_name, reconcile, text, kind) => {
  const { status, fetch, reconcileClipVersion, click, apply } = setup(reconcile)
  fetch.mockRejectedValue(new TypeError('offline'))
  await click(); await click()
  expect(fetch).toHaveBeenCalledOnce()
  expect(reconcileClipVersion).toHaveBeenCalledWith(expect.anything(), 'v1', 'job-a', expect.any(Function), {})
  expect(apply).not.toHaveBeenCalled()
  expect(status.textContent).toContain(text)
  if (kind) expect(status).toHaveClass(kind)
  else expect(status.className).toBe('clip__title-status')
})

it('a reply after the run was reset changes nothing', async () => {
  const { status, fetch, click, apply } = setup()
  let release!: (value: Response) => void
  fetch.mockReturnValue(new Promise<Response>(resolve => { release = resolve }))
  await click()
  const pending = click()
  versionStore.clearAll()
  release(Response.json({ title: 'Старое', restored: true }))
  await pending
  expect(apply).not.toHaveBeenCalled()
  expect(status.textContent).toBe('')
})

it('syncRestore follows restorable, or v1 and the active version without it', () => {
  const { scope, card, button } = setup()
  scope.syncRestore(card, { restorable: false, versions: [{ version_id: 'v1' }], active_version: 'v2' })
  expect(button).toHaveClass('hidden')
  scope.syncRestore(card, { versions: [{ version_id: 'v1' }, { version_id: 'v2' }], active_version: 'v2' })
  expect(button).not.toHaveClass('hidden')
  scope.syncRestore(card, { versions: [{ version_id: 'v1' }], version_id: 'v1' })
  expect(button).toHaveClass('hidden')
  scope.syncRestore(card, { restorable: true })
  expect(button).not.toHaveClass('hidden')
})
