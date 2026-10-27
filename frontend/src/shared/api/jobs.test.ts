// @vitest-environment node
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { addressOf, fixture, fixturesOf, hang, respond, serve, stall, type Call, type Fixture } from '../../test/fakeApi'
import { LAUNCH_TIMEOUT_MS, cancelJob, fetchActiveJob, fetchJob, startJob, submitJob } from './jobs'
import type { JobRequestBody } from './jobTypes'

// Запросы к заданиям: запуск, состояние, активное задание, отмена. fetch подменён
// (test/fakeApi.ts) и отдаёт ответы из эталонов frontend/test/fixtures/api/m/jobs/
// (снято с M 2026-10-20): каждый сценарий проходит через модуль. Сверяется и то, что
// ушло на сервер (адрес, метод, заголовки, тело), и то, во что модуль перевёл ответ.
// Что страница делает с результатом — экран прогона, опрос, окно входа, — проверяет
// стенд compare:legacy (срез 6) и, в части дорезки, legacy.clips.test.ts.

const START = 'POST /api/jobs'
const STATE = 'GET /api/jobs/{job_id}'
const CANCEL = 'POST /api/jobs/{job_id}/cancel'
const ACTIVE = 'GET /api/jobs/active'
const ME = '/api/auth/me'
const JOB = 'job-1'
const KEY = 'peakclip:job-attempt:u-1'
const BODY = fixture(START, 'ok').request.body as JobRequestBody

const named = (route: string): [string, Fixture][] => fixturesOf(route).map((f) => [f.meta.scenario, f])
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status })
const at = (calls: Call[], index: number): Call => {
  const found = calls[index]
  if (!found) throw new Error(`Нет вызова ${index}: ушло ${calls.length}`)
  return found
}
const keyOf = (c: Call) => {
  const headers = c.init?.headers as Record<string, string> | undefined
  return headers?.['Idempotency-Key']
}

/** Ответ, у которого видно, сколько раз прочитали тело. */
class Counting extends Response {
  reads = 0
  override json(): Promise<unknown> {
    this.reads++
    return super.json()
  }
}

function memoryStorage() {
  const data = new Map<string, string>()
  return {
    data,
    getItem: (k: string) => data.get(k) ?? null,
    setItem: (k: string, v: string) => void data.set(k, v),
    removeItem: (k: string) => void data.delete(k),
  }
}
let storage: ReturnType<typeof memoryStorage>

beforeEach(() => {
  storage = memoryStorage()
  vi.stubGlobal('sessionStorage', storage)
})
afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

it('эталоны на месте: запуск 27, состояние 9, отмена 6, активное 5', () => {
  expect(fixturesOf(START).length).toBe(27)
  expect(fixturesOf(STATE).length).toBe(9)
  expect(fixturesOf(CANCEL).length).toBe(6)
  expect(fixturesOf(ACTIVE).length).toBe(5)
})

// --- Запуск ------------------------------------------------------------------

const START_OUTCOME: Record<string, 'accepted' | 'signin' | 'refused'> = {
  ok: 'accepted',
  ok_dev_unlimited: 'accepted',
  clip_ok: 'accepted',
  kick_highlights_ok: 'accepted',
  youtube_sequential_ok: 'accepted',
  idempotent_repeat: 'accepted',
  idempotent_other_body: 'accepted',
  unauthorized: 'signin',
  idempotency_key_ignored: 'refused',
  already_running: 'refused',
  email_not_verified: 'refused',
  staged_model_dev_only: 'refused',
  plan_clips: 'refused',
  plan_resolution: 'refused',
  quota_exhausted: 'refused',
  invalid_body: 'refused',
  rate_limited: 'refused',
  bad_url: 'refused',
  candidate_count_below_top: 'refused',
  kick_needs_highlights: 'refused',
  clip_mode_twitch_only: 'refused',
  local_ml_scope: 'refused',
  local_ml_pool: 'refused',
  tools_missing: 'refused',
  queue_not_configured: 'refused',
  queue_unavailable: 'refused',
  queue_full: 'refused',
}

it('запуск: для каждого сценария эталонов решено, во что он переводится', () => {
  expect(Object.keys(START_OUTCOME).sort()).toEqual(fixturesOf(START).map((f) => f.meta.scenario).sort())
})

