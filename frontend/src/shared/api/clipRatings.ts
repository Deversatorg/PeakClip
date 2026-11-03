/* Оценка момента 0–3 из карточки готового клипа: POST
   /api/runs/{run}/candidates/{candidate}/versions/{version}/ratings.

   Та же таблица, что у экрана обучения (clip_store): relevance 0..3 либо
   review_status='invalid' с пометкой technical_error. Модуль делает один запрос
   и переводит ответ в исход; что показать человеку — features/clips/clipRatings. */

export interface RatingPayload {
  relevance: number | null
  review_status: 'graded' | 'invalid'
  issue_tags: string[]
  note: string
}

export type RatingReply =
  | { kind: 'saved' }
  /** Не сохранено. reason — для подсказки: detail сервера, статус или текст сбоя. */
  | { kind: 'failed'; reason: string }

/** Тело запроса для выбранной кнопки: цифра шкалы или 'invalid'. */
export function ratingPayload(value: string): RatingPayload {
  return value === 'invalid'
    ? { relevance: null, review_status: 'invalid', issue_tags: ['technical_error'], note: '' }
    : { relevance: Number(value), review_status: 'graded', issue_tags: [], note: '' }
}

export function ratingPath(runId: string, candidate: string, version: string): string {
  return `/api/runs/${encodeURIComponent(runId)}/candidates/` +
    `${encodeURIComponent(candidate)}/versions/${encodeURIComponent(version)}/ratings`
}

export async function saveRating(runId: string, candidate: string, version: string, value: string): Promise<RatingReply> {
  try {
    const response = await fetch(ratingPath(runId, candidate, version), {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(ratingPayload(value)),
    })
    // Тело читается и у успеха: ответ не в JSON — значит, сохранение не подтверждено.
    const data = await response.json() as { detail?: unknown } | null
    if (!response.ok) return { kind: 'failed', reason: String(data?.detail || `HTTP ${response.status}`) }
    return { kind: 'saved' }
  } catch (error) {
    return { kind: 'failed', reason: error instanceof Error ? error.message : String(error) }
  }
}
