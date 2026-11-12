// @vitest-environment node
import { expect, it, vi } from 'vitest'
import { CLIP_ADD_PATH, clipReplaceBody, clipReplacePath, deleteClip, sendClipOps, type ClipOpsReply } from './clipOps'
import { clipOpsRefusal, type RefusalTexts } from './clipRefusals'

// Запросы удаления, дорезки и замены клипа. fetch подменён (vi.stubGlobal) и
// отдаёт ответы из эталонов frontend/test/fixtures/api/m/clips/ (снято с M
// 2026-10-20): каждый сценарий эталонов проходит через модуль. Сверяется и то,
// что ушло на сервер (адрес, метод, заголовки, тело), и то, во что модуль
// перевёл ответ. Что страница делает с результатом — таймер «Отменить», плитки,
// сообщения, опрос, — проверяет editorPageManage.scenarios.test.ts.

interface Fixture {
  meta: { route: string; scenario: string }
  request: { path: string; body: unknown }
  response: { status: number; body: unknown }
}

const files = import.meta.glob('../../../test/fixtures/api/m/clips/*.json', {
  query: '?raw',
  import: 'default',
  eager: true,
}) as Record<string, string>
const fixtures = Object.values(files).map((text) => JSON.parse(text) as Fixture)

const DELETE = 'DELETE /api/jobs/{job_id}/clips/{key}'
const ADD = 'POST /api/jobs/{job_id}/clips'
const REPLACE = 'POST /api/jobs/{job_id}/clips/{key}/replace'
const scenarios = (route: string) => fixtures.filter((f) => f.meta.route === route)
const named = (route: string): [string, Fixture][] => scenarios(route).map((f) => [f.meta.scenario, f])

const JOB = 'job-1'
/** Адрес из эталона для нашего прогона: в эталоне вместо id стоит метка. */
const addressOf = (f: Fixture) => f.request.path.replace('<uuid:1>', JOB)
const detailOf = (f: Fixture) => (f.response.body as { detail?: unknown }).detail
const codeOf = (f: Fixture) => (detailOf(f) as { code: string }).code

interface Call {
  url: string
  init: RequestInit
}
const calls: Call[] = []

function serve(reply: () => Response | Promise<Response>): void {
  calls.length = 0
  vi.stubGlobal('fetch', async (url: string, init: RequestInit) => {
    calls.push({ url, init })
    return reply()
  })
}

function only(): Call {
  const [call] = calls
  if (calls.length !== 1 || !call) throw new Error(`Ожидался один запрос, ушло ${calls.length}`)
  return call
}

/** Ответ эталона, как его отдаёт fetch: 204 — без тела. */
function answer(f: Fixture): Response {
  const { status, body } = f.response
  return new Response(body === null ? null : JSON.stringify(body), { status })
}

/** Ответ, у которого видно, сколько раз прочитали тело. */
class Counting extends Response {
  reads = 0
  override json(): Promise<unknown> {
    this.reads++
    return super.json()
  }
}

const quiet = () => vi.spyOn(console, 'error').mockImplementation(() => undefined)
const noHeaders = () => ({})

// Свободные моменты лежат рядом (тот же раздел клипов), их проверяет moments.test.ts.
const MOMENTS = 'GET /api/jobs/{job_id}/moments'

it('эталоны на месте: удаление 8, дорезка 17, замена 18', () => {
  expect(scenarios(DELETE).length).toBe(8)
  expect(scenarios(ADD).length).toBe(17)
  expect(scenarios(REPLACE).length).toBe(18)
  expect(scenarios(MOMENTS).length).toBe(6)
  expect(fixtures.length, 'в каталоге нет посторонних маршрутов').toBe(43 + 6)
})

// --- Удаление ---------------------------------------------------------------

const DELETE_OUTCOME: Record<string, 'gone' | 'signin' | 'refused'> = {
  ok: 'gone',
  not_found: 'gone',
  clip_not_found: 'gone',
  unauthorized: 'signin',
  run_active: 'refused',
  comparison: 'refused',
  clip_busy: 'refused',
  render_pending: 'refused',
}

it('удаление: для каждого сценария эталонов решено, во что он переводится', () => {
  expect(Object.keys(DELETE_OUTCOME).sort()).toEqual(scenarios(DELETE).map((f) => f.meta.scenario).sort())
})

