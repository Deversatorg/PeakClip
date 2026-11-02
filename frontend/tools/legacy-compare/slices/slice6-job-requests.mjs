/* Срез 6: запросы к заданиям (shared/api/jobs, shared/storage/jobAttempt).

   После шага в2 опрос и восстановление перенесены из legacy.js в JobWatch и
   RunStore. Их старые функции больше не существует: новое поведение проверяют
   jobWatch.test.ts, runStore.test.ts и браузерный сценарий восстановления.
   Отмена теперь отбрасывает ответ при смене прогона/аккаунта: её проверяет
   legacy.cancel.test.ts, не сравнение с прежней ошибочной реализацией.
   Здесь остаётся опрос дорезки. Запуск (startJob) ушёл вместе со старой формой
   (этап 5, порция 5.3): его сверка с прежним кодом проходила до коммита 50bc558,
   а поведение запуска формы по умолчанию держат startRun.test.ts, jobs.test.ts и
   браузерные сценарии формы. Исторический полный отчёт — на a707176 (до шага в2).

   Что сверяется: шесть асинхронных функций legacy.js, в которых запрос ушёл в
   модуль. startJob (отправка), pollJobOnce, cancelCurrentJob, resumeRun,
   showFinishedRun и pollExtension остались в legacy.js обёртками; на новой
   стороне они вырезаны оттуда же, из рабочей копии, и зовут модуль под именами
   launchJob, fetchJob, fetchActiveJob, cancelJob. Старая сторона — те же
   функции на базовом коммите: они сами зовут fetch, а startJob — submitJob из
   старого jobRequests.js (его модуль грузится тем же загрузчиком).

   fetch, sessionStorage, crypto, console. Модули живут в основном контуре, а не
   в песочнице, поэтому на время случая (hostScope) подменяются глобальные fetch,
   sessionStorage, crypto и console.error, а в песочнице стоят заглушки с тем же
   именем: оба пути пишут в один журнал. В журнале: вызов fetch (адрес и init),
   чтение тела (json), обращения к хранилищу (get, set, remove), генерация ключа
   (randomUUID), запись в консоль и вызовы страницы (showStartError, askToSignIn,
   applyJobState, …) в порядке вызова. По журналу видно не только что вызвали, но
   и в каком порядке и сколько раз прочитали тело.

   Ответы сервера. Настоящие Response: ответы из эталонов
   frontend/test/fixtures/api/m/jobs/ (статус, заголовки и тело как сняты — для
   своего маршрута и для чужого), настоящий статус с испорченным телом, случайный
   статус и тело (не JSON, пустое, обрезанное, примитивы, странные detail и job),
   обрыв сети (fetch бросает сразу или отклоняет обещание). Иногда, пока идёт
   запрос, человек переключается на другой прогон. Для запуска отдельно отвечает
   GET /api/auth/me (владелец попытки: id, почта, пусто, не JSON, ошибка, обрыв),
   хранилище бывает пустым, с чужой записью, с мусором, недоступным на чтение,
   запись, снятие, целиком и отсутствующим; запуск идёт и дважды подряд, чтобы
   повтор нашёл попытку первого раза.

   Сознательно не сравнивается (намеренные отличия, см. итог шага б1 в 70-stage3.md):
   тело ответа JSON null (раньше TypeError или тихий разбор, теперь «не вышло»);
   id задания с символами, которые кодируются, в pollJobOnce (раньше без
   encodeURIComponent, теперь с ним; id сервера — uuid, разницы нет): для него
   берутся id без таких символов, остальные функции кодировали и раньше.

   Сверяется иначе (KNOWN_DIFFERENCES ниже; ревью шага б1, п. 2): попытка запуска
   (ключ повтора) теперь живёт, пока нет ответа с номером прогона. Это единственное,
   что в startJob отличается от прежнего. Обе стороны по-прежнему гоняются на всех
   входах, включая такие ответы, и всё остальное в них сверяется как раньше:
   вызовы fetch, чтение тела, ключи, записи в консоль, вызовы страницы, результат,
   состояние страницы и хранилище. Исключение — ровно два факта, перечисленные в
   списке, и для каждого стенд проверяет, что новая сторона делает именно то, что
   записано в причине, а не что-то другое: поломка «попытка снимается при 202 без
   job_id» (jobs-attempt-cleared-without-job-id) поэтому ловится. */

