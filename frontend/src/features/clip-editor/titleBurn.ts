import { burnErrorText, type WorkError } from './burnErrors'
import { burnTicker } from './burnTicker'

/* Вшить название и оформление в видео одной карточки (порция 5.6.2).

   Прожиг принадлежит прогону и клипу, а не узлу карточки, который его начал:
   карточку за время прожига могут пересобрать, а прогон — сменить. Поэтому
   ответ ложится на ту карточку этого клипа, что стоит сейчас, а если прогон
   уже другой — никуда. Пока прожиг идёт, второй на тот же клип не уходит.

   Что уходит в запрос (заголовок, цвет, музыка, вставка, субтитры), решают
   панели — это payload у страницы; как разложить ответ по карточке —
   apply (applyBurnResult). Строка статуса карточки пишется здесь. */

type Card = HTMLElement
type Translations = Record<string, string>

export interface TitleBurnResult { ok: boolean, data?: TitleBurnReply, error?: unknown }

export interface TitleBurnReply {
  music?: unknown
  footage?: unknown
  [field: string]: unknown
}

export interface ClipLinks { wideUrl?: string | null, verticalUrl?: string | null, subtitleUrl?: string | null }

export interface TitleBurnDeps {
  job(): string | null
  /** Карточка клипа, что стоит сейчас (её могли пересобрать). */
  card(clipKey: string): Card | null
  twins(card: Card): Card[]
  title(card: Card): string
  links(card: Card): ClipLinks | null | undefined
  /** Восстановить утерянную ссылку на исходник; null — не вышло. */
  recover(card: Card): string | null
  validUrl(url: unknown): boolean
  /** Тело запроса: ссылки, название и всё, что выбрано в панелях. */
  payload(card: Card, clip: { clipUrl: string, links: ClipLinks | null | undefined, title: string }): Promise<object>
  /** POST /api/clips/rerender-title: и локальный 200, и очередь сервиса 202. */
  submit(payload: object, opts: { onAccepted(): void, onStatus(state: string): void }): Promise<TitleBurnReply>
  busy(card: Card, busy: boolean, tr: Translations): void
  apply(card: Card, data: TitleBurnReply, title: string, tr: Translations): void
  sessionExpired(): void
  t(tr: Translations, key: string, fallback: string): string
}

const keyOf = (jobId: string | null, clipKey: string | undefined) => `${jobId}\0${clipKey}`

