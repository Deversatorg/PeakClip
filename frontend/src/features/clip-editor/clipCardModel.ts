import { GRADE_HINT, GRADES, gradeLabel } from '../../clipGrades'
import { mediaUrl } from '../../shared/api/clipUrls'
import { clock } from '../../shared/format/clock'
import type { ClipRatings } from '../clips/clipRatings'
import type { FootageCatalogController } from './footageCatalogController'
import type { MusicCatalogController } from './musicCatalogController'
import type { MusicPick } from './musicPickStore'
import { clipServerKey } from '../clips/clipRules'
import { toSeconds } from '../clips/peakChart'
import { SUB_STYLE_LABEL_KEYS } from './subtitleModel'
import { clipTabDefs, TEMPLATE_KEY, type Say, type TabId } from './tabSummary'

/* Модель карточки клипа в окне: что рисует ClipCardShell (порция 5.6.1).
   Только данные и переводы — разметку панелей строит сама карточка. Клип —
   как пришёл с сервера, поэтому поля читаются осторожно. */

// eslint-disable-next-line @typescript-eslint/no-explicit-any -- клип сервера, поля проверяются по месту
type Clip = Record<string, any>

/* В результате приходит ступень, которая реально сработала, а не заказанный
   режим: при «Автоматически» это asd, smart, static или blur. Без подписей
   для них в карточке показывалось сырое техническое имя. */
export const VERT_KEY: Readonly<Record<string, string>> = {
  off: 'opt_raw_n', blur: 'opt_blur_n', crop: 'opt_crop_n', auto: 'opt_auto_n',
  layout: 'js_rung_layout',
  asd: 'js_rung_asd', speakers: 'js_rung_speakers',
  static: 'js_rung_static', smart: 'js_rung_smart',
  native: 'js_native',
}

/** Подписи топов, когда в прогоне их два (плитка колоды и карточка). */
export const RANK_SRC: Readonly<Record<string, string>> = { chat: 'Чат', ml: 'ML' }

/* Источник бывает уже вертикальным — тогда второго файла нет и не должно
   быть: сам клип и есть версия 9:16. Без этой проверки успех показывался
   как «9:16 не вышло». */
export function isNativeVertical(c: Clip): boolean { return c.vertical_mode === 'native' }

/* Где в клипе пик реакции: с него ставить дроп трека. Момент известен в
   секундах записи, начало клипа — окно рендера из рецепта версии. */
export function peakInClip(c: Clip): number | null {
  const start = Number((((c && c.clip_version) || {}).render_window || {}).start)
  const at = toSeconds(c && c.event_time) - start
  if (!Number.isFinite(at) || at < 0 || at > Number(c.duration_s || 0)) return null
  return at
}

/** Описание, детали и файлы под плеером (ClipExtras). */
export function clipExtrasModel(c: Clip, say: Say, isVertical: boolean, native: boolean, vert: string, wide: string) {
  const rows: { label: string, value: string }[] = []
  if (c.boundary_source) rows.push({ label: say('js_bounds', 'Границы'), value: String(c.boundary_source) })
  if (c.subtitle_lines > 0 && c.subtitle_style) rows.push({
    label: say('js_dl_subs', 'Субтитры'),
    value: say((SUB_STYLE_LABEL_KEYS as Record<string, string>)[c.subtitle_style] || '', c.subtitle_style),
  })
  if (isVertical && c.vertical_mode) {
    const confidence = c.vertical_confidence
      ? ` · ${say('js_conf', 'уверенность')} ${(+c.vertical_confidence).toFixed(2)}` : ''
    rows.push({ label: say('js_verdict_crop', 'Кадрирование'),
      value: say(VERT_KEY[c.vertical_mode] || '', c.vertical_mode) + confidence })
  }
  if (isVertical && c.vertical_template) rows.push({
    label: say('js_template', 'Шаблон'),
    value: say(TEMPLATE_KEY[c.vertical_template] || '', c.vertical_template),
  })
  const files: { url: string, label: string, kind: 'wide' | 'subtitle' }[] = []
  if (vert) files.push({ url: wide, label: native ? '9:16' : '16:9', kind: 'wide' })
  if (c.subtitle_url) files.push({ url: mediaUrl(c.subtitle_url), label: say('js_dl_subs', 'Субтитры'), kind: 'subtitle' })
  return {
    description: c.description || '', rows, files,
    labels: {
      description: say('js_desc_label', 'Описание для публикации'),
      copy: say('js_desc_copy', 'Скопировать'),
      copied: say('js_desc_copied', '✓ Скопировано'),
      select: say('js_desc_select', 'Выделено — нажмите Ctrl+C'),
      details: say('js_details', 'детали'),
      moreFiles: say('js_files_more', 'ещё файлы'),
    },
  }
}

