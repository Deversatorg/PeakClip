import { runFrameRender, type FrameRenderOptions } from './frameRender'
import type * as framingStoreModule from './framingStore'

/* Кадр 9:16 карточки (порция 5.6.4): перерендер в выбранном режиме и как
   новая версия кадра ложится на карточку.

   Запрос, очередь сервиса, двойника и устаревший ответ ведёт runFrameRender;
   здесь — что уходит в запрос (чистый мастер 16:9, вертикаль и субтитры
   карточки, режим и рамка панели, цветокор) и тексты панели. Как разложить
   ответ по карточке (ссылки, плеер, панели) — у страницы: applyBurn. */

type Card = HTMLElement
type Translations = Record<string, string>
// eslint-disable-next-line @typescript-eslint/no-explicit-any -- ответы сервера разбирает страница
type Data = Record<string, any>

export interface FramingActionDeps {
  alive?(): boolean
  job(): unknown
  store: typeof framingStoreModule
  links(card: Card): { wideUrl?: string | null, verticalUrl?: string | null, subtitleUrl?: string | null } | null | undefined
  recover(card: Card): string | null
  validUrl(url: unknown): boolean
  /** Цветокор карточки для запроса (как у прожига) или null. */
  colorGrade(key: string): unknown
  waitForRender: FrameRenderOptions['waitForRender']
  cardForKey(key: string): Element | null
  twins(card: Card): Card[]
  title(card: Card): string
  /** Ответ рендера на карточке: файл, ссылки, версии, панели. */
  applyBurn(card: Card, data: Data, title: string, tr: Translations): void
  sessionExpired(): void
  t(tr: Translations, key: string, fallback: string): string
  render?: typeof runFrameRender
}

export function createFramingActions(deps: FramingActionDeps) {
  const { store, t } = deps
  const render = deps.render ?? runFrameRender

  /** Новая версия кадра (перерендер, переключение версии): метка панели и файл. */
  function apply(card: Card, data: Data, title: string, tr: Translations): void {
    const key = card.dataset.clipKey
    if (!key) return
    const active = data.version_id || data.active_version || store.ensure(key).active_version
    store.update(key, {
      active_version: active,
      ...(data.versions ? { versions: data.versions } : {}),
      badge: `${active} (${data.template || data.mode || ''})`,
    })
    // Испорченную ссылку на исходник чиним до того, как файл ляжет на карточку.
    if (!deps.validUrl(deps.links(card)?.wideUrl)) deps.recover(card)
    deps.applyBurn(card, data, title, tr)
  }

  async function rerender(card: Card, tr: Translations): Promise<void> {
    if (deps.alive && !deps.alive()) return
    const key = card.dataset.clipKey
    if (!key) return
    const framing = store.ensure(key)
    const jobId = deps.job()
    const generation = store.getGeneration()
    const setUi = (status: { kind: string, text: string } | null, busy = false) => { store.setUi(key, status, busy) }

    let links = deps.links(card)
    let clipUrl = links?.wideUrl
    if (!deps.validUrl(clipUrl)) {
      clipUrl = deps.recover(card)
      links = deps.links(card)
    }
    if (!deps.validUrl(clipUrl)) {
      setUi({ kind: 'error', text: t(tr, 'js_clip_url_damaged',
        'Ссылка на исходный клип утеряна. Пожалуйста, обновите список клипов (перезагрузите страницу).') })
      return
    }
    const fileUrl = (url: string | null | undefined) => deps.validUrl(url) ? decodeURI(url as string) : null
    const payload = {
      clip_url: decodeURI(clipUrl as string),
      vertical_url: fileUrl(links?.verticalUrl),
      subtitle_url: fileUrl(links?.subtitleUrl),
      mode: framing.mode,
      manual_crop: framing.mode === 'manual' ? framing.manual_crop : null,
      color_grade: deps.colorGrade(key),
    }

    await render({
      card, jobId, generation, payload,
      alive: deps.alive,
      waitForRender: deps.waitForRender,
      currentJob: deps.job,
      currentGeneration: store.getGeneration,
      cardForKey: deps.cardForKey,
      twinCards: deps.twins,
      applyResult: (target, data) => apply(target, data, deps.title(card).trim(), tr),
      setUi,
      hasState: () => store.has(key),
      currentStatus: () => store.get(key)?.status || null,
      askToSignIn: deps.sessionExpired,
      messages: {
        processing: t(tr, 'js_framing_processing', 'Рендер кадрирования в ffmpeg…'),
        queued: t(tr, 'js_render_queued', 'Ожидает свободного GPU…'),
        queueFull: t(tr, 'js_render_queue_full', 'Очередь обработки клипов заполнена. Повторите через несколько минут.'),
        alreadyQueued: t(tr, 'js_render_already_queued', 'У вас уже ожидает перерисовка клипа. Дождитесь её начала и повторите.'),
        queueUnavailable: t(tr, 'js_render_queue_unavailable', 'Очередь обработки клипов временно недоступна. Повторите позже.'),
        resultUnavailable: t(tr, 'js_render_result_unavailable', 'Не удалось найти результат перерисовки. Обновите страницу и проверьте, сохранился ли клип, прежде чем повторить запрос.'),
        done: t(tr, 'js_framing_done', '✓ Готово: версия {version} ({mode})'),
        sessionExpired: t(tr, 'auth_err_session_expired', 'Сессия закончилась — войдите заново'),
        error: t(tr, 'js_framing_err', 'Ошибка'),
      },
    })
  }

  return { rerender, apply }
}