export function createTitleBurn(deps: TitleBurnDeps) {
  const pending = new Set<string>()
  const tickers = new Set<() => void>()
  let disposed = false
  const { t } = deps

  function say(el: Element | null | undefined, text: string, cls: string) {
    if (!el) return
    el.textContent = text
    el.className = 'clip__title-status' + (cls ? ' ' + cls : '')
  }

  async function burn(card: Card, tr: Translations): Promise<TitleBurnResult> {
    if (disposed) return { ok: false, error: new Error('stale_page') }
    const input = card.querySelector<HTMLInputElement>('.clip__title-input')
    if (!input) return { ok: false, error: new Error('no_input') }
    const statusEl = card.querySelector<HTMLElement>('.clip__title-status')
    const newTitle = deps.title(card).trim()
    const jobId = deps.job()
    const clipKey = card.dataset.clipKey!
    const pendingKey = keyOf(jobId, clipKey)
    if (card.dataset.burning || pending.has(pendingKey)) return { ok: false, error: new Error('busy') }
    const currentCard = () => !disposed && deps.job() === jobId ? deps.card(clipKey) : null
    const current = () => !!currentCard()

    if (!newTitle) {
      say(statusEl, t(tr, 'js_burn_err_empty', 'Название не может быть пустым'), 'is-error')
      return { ok: false, error: new Error('empty_title') }
    }

    let links = deps.links(card)
    let clipUrl = links?.wideUrl
    if (!deps.validUrl(clipUrl)) {
      clipUrl = deps.recover(card)
      links = deps.links(card)
    }
    if (!deps.validUrl(clipUrl)) {
      say(statusEl, t(tr, 'js_clip_url_damaged',
        'Ссылка на исходный клип утеряна. Пожалуйста, обновите список клипов (перезагрузите страницу).'), 'is-error')
      return { ok: false, error: new Error('invalid_clip_url') }
    }

    const payload = await deps.payload(card, { clipUrl: clipUrl as string, links, title: newTitle })
    if (!current()) return { ok: false, error: new Error('stale_card') }

    card.dataset.touched = '1'
    pending.add(pendingKey)
    deps.busy(card, true, tr)
    input.disabled = true
    const stopTicker = burnTicker(statusEl, t(tr, 'js_burning', 'Вшиваю…'))
    tickers.add(stopTicker)
    if (statusEl) statusEl.className = 'clip__title-status'

    try {
      const showRenderStatus = (state: string) => {
        if (!current()) return
        const liveStatus = currentCard()!.querySelector('.clip__title-status')
        if (!liveStatus) return
        if (state === 'queued') liveStatus.textContent = t(tr, 'js_render_queued', 'Ожидает свободного GPU…')
        else if (state === 'running') liveStatus.textContent = t(tr, 'js_burning', 'Вшиваю…')
        else if (state === 'unavailable') liveStatus.textContent = t(tr, 'js_render_queue_unavailable',
          'Очередь обработки клипов временно недоступна. Повторите позже.')
      }
      const data = await deps.submit(payload,
        { onAccepted: () => { stopTicker(); showRenderStatus('queued') }, onStatus: showRenderStatus })
      if (!current()) return { ok: false, error: new Error('stale_card') }

      const target = currentCard()!
      // Тот же момент в обоих топах — один файл: ответ ложится в обе карточки.
      ;[target].concat(deps.twins(target)).forEach(one => deps.apply(one, data, newTitle, tr))
      stopTicker()
      say(target.querySelector('.clip__title-status'), data.music && data.footage
        ? t(tr, 'js_foot_burned_music', '✓ Вшито в видео с треком и вставкой')
        : data.footage ? t(tr, 'js_foot_burned', '✓ Вшито в видео вместе со вставкой')
          : data.music ? t(tr, 'js_music_burned', '✓ Вшито в видео вместе с треком')
            : t(tr, 'js_burned_ok', '✓ Вшито в видео'), 'is-success')
      return { ok: true, data }
    } catch (caught) {
      const err = caught as WorkError
      stopTicker()
      if (!current()) return { ok: false, error: err }
      if (err.status === 401) deps.sessionExpired()
      const liveStatus = currentCard()!.querySelector('.clip__title-status')
      if (liveStatus) {
        say(liveStatus, `${t(tr, 'js_burn_err', 'Ошибка вшивания')}: ${burnErrorText(err, (key, fallback) => t(tr, key, fallback))}`,
          'is-error')
        liveStatus.setAttribute('title', err.message || String(err))
      }
      return { ok: false, error: err }
    } finally {
      stopTicker()
      tickers.delete(stopTicker)
      if (!disposed) input.disabled = false
      pending.delete(pendingKey)
      const target = currentCard()
      if (target) {
        const liveInput = target.querySelector<HTMLInputElement>('.clip__title-input')
        if (liveInput) liveInput.disabled = false
        deps.busy(target, false, tr)
      }
      if (!disposed && target !== card) delete card.dataset.burning
    }
  }

  return {
    burn,
    /** Прожиг этого клипа в этом прогоне ещё идёт (новая карточка встаёт занятой). */
    pending: (jobId: string | null, clipKey: string | undefined) => pending.has(keyOf(jobId, clipKey)),
    dispose(): void {
      disposed = true
      for (const stop of tickers) stop()
      tickers.clear()
      pending.clear()
    },
  }
}

export type TitleBurn = ReturnType<typeof createTitleBurn>
