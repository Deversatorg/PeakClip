import { colorTabSummary } from './colorGradeActions'
import type { ColorGrade } from './colorGradeStore'
import type { FootagePick, FootagePosition } from '../../shared/media/footage'
import { footageSummary } from './footageLayout'
import type { MusicPick } from './musicPickStore'
import { SUB_FONT, SUB_POSITIONS, SUB_STYLE_LABEL_KEYS, type SubtitleState } from './subtitleModel'
import type { TitleStyleSnapshot } from './titleStyleStore'

/* Вкладки инспектора окна клипа: какие есть, что написано на кнопке и чем её
   функцию убрать (порция 5.6.1).

   Сводка на кнопке — мини-превью и текущее значение: кнопка, на которой видно
   «что меняю» (буквы заголовка, полоска цвета, рамка кадра) и «что стоит
   сейчас», объясняет себя сама и остаётся честной, когда панель свёрнута.
   Считается из хранилищ карточки (ConnectedClipTabs подписан на них), поэтому
   правка в панели сама обновляет кнопку. */

/** Перевод по ключу словаря страницы, как t() в legacy.js и useI18n. */
export type Say = (key: string, fallback: string) => string

export type TabId = 'title' | 'subs' | 'color' | 'frame' | 'music' | 'footage'

/** [вкладка, ключ подписи, подпись по умолчанию]. */
export type TabDef = readonly [TabId, string, string]

/* «Музыка» — только если включён чарт (VITE_MUSIC_TRENDS_ENABLED, P13). */
export function clipTabDefs(music: boolean): readonly TabDef[] {
  return [
    ['title', 'js_tab_title', 'Заголовок'],
    // Есть только у клипов, нарезанных после переноса субтитров (у них есть
    // слова — words.json); у остальных субтитры вшиты при нарезке.
    ['subs', 'js_tab_subs', 'Субтитры'],
    ['color', 'js_tab_color', 'Цвет'],
    ['frame', 'js_tab_frame', 'Кадр 9:16'],
    ...(music ? [['music', 'js_tab_music', 'Музыка'] as const] : []),
    ['footage', 'js_tab_footage', 'Вставка'],
  ]
}

/* Крестик «убрать» на кнопке вкладки. Кадр 9:16 не убирают: он есть всегда. */
export const TAB_CLEAR: Partial<Record<TabId, readonly [string, string]>> = {
  title: ['js_title_off', 'Убрать заголовок из видео'],
  subs: ['js_subs_off', 'Убрать субтитры из видео'],
  color: ['js_color_reset', 'Сбросить цветокор'],
  music: ['js_music_clear', 'Убрать трек'],
  footage: ['js_foot_remove', 'Убрать вставку'],
}

/* Ступень кадрирования, которая реально сработала (vertical_template). */
export const TEMPLATE_KEY: Readonly<Record<string, string>> = {
  webcam_screen: 'js_tpl_webcam_screen',
  conference_speaker: 'js_tpl_conference_speaker',
  speaker_focus: 'js_tpl_speaker_focus',
  dual_people: 'js_tpl_dual_people',
  group_overview: 'js_tpl_group_overview',
  face_smart_crop: 'js_tpl_face_smart_crop',
  smart_crop: 'js_tpl_smart_crop',
  native: 'js_native',
}

export function titlePositionLabel(say: Say, id: unknown): string {
  if (id === 'top') return say('js_title_pos_top', 'Сверху')
  if (id === 'bottom') return say('js_title_pos_bottom', 'Снизу')
  return say('js_title_pos_center', 'Центр')
}

export function subStyleLabel(say: Say, style: string): string {
  return say((SUB_STYLE_LABEL_KEYS as Record<string, string>)[style] || '', style)
}

export function subPositionLabel(say: Say, position: string): string {
  const row = SUB_POSITIONS.find(([id]) => id === position) || SUB_POSITIONS[0]
  return say(row[1], row[2])
}