/** Правки в панелях заголовка, цвета, кадра и субтитров (cardPanels.jsx): что
 * они значат для пары карточек, вшитого и превью, знает страница. */
export interface PanelActions {
  titleChange(domKey: string, change: object): void
  titleReturn(domKey: string): void
  titleReset(domKey: string): void
  titlePreset(domKey: string, values: object): void
  colorChange(domKey: string, name: string, value: number): void
  colorReset(domKey: string): void
  frameRerender(domKey: string): void
  subtitleChange(domKey: string, change: object): void
}

/** Вкладка «Музыка» карточки (musicPanels.jsx): каталог — контроллер страницы,
 * щелчки — её действия (плеер один на окно, выбор помнится, фрагмент
 * рассаживается по форме звука). */
export interface MusicPort {
  catalog: MusicCatalogController
  /** Карточку сняли: её поиск и отложенный запрос больше не нужны. */
  release(domKey: string): void
  query(domKey: string, query: string): void
  more(domKey: string): void
  pick(domKey: string, trackId: string): void
  listen(domKey: string, trackId: string): void
  volume(domKey: string, name: string, value: number): void
  fragment(domKey: string, pick: MusicPick, commit: boolean): void
  solo(domKey: string): void
  tryOn(domKey: string): void
  copy(domKey: string): Promise<boolean>
  burn(domKey: string, checked: boolean): void
}

/** Вкладка «Вставка» карточки (footagePanels.jsx): библиотека — контроллер
 * страницы, щелчки — её действия (подготовить ролик, запомнить выбор, собрать
 * кадр поверх плеера). */
export interface FootagePort {
  catalog: FootageCatalogController
  /** Card replacement keeps a request alive; page release makes its reply inert. */
  signal?: AbortSignal
  /** Карточку сняли: её раздел библиотеки больше не нужен. */
  release(domKey: string): void
  added(domKey: string, item: object): void
  pick(domKey: string, id: string): void
  remove(domKey: string, id: string): void
  position(domKey: string, position: string): void
  value(domKey: string, name: string, value: number): void
  /** «Убрать вставку». */
  clear(domKey: string): void
}

export interface CardModelContext {
  say: Say
  /** Запуск страницы — если у клипа нет своего run_id. */
  runId: string
  /** Есть ли вкладка «Музыка» (чарт включён). */
  music: boolean
  ratings: ClipRatings
  onTabSelect: (domKey: string, tab: TabId) => void
  onTabClear: (domKey: string, tab: TabId, button: HTMLButtonElement) => void
  /** Второй щелчок по взведённой «Вернуть исходное видео». */
  onRestore: (domKey: string, button: HTMLButtonElement) => void
  panelActions: PanelActions
  musicPort: MusicPort
  footagePort: FootagePort
}

export interface CardModelOptions {
  /** Первая карточка группы крупнее; по умолчанию — первая в списке. */
  hero?: boolean
  /** Топ, из которого карточка: chat или ml (два топа одного прогона). */
  source?: string
  twin?: { source: string, rank: number } | null
  wantVertical?: boolean
}