it.each(named(START))('запуск: %s', async (scenario, f) => {
  const calls = serve((c) => (c.url === ME ? json({ id: 'u-1' }) : respond(f)))
  const dev = f.request.headers['x-peakclip-dev']
  const reply = await startJob(f.request.body as JobRequestBody, dev ? { headers: { 'X-Peakclip-Dev': dev } } : {})
  // Как у M: сначала владелец попытки (GET /api/auth/me), потом сам запрос.
  expect(calls.map((c) => c.url)).toEqual([ME, '/api/jobs'])
  expect(at(calls, 0).init).toEqual({ credentials: 'same-origin' })
  const post = at(calls, 1)
  expect(post.init).toMatchObject({ method: 'POST', credentials: 'same-origin' })
  expect(post.init?.body, 'тело запроса — тело эталона').toBe(JSON.stringify(f.request.body))
  expect(post.init?.headers).toEqual({
    'Content-Type': 'application/json',
    'Idempotency-Key': expect.any(String),
    ...(dev ? { 'X-Peakclip-Dev': dev } : {}),
  })
  expect(reply.kind).toBe(START_OUTCOME[scenario])
  const answer = f.response.body as { job_id?: string; detail?: unknown }
  if (reply.kind === 'accepted') expect(reply.jobId).toBe(answer.job_id)
  if (reply.kind === 'refused') {
    const detail = answer.detail
    expect(reply.status).toBe(f.response.status)
    expect(reply.detail).toEqual(detail)
    expect(reply.code).toBe(typeof detail === 'string' ? detail : ((detail as { code?: string })?.code ?? null))
    const after = f.response.headers['retry-after']
    expect(reply.retryAfter, 'Retry-After — секунды из заголовка').toBe(after === undefined ? null : Number(after))
  }
})

it('запуск: отказы с кодом и числами (402) и список ошибок проверки (422)', async () => {
  for (const [scenario, code] of [['plan_clips', 'plan_clips'], ['plan_resolution', 'plan_resolution'], ['quota_exhausted', 'quota_exhausted']] as const) {
    serve((c) => (c.url === ME ? json({ id: 'u-1' }) : respond(fixture(START, scenario))))
    const reply = await startJob(BODY)
    expect(reply).toMatchObject({ kind: 'refused', status: 402, code })
  }
  serve((c) => (c.url === ME ? json({ id: 'u-1' }) : respond(fixture(START, 'invalid_body'))))
  expect(await startJob(BODY)).toMatchObject({ kind: 'refused', status: 422, code: null })
  serve((c) => (c.url === ME ? json({ id: 'u-1' }) : respond(fixture(START, 'queue_full'))))
  expect(await startJob(BODY)).toMatchObject({ kind: 'refused', status: 503, retryAfter: 30 })
})

it('запуск: обрыв сети — ответ потерян, попытка осталась', async () => {
  serve((c) => {
    if (c.url === ME) return json({ id: 'u-1' })
    throw new TypeError('Failed to fetch')
  })
  expect(await startJob(BODY)).toEqual({ kind: 'lost', reason: 'network', status: 0 })
  expect(storage.data.has(KEY)).toBe(true)
})

it('запуск: тело, которое не собирается в JSON, — тот же «обрыв», запроса нет', async () => {
  const calls = serve(() => json({ id: 'u-1' }))
  const loop: Record<string, unknown> = {}
  loop.self = loop
  expect(await startJob(loop as unknown as JobRequestBody)).toEqual({ kind: 'lost', reason: 'network', status: 0 })
  expect(calls.map((c) => c.url), 'ушёл только запрос владельца').toEqual([ME])
})

it('запуск: 2xx без номера прогона и 2xx не в JSON — «ответ не годится», а не падение', async () => {
  for (const reply of [json({}), json(null), new Response('<html>ok</html>', { status: 200 }), json({ job_id: '' }), json([])]) {
    serve((c) => (c.url === ME ? json({ id: 'u-1' }) : reply.clone()))
    expect(await startJob(BODY)).toEqual({ kind: 'lost', reason: 'body', status: 200 })
  }
})

