/* Запросы к заданиям: запуск, состояние, активное задание и отмена.

   Здесь всё, что уходит на сервер и приходит с него: адрес, метод, заголовки,
   тело, fetch и перевод ответа в объект результата — по статусу и коду. Что
   страница делает с результатом (экран прогона, опрос, часы, окно входа, тексты
   отказов), остаётся в legacy.js и зовёт этот модуль. Опрос и таймеры сюда не
   входят: модуль делает один запрос и отвечает на него.

   Ответы сняты эталонами frontend/test/fixtures/api/m/jobs/, каждый сценарий
   проверяется в jobs.test.ts. Куки уходят сами (запросы того же источника).

   Два режима вызова. Без параметров запросы ведут себя как у страницы до выноса
   (M): без срока, владелец попытки запуска — отдельным GET /api/auth/me,
   отмена принимается и по 404. Параметры включают требования P (аудит): `timeoutMs`
   — один срок на заголовки и на чтение тела (P02), `actor` — владелец известен
   заранее, отдельного /api/auth/me нет, `strict` — отмена принята только при
   `ok: true` (P05). Старая форма параметров не передаёт, новая — передаст. */

import { clearJobAttempt, takeJobAttempt } from '../storage/jobAttempt'
import { readJson } from './http'
import type { ActiveJob, JobRequestBody, JobStatus } from './jobTypes'

/** Срок запуска в режиме P (P02): на заголовки и на чтение тела вместе. */
export const LAUNCH_TIMEOUT_MS = 30_000

/** Параметры любого запроса модуля. */
export interface RequestOptions {
  /** Срок в мс на заголовки и чтение тела вместе. Не задан — без срока, как в M. */
  timeoutMs?: number
}

/** Параметры запуска. */
export interface SubmitOptions extends RequestOptions {
  /** Заголовки режима разработчика; уходят после Content-Type и Idempotency-Key. */
  headers?: Record<string, string>
  /** Чья это попытка: id или почта аккаунта, null — гость. Не задан — GET /api/auth/me, как в M. */
  actor?: string | null
}

/** Параметры отмены. */
export interface CancelOptions extends RequestOptions {
  /** Принято только при ответе `{ok: true}` (P05); без этого — любой 2xx, как в M. */
  strict?: boolean
}

/** Ответ запуска: настоящий Response или, при сроке, его копия с уже прочитанным телом (как в P). */
export interface JobReply {
  ok: boolean
  status: number
  headers: Headers
  json(): Promise<unknown>
}

/** Что пришло на запуск. */
export type StartReply =
  /** 2xx и в теле job_id. */
  | { kind: 'accepted'; jobId: string }
  /** 401: сессия кончилась; тело при этом читается, как и раньше, но не нужно. */
  | { kind: 'signin' }
  /**
   * Отказ сервера. detail как пришёл: строка, объект с кодом (402) или список
   * ошибок проверки (422); тела нет или оно не JSON — undefined. code — строка
   * detail или detail.code, иначе null. retryAfter — секунды из Retry-After.
   * 409 здесь же: страница по нему показывает идущий прогон.
   */
  | { kind: 'refused'; status: number; code: string | null; detail: unknown; retryAfter: number | null }
  /**
   * Ответа нет или он не годится. network — обрыв сети и всё, что бросила сборка
   * запроса; timeout — вышел срок (только с timeoutMs); body — тело не JSON или
   * в 2xx нет job_id. Сервер мог принять задание: попытка в sessionStorage осталась.
   */
  | { kind: 'lost'; reason: 'network' | 'timeout' | 'body'; status: number }

/** Почему не получилось: сервер ответил не-OK, оборвалась сеть, тело не разобралось или вышел срок. */
export interface Failure {
  kind: 'failed'
  reason: 'status' | 'network' | 'body' | 'timeout'
  /** Статус ответа, если он был, иначе 0. */
  status: number
}

/** Что пришло на запрос состояния задания. */
export type StateReply =
  | { kind: 'snapshot'; data: JobStatus }
  /** 404: сервер этого задания не помнит (перезапуск, чужое, неизвестное). */
  | { kind: 'gone' }
  /** 401: сессия кончилась. */
  | { kind: 'signin' }
  | Failure

/** Что пришло на запрос активного задания. */
export type ActiveReply =
  /** У человека есть идущее задание (прогон или дорезка). */
  | { kind: 'job'; job: ActiveJob }
  /** Идущего нет (в том числе гость: сервер отвечает `{job: null}`). */
  | { kind: 'none' }
  | Failure

