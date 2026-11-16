import type { TitleChange, TitleStyleStore, TitleValues } from './titleStyleStore'

/* Оформление заголовка карточки (порция 6.4а; раньше — legacy.js).

   Числа — те же единицы холста, что уходят в ASS: кегль множителем к кеглю
   профиля, обводка и тень в единицах холста, длительность в секундах.
   Границы берутся из ответа сервера, чтобы ползунок не обещал того, что
   сервер не примет.

   Оформление одно на весь прогон: правка на одной карточке сразу переносится
   на все остальные и запоминается для следующих прогонов. Каждая карточка
   хранит собственный снимок: у карточек бывают разные профили, и «Вернуть как
   в профиле» должно вернуть каждой её умолчания. Пары одного момента
   (чат и ML) получают одинаковые значения.

   Карточки — узлы страницы: ключ оформления карточки — data-clip-id её поля
   названия, ключ наложения — data-clip-key самой карточки. */

export interface TitleStyleCard {
  dataset: DOMStringMap
  querySelector(selector: string): { dataset: DOMStringMap } | null
}

type Styles = Pick<TitleStyleStore, 'has' | 'get' | 'ensure' | 'set' | 'merge' | 'change' | 'setOff'>

export interface TitleStylePorts<Card extends TitleStyleCard> {
  styles: Styles
  /** Умолчания стиля из метаданных сервера; null — их ещё нет или стиль неизвестен. */
  defaults(styleId: string): TitleValues | null
  /** Профиль заголовка карточки, если сервер его назвал. */
  profile(card: Card): string | null | undefined
  /** Оформление, запомненное с прошлых правок (переживает прогоны). */
  recall(): TitleValues | null
  remember(values: Readonly<TitleValues>): void
  /** Только поля оформления из ответа сервера. */
  pick(style: unknown): TitleValues
  /** Все карточки страницы, в порядке разметки. */
  cards(): Iterable<Card>
  /** Вторая карточка того же момента (два топа). */
  twins(card: Card): Card[]
  /** Наложение заголовка карточки снова на экране. */
  showOverlay(key: string): void
  /** Подтверждение «Скачать» выдавалось под прежнее оформление. */
  syncCta(card: Card): void
}

const FALLBACK_PROFILE = 'tiktok_classic'

export function createTitleStyleActions<Card extends TitleStyleCard>(ports: TitleStylePorts<Card>) {
  const { styles } = ports
  const styleKey = (card: Card): string | undefined =>
    card.querySelector('.clip__title-input')?.dataset.clipId
  const touch = (card: Card) => { card.dataset.touched = '1' }

  /** Снимок оформления карточки: сервер, поверх — запомненное, поверх — своё. */
  function ensure(key: string, styleId: string, initial: unknown = null): Readonly<TitleValues> | null {
    if (!styles.has(key)) {
      const base = ports.defaults(styleId)
      if (!base) return null
      styles.ensure(key, base, ports.recall(), initial)
    }
    return styles.get(key) ?? null
  }

  /* Кегль превью ведётся от ширины плеера — её меряет ClipMedia. Здесь —
     только вернуть заголовок на экран, когда его правят: посреди
     воспроизведения он мог уйти после интро. */
  function reveal(card: Card | null | undefined): void {
    const key = card?.dataset.clipKey
    if (!card || !key || !styles.get(key) || !card.querySelector('.clip__title-overlay')) return
    ports.showOverlay(key)
  }

  /* Правка переносится на все карточки. Пометку «правлено» ставим только
     паре: прочие карточки можно спокойно пересобирать на пополнении списка —
     значения живут в хранилище, и новая разметка возьмёт их оттуда же. */
  function spread(card: Card, values: Readonly<TitleValues>): void {
    const twins = new Set(ports.twins(card))
    for (const other of ports.cards()) {
      if (other === card) continue
      const key = styleKey(other)
      if (!key) continue
      if (twins.has(other)) {
        styles.set(key, values)
      } else {
        if (!styles.get(key)) continue
        styles.merge(key, values)
      }
      if (twins.has(other)) touch(other)
      if (twins.has(other)) reveal(other)
      ports.syncCta(other)
    }
  }

  function change(card: Card, edit: TitleChange): void {
    const key = styleKey(card)
    if (!key || !styles.get(key)) return
    const next = styles.change(key, edit)
    if (!next) return
    touch(card)
    reveal(card)
    spread(card, next)
    ports.syncCta(card)
    ports.remember(next)
  }

  /** Пресет — как ручная правка: этой карточке, всем остальным и в память. */
  function preset(card: Card, values: TitleValues): void {
    const key = styleKey(card)
    if (!key || !styles.get(key)) return
    const next = styles.merge(key, values)
    if (!next) return
    touch(card)
    ports.syncCta(card)
    reveal(card)
    spread(card, next)
    ports.remember(next)
  }

  /** «Вернуть как в профиле»: умолчания профиля этой карточки — всем. */
  function reset(card: Card): void {
    const key = styleKey(card)
    const fresh = key ? ports.defaults(ports.profile(card) || FALLBACK_PROFILE) : null
    if (!key || !styles.get(key) || !fresh) return
    const next = styles.merge(key, fresh)
    if (!next) return
    touch(card)
    reveal(card)
    spread(card, next)
    ports.syncCta(card)
    ports.remember(next)
  }

  /* Активная версия несёт оформление, вшитое в её MP4. Ручки возвращаются к
     нему до того, как страница запомнит вшитое (markBaked). Убранный
     крестиком заголовок — флаг, а режим показа остаётся умолчанием профиля. */
  function restore(card: Card, style: unknown): void {
    if (!style || typeof style !== 'object' || Array.isArray(style)) return
    const key = styleKey(card)
    if (!key || !styles.get(key)) return
    const defaults: TitleValues = ports.defaults(ports.profile(card) || FALLBACK_PROFILE) || {}
    const next: TitleValues = { ...defaults, ...ports.pick(style) }
    if (next.mode === 'off') {
      styles.setOff(key, true)
      next.mode = defaults.mode || 'intro'
    } else {
      styles.setOff(key, false)
    }
    styles.merge(key, next)
  }

  return { ensure, reveal, change, preset, reset, restore }
}

export type TitleStyleActions<Card extends TitleStyleCard = TitleStyleCard> =
  ReturnType<typeof createTitleStyleActions<Card>>
