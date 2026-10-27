/* Строки панели «Свободные моменты»: что показать о каждом моменте пула.
   Тексты приходят готовыми функцией say (перевод страницы), время — clock. */

import type { FreeMoment } from '../../shared/api/moments'

export interface MomentRow {
  candidateId: string
  /** Время момента в записи. */
  when: string
  /** Сила относительно самого сильного момента списка, 0–100. */
  share: number
  /** Подпись полосы силы для читалки и подсказки. */
  strength: string
  /** Часть записи, глава, длина клипа, «Момент слабее». */
  facts: string[]
  /** Первые три сообщения чата. */
  chat: string[]
}

export interface MomentRowTexts {
  say(key: string, fallback: string): string
  clock(value: unknown): string
}

export function momentRows(list: readonly FreeMoment[], { say, clock }: MomentRowTexts): MomentRow[] {
  const top = Math.max(...list.map((m) => Number(m.strength) || 0)) || 1
  return list.map((m) => {
    const share = Math.round(Math.max(0, Math.min(1, (Number(m.strength) || 0) / top)) * 100)
    const facts: string[] = []
    if (m.part_number != null) facts.push(say('js_moment_part', 'Часть {n}').replace('{n}', String(m.part_number)))
    if (m.chapter_title) facts.push(m.chapter_title)
    if (m.clip_start != null && m.clip_end != null) {
      facts.push(`${Math.round(m.clip_end - m.clip_start)} ${say('js_sec', 'с')}`)
    }
    if (m.widened) facts.push(say('js_clip_weak', 'Момент слабее'))
    return {
      candidateId: String(m.candidate_id),
      when: clock(m.event_seconds != null ? m.event_seconds : m.time),
      share,
      strength: say('js_moment_strength', 'Сила: {n}%').replace('{n}', String(share)),
      facts,
      chat: (m.chat || []).slice(0, 3).map(String),
    }
  })
}