it('запуск: отказ с телом не в JSON (502 от прокси) — отказ без причины', async () => {
  serve((c) => (c.url === ME ? json({ id: 'u-1' }) : new Response('<html>Bad Gateway</html>', { status: 502 })))
  expect(await startJob(BODY)).toEqual({ kind: 'refused', status: 502, code: null, detail: undefined, retryAfter: null })
})

it('запуск: Retry-After читается числом; дата и мусор — null', async () => {
  const withHeader = (value: string) =>
    serve((c) => (c.url === ME ? json({ id: 'u-1' }) : new Response('{"detail":"x"}', { status: 429, headers: { 'Retry-After': value } })))
  for (const [value, expected] of [['12', 12], [' 7 ', 7], ['Wed, 21 Oct 2026 07:28:00 GMT', null], ['-3', null], ['1.5', null], ['', null]] as const) {
    withHeader(value)
    expect(await startJob(BODY), value).toMatchObject({ kind: 'refused', retryAfter: expected })
  }
})

it('запуск: на 401 тело всё равно читается, как и раньше, но результат — только «вход»', async () => {
  const res = new Counting('{"detail":"Нужно войти"}', { status: 401 })
  serve((c) => (c.url === ME ? json({ id: 'u-1' }) : res))
  expect(await startJob(BODY)).toEqual({ kind: 'signin' })
  expect(res.reads).toBe(1)
})

const CLEARS: [number, boolean][] = [
  [202, true], [400, true], [401, true], [402, true], [403, true], [409, true], [422, true],
  [429, false], [500, false], [502, false], [503, false],
]

it.each(CLEARS)('попытка запуска после ответа %i: снята — %s', async (status, cleared) => {
  serve((c) => (c.url === ME ? json({ id: 'u-1' }) : json(status === 202 ? { job_id: 'j1' } : { detail: 'x' }, status)))
  await startJob(BODY)
  expect(storage.data.has(KEY)).toBe(!cleared)
})

it('P02: тот же адрес и тело — тот же ключ, другое тело — новый', async () => {
  const calls = serve((c) => (c.url === ME ? json({ id: 'u-1' }) : json({ detail: 'x' }, 503)))
  await startJob(BODY)
  await startJob(BODY)
  await startJob({ ...BODY, top: BODY.top + 1 })
  const keys = calls.filter((c) => c.url === '/api/jobs').map(keyOf)
  expect(keys[1]).toBe(keys[0])
  expect(keys[2]).not.toBe(keys[0])
  expect(storage.data.size, 'одна запись на владельца').toBe(1)
})

it('владелец не определился (/api/auth/me не ответил) — попытка лежит под anon', async () => {
  serve((c) => (c.url === ME ? json({ detail: 'x' }, 500) : json({ detail: 'x' }, 503)))
  await startJob(BODY)
  expect([...storage.data.keys()]).toEqual(['peakclip:job-attempt:anon'])
})

// --- Запуск в режиме P: срок, владелец заранее -----------------------------------

it('P: владелец передан — отдельного /api/auth/me нет, ответ приходит прочитанным', async () => {
  const calls = serve(() => json({ job_id: 'j1' }, 202))
  const reply = await submitJob('/api/jobs', BODY, { actor: 'acct', timeoutMs: LAUNCH_TIMEOUT_MS })
  expect(calls.map((c) => c.url)).toEqual(['/api/jobs'])
  expect(at(calls, 0).init?.signal, 'срок — через AbortSignal').toBeInstanceOf(AbortSignal)
  expect(reply.status).toBe(202)
  expect(await reply.json()).toEqual({ job_id: 'j1' })
  expect(await reply.json(), 'читается повторно: тело уже прочитано').toEqual({ job_id: 'j1' })
  expect(storage.data.has('peakclip:job-attempt:acct')).toBe(false)
})