export function footagePositionLabel(say: Say, position: FootagePosition): string {
  return position === 'top' ? say('js_foot_top', 'Сверху') : say('js_foot_bottom', 'Снизу')
}

/* Названия режимов — одни на панель «Кадр 9:16» и на сводку на её кнопке. */
export function framingModeLabels(say: Say): Record<string, string> {
  return {
    auto: say('js_framing_mode_auto', 'Автоматически'),
    smart: say('js_framing_mode_smart', 'Следить за действием'),
    asd: say('js_framing_mode_asd', 'По говорящему'),
    blur: say('js_framing_mode_blur', 'Полный кадр с размытием'),
    layout: say('js_framing_mode_layout', 'Вебка + экран'),
    manual: say('js_framing_mode_manual', 'Ручная рамка'),
  }
}

export function rgbaOf(hex: unknown, alpha: unknown): string {
  const m = /^#?([0-9a-f]{6})$/i.exec(String(hex || ''))
  if (!m) return 'transparent'
  const n = parseInt(m[1]!, 16)
  return `rgba(${n >> 16}, ${(n >> 8) & 255}, ${n & 255}, ${Math.max(0, Math.min(1, Number(alpha) || 0))})`
}

/** Что сейчас стоит у карточки — снимки её хранилищ. */
export interface TabSources {
  title: TitleStyleSnapshot
  subs: SubtitleState | undefined
  color: Readonly<ColorGrade> | null | undefined
  music: Readonly<MusicPick> | null | undefined
  footage: FootagePick | null | undefined
  /** Режим кадрирования; нет состояния — «Автоматически». */
  frame: string | undefined
}

export interface TabSummary {
  value: string
  /** Оформление мини-превью, CSS-строкой. */
  style: string
  /** Функция включена: кнопка подсвечена, крестик виден. */
  on?: boolean
}

const EMPTY: TabSummary = { value: '', style: '' }

export function tabSummaryOf(id: TabId, sources: TabSources, say: Say): TabSummary {
  if (id === 'title') {
    const values = sources.title.values
    // Убранный заголовок — чистая кнопка: только значок и имя.
    if (!values || sources.title.off) return EMPTY
    const stroke = Number(values.outline) > 0 ? '-webkit-text-stroke:1px #000;' : ''
    const plate = values.plate ? `background:${rgbaOf(values.plate_colour, values.plate_alpha)};` : ''
    return {
      value: `${titlePositionLabel(say, values.position)} · ×${Number(values.size).toFixed(2)}`,
      style: `color:${values.colour};${stroke}${plate}`,
      on: true,
    }
  }
  if (id === 'subs') {
    const st = sources.subs
    if (!st || !st.enabled) return EMPTY
    return {
      value: `${subStyleLabel(say, st.style)} · ${subPositionLabel(say, st.position)}`,
      style: `font-family:${(SUB_FONT as Record<string, string>)[st.style] || 'inherit'}`,
      on: true,
    }
  }
  if (id === 'color') {
    if (!sources.color) return EMPTY
    return colorTabSummary(sources.color, {
      brightness: say('js_color_brightness', 'Яркость'),
      contrast: say('js_color_contrast', 'Контраст'),
      saturation: say('js_color_saturation', 'Насыщенность'),
      gamma: say('js_color_gamma', 'Гамма / средние тона'),
    })
  }
  if (id === 'music') {
    const pick = sources.music
    return { value: pick ? `${pick.artist} — ${pick.title}` : '', style: '', on: !!pick }
  }
  if (id === 'footage') {
    const pick = sources.footage
    return { value: footageSummary(pick, position => footagePositionLabel(say, position)), style: '', on: !!pick }
  }
  // Кадр 9:16 не включают и не выключают — он есть всегда, поэтому без on.
  const mode = sources.frame || 'auto'
  const labels = framingModeLabels(say)
  return { value: labels[mode] || say(TEMPLATE_KEY[mode] || '', '') || labels.auto!, style: '' }
}