it.each(named(DELETE))('удаление: %s', async (scenario, f) => {
  serve(() => answer(f))
  const reply = await deleteClip(JOB, 'uid-c1')
  // DELETE по адресу эталона, без заголовков и тела: куки уходят сами.
  expect(only().url).toBe(addressOf(f))
  expect(only().init).toEqual({ method: 'DELETE' })
  expect(reply.kind).toBe(DELETE_OUTCOME[scenario])
  if (reply.kind === 'refused') {
    expect(reply.status).toBe(f.response.status)
    expect(await reply.readCode(), 'код — из detail.code').toBe(codeOf(f))
  }
})

it('удаление: прогон и ключ уходят в адрес закодированными', async () => {
  serve(() => new Response(null, { status: 204 }))
  await deleteClip('job 1', 'clip_2_старый.mp4')
  expect(only().url).toBe('/api/jobs/job%201/clips/' + encodeURIComponent('clip_2_старый.mp4'))
})

it('удаление: тело читается, только когда страница спросит причину, и один раз', async () => {
  const gone = [204, 404].map((status) => new Counting(status === 204 ? null : '{}', { status }))
  const unauthorized = new Counting('{"detail":"Нужно войти"}', { status: 401 })
  for (const res of [...gone, unauthorized]) {
    serve(() => res)
    await deleteClip(JOB, 'uid-c1')
    expect(res.reads, `статус ${res.status}: тело не читалось`).toBe(0)
  }

  const refused = new Counting('{"detail":{"code":"render_pending"}}', { status: 409 })
  serve(() => refused)
  const reply = await deleteClip(JOB, 'uid-c1')
  if (reply.kind !== 'refused') throw new Error(`Ждали refused, пришло ${reply.kind}`)
  expect(refused.reads, 'ответ получен, причину ещё не спрашивали').toBe(0)
  expect(await reply.readCode()).toBe('render_pending')
  expect(await reply.readCode(), 'повторный вопрос — тот же ответ').toBe('render_pending')
  expect(refused.reads).toBe(1)
})

it('удаление: тело отказа не то — код пустой, а не исключение', async () => {
  const bodies = [
    '<html>502 Bad Gateway</html>',
    '',
    '{"detail":{"co',
    'null',
    '0',
    '"строка"',
    '[]',
    '{}',
    '{"detail":"Нужно войти"}',
    '{"detail":null}',
    '{"detail":{}}',
    '{"detail":{"code":""}}',
  ]
  for (const text of bodies) {
    serve(() => new Response(text, { status: 409 }))
    const reply = await deleteClip(JOB, 'uid-c1')
    if (reply.kind !== 'refused') throw new Error(`Ждали refused на ${JSON.stringify(text)}`)
    expect(await reply.readCode(), JSON.stringify(text)).toBe('')
  }
})

it('удаление: обрыв сети — отказ со статусом 0, запись в консоли, код пустой', async () => {
  const error = quiet()
  const cut = new TypeError('Failed to fetch')
  vi.stubGlobal('fetch', () => Promise.reject(cut))
  const reply = await deleteClip(JOB, 'uid-c1')
  if (reply.kind !== 'refused') throw new Error(`Ждали refused, пришло ${reply.kind}`)
  expect(reply.status).toBe(0)
  expect(await reply.readCode()).toBe('')
  expect(error).toHaveBeenCalledWith('Clip delete failed', cut)

  // fetch, который бросает сразу, а не отклоняет обещание, — тот же сбой.
  vi.stubGlobal('fetch', () => {
    throw cut
  })
  expect(await deleteClip(JOB, 'uid-c1')).toMatchObject({ kind: 'refused', status: 0 })
  expect(error).toHaveBeenCalledTimes(2)
})

// --- Дорезка и замена -------------------------------------------------------

function expectReply(f: Fixture, reply: ClipOpsReply): void {
  const { status, body } = f.response
  if (status === 202) expect(reply).toEqual({ kind: 'accepted', data: body })
  else if (status === 401) expect(reply).toEqual({ kind: 'signin' })
  else expect(reply).toEqual({ kind: 'refused', status, detail: detailOf(f) })
}

function expectRequest(f: Fixture): void {
  expect(only().url).toBe(addressOf(f))
  expect(only().init).toEqual({
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'Idempotency-Key': expect.any(String) },
    body: JSON.stringify(f.request.body),
  })
}

