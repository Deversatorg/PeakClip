/* Переключение активной версии клипа: POST /api/clips/switch-version.

   Здесь запрос и перевод ответа в один из трёх исходов. Что страница делает с
   ними — применение файла и оформления к обеим карточкам момента, сверка с
   прогоном после потерянного ответа (P08), подписи — в versionPageActions.

   Ответы сняты эталонами frontend/test/fixtures/api/m/versions/ и проверены в
   versionSwitch.test.ts. Порядок как до выноса: тело читается при любом
   статусе; сбой сборки запроса (decodeURI битой ссылки) и обрыв сети — тот же
   «ответ потерян», что и 5xx: сервер мог успеть переключить, повторять запрос
   нельзя, нужно сверяться с прогоном. */

/** Ответ сервера на переключение (40-api-responses.md, VersionResult). */
export interface VersionSwitchResult {
  title?: unknown
  title_style?: unknown
  color_grade?: unknown
  [field: string]: unknown
}

export type VersionSwitchReply =
  /** 2xx с читаемым телом. */
  | { kind: 'switched'; data: VersionSwitchResult }
  /** Отказ сервера ниже 500 с телом: detail как пришёл. */
  | { kind: 'refused'; status: number; detail: unknown }
  /** Нет ответа, 5xx или тело не читается: результат неизвестен. status — если ответ был. */
  | { kind: 'lost'; status: number | null }

export const VERSION_SWITCH_PATH = '/api/clips/switch-version'

export async function switchClipVersion(clipUrl: string, versionId: string): Promise<VersionSwitchReply> {
  let res: Response | null = null
  try {
    res = await fetch(VERSION_SWITCH_PATH, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ clip_url: decodeURI(clipUrl), version_id: versionId }),
    })
  } catch { /* ответ потерян — ниже */ }
  const data: unknown = res ? await res.json().catch(() => null) : null
  if (!res || res.status >= 500 || !data) return { kind: 'lost', status: res ? res.status : null }
  if (!res.ok) return { kind: 'refused', status: res.status, detail: (data as { detail?: unknown }).detail }
  return { kind: 'switched', data: data as VersionSwitchResult }
}
