/* Свободные моменты прогона: GET /api/jobs/{id}/moments, панель «Выбрать момент».

   Ответ снят эталонами frontend/test/fixtures/api/m/clips/get__jobs.job_id.moments__*
   (2026-10-26), сценарии проверяет moments.test.ts. Что страница делает с
   результатом (список, окно входа, сообщение об ошибке), делает editorPageManage. */

import { readJson, tryFetch } from './http'

/** Момент пула, как его отдаёт moment_pool.public_remaining. */
export interface FreeMoment {
  candidate_id: string
  time?: string | null
  event_seconds?: number | null
  clip_start?: number | null
  clip_end?: number | null
  strength?: number | null
  z?: number | null
  replay_percentile?: number | null
  part_number?: number | null
  chapter_title?: string | null
  chat?: string[] | null
  widened?: boolean | null
}

export type MomentsReply =
  | { kind: 'ok'; moments: FreeMoment[] }
  /** 401: сессии нет — странице пора предложить вход. */
  | { kind: 'signin' }
  /** Отказ (404, 409), сбой сети или тело не в JSON: «не удалось загрузить». */
  | { kind: 'failed'; status: number }

export async function fetchMoments(jobId: string): Promise<MomentsReply> {
  const res = await tryFetch('Moments request failed', () =>
    fetch(`/api/jobs/${encodeURIComponent(jobId)}/moments`),
  )
  if (!res) return { kind: 'failed', status: 0 }
  if (res.status === 401) return { kind: 'signin' }
  const data = res.ok ? ((await readJson(res)) as { moments?: unknown } | null) : null
  if (!data) return { kind: 'failed', status: res.status }
  return { kind: 'ok', moments: Array.isArray(data.moments) ? (data.moments as FreeMoment[]) : [] }
}