it('P02: заголовки пришли, тело зависло — через срок «потерян», ключ остаётся для повтора', async () => {
  vi.useFakeTimers()
  const calls = serve(() => hang(202))
  const pending = startJob(BODY, { actor: 'acct', timeoutMs: LAUNCH_TIMEOUT_MS })
  let settled = false
  void pending.then(() => {
    settled = true
  })
  await vi.advanceTimersByTimeAsync(LAUNCH_TIMEOUT_MS - 1)
  expect(settled, 'до срока ответа нет').toBe(false)
  await vi.advanceTimersByTimeAsync(1)
  expect(await pending).toEqual({ kind: 'lost', reason: 'timeout', status: 0 })
  expect(storage.data.has('peakclip:job-attempt:acct')).toBe(true)
  // Повтор с теми же настройками — тот же ключ.
  const retry = serve(() => json({ job_id: 'j1' }, 202))
  expect(await startJob(BODY, { actor: 'acct', timeoutMs: LAUNCH_TIMEOUT_MS })).toEqual({ kind: 'accepted', jobId: 'j1' })
  expect(keyOf(at(retry, 0))).toBe(keyOf(at(calls, 0)))
  expect(storage.data.has('peakclip:job-attempt:acct'), 'принят — попытка снята').toBe(false)
})

it('P02: запрос, который не отвечает вовсе, тоже кончается сроком', async () => {
  vi.useFakeTimers()
  serve(() => stall())
  const pending = startJob(BODY, { actor: 'acct', timeoutMs: 5000 })
  await vi.advanceTimersByTimeAsync(5000)
  expect(await pending).toEqual({ kind: 'lost', reason: 'timeout', status: 0 })
})

it('P: тело 2xx не в JSON — ответ потерян, ключ остаётся (сервер мог принять)', async () => {
  serve(() => new Response('<html>ok</html>', { status: 202 }))
  expect(await startJob(BODY, { actor: 'acct', timeoutMs: LAUNCH_TIMEOUT_MS })).toEqual({
    kind: 'lost',
    reason: 'body',
    status: 0,
  })
  expect(storage.data.has('peakclip:job-attempt:acct')).toBe(true)
})

it('P: срок снимается, когда ответ пришёл вовремя', async () => {
  vi.useFakeTimers()
  serve(() => json({ job_id: 'j1' }, 202))
  const reply = await startJob(BODY, { actor: null, timeoutMs: LAUNCH_TIMEOUT_MS })
  expect(reply).toEqual({ kind: 'accepted', jobId: 'j1' })
  expect(vi.getTimerCount(), 'таймер срока снят').toBe(0)
})

// --- Срок запуска от его начала: /api/auth/me, POST и чтение тела под одним сроком ----

/** Следит, кончился ли промис: до срока запуск кончаться не должен. */
function watch(promise: Promise<unknown>) {
  const state = { done: false }
  void promise.then(() => {
    state.done = true
  })
  return state
}

type Hanging = ReturnType<typeof stall> | ReturnType<typeof hang>
const ME_HANGS: [string, () => Hanging][] = [
  ['заголовки не пришли', () => stall()],
  ['заголовки пришли, тело зависло', () => hang(200)],
]

it.each(ME_HANGS)('срок запуска: /api/auth/me зависает (%s) — срок кончает запуск, POST не уходит, попытки нет', async (_label, hangs) => {
  vi.useFakeTimers()
  const calls = serve(() => hangs())
  const pending = startJob(BODY, { timeoutMs: 5000 })
  const state = watch(pending)
  await vi.advanceTimersByTimeAsync(4999)
  expect(state.done, 'до срока запуск не кончается').toBe(false)
  await vi.advanceTimersByTimeAsync(1)
  expect(await pending).toEqual({ kind: 'lost', reason: 'timeout', status: 0 })
  expect(calls.map((c) => c.url), 'POST не уходил').toEqual([ME])
  expect(at(calls, 0).init?.signal?.aborted, 'запрос /api/auth/me отменён').toBe(true)
  expect(storage.data.size, 'POST не уходил — попытки нет').toBe(0)
  expect(vi.getTimerCount(), 'таймер срока снят').toBe(0)
})

