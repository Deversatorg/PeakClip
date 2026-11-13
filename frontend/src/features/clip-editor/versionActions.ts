import type { StateReply } from '../../shared/api/jobs'
import type { RestoreTitleReply } from '../../shared/api/restoreTitle'
import type { VersionSwitchReply } from '../../shared/api/versionSwitch'
import { burnErrorText, workRefusalText, type WorkError } from './burnErrors'
import type { RestoreStore } from './restoreStore'
import type * as versionStoreModule from './versionStore'

/* Переключение версии клипа и «Вернуть исходное видео» (порция 5.6.3).

   Оба заменяют файл на сервере. Ответ может потеряться (обрыв, 5xx,
   нечитаемое тело) — сервер мог успеть. Тогда ничего не повторяем сами, а
   перечитываем прогон и показываем версию, которая там действительно активна
   (P08): успех — только если это выбранная. Пока ждали, могли смениться
   прогон, аккаунт или карточка — тогда ответ никуда не ложится.

   Как разложить новую версию по карточке (ссылки, плеер, панели) — у
   страницы: applyFramingResult и applyBurnResult. */

type Card = HTMLElement
type Translations = Record<string, string>
// eslint-disable-next-line @typescript-eslint/no-explicit-any -- ответы сервера разбирает страница
type Data = Record<string, any>

export interface VersionActionDeps {
  /** The request may finish after its editor page has been released. */
  alive?(): boolean
  job(): string | null
  versions: typeof versionStoreModule
  restores: RestoreStore
  links(card: Card): { wideUrl?: string | null, verticalUrl?: string | null } | null | undefined
  recover(card: Card): string | null
  validUrl(url: unknown): boolean
  switchVersion(clipUrl: string, versionId: string): Promise<VersionSwitchReply>
  restoreTitle(clipUrl: string, verticalUrl: string | null): Promise<RestoreTitleReply>
  fetchJob(jobId: string): Promise<StateReply>
  serverKey(clip: unknown): string
  twins(card: Card): Card[]
  title(card: Card): string
  /** Новая версия после переключения или сверки: заголовок, цвет, кадр, файл. */
  applySwitched(card: Card, data: Data, title: string, tr: Translations): void
  /** Ответ возврата: файл, ссылки, версии, метка плитки. */
  applyRestored(card: Card, data: Data, title: string, tr: Translations): void
  sessionExpired(): void
  t(tr: Translations, key: string, fallback: string): string
}

export interface Reconciled { checked?: boolean, matched?: boolean, stale?: boolean, authExpired?: boolean }