import fs from 'node:fs'
import path from 'node:path'
import { FRONTEND_DIR } from '../lib/source.mjs'

/** @typedef {import('../lib/observe.mjs').Rng} Rng */
/** @typedef {import('../lib/engine.mjs').Env} Env */

// --- Намеренные отличия ------------------------------------------------------

/**
 * Явный список: чем новая сторона отличается от старой нарочно, почему и как стенд
 * это принимает. Печатается в отчёте среза. Всё, чего в списке нет, сверяется как
 * раньше; отключать сверку целиком или выбрасывать входы из генератора нельзя.
 */
/* Намеренные отличия запуска (KNOWN_DIFFERENCES) ушли вместе с ним в 5.3. */

/** Читает тело так же, как startJob: не JSON, пусто, null и пустой job_id — «номера прогона нет». @param {unknown} text */
function hasJobId(text) {
  try {
    const data = JSON.parse(/** @type {string} */ (text))
    return Boolean(data && data.job_id)
  } catch {
    return false
  }
}

/** Ответ сервера — 2xx. @param {Record<string, any>} answer */
const isOk = (answer) => !answer.fail && answer.status >= 200 && answer.status < 300

/** Ответ из класса «2xx без номера прогона» (attempt-kept-on-2xx-without-job-id). @param {Record<string, any>} answer */
const isEdge = (answer) => isOk(answer) && !hasJobId(answer.text)

// --- Эталоны ответов -------------------------------------------------------

const FIXTURES_DIR = path.join(FRONTEND_DIR, 'test', 'fixtures', 'api', 'm', 'jobs')

/** @type {{ route: string, scenario: string, status: number, headers: Record<string, string>, text: string | null }[]} */
const FIXTURES = fs
  .readdirSync(FIXTURES_DIR)
  .filter((name) => name.endsWith('.json'))
  .sort()
  .map((name) => {
    const fixture = JSON.parse(fs.readFileSync(path.join(FIXTURES_DIR, name), 'utf8'))
    const body = fixture.response.body
    return {
      route: fixture.meta.route,
      scenario: fixture.meta.scenario,
      status: fixture.response.status,
      headers: fixture.response.headers ?? {},
      text: body === null ? null : JSON.stringify(body),
    }
  })
const byRoute = (/** @type {string} */ route) => FIXTURES.filter((f) => f.route === route)
const START_FIXTURES = byRoute('POST /api/jobs')
const STATE_FIXTURES = byRoute('GET /api/jobs/{job_id}')
const ACTIVE_FIXTURES = byRoute('GET /api/jobs/active')
const CANCEL_FIXTURES = byRoute('POST /api/jobs/{job_id}/cancel')
if (!START_FIXTURES.length || !STATE_FIXTURES.length || !ACTIVE_FIXTURES.length || !CANCEL_FIXTURES.length) {
  throw new Error(`В ${FIXTURES_DIR} нет эталонов заданий`)
}

const STATUSES = [200, 200, 201, 202, 202, 204, 301, 304, 400, 401, 401, 402, 403, 404, 404, 409, 422, 429, 500, 502, 503, 504]
const NO_BODY = new Set([204, 205, 304])
/** Тела, которых нет в эталонах: не JSON, пустые, обрезанные, примитивы, странные detail, job и job_id. */
const ODD_BODIES = [
  '', ' ', '0', '""', 'false', 'true', '[]', '{}', '5', '"Нужно войти"',
  '{"detail":null}', '{"detail":""}', '{"detail":0}', '{"detail":"строка"}', '{"detail":"email_not_verified"}',
  '{"detail":{}}', '{"detail":{"code":"plan_clips"}}', '{"detail":[{"msg":"x"}]}',
  '{"job":null}', '{"job":0}', '{"job":""}', '{"job":{}}', '{"job":{"job_id":"j9","kind":"run","params":{}}}',
  '{"job":{"job_id":"j9","kind":"extend","parent_id":"p1"}}', '{"job":5}', '{"job":"x"}',
  '{"status":"running"}', '{"status":"done","clips":[],"job":{}}', '{"status":"queued","job":null}',
  '{"job_id":"j-new"}', '{"job_id":""}', '{"job_id":0}', '{"job_id":5}', '{"job_id":"j-new","detail":"x"}',
  '<html><body>502 Bad Gateway</body></html>', 'Internal Server Error', '{"detail":{"co', '\u0000', 'ключ',
]
/** Тела, на которых прежний код падал (JSON null), в сверку не входят: намеренное смягчение. */
const odd = (/** @type {boolean} */ withNull) => (withNull ? [...ODD_BODIES, 'null'] : ODD_BODIES)