it('срок запуска идёт от его начала: /api/auth/me занял часть срока, зависший POST кончается вместе со всем запуском', async () => {
  vi.useFakeTimers()
  const calls = serve((c) =>
    c.url === ME ? new Promise<Response>((resolve) => setTimeout(() => resolve(json({ id: 'u-1' })), 3000)) : stall(),
  )
  const pending = startJob(BODY, { timeoutMs: 5000 })
  const state = watch(pending)
  await vi.advanceTimersByTimeAsync(3000)
  expect(calls.map((c) => c.url), '/api/auth/me ответил на 3-й секунде, POST ушёл').toEqual([ME, '/api/jobs'])
  await vi.advanceTimersByTimeAsync(1999)
  expect(state.done, 'на 4999-й мс от начала запуска ещё нет').toBe(false)
  await vi.advanceTimersByTimeAsync(1)
  expect(await pending, 'срок вышел на 5000-й мс от начала, а не через 5000 мс после /api/auth/me').toEqual({
    kind: 'lost',
    reason: 'timeout',
    status: 0,
  })
  const me = at(calls, 0).init?.signal
  const launch = at(calls, 1).init?.signal
  expect(launch, 'один срок на оба запроса').toBe(me)
  expect(launch?.aborted, 'по истечении отменён и он').toBe(true)
  expect(storage.data.has(KEY), 'POST уходил — ключ остался для повтора').toBe(true)
  expect(vi.getTimerCount(), 'таймер срока снят').toBe(0)
})

it('срок запуска: заголовки POST пришли, тело зависло — через срок «потерян», ключ остаётся для повтора', async () => {
  vi.useFakeTimers()
  const calls = serve((c) => (c.url === ME ? json({ id: 'u-1' }) : hang(202)))
  const pending = startJob(BODY, { timeoutMs: 5000 })
  const state = watch(pending)
  await vi.advanceTimersByTimeAsync(4999)
  expect(state.done, 'до срока ответа нет').toBe(false)
  await vi.advanceTimersByTimeAsync(1)
  expect(await pending).toEqual({ kind: 'lost', reason: 'timeout', status: 0 })
  expect(at(calls, 1).init?.signal?.aborted, 'чтение тела отменено сроком').toBe(true)
  expect(storage.data.has(KEY)).toBe(true)
  const retry = serve((c) => (c.url === ME ? json({ id: 'u-1' }) : json({ job_id: 'j1' }, 202)))
  expect(await startJob(BODY, { timeoutMs: 5000 })).toEqual({ kind: 'accepted', jobId: 'j1' })
  expect(keyOf(at(retry, 1)), 'повтор — с тем же ключом').toBe(keyOf(at(calls, 1)))
  expect(storage.data.has(KEY), 'принят — попытка снята').toBe(false)
})

it('срок запуска вышел в тот миг, когда /api/auth/me ответил: POST не уходит, попытка не берётся', async () => {
  vi.useFakeTimers()
  const calls = serve(() => new Promise<Response>((resolve) => setTimeout(() => resolve(json({ id: 'u-1' })), 5000)))
  const pending = startJob(BODY, { timeoutMs: 5000 })
  await vi.advanceTimersByTimeAsync(5000)
  expect(await pending).toEqual({ kind: 'lost', reason: 'timeout', status: 0 })
  expect(calls.map((c) => c.url)).toEqual([ME])
  expect(storage.data.size).toBe(0)
})

// --- Попытка живёт до ответа с номером прогона или окончательного отказа ----------

const NO_JOB_ID: [string, () => Response][] = [
  ['202 {}', () => json({}, 202)],
  ['202 null', () => json(null, 202)],
  ['200 []', () => json([])],
  ['202 с пустым job_id', () => json({ job_id: '' }, 202)],
  ['204 без тела', () => new Response(null, { status: 204 })],
  ['200 не JSON', () => new Response('<html>ok</html>', { status: 200 })],
]

it.each(NO_JOB_ID)('2xx без номера прогона (%s): «ответ потерян», ключ жив — повтор идёт с тем же Idempotency-Key', async (_label, answer) => {
  const calls = serve((c) => (c.url === ME ? json({ id: 'u-1' }) : answer()))
  expect(await startJob(BODY)).toMatchObject({ kind: 'lost', reason: 'body' })
  expect(storage.data.has(KEY), 'попытка не снята: сервер мог принять задание').toBe(true)
  const retry = serve((c) => (c.url === ME ? json({ id: 'u-1' }) : json({ job_id: 'j1' }, 202)))
  expect(await startJob(BODY)).toEqual({ kind: 'accepted', jobId: 'j1' })
  expect(keyOf(at(retry, 1)), 'тот же ключ — сервер вернёт то же задание, а не заведёт второе').toBe(keyOf(at(calls, 1)))
  expect(storage.data.has(KEY), 'ответ с job_id снял попытку').toBe(false)
})

