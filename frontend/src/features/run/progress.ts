/** Чистая модель прогресса M. DOM, таймер и последняя живая стадия принадлежат
 * вызывающему. Значения не нормализуем: старый интерфейс использует JS coercion. */
export interface ProgressSnapshot {
  stage?: string
  percent?: number
  scan?: { done: number; total: number; messages: number; phase?: string } | null
  cutting?: { current: number; total: number; step?: string } | null
  vod?: { duration: number } | null
  coverage?: number | null
}

export const STAGE_ORDER = ['resolving', 'scanning', 'scoring', 'refining', 'moments', 'cutting', 'done']
export const STAGE_SPAN: Record<string, readonly [number, number]> = {
  resolving: [0, 3], scanning: [3, 40], scoring: [40, 45], refining: [45, 55],
  moments: [55, 58], cutting: [58, 100],
}
/** W01: нарезка кончается на 98%, публикация держит 98–99% до окончательного статуса.
 * Новая форма; старая читает STAGE_SPAN и не меняется. */
export const PUBLICATION_STAGE_SPAN: Record<string, readonly [number, number]> = {
  ...STAGE_SPAN, cutting: [58, 98], publishing: [98, 99],
}
export const CREEP_SHARE = 0.9
export const CREEP_LEAD = 6
export const CREEP_RATE = 0.05

/** Что видит человек во время публикации (W01): этап publishing и 98–99%, пока
 * сервер не сообщил окончательный статус, даже если нарезка уже прислала 100%. */
export function publicationProgress<T extends ProgressSnapshot>(status: string | null | undefined, p: T): T {
  if (status !== 'publishing') return p
  return { ...p, stage: 'publishing', percent: Math.min(99, Math.max(98, Number(p.percent) || 0)) }
}

export function humanElapsed(ms: number): string {
  const total = Math.max(0, Math.floor(ms / 1000))
  const h = Math.floor(total / 3600), m = Math.floor((total % 3600) / 60), sec = total % 60
  const mm = h ? String(m).padStart(2, '0') : String(m)
  return (h ? h + ':' : '') + mm + ':' + String(sec).padStart(2, '0')
}

/** Конец текущего шага: следующий кусок чата, текущий клип или весь этап.
 * Ожидание в очереди не считается шагом. */
export function stepEnd(p: ProgressSnapshot, spans: Record<string, readonly [number, number]> = STAGE_SPAN): number {
  const span = spans[p.stage as string]
  if (!span) return 0
  const [lo, hi] = span
  const part = (done: number, total: number) => (total ? Math.min(hi, lo + (hi - lo) * done / total) : hi)
  const scan = p.scan
  if (scan && ((p.stage === 'scanning' && scan.phase !== 'refine')
    || (p.stage === 'refining' && scan.phase === 'refine'))) {
    return part(scan.done + 1, scan.total)
  }
  if (p.stage === 'cutting' && p.cutting) return part(p.cutting.current, p.cutting.total)
  return hi
}

export function barUpdate(p: ProgressSnapshot, shown: number,
  spans: Record<string, readonly [number, number]> = STAGE_SPAN): { target: number; advance: number | null } {
  const real = p.percent || 0
  const end = stepEnd(p, spans)
  return {
    target: end > real ? Math.min(real + (end - real) * CREEP_SHARE, real + CREEP_LEAD) : real,
    advance: real > shown ? real : null,
  }
}

/** Один секундный тик. null означает, что запись в DOM вообще не нужна. */
export function creepValue(shown: number, target: number): number | null {
  if (target - shown < 0.01) return null
  return shown + (target - shown) * CREEP_RATE
}

export const barFraction = (value: number): number => value / 100
export const barLabel = (value: number): string => Math.floor(value) + '%'

/** Последняя живая стадия сохраняется для подсветки ошибки. */
export function stepState(stage: string | null | undefined, lastLive: string | null | undefined) {
  if (stage === 'error') return { stage: lastLive, lastLive }
  return { stage, lastLive: stage || lastLive }
}

export function stepClass(stage: string | null | undefined, chip: string): 'active' | 'done' | null {
  const currentIdx = STAGE_ORDER.indexOf((stage === 'moments' ? 'refining' : stage) as string)
  const idx = STAGE_ORDER.indexOf(chip)
  if (stage === 'done') return 'done'
  if (idx < currentIdx) return 'done'
  if (idx === currentIdx) return 'active'
  return null
}

/** Язык читается лениво: без scan старый код не обращался к localStorage. */
export function progressCells(p: ProgressSnapshot, text: (key: string) => string, language: () => string): [string, string][] {
  const cells: [string, string][] = []
  if (p.vod && p.vod.duration) {
    const min = Math.round(p.vod.duration / 60)
    cells.push([text('js_stream_dur'), min + ' ' + text('js_min')])
  }
  if (p.scan) {
    cells.push([p.scan.phase === 'refine' ? text('js_refined') : text('js_scanned'), p.scan.done + ' / ' + p.scan.total])
    cells.push([text('js_msgs'), p.scan.messages.toLocaleString(language())])
  }
  if (p.coverage !== null && p.coverage !== undefined) cells.push([text('js_coverage'), p.coverage + '%'])
  if (p.cutting && p.stage !== 'done') {
    cells.push([text('js_clip'), p.cutting.current + ' / ' + p.cutting.total])
    if (p.cutting.step) cells.push([text('js_step'), p.cutting.step])
  }
  return cells
}