export function createVersionActions(deps: VersionActionDeps) {
  const { t, versions } = deps
  const alive = deps.alive ?? (() => true)
  const say = (tr: Translations) => (key: string, fallback: string) => t(tr, key, fallback)
  const damaged = (tr: Translations) => t(tr, 'js_clip_url_damaged',
    'Ссылка на исходный клип утеряна. Пожалуйста, обновите список клипов (перезагрузите страницу).')

  function sourceUrl(card: Card): string | null {
    let clipUrl = deps.links(card)?.wideUrl
    if (!deps.validUrl(clipUrl)) clipUrl = deps.recover(card)
    return deps.validUrl(clipUrl) ? clipUrl as string : null
  }

  /** Перечитать прогон после потерянного ответа и показать то, что активно на сервере. */
  async function reconcile(card: Card, expected: string, jobId: string | null, currentCard: () => boolean,
    tr: Translations): Promise<Reconciled> {
    if (!alive()) return { stale: true }
    if (!jobId || !card.dataset.serverKey) return { checked: false }
    const reply = await deps.fetchJob(jobId)
    if (!currentCard() || deps.job() !== jobId) return { stale: true }
    if (reply.kind === 'signin') { deps.sessionExpired(); return { authExpired: true } }
    const clips: Data[] = reply.kind === 'snapshot' && Array.isArray(reply.data.clips) ? reply.data.clips as Data[] : []
    const clip = clips.find(item => deps.serverKey(item) === card.dataset.serverKey)
    if (!clip || !clip.active_version) return { checked: false }
    const shown = versions.getSnapshot(card.dataset.clipKey!)?.activeVersion
    if (clip.active_version !== shown) {
      const active = (clip.versions || []).find((v: Data) => (v.version_id || v.id) === clip.active_version)
      const data = { ...clip, version_id: clip.active_version, restored: active?.kind === 'original' }
      const title = typeof clip.title === 'string' && clip.title.trim() ? clip.title.trim() : deps.title(card).trim()
      ;[card].concat(deps.twins(card)).forEach(target => deps.applySwitched(target, data, title, tr))
    }
    return { checked: true, matched: clip.active_version === expected }
  }

  async function switchTo(card: Card, verId: string, tr: Translations): Promise<void> {
    if (!alive()) return
    const key = card.dataset.clipKey
    if (!key) return
    // Пока идёт прожиг или другой запрос переключения, выбранный файл менять нельзя.
    if (card.dataset.burning || versions.getSnapshot(key)?.busy) return
    const clipUrl = sourceUrl(card)
    if (!clipUrl) {
      versions.setUi(key, { busy: false, status: null, error: damaged(tr) })
      return
    }
    const epoch = versions.generation()
    const keyEpoch = versions.keyGeneration(key)
    const jobId = deps.job()
    const currentRun = () => alive() && versions.generation() === epoch && versions.keyGeneration(key) === keyEpoch
    const currentCard = () => currentRun() && card.isConnected !== false
    versions.setUi(key, { busy: true, status: t(tr, 'js_ver_switching', 'Переключаю…'), error: null })
    let failure = ''
    let note = ''
    try {
      const reply = await deps.switchVersion(clipUrl, verId)
      if (!currentCard()) return
      if (reply.kind === 'lost') {
        const recovered = await reconcile(card, verId, jobId, currentCard, tr)
        // P 20e58ec: сервер успел переключить — так и сказать, а не промолчать.
        if (recovered.matched) note = `✓ ${t(tr, 'js_framing_active_version', 'Активна версия')} ${verId}`
        if (recovered.stale || recovered.authExpired || recovered.matched) return
        // P: сервер не переключил — пауза и нехватка места называются (503 с кодом).
        const reason = workRefusalText({ status: reply.status ?? undefined, message: String(reply.detail ?? '') }, say(tr))
          || (reply.status !== null ? `HTTP ${reply.status}` : '')
        failure = recovered.checked
          ? t(tr, 'js_ver_switch_err', 'Не удалось переключить') + (reason ? `: ${reason}` : '')
          : t(tr, 'js_clip_result_unknown', 'Не удалось проверить результат. Обновите страницу.')
        return
      }
      if (reply.kind === 'refused') throw Object.assign(
        new Error(reply.detail ? String(reply.detail) : `HTTP ${reply.status}`), { status: reply.status })
      const data = reply.data as Data
      // Название — той версии, на которую переключились (сервер уже записал его
      // в прогон), а не то, что набрано в поле.
      const versionTitle = typeof data.title === 'string' && data.title.trim() ? data.title.trim() : deps.title(card).trim()
      ;[card].concat(deps.twins(card)).forEach(target => deps.applySwitched(target, data, versionTitle, tr))
    } catch (caught) {
      if (!alive()) return
      const err = caught as WorkError
      if (err.status === 401) deps.sessionExpired()
      failure = `${t(tr, 'js_ver_switch_err', 'Не удалось переключить')}: ${workRefusalText(err, say(tr)) || err.message || String(err)}`
    } finally {
      if (currentRun()) versions.setUi(key, { busy: false, status: failure ? null : note, error: failure || null })
    }
  }

  /** Второй щелчок по взведённой «Вернуть исходное видео». */
  async function restore(card: Card, tr: Translations): Promise<void> {
    if (!alive()) return
    const key = card.dataset.clipKey
    if (!key || deps.restores.getSnapshot(key).busy) return
    if (card.dataset.burning || versions.getSnapshot(key)?.busy) return
    const statusEl = card.querySelector('.clip__title-status')
    const show = (text: string, kind: string | null, hint: string | null = null) => {
      if (!statusEl) return
      statusEl.textContent = text
      statusEl.className = 'clip__title-status' + (kind ? ' is-' + kind : '')
      // Подсказка — причина этого отказа; у успеха её нет (старая не остаётся).
      if (hint === null) statusEl.removeAttribute('title')
      else statusEl.setAttribute('title', hint)
    }
    const clipUrl = sourceUrl(card)
    if (!clipUrl) {
      show(damaged(tr), 'error')
      deps.restores.idle(key)
      return
    }
    const epoch = versions.generation()
    const keyEpoch = versions.keyGeneration(key)
    const jobId = deps.job()
    const currentCard = () => alive() && versions.generation() === epoch
      && versions.keyGeneration(key) === keyEpoch && card.isConnected !== false
    deps.restores.setBusy(key, true)
    try {
      const vertical = deps.links(card)?.verticalUrl
      const reply = await deps.restoreTitle(clipUrl, deps.validUrl(vertical) ? vertical as string : null)
      if (!currentCard()) return
      if (reply.kind === 'restored') {
        const data = reply.data as Data
        const title = typeof data.title === 'string' ? data.title : ''
        ;[card].concat(deps.twins(card)).forEach(target => deps.applyRestored(target, data, title, tr))
        show(t(tr, 'js_restored_ok', '✓ Возвращено исходное видео'), 'success')
        return
      }
      if (reply.kind === 'lost') {
        const recovered = await reconcile(card, 'v1', jobId, currentCard, tr)
        if (recovered.stale) return
        if (recovered.authExpired) { show('', null); return }
        if (recovered.matched) { show(t(tr, 'js_restored_ok', '✓ Возвращено исходное видео'), 'success'); return }
        if (!recovered.checked) {
          show(t(tr, 'js_clip_result_unknown', 'Не удалось проверить результат. Обновите страницу.'), 'error')
          return
        }
      }
      // У потерянного 5xx-ответа тоже бывает код (pilot_paused): burnErrorText его назовёт.
      const err = Object.assign(new Error(reply.detail ? String(reply.detail)
        : `HTTP ${reply.status ?? 0}`), { status: reply.status ?? undefined })
      if (err.status === 401) deps.sessionExpired()
      // 409 — точки возврата нет: burnErrorText отдаёт осмысленный текст сервера как есть.
      show(`${t(tr, 'js_restore_err', 'Не удалось вернуть')}: ${burnErrorText(err, say(tr))}`, 'error', err.message)
      if (err.status === 409) deps.restores.setVisible(key, false)
    } finally {
      if (alive() && card.isConnected !== false) deps.restores.idle(key)
    }
  }

  return { switchTo, restore, reconcile }
}

export type VersionActions = ReturnType<typeof createVersionActions>