it('попытка живёт до ответа с номером прогона или окончательного отказа: 202 {}, 503 и 429 её оставляют, 409 снимает', async () => {
  const answers: (() => Response)[] = [
    () => json({}, 202),
    () => json({ detail: 'queue_full' }, 503),
    () => json({ detail: 'rate_limited' }, 429),
    () => json({ detail: 'already_running' }, 409),
  ]
  let next = 0
  const calls = serve((c) => (c.url === ME ? json({ id: 'u-1' }) : (answers[next++] as () => Response)()))
  const alive: boolean[] = []
  for (let i = 0; i < answers.length; i++) {
    await startJob(BODY)
    alive.push(storage.data.has(KEY))
  }
  expect(alive).toEqual([true, true, true, false])
  const keys = calls.filter((c) => c.url === '/api/jobs').map(keyOf)
  expect(new Set(keys).size, 'все четыре запуска шли с одним ключом').toBe(1)
})

it('P: 202 {} при сроке — тоже «ответ потерян» (статус 202), ключ доживает до ответа с номером прогона', async () => {
  const calls = serve(() => json({}, 202))
  expect(await startJob(BODY, { actor: 'acct', timeoutMs: LAUNCH_TIMEOUT_MS })).toEqual({ kind: 'lost', reason: 'body', status: 202 })
  expect(storage.data.has('peakclip:job-attempt:acct')).toBe(true)
  const retry = serve(() => json({ job_id: 'j1' }, 202))
  expect(await startJob(BODY, { actor: 'acct', timeoutMs: LAUNCH_TIMEOUT_MS })).toEqual({ kind: 'accepted', jobId: 'j1' })
  expect(keyOf(at(retry, 0))).toBe(keyOf(at(calls, 0)))
  expect(storage.data.has('peakclip:job-attempt:acct')).toBe(false)
})

it('submitJob (вход для теста production) тела не читает: 2xx снимает попытку, номер прогона проверяет startJob', async () => {
  serve(() => json({}, 202))
  const reply = await submitJob('/api/jobs', BODY, { actor: 'acct' })
  expect(reply.status).toBe(202)
  expect(storage.data.has('peakclip:job-attempt:acct')).toBe(false)
})

// --- Состояние задания -------------------------------------------------------

const STATE_OUTCOME: Record<string, 'snapshot' | 'signin' | 'gone'> = {
  queued: 'snapshot',
  running_scanning: 'snapshot',
  running: 'snapshot',
  done: 'snapshot',
  done_extending: 'snapshot',
  error: 'snapshot',
  cancelled: 'snapshot',
  unauthorized: 'signin',
  not_found: 'gone',
}

it('состояние: для каждого сценария эталонов решено, во что он переводится', () => {
  expect(Object.keys(STATE_OUTCOME).sort()).toEqual(fixturesOf(STATE).map((f) => f.meta.scenario).sort())
})

it.each(named(STATE))('состояние: %s', async (scenario, f) => {
  const calls = serve(() => respond(f))
  const logFrom = f.request.query.log_from
  const reply = await fetchJob(JOB, logFrom === undefined ? undefined : Number(logFrom))
  expect(calls.length).toBe(1)
  expect(at(calls, 0).url).toBe(addressOf(f, JOB))
  expect(at(calls, 0).init, 'GET без заголовков и опций').toBeUndefined()
  expect(reply.kind).toBe(STATE_OUTCOME[scenario])
  if (reply.kind === 'snapshot') {
    expect(reply.data).toEqual(f.response.body)
    expect(reply.data.status).toBe(scenario.replace(/_.*$/, ''))
  }
})