/** Что пришло на отмену. */
export type CancelReply =
  | { kind: 'accepted' }
  /** 404: такого задания у человека нет — отменять нечего. M считает это принятой отменой. */
  | { kind: 'gone' }
  | { kind: 'signin' }
  /** Другой статус или (при strict) 2xx без `ok: true`: например `{ok: false}` у уже законченного. */
  | { kind: 'refused'; status: number }
  /** Обрыв сети или срок: в консоль уходит «Cancel request failed». */
  | { kind: 'lost' }

/**
 * fetch; если задан срок, то один AbortController на запрос и на чтение тела
 * (read), таймер снимается в finally. Без срока fetch зовётся как есть — один
 * аргумент или два, как у вызвавшего.
 */
async function exchange<T>(
  timeoutMs: number | undefined,
  url: string,
  init: RequestInit | undefined,
  read: (res: Response) => Promise<T>,
): Promise<T> {
  if (timeoutMs === undefined) return read(await (init ? fetch(url, init) : fetch(url)))
  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(), timeoutMs)
  try {
    const result = await read(await fetch(url, { ...init, signal: controller.signal }))
    // Срок вышел, пока читалось тело: читатели глотают сбой чтения, поэтому срок проверяется здесь.
    if (controller.signal.aborted) throw controller.signal.reason
    return result
  } catch (e) {
    // Сбой после срока — это срок, как бы он ни выглядел у fetch и у чтения тела.
    throw controller.signal.aborted ? controller.signal.reason : e
  } finally {
    clearTimeout(timer)
  }
}

/** Имя ошибки: AbortError — вышел наш срок. */
const nameOf = (e: unknown): unknown => (e as { name?: unknown } | null | undefined)?.name

const failReason = (e: unknown): Failure['reason'] => (nameOf(e) === 'AbortError' ? 'timeout' : 'network')

/** Владелец попытки по GET /api/auth/me. Любой сбой — null (попытка ляжет под `anon`). */
async function identity(): Promise<string | null> {
  try {
    const response = await fetch('/api/auth/me', { credentials: 'same-origin' })
    if (!response.ok) return null
    const data = (await response.json()) as { id?: unknown; email?: unknown }
    return String(data.id || data.email || 'user')
  } catch {
    return null
  }
}

/** Ответ с телом, прочитанным внутри срока: json() отдаёт уже прочитанное, а не читает снова. */
async function cacheJson(response: Response): Promise<JobReply> {
  const data: unknown = await response.json()
  return { ok: response.ok, status: response.status, headers: response.headers, json: async () => data }
}

/**
 * POST с Idempotency-Key и памятью о попытке (P02). Тот же адрес и тело — тот же
 * ключ, пока попытка не снята; снимается при 2xx и при 4xx кроме 429, остаётся при
 * 429, 5xx, обрыве и сроке. Возвращает ответ как есть; обрыв и срок — исключение.
 * startJob — то же, но с переводом ответа в результат; этот вход оставлен под
 * именем из jobRequests.js (его читает тест production).
 */
export async function submitJob(url: string, payload: unknown, options: SubmitOptions = {}): Promise<JobReply> {
  const actor = options.actor !== undefined ? options.actor : await identity()
  const body = JSON.stringify(payload)
  const attempt = takeJobAttempt(actor, url, body)
  const headers = {
    'Content-Type': 'application/json',
    'Idempotency-Key': attempt.key,
    ...(options.headers || {}),
  }
  const read: (res: Response) => Promise<JobReply> =
    options.timeoutMs === undefined ? async (res) => res : cacheJson
  const reply = await exchange(
    options.timeoutMs,
    attempt.url,
    { method: 'POST', credentials: 'same-origin', headers, body: attempt.body },
    read,
  )
  if (reply.ok || (reply.status >= 400 && reply.status < 500 && reply.status !== 429)) clearJobAttempt(actor)
  return reply
}

/** Секунды из Retry-After; заголовка нет или это дата — null. */
function retryAfterOf(headers: Headers): number | null {
  const raw = headers.get('Retry-After')
  return raw !== null && /^\s*\d+\s*$/.test(raw) ? Number(raw) : null
}

/** Код отказа: detail-строка или detail.code. */
function codeOf(detail: unknown): string | null {
  if (typeof detail === 'string') return detail
  const code = (detail as { code?: unknown } | null | undefined)?.code
  return typeof code === 'string' ? code : null
}

