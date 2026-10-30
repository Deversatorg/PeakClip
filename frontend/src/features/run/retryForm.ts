import { autoPool, poolBounds, reduceForm, rerankerValue, type Method, type RunFormState } from './formModel'
import { formatTimelineTime } from './timelineModel'
import { canRetryPlatform } from '../../retryRun'

/** Сохранённые настройки законченного прогона (`job.retry_params`, P f52b3c1).
 * Сервер отдаёт их владельцу у законченного прогона: done, error, cancelled. */
export interface RetryParams {
  url?: unknown
  platform?: unknown
  mode?: unknown
  top?: unknown
  candidate_count?: unknown
  reranker?: unknown
  max_duration?: unknown
  ignore_start?: unknown
  ignore_end?: unknown
  delay_compensation?: unknown
  refine?: unknown
  vertical?: unknown
  resolution?: unknown
  seq_start?: unknown
  dynamic_duration?: unknown
  source_credit?: unknown
  audio_language?: unknown
}

const METHODS = new Set<Method>(['off', 'local_ml_only', 'local_ml', 'heuristic', 'ollama'])
const FINISHED = new Set(['done', 'error', 'cancelled'])

const number = (value: unknown): number | null =>
  value !== null && value !== undefined && value !== '' && Number.isFinite(Number(value)) ? Number(value) : null
const text = (value: unknown): string | null => typeof value === 'string' && value ? value : null

/** Форма с настройками прошлого прогона или null, если восстановить нечего.
 * Ничего не отправляет: человек проверяет поля и запускает сам. */
export function retryForm(status: unknown, params: RetryParams | null | undefined,
  base: RunFormState, devMode: boolean): RunFormState | null {
  if (!FINISHED.has(String(status)) || !params) return null
  const url = text(params.url)
  // P 26a8e73: те же площадки, что принимает запуск, — и Kick.
  const platform = canRetryPlatform(params.platform) ? params.platform as 'twitch' | 'youtube' | 'kick' : null
  if (!url || !platform) return null

  let next = reduceForm(base, { url, platform })
  // P знал только последовательный режим YouTube; «Готовый клип» Twitch (M
  // 5b9bcad) иначе восстанавливался как нарезка лучших моментов и не запускался.
  next.mode = platform === 'youtube' && params.mode === 'sequential' ? 'sequential'
    : platform === 'twitch' && params.mode === 'clip' ? 'clip' : 'highlights'
  const numbers = {
    top: number(params.top), maxDuration: number(params.max_duration),
    ignoreStart: number(params.ignore_start), ignoreEnd: number(params.ignore_end),
    delay: number(params.delay_compensation),
  }
  for (const [field, value] of Object.entries(numbers)) {
    if (value !== null) next = { ...next, [field]: value }
  }
  const reranker = text(params.reranker)
  if (reranker === 'local_ml') next = { ...next, method: 'local_ml_only', dualCut: devMode }
  else if (reranker && METHODS.has(reranker as Method)) next = { ...next, method: reranker as Method, dualCut: false }
  const resolution = text(params.resolution)
  if (resolution) next.resolution = resolution
  if (typeof params.refine === 'boolean') next.cutQuality = params.refine ? 'deep' : 'standard'
  const vertical = text(params.vertical)
  if (vertical) next.vertical = vertical
  if (typeof params.dynamic_duration === 'boolean') next.dynamicDuration = params.dynamic_duration
  if (typeof params.source_credit === 'boolean') next.sourceCredit = params.source_credit
  next.audioLanguage = text(params.audio_language) ?? undefined
  const seqStart = Math.max(0, number(params.seq_start) ?? 0)
  next = { ...next, seqStart, seqStartText: formatTimelineTime(seqStart) }

  // Пул вне пределов текущего метода не восстанавливается: форма берёт свой автоматический.
  const pool = number(params.candidate_count)
  const [min, max] = poolBounds(rerankerValue(next, devMode), next.top || 1)
  next.candidateCount = pool !== null && Number.isInteger(pool) && pool >= min && pool <= max
    ? pool : autoPool(next, devMode)
  return next
}