it.each(named(ADD))('дорезка: %s', async (_scenario, f) => {
  serve(() => answer(f))
  const reply = await sendClipOps(JOB, CLIP_ADD_PATH, f.request.body, noHeaders)
  expectRequest(f)
  expectReply(f, reply)
})

// Ключ клипа в эталоне: у большинства сценариев uid-c1, у «нет такого клипа» и
// «подряд» — свой.
const keyOf = (f: Fixture) => /\/clips\/([^/]+)\/replace$/.exec(f.request.path)?.[1] ?? ''

it.each(named(REPLACE))('замена: %s', async (_scenario, f) => {
  serve(() => answer(f))
  const reply = await sendClipOps(JOB, clipReplacePath(keyOf(f)), f.request.body, noHeaders)
  expectRequest(f)
  expectReply(f, reply)
})

it('адреса и тело замены: ключ кодируется, момент уходит, только если назван', () => {
  expect(CLIP_ADD_PATH).toBe('/clips')
  expect(clipReplacePath('uid-c1')).toBe('/clips/uid-c1/replace')
  expect(clipReplacePath('a b/c?d#e')).toBe('/clips/a%20b%2Fc%3Fd%23e/replace')
  expect(clipReplacePath('clip_2_старый.mp4')).toBe('/clips/' + encodeURIComponent('clip_2_старый.mp4') + '/replace')
  expect(clipReplaceBody('m7')).toEqual({ candidate_id: 'm7' })
  for (const none of [undefined, null, '']) expect(clipReplaceBody(none), String(none)).toEqual({})
})

it('дорезка: заголовки режима разработчика идут после Content-Type, зовутся один раз', async () => {
  serve(() => new Response('{"extension_id":"e1","ops":[]}', { status: 202 }))
  const dev = vi.fn(() => ({ 'X-Peakclip-Dev': '1' }))
  await sendClipOps(JOB, CLIP_ADD_PATH, { count: 1 }, dev)
  expect(only().init.headers).toEqual({ 'Content-Type': 'application/json',
    'Idempotency-Key': expect.any(String), 'X-Peakclip-Dev': '1' })
  expect(Object.keys(only().init.headers as object)).toEqual(['Content-Type', 'Idempotency-Key', 'X-Peakclip-Dev'])
  expect(dev).toHaveBeenCalledTimes(1)
})

it('дорезка: прогон и ключ в адресе кодируются, тело — JSON как есть', async () => {
  serve(() => new Response('{"extension_id":"e1","ops":[]}', { status: 202 }))
  await sendClipOps('job 1', clipReplacePath('ж/1'), { candidate_id: 'm7' }, noHeaders)
  expect(only().url).toBe('/api/jobs/job%201/clips/%D0%B6%2F1/replace')
  expect(only().init.body).toBe('{"candidate_id":"m7"}')
})

it('дорезка: 401 — вход, тело не читается; 202 — читается один раз', async () => {
  const signin = new Counting('{"detail":"Нужно войти"}', { status: 401 })
  serve(() => signin)
  expect(await sendClipOps(JOB, CLIP_ADD_PATH, { count: 1 }, noHeaders)).toEqual({ kind: 'signin' })
  expect(signin.reads).toBe(0)

  const accepted = new Counting('{"extension_id":"e1","ops":[]}', { status: 202 })
  serve(() => accepted)
  expect(await sendClipOps(JOB, CLIP_ADD_PATH, { count: 1 }, noHeaders)).toMatchObject({ kind: 'accepted' })
  expect(accepted.reads).toBe(1)
})

it('дорезка: ответ не в JSON, пустой или не 202 — отказ, а не падение', async () => {
  const cases: [number, string | null, unknown][] = [
    [502, '<html>502 Bad Gateway</html>', null],
    [202, '', null],
    [202, '{"detail":{"co', null],
    [202, 'null', null],
    [202, '0', 0],
    [202, '""', ''],
    [200, '{}', undefined],
    [200, '{"extension_id":"e1","ops":[]}', undefined],
    [500, '{"detail":"Internal"}', 'Internal'],
    [409, '{"detail":{"code":"busy"}}', { code: 'busy' }],
  ]
  for (const [status, text, detail] of cases) {
    serve(() => new Response(text, { status }))
    const reply = await sendClipOps(JOB, CLIP_ADD_PATH, { count: 1 }, noHeaders)
    expect(reply, `${status} ${JSON.stringify(text)}`).toEqual({ kind: 'refused', status, detail })
  }
})