/** Ответ, у которого журнал видит чтение тела. */
class LoggedResponse extends Response {
  #cur
  /** @param {string | null} text @param {number} status @param {{ log: unknown[] }} cur @param {Record<string, string>} headers */
  constructor(text, status, cur, headers) {
    super(text, { status, headers })
    this.#cur = cur
  }

  json() {
    this.#cur.log.push(['json'])
    return super.json()
  }
}

/**
 * Что ответит сервер: данные, без функций, чтобы их можно было напечатать при расхождении.
 * @param {Rng} r
 * @param {{ status: number, headers: Record<string, string>, text: string | null }[]} own
 * @param {boolean} withNull
 */
function genAnswer(r, own, withNull) {
  const k = r.f()
  /** @type {Record<string, any>} */
  const answer = {}
  if (k < 0.07) {
    answer.fail = r.pick(['sync', 'async'])
    answer.error = r.pick([() => new TypeError('Failed to fetch'), () => 'boom', () => undefined, () => null, () => ({ code: 1 })])()
  } else {
    let status
    let text
    let headers = {}
    if (k < 0.62) {
      const f = r.pick(r.chance(0.12) ? FIXTURES : own)
      status = f.status
      text = f.text
      headers = f.headers
    } else if (k < 0.85) {
      status = r.pick(STATUSES)
      text = r.pick(odd(withNull))
      if (status === 429 && r.chance(0.5)) headers = { 'Retry-After': r.pick(['7', '0', 'x']) }
    } else {
      status = r.pick(own).status
      text = r.pick(odd(withNull))
    }
    answer.status = status
    answer.text = NO_BODY.has(status) ? null : text
    answer.headers = headers
  }
  // Пока идёт запрос, человек ушёл в другой прогон.
  if (r.chance(0.12)) answer.switchTo = r.pick(['job-OTHER', null, undefined, ''])
  return answer
}

/** Ответ GET /api/auth/me: владелец попытки запуска. @param {Rng} r */
function genMe(r) {
  return r.weighted(
    /** @type {[Record<string, any>, number][]} */ ([
      [{ status: 200, text: '{"id":"u-1"}', headers: {} }, 6],
      [{ status: 200, text: '{"id":"u-1","email":"a@b.c"}', headers: {} }, 3],
      [{ status: 200, text: '{"email":"a@b.c"}', headers: {} }, 2],
      [{ status: 200, text: '{"id":"","email":"x@y.z"}', headers: {} }, 1],
      [{ status: 200, text: '{}', headers: {} }, 1],
      [{ status: 200, text: 'null', headers: {} }, 0.5],
      [{ status: 200, text: '5', headers: {} }, 0.3],
      [{ status: 200, text: '<html>', headers: {} }, 0.5],
      [{ status: 200, text: '', headers: {} }, 0.3],
      [{ status: 401, text: '{"detail":"Нужно войти"}', headers: {} }, 0.8],
      [{ status: 500, text: '{"id":"u-9"}', headers: {} }, 0.5],
      [{ fail: 'sync', error: new TypeError('Failed to fetch') }, 0.4],
      [{ fail: 'async', error: 'boom' }, 0.4],
    ]),
  )
}

const SEED_KEYS = ['u-1', 'a@b.c', 'user', 'x@y.z', 'anon'].map((who) => `peakclip:job-attempt:${who}`)
const SEEDS = [null, null, null, null, '{oops', 'null', '{}', '[]', '{"url":"/api/jobs","body":"other","key":"seed-key"}', '{"url":"/other","body":"x","key":"s"}']

/** Хранилище попыток: пустое, с записью (своей или чужой), с мусором, недоступное. @param {Rng} r */
function genStorage(r) {
  return {
    mode: r.weighted([['ok', 8], ['get', 0.5], ['set', 0.5], ['remove', 0.5], ['all', 0.4], ['missing', 0.3]]),
    seed: r.pick(SEEDS),
  }
}