it('состояние: журнал с позиции — ?log_from=, без позиции — без query, id кодируется', async () => {
  const calls = serve(() => json({ status: 'queued' }))
  await fetchJob(JOB, 0)
  await fetchJob(JOB, 17)
  await fetchJob(JOB)
  await fetchJob(JOB, null)
  await fetchJob('a b/c?#', 3)
  expect(calls.map((c) => c.url)).toEqual([
    '/api/jobs/job-1?log_from=0',
    '/api/jobs/job-1?log_from=17',
    '/api/jobs/job-1',
    '/api/jobs/job-1',
    '/api/jobs/a%20b%2Fc%3F%23?log_from=3',
  ])
})

it('состояние: не-OK, обрыв сети, тело не JSON и JSON null — «не получилось»', async () => {
  serve(() => json({ detail: 'x' }, 500))
  expect(await fetchJob(JOB, 0)).toEqual({ kind: 'failed', reason: 'status', status: 500 })
  serve(() => {
    throw new TypeError('Failed to fetch')
  })
  expect(await fetchJob(JOB, 0)).toEqual({ kind: 'failed', reason: 'network', status: 0 })
  serve(() => new Response('<html>Bad Gateway</html>', { status: 200 }))
  expect(await fetchJob(JOB, 0)).toEqual({ kind: 'failed', reason: 'body', status: 200 })
  serve(() => new Response('null', { status: 200 }))
  expect(await fetchJob(JOB, 0)).toEqual({ kind: 'failed', reason: 'body', status: 200 })
  serve(() => Promise.reject('boom'))
  expect(await fetchJob(JOB, 0)).toMatchObject({ kind: 'failed', reason: 'network' })
  expect(await fetchJob('\ud800', 0), 'id, который не кодируется, запроса не делает').toMatchObject({ kind: 'failed', reason: 'network' })
})

it('состояние: на 401 и 404 тело не читается', async () => {
  for (const status of [401, 404]) {
    const res = new Counting('{"detail":"x"}', { status })
    serve(() => res)
    await fetchJob(JOB, 0)
    expect(res.reads, String(status)).toBe(0)
  }
})

it('W01: publishing — обычный снимок, тип зарезервирован, логики нет', async () => {
  serve(() => json({ status: 'publishing', progress: {}, log_lines: [], log_total: 0 }))
  const reply = await fetchJob(JOB, 0)
  expect(reply.kind).toBe('snapshot')
  if (reply.kind === 'snapshot') expect(reply.data.status).toBe('publishing')
})

it('P: срок на состояние — зависшее тело и молчащий сервер дают «срок», а не вечное ожидание', async () => {
  vi.useFakeTimers()
  serve(() => hang(200))
  const slowBody = fetchJob(JOB, 0, { timeoutMs: 8000 })
  await vi.advanceTimersByTimeAsync(8000)
  expect(await slowBody).toMatchObject({ kind: 'failed', reason: 'timeout' })
  serve(() => stall())
  const silent = fetchJob(JOB, 0, { timeoutMs: 8000 })
  await vi.advanceTimersByTimeAsync(8000)
  expect(await silent).toEqual({ kind: 'failed', reason: 'timeout', status: 0 })
})

// --- Активное задание --------------------------------------------------------

const ACTIVE_OUTCOME: Record<string, 'job' | 'none'> = {
  running: 'job',
  queued: 'job',
  extend: 'job',
  none: 'none',
  guest: 'none',
}

it('активное: для каждого сценария эталонов решено, во что он переводится', () => {
  expect(Object.keys(ACTIVE_OUTCOME).sort()).toEqual(fixturesOf(ACTIVE).map((f) => f.meta.scenario).sort())
})

it.each(named(ACTIVE))('активное: %s', async (scenario, f) => {
  const calls = serve(() => respond(f))
  const reply = await fetchActiveJob()
  expect(calls.length).toBe(1)
  expect(at(calls, 0).url).toBe('/api/jobs/active')
  expect(at(calls, 0).init).toBeUndefined()
  expect(reply.kind).toBe(ACTIVE_OUTCOME[scenario])
  if (reply.kind === 'job') {
    const job = (f.response.body as { job: { kind: string } }).job
    expect(reply.job).toEqual(job)
    expect(reply.job.kind, 'дорезка приходит той же формой').toBe(scenario === 'extend' ? 'extend' : 'run')
  }
})