it('дорезка: обрыв сети и сбой сборки запроса — отказ со статусом 0, запись в консоли', async () => {
  const error = quiet()
  const cut = new TypeError('Failed to fetch')
  vi.stubGlobal('fetch', () => Promise.reject(cut))
  expect(await sendClipOps(JOB, CLIP_ADD_PATH, { count: 1 }, noHeaders)).toEqual({
    kind: 'refused',
    status: 0,
    detail: null,
  })
  expect(error).toHaveBeenLastCalledWith('Clip operation request failed', cut)

  serve(() => new Response('{}', { status: 202 }))
  const dev = new Error('режим разработчика не прочитан')
  const reply = await sendClipOps(JOB, CLIP_ADD_PATH, { count: 1 }, () => {
    throw dev
  })
  expect(reply).toEqual({ kind: 'refused', status: 0, detail: null })
  expect(calls.length, 'запрос не ушёл').toBe(0)
  expect(error).toHaveBeenLastCalledWith('Clip operation request failed', dev)

  const loop: Record<string, unknown> = {}
  loop.self = loop
  expect(await sendClipOps(JOB, CLIP_ADD_PATH, loop, noHeaders)).toMatchObject({ kind: 'refused', status: 0 })
  expect(calls.length, 'тело не собралось — запрос не ушёл').toBe(0)
  expect(error).toHaveBeenCalledTimes(3)
})

it('отказ по тарифу доходит до текста с числом: модуль и тексты отказов вместе', async () => {
  const f = scenarios(ADD).find((x) => x.meta.scenario === 'plan_clips')
  if (!f) throw new Error('нет эталона plan_clips')
  serve(() => answer(f))
  const reply = await sendClipOps(JOB, CLIP_ADD_PATH, f.request.body, noHeaders)
  if (reply.kind !== 'refused') throw new Error(`Ждали refused, пришло ${reply.kind}`)
  const texts: RefusalTexts = { say: (_key, fallback) => fallback, quota: () => 'тариф', serverText: () => '' }
  expect(clipOpsRefusal(reply.status, reply.detail, texts)).toMatch(/до 5 клипов/)
})

it('потерянный ответ сохраняет ключ и тело операции для повтора, подтверждение освобождает ключ', async () => {
  const values = new Map<string, string>()
  vi.stubGlobal('sessionStorage', {
    getItem: (key: string) => values.get(key) ?? null,
    setItem: (key: string, value: string) => values.set(key, value),
    removeItem: (key: string) => values.delete(key),
  })
  const error = quiet()
  serve(() => Promise.reject(new Error('reply lost')))
  expect(await sendClipOps(JOB, CLIP_ADD_PATH, { count: 2 }, noHeaders)).toMatchObject({ kind: 'refused', status: 0 })
  const first = only()
  const key = new Headers(first.init.headers).get('Idempotency-Key')
  expect(key).toBeTruthy()
  expect(values.size).toBe(1)

  serve(() => new Response('{"extension_id":"e1","ops":[]}', { status: 202 }))
  expect(await sendClipOps(JOB, CLIP_ADD_PATH, { count: 2 }, noHeaders)).toMatchObject({ kind: 'accepted' })
  expect(new Headers(only().init.headers).get('Idempotency-Key')).toBe(key)
  expect(only().init.body).toBe(first.init.body)
  expect(values.size).toBe(0)

  serve(() => new Response('{"extension_id":"e2","ops":[]}', { status: 202 }))
  await sendClipOps(JOB, CLIP_ADD_PATH, { count: 2 }, noHeaders)
  expect(new Headers(only().init.headers).get('Idempotency-Key')).not.toBe(key)
  error.mockRestore()
})

it.each([
  [401, '{"detail":"Нужно войти"}', false],
  [409, '{"detail":{"code":"busy"}}', false],
  [503, '{"detail":"render_queue_unavailable"}', true],
  [202, 'null', true],
] as const)('ключ после ответа %i сохраняется только при неопределённом исходе', async (status, body, keep) => {
  const values = new Map<string, string>()
  vi.stubGlobal('sessionStorage', {
    getItem: (key: string) => values.get(key) ?? null,
    setItem: (key: string, value: string) => values.set(key, value),
    removeItem: (key: string) => values.delete(key),
  })
  serve(() => new Response(body, { status }))
  await sendClipOps(JOB, CLIP_ADD_PATH, { count: 3 }, noHeaders)
  expect(values.size).toBe(keep ? 1 : 0)
})