const lostReason = (e: unknown): 'network' | 'timeout' | 'body' => {
  const name = nameOf(e)
  return name === 'AbortError' ? 'timeout' : name === 'SyntaxError' ? 'body' : 'network'
}

/** Запустить прогон: POST /api/jobs с телом формы. */
export async function startJob(body: JobRequestBody, options: SubmitOptions = {}): Promise<StartReply> {
  let reply: JobReply
  try {
    reply = await submitJob('/api/jobs', body, options)
  } catch (e) {
    return { kind: 'lost', reason: lostReason(e), status: 0 }
  }
  // Тело читается при любом статусе, как и раньше. Нечитаемое и JSON null — пустой ответ.
  let data: { job_id?: unknown; detail?: unknown } | null
  try {
    data = (await reply.json()) as { job_id?: unknown; detail?: unknown } | null
  } catch {
    data = null
  }
  const answer = data == null ? {} : data
  if (reply.ok) {
    return answer.job_id
      ? { kind: 'accepted', jobId: answer.job_id as string }
      : { kind: 'lost', reason: 'body', status: reply.status }
  }
  if (reply.status === 401) return { kind: 'signin' }
  return {
    kind: 'refused',
    status: reply.status,
    code: codeOf(answer.detail),
    detail: answer.detail,
    retryAfter: retryAfterOf(reply.headers),
  }
}

/**
 * Состояние задания: GET /api/jobs/{id}, с ?log_from= если журнал читается с
 * позиции (logFrom), иначе без неё. Не-OK, обрыв и тело не JSON (или JSON null)
 * — одно и то же «не получилось», как их и читал опрос.
 */
export async function fetchJob(jobId: string, logFrom?: number | null, options: RequestOptions = {}): Promise<StateReply> {
  let status = 0
  try {
    const url = `/api/jobs/${encodeURIComponent(jobId)}` + (logFrom == null ? '' : `?log_from=${logFrom}`)
    return await exchange(options.timeoutMs, url, undefined, async (res): Promise<StateReply> => {
      status = res.status
      if (res.status === 404) return { kind: 'gone' }
      if (res.status === 401) return { kind: 'signin' }
      if (!res.ok) return { kind: 'failed', reason: 'status', status }
      const data = await readJson(res)
      return data === null ? { kind: 'failed', reason: 'body', status } : { kind: 'snapshot', data: data as JobStatus }
    })
  } catch (e) {
    return { kind: 'failed', reason: failReason(e), status }
  }
}

/**
 * Активное задание человека: GET /api/jobs/active. У гостя и когда идущего нет —
 * none. Любой сбой — failed: старая форма читает его как «нет», точка в шапке
 * различает не-OK (значит, «нет») и обрыв с нечитаемым телом (оставить как было).
 */
export async function fetchActiveJob(options: RequestOptions = {}): Promise<ActiveReply> {
  let status = 0
  try {
    return await exchange(options.timeoutMs, '/api/jobs/active', undefined, async (res): Promise<ActiveReply> => {
      status = res.status
      if (!res.ok) return { kind: 'failed', reason: 'status', status }
      let data: unknown
      try {
        data = await res.json()
      } catch {
        return { kind: 'failed', reason: 'body', status }
      }
      const job = data && (data as { job?: unknown }).job
      return job ? { kind: 'job', job: job as ActiveJob } : { kind: 'none' }
    })
  } catch (e) {
    return { kind: 'failed', reason: failReason(e), status }
  }
}

/**
 * Отменить задание: POST /api/jobs/{id}/cancel без тела. 2xx — принято; прогон
 * при этом ещё идёт, исход покажет опрос (кроме `{ok: false}` у уже законченного:
 * при strict это отказ).
 */
export async function cancelJob(jobId: string, options: CancelOptions = {}): Promise<CancelReply> {
  try {
    return await exchange(
      options.timeoutMs,
      `/api/jobs/${encodeURIComponent(jobId)}/cancel`,
      { method: 'POST' },
      async (res): Promise<CancelReply> => {
        if (res.status === 404) return { kind: 'gone' }
        if (res.status === 401) return { kind: 'signin' }
        if (!res.ok) return { kind: 'refused', status: res.status }
        if (options.strict) {
          const answer = (await readJson(res)) as { ok?: unknown } | null
          if (!answer || answer.ok !== true) return { kind: 'refused', status: res.status }
        }
        return { kind: 'accepted' }
      },
    )
  } catch (e) {
    console.error('Cancel request failed', e)
    return { kind: 'lost' }
  }
}
