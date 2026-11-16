import { NEUTRAL_GRADE } from './colorGradeActions'
import {
  activeDecorVersion, bakedDecorParts, firstUnbakedDecorPart, NO_DECOR,
  type DecorBaselineStore, type DecorParts, type DecorVersionHistory,
} from './decorModel'
import type { ExportUiStore } from './exportUiStore'

/* Оформление карточки против файла и главная кнопка подвала (порция 6.4г;
   раньше — legacy.js: decorParts … handleCtaSync).

   Главная кнопка подвала одна (2026-10-12): «Скачать», «Вшить в MP4» и
   «Вшить во все» были тремя кнопками, и человек сам должен был понять, что
   сначала вшить, а потом скачать. Теперь кнопка знает это сама: в файле не
   то, что видно в окне, — «Вшить и скачать», и одним нажатием; всё вшито —
   просто «Скачать». Под ней мелко — что именно ляжет в файл. Остальное
   (вшить без скачивания, вшить во все клипы, исходник без оформления) — в
   меню у стрелки: нужно редко, но должно быть под рукой.

   Карточки — узлы страницы (.clip). Ключ снимка «что вшито» — data-clip-id
   поля названия, ключ кнопки и панелей — data-clip-key карточки. */

type Tr = unknown

interface SubState { enabled?: boolean; style: string; position: string }
interface MusicPick {
  id: unknown; source: unknown; start: unknown; length: unknown; offset: unknown
  volume: unknown; clipVolume: unknown; burn?: boolean
}

export interface DecorPorts {
  baselines: Pick<DecorBaselineStore, 'set' | 'get' | 'getUnbaked'>
  exportUi: Pick<ExportUiStore, 'setOpen' | 'setDetails' | 'setBusy'>
  /** Цвет карточки, только поля цветокора (pickColorGrade). */
  colorGrade(key: string): Record<string, unknown> | null | undefined
  subtitles(key: string): SubState | null | undefined
  musicPick(key: string): MusicPick | null | undefined
  /** Вшивает ли сервер музыку вообще (null — ещё не ответил). */
  musicBurns(): boolean | null
  title(card: HTMLElement): string
  titleOff(key: string): boolean
  /** Оформление заголовка, только поля оформления (pickStyle). */
  titleStyle(key: string): unknown
  profile(card: HTMLElement): unknown
  footage(card: HTMLElement): unknown
  versions(key: string): { versions?: DecorVersionHistory['versions']; activeVersion?: string | null } | null | undefined
  fileLinks(card: HTMLElement): { wideUrl?: string } | null | undefined
  /** Карточка открыта в окне клипа. */
  isOpen(key: string): boolean
  /** Превью субтитров открытой карточки (сравнивает файл и окно). */
  previewSubtitles(card: HTMLElement): void
  /** Все карточки прогона, в порядке разметки. */
  cards(): Iterable<HTMLElement>
  twins(card: HTMLElement): HTMLElement[]
  selectTab(tab: string): void
  tabOpened(card: HTMLElement, tab: string): void
  reducedMotion(): boolean
  frame(fn: () => void): number
  language(): Tr
  t(tr: Tr, key: string, fallback: string): string
  subStyleName(tr: Tr, style: string): string
  subPositionName(tr: Tr, position: string): string
}

const DECOR_TABS = ['subs', 'title', 'color', 'music', 'footage']

