import { clipDomKey } from './clipRules'

/* Колода клипов: из чего она складывается (этап 5, порция 5.5а).

   Вынесено из legacy.js без изменений поведения. clipSignature, stablePart,
   fileIdOf и groupHead до 6.6г-г2 сверял со старым кодом срез 13 стенда
   compare:legacy, теперь — deckModel.test.ts; deckEntries и deckOrientation
   были частью renderClips — их держат
   deckModel.test.ts и браузерные сценарии двух топов. Связывание оформления
   пары карточек (хранилища) — в renderResults (раньше legacy.js): модуль только говорит, с
   какой карточкой связывать (link). */

type Translate = (key: string, fallback: string) => string
export type Clip = Record<string, any>

export interface DeckGroup { group: { title: string; note: string } }
export interface DeckClip {
  key: string
  clip: Clip
  rank: number
  opts: { hero?: boolean; source?: 'chat' | 'ml'; twin?: { source: 'chat' | 'ml'; rank: number } | null }
  /** Карточка ML-топа, у которой есть пара в топе чата: ключ этой пары. */
  link?: string
}
export type DeckEntry = DeckGroup | DeckClip

/* Подпись без строки запроса: подписанная ссылка меняется при каждом ответе
   сервера (в ней дата подписи), и сравнение целиком перерисовывало бы
   карточку вместе с играющим плеером на каждом опросе. */
export function stablePart(url: unknown): string {
  return ((url as string) || '').split('?')[0]!
}

/* Какой файл показывает плеер карточки: вертикаль, если она есть. Нужен,
   чтобы попросить свежую ссылку именно на него. */
export function fileIdOf(c: Clip): string {
  const files = c.files || {}
  return files.vertical || files.horizontal || ''
}

/* Всё, что карточка рисует из ответа сервера. Совпали подписи — значит
   пересобирать нечего, и узел можно оставить нетронутым вместе с плеером,
   набранным названием и раскрытыми блоками. */
export function clipSignature(c: Clip): string {
  return [stablePart(c.url), stablePart(c.vertical_url), c.vertical_mode,
    c.vertical_confidence, c.vertical_template, c.vertical_reason,
    stablePart(c.subtitle_url), c.subtitle_style, c.subtitle_lines, c.duration_s,
    c.event_time, c.boundary_source, c.chat_rank, c.ml_rank,
    JSON.stringify(c.title_style || null), JSON.stringify(c.color_grade || null),
    c.title || c.clip || '', !!c.restorable, c.already_from_live === true].join('|')
}

/* Шапка группы. Заголовки и пояснения были написаны строками прямо в разметке
   и мимо словаря — на английской локали блок выходил наполовину русским.
   Количество подставляется в {n}: порядок слов в переводе не наш. */
const GROUP_TEXT = {
  chat: ['js_group_chat', 'Топ-{n} чата',
    'js_group_chat_note', 'Самые сильные пики реакции зрителей.'],
  ml: ['js_group_ml', 'Топ-{n} ML',
    'js_group_ml_note', 'Модель пересортировала тот же пул моментов по их клиповому потенциалу.'],
} as const

export function groupHead(translate: Translate, source: 'chat' | 'ml', count: number): DeckGroup {
  const [titleKey, titleRu, noteKey, noteRu] = GROUP_TEXT[source]
  return { group: { title: translate(titleKey, titleRu).replace('{n}', String(count)), note: translate(noteKey, noteRu) } }
}

/* Записи колоды: заголовки групп и клипы с ключом, местом и бейджем пары.

   Клипы приходят отсортированными по силе всплеска, так что первый — не
   первый по времени, а самый сильный: он получает место героя. В режиме двух
   топов (chat_ml_union) ранг выставлен бэкендом только тем клипам, что вошли
   в соответствующий топ, так что длина группы — это N без среза; момент может
   оказаться в обоих, и место в чужом списке — бейдж обеих карточек. */
export function deckEntries(clips: Clip[], translate: Translate): DeckEntry[] {
  const entries: DeckEntry[] = []
  const clipEntry = (c: Clip, rank: number, key: string, opts: DeckClip['opts'] = {}): DeckClip =>
    ({ key, clip: c, rank, opts })
  if (!clips.some(c => c.ranking_mode === 'chat_ml_union')) {
    clips.forEach((c, i) => entries.push(clipEntry(c, i, clipDomKey(c, i))))
    return entries
  }
  const chatClips = clips.filter(c => c.chat_rank != null).sort((a, b) => a.chat_rank - b.chat_rank)
  const mlClips = clips.filter(c => c.ml_rank != null).sort((a, b) => a.ml_rank - b.ml_rank)
  const chatRank = new Map<unknown, number>()
  chatClips.forEach(c => { if (c.candidate_id) chatRank.set(c.candidate_id, c.chat_rank) })
  const mlRank = new Map<unknown, number>()
  mlClips.forEach(c => { if (c.candidate_id) mlRank.set(c.candidate_id, c.ml_rank) })

  entries.push(groupHead(translate, 'chat', chatClips.length))
  chatClips.forEach((c, i) => entries.push(clipEntry(c, c.chat_rank - 1, 'chat-' + clipDomKey(c, i), {
    // Корона говорит «сильнейший сигнал зрителей» — это ровно то, чем
    // ранжирует чат. В топе ML её быть не должно.
    hero: c.chat_rank === 1,
    source: 'chat',
    twin: mlRank.has(c.candidate_id) ? { source: 'ml', rank: mlRank.get(c.candidate_id)! } : null,
  })))

  entries.push(groupHead(translate, 'ml', mlClips.length))
  mlClips.forEach((c, i) => {
    const entry = clipEntry(c, c.ml_rank - 1, 'ml-' + clipDomKey(c, i), {
      hero: false,
      source: 'ml',
      twin: chatRank.has(c.candidate_id) ? { source: 'chat', rank: chatRank.get(c.candidate_id)! } : null,
    })
    // Оформление заголовка и цвет у пары общие: один файл на диске.
    if (chatRank.has(c.candidate_id)) entry.link = 'chat-' + clipDomKey(c, i)
    entries.push(entry)
  })
  return entries
}

/* Ширина колонки зависит от пропорции кадров, а она в прогоне одна на всех.
   Считаем по большинству: даже когда 9:16 вышел не у каждого клипа, колонку
   задаёт тот формат, которого в деке больше. */
export function deckOrientation(clips: Clip[], isNativeVertical: (clip: Clip) => boolean): 'v' | 'h' {
  const vertical = clips.filter(c => c.vertical_url || isNativeVertical(c)).length
  return vertical * 2 > clips.length ? 'v' : 'h'
}