/** @param {{ mode: string, seed: string | null }} spec @param {{ log: unknown[] }} cur */
function makeStorage(spec, cur) {
  if (spec.mode === 'missing') return undefined
  const data = new Map()
  if (spec.seed !== null) for (const key of SEED_KEYS) data.set(key, spec.seed)
  const note = (/** @type {unknown[]} */ ...entry) => { cur.log.push(entry) }
  const guard = (/** @type {string} */ op) => {
    if (spec.mode === 'all' || spec.mode === op) throw new Error(`storage ${op}`)
  }
  return {
    data,
    getItem: (/** @type {string} */ key) => { note('storage.get', key); guard('get'); return data.has(key) ? data.get(key) : null },
    setItem: (/** @type {string} */ key, /** @type {string} */ value) => { note('storage.set', key, value); guard('set'); data.set(key, value) },
    removeItem: (/** @type {string} */ key) => {
      if (cur.afterOk && SEED_KEYS.includes(key)) {
        // Снятие попытки после ответа 2xx — намеренные отличия (KNOWN_DIFFERENCES): не в журнал, а в список.
        // Старая сторона в классе «2xx без номера прогона» попытку снимала, новая — нет: её снятие не берётся в счёт.
        if (cur.afterEdge && cur.side === 'old') return
        cur.okRemoves.push(key)
      } else note('storage.remove', key)
      guard('remove')
      data.delete(key)
    },
  }
}

/** Заголовки режима разработчика: пустые, настоящие, мешающие Content-Type, мусор и сбой. @param {Rng} r */
function genDev(r) {
  const k = r.f()
  if (k < 0.5) return { value: {} }
  if (k < 0.78) return { value: { 'X-Peakclip-Dev': '1' } }
  if (k < 0.84) return { value: { 'Content-Type': 'text/plain', 'Idempotency-Key': 'mine' } }
  if (k < 0.88) return { value: null }
  if (k < 0.91) return { value: undefined }
  if (k < 0.94) return { value: 'ab' }
  return { throws: true, error: r.pick([new Error('режим разработчика не прочитан'), 'storage']) }
}

/** @param {Record<string, any>[]} answers @param {Record<string, any>} me @param {Env} env */
function makeFetch(answers, me, env) {
  let posts = 0
  const reply = (/** @type {Record<string, any>} */ answer) => {
    if (answer.fail === 'sync') throw answer.error
    if (answer.fail === 'async') return Promise.reject(answer.error)
    return Promise.resolve(new LoggedResponse(answer.text, answer.status, env.cur, answer.headers ?? {}))
  }
  return (/** @type {unknown} */ url, /** @type {unknown} */ init) => {
    env.cur.log.push(['fetch', url, init])
    env.cur.afterOk = false
    env.cur.afterEdge = false
    if (url === '/api/auth/me') return reply(me)
    const answer = /** @type {Record<string, any>} */ (answers[Math.min(posts++, answers.length - 1)])
    if ('switchTo' in answer) env.world.CURRENT_JOB = answer.switchTo
    // Дальше, до следующего запроса, снятие попытки учитывается как после ответа 2xx (см. makeStorage).
    env.cur.afterOk = isOk(answer)
    env.cur.afterEdge = isEdge(answer)
    return reply(answer)
  }
}

// --- Входы -----------------------------------------------------------------

/** Любые id, в том числе те, что кодируются (так всегда было с encodeURIComponent). */
const JOBS = ['job-1', 'job-2', 'ж 1', 'a/b', 'x?y#z', '', 'job:1', '0', 'null', 'a b', '\ud800']
/** Для pollJobOnce: прежний код id не кодировал, берём те, где encodeURIComponent ничего не меняет. */
const PLAIN_JOBS = ['job-1', 'job-2', 'job_3', '0', 'null', '', 'abc.def']
const RADIO = { platform: 'twitch', mode: 'highlights', cutQuality: 'deep', vertical: 'off', resolution: '720p' }
const FIELD_VALUES = { url: ' https://www.twitch.tv/videos/2345678901 ', top: '3', candidateCount: '15', maxDuration: '45', ignoreStart: '300', ignoreEnd: '0', delay: '15', seqStart: '0', seqStartText: '0:00:00' }