it('активное: не-OK, обрыв и тело не JSON — сбой с причиной; пустое «job» — «нет»', async () => {
  serve(() => json({ detail: 'x' }, 500))
  expect(await fetchActiveJob()).toEqual({ kind: 'failed', reason: 'status', status: 500 })
  serve(() => {
    throw new TypeError('Failed to fetch')
  })
  expect(await fetchActiveJob()).toEqual({ kind: 'failed', reason: 'network', status: 0 })
  serve(() => new Response('<html>Bad Gateway</html>', { status: 200 }))
  expect(await fetchActiveJob()).toEqual({ kind: 'failed', reason: 'body', status: 200 })
  for (const text of ['null', '0', '"x"', '[]', '{}', '{"job":null}', '{"job":0}', '{"job":""}']) {
    serve(() => new Response(text, { status: 200 }))
    expect(await fetchActiveJob(), text).toEqual({ kind: 'none' })
  }
})

it('активное: срок — молчащий сервер даёт сбой по сроку', async () => {
  vi.useFakeTimers()
  serve(() => stall())
  const pending = fetchActiveJob({ timeoutMs: 8000 })
  await vi.advanceTimersByTimeAsync(8000)
  expect(await pending).toEqual({ kind: 'failed', reason: 'timeout', status: 0 })
})

// --- Отмена ------------------------------------------------------------------

const CANCEL_OUTCOME: Record<string, 'accepted' | 'gone' | 'signin'> = {
  ok_queued: 'accepted',
  ok_running: 'accepted',
  already_done: 'accepted',
  already_cancelled: 'accepted',
  not_found: 'gone',
  unauthorized: 'signin',
}

it('отмена: для каждого сценария эталонов решено, во что он переводится', () => {
  expect(Object.keys(CANCEL_OUTCOME).sort()).toEqual(fixturesOf(CANCEL).map((f) => f.meta.scenario).sort())
})

it.each(named(CANCEL))('отмена: %s', async (scenario, f) => {
  const calls = serve(() => respond(f))
  const reply = await cancelJob(JOB)
  expect(calls.length).toBe(1)
  expect(at(calls, 0).url).toBe(addressOf(f, JOB))
  expect(at(calls, 0).init, 'POST без заголовков и тела').toEqual({ method: 'POST' })
  // Как у M: любой 2xx — принято, и {ok: false} у уже законченного тоже.
  expect(reply.kind).toBe(CANCEL_OUTCOME[scenario])
})

it.each(named(CANCEL))('отмена, строго (P05): %s', async (scenario, f) => {
  serve(() => respond(f))
  const reply = await cancelJob(JOB, { strict: true })
  const expected = scenario === 'already_done' || scenario === 'already_cancelled' ? 'refused' : CANCEL_OUTCOME[scenario]
  expect(reply.kind).toBe(expected)
  if (reply.kind === 'refused') expect(reply.status).toBe(200)
})

it('отмена: другой статус — отказ; обрыв — «потеряна» с записью в консоль', async () => {
  serve(() => json({ detail: 'x' }, 500))
  expect(await cancelJob(JOB)).toEqual({ kind: 'refused', status: 500 })
  const log = vi.spyOn(console, 'error').mockImplementation(() => undefined)
  const failure = new TypeError('Failed to fetch')
  serve(() => {
    throw failure
  })
  expect(await cancelJob(JOB)).toEqual({ kind: 'lost' })
  expect(log).toHaveBeenCalledWith('Cancel request failed', failure)
})

it('отмена, строго: 2xx не в JSON или без ok: true — отказ; id кодируется, не кодируемый — «потеряна»', async () => {
  for (const text of ['<html>ok</html>', 'null', '{}', '{"ok":"yes"}', '{"ok":false,"status":"done"}']) {
    serve(() => new Response(text, { status: 200 }))
    expect(await cancelJob(JOB, { strict: true }), text).toEqual({ kind: 'refused', status: 200 })
  }
  const calls = serve(() => json({ ok: true, status: 'cancelled' }))
  expect(await cancelJob('a b', { strict: true })).toEqual({ kind: 'accepted' })
  expect(at(calls, 0).url).toBe('/api/jobs/a%20b/cancel')
  vi.spyOn(console, 'error').mockImplementation(() => undefined)
  expect(await cancelJob('\ud800')).toEqual({ kind: 'lost' })
})
