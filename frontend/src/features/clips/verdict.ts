/* Итог прогона над колодой: формат, кадрирование, субтитры, язык и (в DEV)
   модель отбора. Факт — подпись и значение; тексты — через say. */

export interface VerdictFact {
  label: string
  value: string
  warn: boolean
  /** Дополнительный класс, например dev-only для служебного факта. */
  extra: string
}

export interface VerdictClip {
  vertical_url?: string | null
  vertical_mode?: string | null
  subtitle_lines?: number | null
  subtitle_style?: string | null
  language?: string | null
  model_track?: string | null
  model_seen_vod?: boolean | null
}

export interface VerdictTexts {
  say(key: string, fallback: string): string
  isNativeVertical(clip: VerdictClip): boolean
  /** Ключ перевода режима кадрирования и стиля субтитров (VERT_KEY, SUB_KEY). */
  cropKey(mode: string): string
  styleKey(style: string): string
  /** Запасные имена моделей отбора (MODEL_TRACK_NAMES). */
  trackName(track: string): string
}

const fact = (label: string, value: string, warn = false, extra = ''): VerdictFact => ({ label, value, warn, extra })

/** Факты итога; пустой список, когда клипов нет (удалили все). */
export function verdictFacts(clips: readonly VerdictClip[], wantVertical: boolean, x: VerdictTexts): VerdictFact[] {
  if (!clips.length) return []
  const gotVertical = clips.some((c) => c.vertical_url || x.isNativeVertical(c))
  const withSubs = clips.filter((c) => (c.subtitle_lines ?? 0) > 0)
  const facts = [fact(x.say('js_verdict_fmt', 'Формат'), gotVertical ? '9:16' : '16:9')]

  // Режим кадрирования — фактический: auto умеет откатиться на crop. При native
  // кадрировать было нечего.
  const mode = clips.find((c) => c.vertical_mode && !x.isNativeVertical(c))?.vertical_mode
  if (gotVertical && mode) facts.push(fact(x.say('js_verdict_crop', 'Кадрирование'), x.say(x.cropKey(mode), mode)))
  if (wantVertical && !gotVertical) facts.push(fact('', x.say('js_vert_failed', '9:16 не вышло'), true))

  const style = withSubs.find((c) => c.subtitle_style)?.subtitle_style
  facts.push(withSubs.length
    ? fact(x.say('js_dl_subs', 'Субтитры'), style ? x.say(x.styleKey(style), style) : '')
    : fact(x.say('js_no_subs', 'Без субтитров'), ''))

  // Язык определяется сам: чип показывает, что определилось.
  const lang = clips.find((c) => c.language)?.language
  if (lang) facts.push(fact(x.say('js_verdict_lang', 'Язык'), String(lang).toUpperCase()))

  const track = clips.find((c) => c.model_track)?.model_track
  if (track) {
    facts.push(fact(x.say('js_verdict_model', 'Модель'), x.say('js_model_track_' + track, x.trackName(track)), false, 'dev-only'))
    if (clips.some((c) => c.model_seen_vod)) {
      facts.push(fact('', x.say('js_model_seen_vod', 'училась на этой записи'), true, 'dev-only'))
    }
  }
  return facts
}