/** Элемент страницы: данные и вызовы, которые страница из этих функций делает. @param {string} id @param {{ log: unknown[] }} cur */
function makeEl(id, cur) {
  const note = (/** @type {unknown[]} */ ...entry) => { cur.log.push(entry) }
  return {
    id,
    value: /** @type {Record<string, string>} */ (FIELD_VALUES)[id] ?? '',
    checked: false,
    disabled: false,
    textContent: '',
    style: {},
    classList: { add: (/** @type {string} */ c) => note('classList.add', id, c), remove: (/** @type {string} */ c) => note('classList.remove', id, c) },
    focus: (/** @type {unknown} */ o) => note('focus', id, o),
    scrollIntoView: (/** @type {unknown} */ o) => note('scrollIntoView', id, o),
  }
}

/** Настоящие функции, подменяемые заглушкой на время случая и возвращаемые после. @param {Env} env @param {string} name @param {unknown} stub */
function swapStub(env, name, stub) {
  const world = env.world
  const real = (world.__real ??= {})
  if (!(name in real)) real[name] = world[name]
  world[name] = stub ?? real[name]
}

/**
 * Состояние страницы и сервер — общие для всех функций среза. Всё, что зависит
 * от стороны (журнал, песочница), берётся из env; случайные значения строятся
 * одинаково на обеих сторонах.
 * @param {Rng} r @param {Env} env @param {{ own: any[], withNull: boolean, answers?: number, page: unknown }} spec
 */
function common(r, env, spec) {
  const { cur, world } = env
  const answers = Array.from({ length: spec.answers ?? 1 }, () => genAnswer(r, spec.own, spec.withNull))
  const me = genMe(r)
  const storage = genStorage(r)
  // Для намеренных отличий (KNOWN_DIFFERENCES): какая это сторона, после какого ответа идёт снятие попытки, класс случая.
  Object.assign(cur, { side: env.side, okRemoves: [], afterOk: false, afterEdge: false, edge: false })
  cur.fetch = makeFetch(answers, me, env)
  cur.storage = makeStorage(storage, cur)
  let uuids = 0
  cur.crypto = { randomUUID: () => { cur.log.push(['randomUUID']); return `key-${++uuids}` } }
  cur.els = {}
  cur.noEls = new Set()
  cur.dev = genDev(r)
  Object.assign(world, {
    CURRENT_JOB: spec.page,
    CURRENT_RUN_ID: 'run-0',
    LOG_AT: 0,
    LOG_LINES: ['x'],
    pollFails: 0,
    POLL_LOST: false,
    ON_FORM: false,
    poller: null,
    watchOwner: undefined,
    jobStartedAt: 1,
    EXT_POLL_BUSY: false,
    LOOKS_ERROR: undefined,
  })
  // Настоящие resumeRun и showFinishedRun возвращаются на место; кому нужна заглушка — ставит сам.
  swapStub(env, 'resumeRun', null)
  swapStub(env, 'showFinishedRun', null)
  return { answers, me, storage }
}

/** Что видно после вызова: переменные страницы, хранилище и данные элементов. @param {Env} env */
const snapshot = (env) => () => {
  const w = env.world
  const cur = env.cur
  const els = Object.fromEntries(
    Object.entries(cur.els).map(([id, el]) => [id, { disabled: el.disabled, textContent: el.textContent, style: el.style, value: el.value }]),
  )
  return {
    CURRENT_JOB: w.CURRENT_JOB, CURRENT_RUN_ID: w.CURRENT_RUN_ID, LOG_AT: w.LOG_AT, LOG_LINES: w.LOG_LINES, pollFails: w.pollFails,
    POLL_LOST: w.POLL_LOST, watchOwner: w.watchOwner, jobStartedAt: w.jobStartedAt, EXT_POLL_BUSY: w.EXT_POLL_BUSY,
    LOOKS_ERROR: w.LOOKS_ERROR, storage: cur.storage ? [...cur.storage.data] : null, els,
    // Намеренные отличия (KNOWN_DIFFERENCES): класс случая и снятия попытки после ответа 2xx.
    edge: cur.edge, okRemoves: [...cur.okRemoves],
  }
}

