/* Запросы к клипам прогона: удаление, дорезка («+ Ещё клип») и замена.

   Здесь всё, что уходит на сервер и приходит с него: адрес, метод, заголовки,
   тело, fetch и перевод ответа в объект результата — по статусу и коду. Что
   страница делает с результатом (таймер «Отменить», плитки, сообщения, опрос
   дорезки, окно входа), остаётся в legacy.js и зовёт этот модуль. Тексты
   отказов лежат рядом, в clipRefusals.ts, сюда они не входят.

   Ответы сняты эталонами frontend/test/fixtures/api/m/clips/, каждый сценарий
   проверяется в clipOps.test.ts. Куки уходят сами (запросы того же источника),
   таймаутов и AbortController у этих запросов не было и нет. Тело ответа
   разбирается с защитой (http.ts): ответ не в JSON — отказ, а не падение. */

import type { RefusalDetail } from './clipRefusals'
import { readJson, tryFetch } from './http'
import { clearClipOpsAttempt, takeClipOpsAttempt, type ClipOpsAttempt } from '../storage/clipOpsAttempt'

/** Операция дорезки, как её присылает сервер (40-api-responses.md, 4.12). */
export interface ClipOp {
  id: string
  op: 'add' | 'replace'
  /** Ключ заменяемого клипа у replace, иначе null. */
  target: string | null
  /** Момент: назван человеком (chosen: true) или null — воркер назначит позже. */
  candidate_id: string | null
  chosen: boolean
  /** pending при приёме; дальше воркер: working, done или failed. */
  state: string
  error: string
  result_uid: string | null
}

/** 202: дорезка принята, операции стоят в очереди. */
export interface ClipOpsAccepted {
  extension_id: string
  ops: ClipOp[]
}

/**
 * detail отказа дорезки как пришёл: объект с кодом и лимитами, строка (401, 403,
 * 429, 400) или список ошибок проверки (422) — clipOpsRefusal читает список как
 * объект без кода. Тела нет или оно не разобралось — null.
 */
export type ClipOpsDetail = RefusalDetail | string | null | undefined

/** Что пришло на удаление клипа. */
export type ClipDeleteReply =
  /** 204 или 404: клипа на сервере больше нет, цель достигнута. */
  | { kind: 'gone' }
  /** 401: сессия кончилась. */
  | { kind: 'signin' }
  /**
   * Любой другой статус и обрыв сети (status 0): клип остался. Причину читает
   * readCode, когда страница о ней попросит: сначала она снимает «Отменить» и
   * возвращает клип на место, потом читает тело — как и прежде. Код — detail.code
   * или пустая строка, если тела нет или оно не то; читается один раз.
   */
  | { kind: 'refused'; status: number; readCode: () => Promise<string> }

/** Что пришло на дорезку или замену. */
export type ClipOpsReply =
  /** 202 и тело на месте. */
  | { kind: 'accepted'; data: ClipOpsAccepted }
  /** 401: сессия кончилась; тело не читалось. */
  | { kind: 'signin' }
  /** Всё остальное, включая 202 без читаемого тела и обрыв сети (status 0, detail null). */
  | { kind: 'refused'; status: number; detail: ClipOpsDetail }

/** Тело ответа дорезки до разбора: 202 — extension_id и ops, отказ — detail. */
interface ClipOpsAnswer {
  extension_id?: string
  ops?: ClipOp[]
  detail?: ClipOpsDetail
}

/** Хвост адреса после /api/jobs/{id}: добавить клипы в конец набора. */
export const CLIP_ADD_PATH = '/clips'

/** Хвост адреса после /api/jobs/{id}: заменить клип serverKey. */
export function clipReplacePath(serverKey: string): string {
  return '/clips/' + encodeURIComponent(serverKey) + '/replace'
}

/** Тело замены: момент назван человеком — уходит в нём, иначе пустое (сервер возьмёт следующий по силе). */
export function clipReplaceBody(candidateId?: string | null): { candidate_id?: string } {
  return candidateId ? { candidate_id: candidateId } : {}
}

/** Код отказа из тела: detail.code. Тела нет или оно не то — пустая строка. */
async function refusalCode(res: Response | null): Promise<string> {
  const body = (await readJson(res)) as { detail?: { code?: string } } | null
  const detail: { code?: string } = (body && body.detail) || {}
  return detail.code || ''
}

/** Удалить клип прогона: DELETE без заголовков и тела. */
export async function deleteClip(jobId: string, serverKey: string): Promise<ClipDeleteReply> {
  const res = await tryFetch('Clip delete failed', () =>
    fetch(`/api/jobs/${encodeURIComponent(jobId)}/clips/${encodeURIComponent(serverKey)}`, { method: 'DELETE' }),
  )
  // 404 — клипа на сервере уже нет (удалён из другой вкладки): цель достигнута.
  if (res && (res.status === 204 || res.status === 404)) return { kind: 'gone' }
  if (res && res.status === 401) return { kind: 'signin' }
  let code: Promise<string> | undefined
  return { kind: 'refused', status: res ? res.status : 0, readCode: () => (code ??= refusalCode(res)) }
}

/**
 * Отправить операцию дорезки: POST /api/jobs/{id}{path} с телом body. path — один
 * из CLIP_ADD_PATH и clipReplacePath(ключ); devHeaders — заголовки режима
 * разработчика, их читает страница, поэтому приходят функцией: она зовётся
 * там же, где собирается весь запрос, и её сбой — такой же сбой запроса.
 */
export async function sendClipOps(
  jobId: string,
  path: string,
  body: unknown,
  devHeaders: () => Record<string, string>,
): Promise<ClipOpsReply> {
  let attempt: ClipOpsAttempt | null = null
  const res = await tryFetch('Clip operation request failed', () =>
    {
      const url = `/api/jobs/${encodeURIComponent(jobId)}${path}`
      const extraHeaders = devHeaders()
      const bodyText = JSON.stringify(body)
      attempt = takeClipOpsAttempt(jobId, path, bodyText)
      return fetch(url, {
      method: 'POST',
      // devHeaders — режим разработчика: сервер снимет лимиты, если разрешено.
      headers: Object.assign({ 'Content-Type': 'application/json', 'Idempotency-Key': attempt.key }, extraHeaders),
      body: bodyText,
      })
    },
  )
  if (res && res.status === 401) {
    clearClipOpsAttempt(attempt)
    return { kind: 'signin' }
  }
  const data = (await readJson(res)) as ClipOpsAnswer | null
  if (!res || res.status !== 202 || !data) {
    if (res && res.status < 500 && data) clearClipOpsAttempt(attempt)
    return { kind: 'refused', status: res ? res.status : 0, detail: data && data.detail }
  }
  clearClipOpsAttempt(attempt)
  return { kind: 'accepted', data: data as ClipOpsAccepted }
}