export function createDecorActions(ports: DecorPorts) {
  const titleField = (card: HTMLElement | null | undefined): HTMLElement | null =>
    card ? card.querySelector<HTMLElement>('.clip__title-input') : null

  /** Оформление, которое ушло бы в файл по «Вшить в MP4» сейчас. */
  function parts(card: HTMLElement): DecorParts {
    const key = card.dataset.clipKey as string
    const grade = ports.colorGrade(key)
    const graded = !!grade && (Object.keys(NEUTRAL_GRADE) as (keyof typeof NEUTRAL_GRADE)[])
      .some(name => Math.abs(Number(grade[name] ?? NEUTRAL_GRADE[name]) - NEUTRAL_GRADE[name]) > 0.001)
    const sub = card.dataset.words ? ports.subtitles(key) : null
    const pick = ports.musicPick(card.dataset.clipKey as string)
    const title = ports.title(card).trim()
    return {
      title: title && !ports.titleOff(key)
        ? { text: title, style: ports.titleStyle(key), profile: ports.profile(card) } : null,
      subs: sub && sub.enabled ? { style: sub.style, position: sub.position } : null,
      color: graded ? grade : null,
      // Как в musicForBurn: трек, который сервер не вшивает, в файл не попадёт.
      music: pick && pick.burn !== false && ports.musicBurns() !== false
        ? [pick.id, pick.source, pick.start, pick.length, pick.offset, pick.volume, pick.clipVolume] : null,
      footage: ports.footage(card),
    }
  }

  /* Что вшито в файл активной версии. Субтитры версия хранит сама, про
     музыку и вставку знает, есть ли они в ней; заголовок и цвет — такие, с
     какими карточка открылась: она открывается с тем, что записано в клип. */
  function baked(card: HTMLElement): DecorParts {
    const entry = ports.versions(card.dataset.clipKey as string)
    const version = entry && { versions: entry.versions, active: entry.activeVersion }
    return bakedDecorParts({ current: parts(card), activeVersion: activeDecorVersion(version),
      words: !!card.dataset.words })
  }

  function markBaked(card: HTMLElement | null | undefined): void {
    const input = titleField(card)
    if (!card || !input) return
    ports.baselines.set(input.dataset.clipId as string, baked(card))
    syncCta(card)
  }

  /** Оформление карточки, если оно расходится с файлом, иначе null. */
  function unbaked(card: HTMLElement | null | undefined): DecorParts | null {
    const input = titleField(card)
    if (!card || !input) return null
    return ports.baselines.getUnbaked(input.dataset.clipId as string, parts(card))
  }

  /** Вкладка, с которой начинать правку: первая, где окно расходится с файлом. */
  function firstUnbakedTab(card: HTMLElement): string {
    const input = titleField(card) as HTMLElement
    const now = parts(card)
    const file = ports.baselines.get(input.dataset.clipId as string) || NO_DECOR
    const available = new Set(DECOR_TABS.filter(tab => card.querySelector(`.clip__tab[data-tab="${tab}"]`)))
    return firstUnbakedDecorPart(now, file, available)
  }

  function openTab(card: HTMLElement, tab: string): void {
    ports.selectTab(tab)
    ports.tabOpened(card, tab)
    const btn = card.querySelector<HTMLElement>(`.clip__tab[data-tab="${tab}"]`)
    if (btn) {
      btn.scrollIntoView({ block: 'nearest', behavior: ports.reducedMotion() ? 'auto' : 'smooth' })
      btn.focus({ preventScroll: true })
    }
  }

  /** Что именно ляжет в файл — под кнопкой «Вшить и скачать». */
  function summary(now: DecorParts, tr: Tr): string {
    const items: string[] = []
    if (now.subs) {
      items.push(`${ports.t(tr, 'js_dl_sum_subs', 'субтитры')}: ${ports.subStyleName(tr, now.subs.style)}, ` +
                 ports.subPositionName(tr, now.subs.position).toLowerCase())
    }
    if (now.title) items.push(ports.t(tr, 'js_dl_sum_title', 'заголовок'))
    if (now.color) items.push(ports.t(tr, 'js_dl_sum_color', 'цвет'))
    if (now.music) items.push(ports.t(tr, 'js_dl_sum_music', 'музыка'))
    if (now.footage) items.push(ports.t(tr, 'js_dl_sum_footage', 'вставка'))
    return items.length ? items.join(' · ') : ports.t(tr, 'js_dl_sum_none', 'чистый клип, без оформления')
  }

  function setMenu(card: HTMLElement, open: boolean): void {
    ports.exportUi.setOpen(card.dataset.clipKey as string, open)
  }

  function closeMenu(card: HTMLElement | null | undefined): void {
    if (card) setMenu(card, false)
  }

  function syncDetails(card: HTMLElement | null | undefined): void {
    const key = card?.dataset.clipKey
    const input = card?.querySelector('.clip__title-input')
    if (!card || !key || !input || !card.isConnected) return
    const tr = ports.language()
    const now = unbaked(card)
    const decorNote = now
      ? ports.t(tr, 'js_dl_into_file', 'В файл ляжет: {list}').replace('{list}', summary(now, tr)) : ''
    ports.exportUi.setDetails(key, ports.title(card).trim(), !!now, decorNote)
  }

  function syncCta(card: HTMLElement | null | undefined): void {
    if (!card || card.dataset.burning) return
    // Плеер и наложения — по тому же сравнению (syncLiveBase). Пока карточка
    // принимает ответ прожига, файл и отметка «вшито» ещё не сошлись.
    if (ports.isOpen(card.dataset.clipKey as string) && !card.dataset.settling) ports.previewSubtitles(card)
    syncDetails(card)
  }

  /** Кнопка на время прожига: занята и говорит об этом. */
  function setBusy(card: HTMLElement, busy: boolean): void {
    if (busy) {
      card.dataset.burning = '1'
      closeMenu(card)
      ports.exportUi.setBusy(card.dataset.clipKey as string, true)
      return
    }
    delete card.dataset.burning
    ports.exportUi.setBusy(card.dataset.clipKey as string, false)
    syncCta(card)
  }

  /* Клипы прогона, в файлах которых не то, что видно в окне. Пара карточек
     одного момента (чат и модель) — один файл, поэтому по одной на ссылку. */
  function unbakedCards(): HTMLElement[] {
    const seen = new Set<string>()
    return Array.from(ports.cards()).filter(card => {
      const input = card.querySelector('.clip__title-input')
      const url = input && ports.fileLinks(card)?.wideUrl
      if (!url || seen.has(url)) return false
      seen.add(url)
      return !!unbaked(card)
    })
  }

  /* Подпись кнопки следует за правками: любой клик или ввод в карточке может
     изменить оформление. Пересчёт — раз за кадр, после обработчиков правки. */
  let frame = 0
  const pending = new Set<HTMLElement>()
  function syncSoon(target: EventTarget | null): void {
    const card = target && typeof (target as Element).closest === 'function'
      ? (target as Element).closest<HTMLElement>('.clip') : null
    if (!card) return
    pending.add(card)
    ports.twins(card).forEach(twin => pending.add(twin))
    if (frame) return
    frame = ports.frame(() => {
      frame = 0
      pending.forEach(one => syncCta(one))
      pending.clear()
    })
  }

  return {
    parts, markBaked, unbaked, firstUnbakedTab, openTab,
    setMenu, closeMenu, syncDetails, syncCta, setBusy, unbakedCards, syncSoon,
  }
}

export type DecorActions = ReturnType<typeof createDecorActions>
