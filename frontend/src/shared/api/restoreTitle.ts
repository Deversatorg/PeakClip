/* Возврат клипа к исходному видео: POST /api/clips/restore-title (P 37301d4,
   20e58ec, 6478259; перенос 7д).

   На сервере это переключение на версию v1, а у старых прогонов без истории
   версий — возврат по снимку `.restore.json`. Модуль делает один запрос и
   переводит ответ в исход, как versionSwitch.ts: обрыв, 5xx и нечитаемое тело
   — «ответ потерян», сервер мог успеть вернуть, повторять нельзя, нужно
   сверяться с прогоном. Что делать с исходом, решает вызывающий модуль. */

/** Ответ сервера на возврат: те же поля, что у прожига и переключения версии. */
export interface RestoreTitleResult {
  title?: unknown
  versions?: unknown
  restored?: unknown
  [field: string]: unknown
}

export type RestoreTitleReply =
  | { kind: 'restored'; data: RestoreTitleResult }
  /** Отказ ниже 500. detail как пришёл; 409 — точки возврата нет. */
  | { kind: 'refused'; status: number; detail: unknown }
  /** detail — код 5xx-отказа (pilot_paused, disk_space_low), как у versionSwitch. */
  | { kind: 'lost'; status: number | null; detail?: unknown }

export const RESTORE_TITLE_PATH = '/api/clips/restore-title'

export async function restoreClipTitle(clipUrl: string, verticalUrl: string | null): Promise<RestoreTitleReply> {
  let res: Response | null = null
  try {
    res = await fetch(RESTORE_TITLE_PATH, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ clip_url: decodeURI(clipUrl), vertical_url: verticalUrl ? decodeURI(verticalUrl) : null }),
    })
  } catch { /* ответ потерян — ниже */ }
  if (!res) return { kind: 'lost', status: null }
  const data: unknown = await res.json().catch(() => null)
  const detail = (data as { detail?: unknown } | null)?.detail
  if (res.status >= 500) return detail === undefined ? { kind: 'lost', status: res.status } : { kind: 'lost', status: res.status, detail }
  if (!res.ok) return { kind: 'refused', status: res.status, detail: (data as { detail?: unknown } | null)?.detail }
  if (!data) return { kind: 'lost', status: res.status }
  return { kind: 'restored', data: data as RestoreTitleResult }
}