export function clipCardModel(c: Clip, i: number, domKey: string, ctx: CardModelContext, opts: CardModelOptions = {}) {
  const { say } = ctx
  const hero = opts.hero !== undefined ? opts.hero : i === 0
  const wide = mediaUrl(c.url)
  const vert = mediaUrl(c.vertical_url)
  const native = isNativeVertical(c)
  const vertical = !!vert || native
  const extras = clipExtrasModel(c, say, vertical, native, vert, wide)
  const versionId = c.clip_version && c.clip_version.version_id
  const vote = ('rating' in c) && !!clipServerKey(c)
  const rateQuestion = say('js_rate_q', 'Насколько хорош этот момент?')
  const rating = versionId && !vote ? {
    candidate: c.candidate_id || '',
    version: versionId,
    question: rateQuestion,
    grades: GRADES.map(([value, label, key]) => ({ value, label: gradeLabel(value, say(key as string, label as string)) })),
    hint: say('js_rate_hint', GRADE_HINT),
    optional: say('js_rate_optional', 'Необязательно: на этот прогон оценка не влияет, она учит ранжирование.'),
    texts: {
      saving: say('js_rate_saving', 'Сохраняю…'),
      saved: say('js_rate_saved', 'Сохранено'),
      failed: say('js_rate_failed', 'Оценка не сохранена'),
      retry: say('js_rate_retry', 'попробуйте ещё раз.'),
      noRun: say('js_rate_no_run', 'Не удалось связать оценку с запуском.'),
    },
    ratings: ctx.ratings,
  } : null
  // Вкладка «Субтитры» — у клипа со словами; без них — только если есть что
  // сказать (почему субтитров нет).
  const subsWarning = String(c.subtitle_warning || c.subtitle_error || '')
  const tabs = clipTabDefs(ctx.music).filter(([id]) => id !== 'subs' || c.words || subsWarning)
    .map(([id, labelKey, label]) => ({ id, labelKey, label }))
  const peak = peakInClip(c)
  return {
    domKey,
    className: `clip clip--${vertical ? 'v' : 'h'}${hero ? ' clip--hero' : ''}`,
    serverKey: clipServerKey(c) || '',
    candidate: c.candidate_id || '',
    runId: c.run_id || ctx.runId || '',
    rank: i + 1,
    sourceName: opts.source ? say('js_rank_src_' + opts.source, RANK_SRC[opts.source] as string) : '',
    eventSeconds: Math.round(toSeconds(c.event_time)),
    words: !!c.words,
    mainUrl: vert || wide,
    mainFmt: (vert || native) ? '9:16' : '16:9',
    // P 37301d4: после открытия прогона «Вернуть» видна, если сервер так сказал.
    restore: { visible: !!c.restorable, label: say('js_restore_btn', 'Вернуть исходное видео') },
    onRestore: ctx.onRestore,
    panelActions: ctx.panelActions,
    musicPort: ctx.musicPort,
    footagePort: ctx.footagePort,
    tabs,
    onTabSelect: ctx.onTabSelect,
    onTabClear: ctx.onTabClear,
    // Что лежит в панелях: длина клипа — потолок «Держится в кадре» у заголовка.
    panels: { titleSeconds: c.duration_s ?? '', subsWarning },
    missingPanelText: say('js_panel_unavailable', 'Настройки не загрузились. Обновите страницу.'),
    hasExtras: !!(extras.description || extras.rows.length || extras.files.length || rating),
    extras,
    header: {
      domKey, rank: i + 1, source: opts.source || null,
      eventTime: clock(c.event_time), durationSeconds: c.duration_s,
      subtitleLines: c.subtitle_lines, hero, twin: opts.twin || null,
      missedVertical: !!opts.wantVertical && !vert && !native,
      subtitleWarning: c.subtitle_warning, subtitleError: c.subtitle_error,
      candidateId: c.candidate_id ?? '', runId: c.run_id ?? ctx.runId ?? '',
    },
    rating,
    vote,
    music: {
      duration: Number(c.duration_s) || 0,
      peak,
      peakClock: peak === null ? '' : clock(peak),
      hint: say('js_music_hint',
        'Трек добавляется в приложении TikTok или Reels: так клип не заглушат за авторские права. Здесь его можно выбрать и примерить.'),
      peakLabel: say('js_music_peak', 'пик реакции: поставьте на него дроп трека'),
    },
    footage: {
      vertical,
      hint: say('js_foot_hint',
        'Второе видео или фото под клипом или над ним: держит взгляд, пока идёт речь. Попадёт в вертикальную версию после «Вшить в MP4».'),
      noVertical: say('js_foot_no_vertical',
        'У этого клипа нет вертикальной версии 9:16, а вставка ложится только на неё. Сделайте её во вкладке «Кадр 9:16».'),
    },
  }
}

export type ClipCardModel = ReturnType<typeof clipCardModel>