/** Ответ без функций: то, что печатается как «вход» при расхождении. @param {{ answers: any[], me: any, storage: any }} common */
const printable = (common) => ({ answers: common.answers, me: common.me, storage: common.storage })

/** @type {Record<string, (r: Rng, env: Env) => import('../lib/engine.mjs').Made>} */
const cases = {
  pollExtension(r, env) {
    const jobId = r.pick(JOBS)
    const page = r.weighted([[jobId, 8], ['job-OTHER', 2]])
    const state = common(r, env, { own: STATE_FIXTURES, withNull: false, page })
    Object.assign(env.world, { EXT_POLL_BUSY: r.weighted([[false, 9], [true, 1]]), LOG_AT: r.pick([0, 3, 17]) })
    env.cur.applyThrows = r.chance(0.1)
    return { args: [jobId], input: { jobId, page, ...printable(state) }, after: snapshot(env) }
  },
}

/** Ветки, которые прошёл случай: по записям журнала. */
const SHOWN_IN_REPORT = new Set([
  'json', 'console.error', 'randomUUID', 'storage.set', 'storage.remove', 'askToSignIn', 'showStartError', 'quotaRefusal', 'resumeRun',
  'watchRun', 'failStatus', 'showPollLost', 'showBanner', 'applyJobState', 'forgetRun', 'restoreRunView', 'applyRunUpdate',
  'stopExtensionWatch', 'resetRunView',
])

/** @type {import('../lib/engine.mjs').Slice} */
export default {
  id: 6,
  title: 'опрос дорезки (shared/api/jobs)',
  base: '3ade1cf',
  modules: ['shared/api/jobs.ts'],
  functions: ['pollExtension'],
  async: true,
  hostScope(side) {
    const cur = side.cur
    const saved = ['fetch', 'sessionStorage', 'crypto'].map((name) => /** @type {const} */ ([name, Object.getOwnPropertyDescriptor(globalThis, name)]))
    const realError = console.error
    const put = (/** @type {string} */ name, /** @type {unknown} */ value) => Object.defineProperty(globalThis, name, { value, configurable: true, writable: true })
    put('fetch', (/** @type {unknown[]} */ ...args) => cur.fetch(...args))
    put('sessionStorage', cur.storage)
    put('crypto', cur.crypto)
    console.error = (...args) => { cur.log.push(['console.error', ...args]) }
    return () => {
      console.error = realError
      for (const [name, descriptor] of saved) {
        if (descriptor) Object.defineProperty(globalThis, name, descriptor)
        else delete (/** @type {any} */ (globalThis))[name]
      }
    }
  },
  stubs(tools) {
    const cur = tools.cur
    const note = (/** @type {unknown[]} */ ...entry) => { cur.log.push(entry) }
    /** @type {Record<string, any>} */
    const sandbox = {
      runStore: { getSnapshot: () => ({ epoch: 0 }) },
      DEV_MODE: false,
      STAGED_MODEL: null,
      console: { error: (/** @type {unknown[]} */ ...args) => note('console.error', ...args) },
      fetch: (/** @type {unknown[]} */ ...args) => cur.fetch(...args),
      // Элементы страницы. Нет элемента (cur.noEls) — null, как у страницы без формы.
      $: (/** @type {string} */ id) => {
        note('$', id)
        if (cur.noEls.has(id)) return null
        return (cur.els[id] ??= makeEl(id, cur))
      },
      tk: (/** @type {string} */ key, /** @type {unknown} */ fallback) => { note('tk', key, fallback); return 'T:' + key },
      askToSignIn: () => note('askToSignIn'),
      showBanner: (/** @type {unknown} */ text) => note('showBanner', text),
      hide: (/** @type {unknown} */ id) => note('hide', id),
      // startJob
      needsAccount: async () => { note('needsAccount'); return false },
      showStartError: (/** @type {unknown} */ text, /** @type {unknown} */ opts) => note('showStartError', text, opts),
      clearStartError: () => note('clearStartError'),
      clearBanner: () => note('clearBanner'),
      checkLooks: () => { note('checkLooks'); return true },
      quotaBlock: () => { note('quotaBlock'); return null },
      quotaRefusal: (/** @type {unknown} */ detail) => { note('quotaRefusal', detail); return 'Q:' + JSON.stringify(detail) },
      errorText: (/** @type {unknown} */ fn, /** @type {unknown} */ detail) => {
        note('errorText', typeof fn, detail)
        if (detail === 'email_not_verified') {
          note('tk', 'auth_err_unverified', 'Сначала подтвердите адрес почты: ссылка — в письме, которое пришло при регистрации')
          return 'T:auth_err_unverified'
        }
        return typeof detail === 'string' && detail.length < 14 ? 'E:' + detail : ''
      },
      rerankerValue: () => 'off',
      usesChatScan: () => false,
      poolBounds: () => [2, 30],
      radioValue: (/** @type {string} */ name) => /** @type {Record<string, string>} */ (RADIO)[name],
      parseHMS: () => 0,
      setSeqStart: () => undefined,
      seqStartSeconds: 0,
      isClipMode: () => false,
      modelTrackValue: () => 'active',
      jobMode: () => 'highlights',
      chosenAudioLanguage: () => null,
      REDUCED: false,
      resetRunView: (/** @type {unknown} */ opts) => note('resetRunView', opts),
      watchRun: (/** @type {unknown} */ id, /** @type {unknown} */ started) => note('watchRun', id, started),
      devHeaders: () => {
        note('devHeaders')
        if (cur.dev.throws) throw cur.dev.error
        return cur.dev.value
      },
      // pollJobOnce
      stopRunWatch: () => note('stopRunWatch'),
      stopJobClock: () => note('stopJobClock'),
      forgetRun: (/** @type {unknown} */ id) => note('forgetRun', id),
      announceRun: (/** @type {unknown} */ id, /** @type {unknown} */ on) => note('announceRun', id, on),
      setRunNote: (/** @type {unknown} */ kind, /** @type {unknown} */ at) => note('setRunNote', kind, at),
      failStatus: (/** @type {unknown} */ title, /** @type {unknown} */ detail) => note('failStatus', title, detail),
      showPollLost: (/** @type {unknown} */ text) => note('showPollLost', text),
      clearStatusFailure: () => note('clearStatusFailure'),
      applyJobState: (/** @type {unknown} */ id, /** @type {unknown} */ data) => note('applyJobState', id, data),
      // resumeRun, showFinishedRun
      ownerTag: (/** @type {unknown} */ account) => { note('ownerTag', account); return 'O:' + JSON.stringify(account) },
      loadAccount: async () => { note('loadAccount'); return cur.account },
      watchedRun: () => { note('watchedRun'); return cur.watched },
      restoreRunView: (/** @type {unknown} */ job, /** @type {unknown} */ kind) => note('restoreRunView', job, kind),
      humanElapsed: (/** @type {unknown} */ ms) => { note('humanElapsed', ms); return 'H:' + ms },
      // pollExtension
      stopExtensionWatch: () => note('stopExtensionWatch'),
      applyRunUpdate: (/** @type {unknown} */ data) => {
        note('applyRunUpdate', data)
        if (cur.applyThrows) throw new Error('applyRunUpdate')
      },
    }
    return sandbox
  },
  cases: { pollExtension: cases.pollExtension },
  tags: (_label, obs) => {
    const seen = new Set()
    for (const entry of obs.log[1]) {
      const name = entry[1]?.[0]?.[1]
      if (SHOWN_IN_REPORT.has(name)) seen.add(name)
    }
    return [...seen]
  },
  check({ newSide }) {
    // Запрос ушёл в модуль целиком: в обёртках legacy.js не осталось своего fetch.
    return ['pollExtension']
      .filter((name) => /\bfetch\s*\(/.test(String(newSide.sandbox[name])))
      .map((name) => `в новом legacy.js ${name} сам зовёт fetch: запрос должен быть в shared/api/jobs`)
  },
  mutations: [
    {
      id: 'jobs-state-reads-body-before-status',
      file: 'shared/api/jobs.ts',
      from: "      status = res.status\n      if (res.status === 404) return { kind: 'gone' }",
      to: "      status = res.status\n      await readJson(res)\n      if (res.status === 404) return { kind: 'gone' }",
    },
    {
      id: 'jobs-state-id-not-encoded',
      file: 'shared/api/jobs.ts',
      from: 'const url = `/api/jobs/${encodeURIComponent(jobId)}` + (logFrom',
      to: 'const url = `/api/jobs/${jobId}` + (logFrom',
    },
  ],
}
