/* Срез 5: запросы к клипам прогона (shared/api/clipOps, shared/api/http).

   Что сверяется: пять асинхронных функций. commitClipDelete, requestClipOps и
   requestClipReplace — те, из которых вынесены запросы; requestClipAdd и
   pickMoment — места вызова requestClipOps, в которых адрес дорезки теперь
   берётся из модуля. Все пять остались в legacy.js (на новой стороне — вырезаны
   оттуда же, из рабочей копии); сам запрос, его адрес, заголовки, тело и разбор
   ответа — в модулях.

   fetch. Модули грузятся в основном контуре, а не в песочнице, поэтому на время
   каждого случая подменяются глобальные fetch и console.error (hostScope), а
   в песочнице стоят заглушки с тем же именем: оба пути пишут в один журнал.
   Журнал: вызов fetch (адрес и init), чтение тела (json), запись в консоль,
   вызовы страницы (renderClips, showClipToast, askToSignIn, …) и снятие
   сообщения «Отменить». По журналу видно не только что вызвали, но и в каком
   порядке: тело отказа на удаление читается после того, как клип вернулся на
   место, а не раньше.

   Ответы сервера. Настоящие Response: ответы из эталонов
   frontend/test/fixtures/api/m/clips/ (статус и тело как сняты — для своего
   маршрута и для чужого), настоящий статус с испорченным телом, случайный
   статус и тело (не JSON, пустое, обрезанное, JSON null и примитивы), обрыв
   сети (fetch бросает сразу или отклоняет обещание, причиной бывает не только
   ошибка). Иногда, пока идёт запрос, человек переключается на другой прогон.
   Входы: ключи и прогоны с пробелами, кириллицей, «?», «#», «%» и одиночными
   суррогатами (encodeURIComponent бросает), тела запросов, которые не
   собираются в JSON (цикл, BigInt, toJSON с исключением), заголовки режима
   разработчика, которые мешают Content-Type или бросают. */

import fs from 'node:fs'
import path from 'node:path'
import { FRONTEND_DIR } from '../lib/source.mjs'

/** @typedef {import('../lib/observe.mjs').Rng} Rng */
/** @typedef {import('../lib/engine.mjs').Env} Env */

// --- Эталоны ответов -------------------------------------------------------

const FIXTURES_DIR = path.join(FRONTEND_DIR, 'test', 'fixtures', 'api', 'm', 'clips')

/** @type {{ route: string, scenario: string, status: number, text: string | null }[]} */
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
      text: body === null ? null : JSON.stringify(body),
    }
  })
const DELETE_FIXTURES = FIXTURES.filter((f) => f.route.startsWith('DELETE '))
const OPS_FIXTURES = FIXTURES.filter((f) => f.route.startsWith('POST '))
const ACCEPTED_FIXTURES = OPS_FIXTURES.filter((f) => f.status === 202)
if (!DELETE_FIXTURES.length || !ACCEPTED_FIXTURES.length) throw new Error(`В ${FIXTURES_DIR} нет эталонов клипов`)

const STATUSES = [200, 201, 202, 202, 204, 205, 301, 304, 400, 401, 401, 402, 403, 404, 404, 405, 409, 410, 413, 422, 429, 500, 501, 502, 503, 504, 599]
/** Тела, которых нет в эталонах: не JSON, пустые, обрезанные, примитивы, странные detail и ops. */
const ODD_BODIES = [
  '', ' ', 'null', '0', '""', 'false', 'true', '[]', '{}', '5', '"Нужно войти"',
  '{"detail":null}', '{"detail":""}', '{"detail":0}', '{"detail":"строка"}', '{"detail":{}}',
  '{"detail":{"code":""}}', '{"detail":{"code":5}}', '{"detail":{"code":"run_active"}}', '{"detail":[{"msg":"x"}]}',
  '<html><body>502 Bad Gateway</body></html>', 'Internal Server Error', '{"detail":{"co',
  '{"extension_id":"e1"}', '{"ops":[],"extension_id":"e1"}', '{"ops":null}', '{"ops":5}', '{"ops":[null,1,"x"]}',
  '{"ops":[{"id":"a","state":"pending"}],"extension_id":7}', '\u0000', 'ключ',
]
/** Статусы, при которых у Response не может быть тела. */
const NO_BODY = new Set([204, 205, 304])

/** Ответ, у которого журнал видит чтение тела. */
class LoggedResponse extends Response {
  #cur
  /** @param {string | null} text @param {number} status @param {{ log: unknown[] }} cur */
  constructor(text, status, cur) {
    super(text, { status })
    this.#cur = cur
  }

  json() {
    this.#cur.log.push(['json'])
    return super.json()
  }
}

/**
 * Что ответит сервер на этот случай: данные, без функций, чтобы их можно было
 * напечатать при расхождении.
 * @param {Rng} r
 * @param {'delete' | 'ops'} family
 */
function genAnswer(r, family) {
  const own = family === 'delete' ? DELETE_FIXTURES : OPS_FIXTURES
  const k = r.f()
  /** @type {Record<string, unknown>} */
  const answer = {}
  if (k < 0.07) {
    answer.fail = r.pick(['sync', 'async'])
    answer.error = r.pick([() => new TypeError('Failed to fetch'), () => 'boom', () => undefined, () => null, () => ({ code: 1 })])()
  } else {
    let status
    let text
    if (k < 0.65) {
      // Принятая дорезка (202) нужна чаще других: за ней идёт всё состояние страницы.
      const pool = family === 'ops' && r.chance(0.3) ? ACCEPTED_FIXTURES : r.chance(0.12) ? FIXTURES : own
      const f = r.pick(pool)
      status = f.status
      text = f.text
    } else if (k < 0.85) {
      status = r.pick(STATUSES)
      text = r.pick(ODD_BODIES)
    } else {
      status = r.pick(own).status
      text = r.pick(ODD_BODIES)
    }
    answer.status = status
    answer.text = NO_BODY.has(status) ? null : text
  }
  // Пока идёт запрос, человек ушёл в другой прогон.
  if (r.chance(0.12)) answer.switchTo = r.pick(['job-OTHER', null, undefined, ''])
  return answer
}

/** @param {Record<string, any>} answer @param {Env} env */
function makeFetch(answer, env) {
  return (/** @type {unknown} */ url, /** @type {unknown} */ init) => {
    env.cur.log.push(['fetch', url, init])
    if ('switchTo' in answer) env.world.CURRENT_JOB = answer.switchTo
    if (answer.fail === 'sync') throw answer.error
    if (answer.fail === 'async') return Promise.reject(answer.error)
    return Promise.resolve(new LoggedResponse(answer.text, answer.status, env.cur))
  }
}

// --- Входы -----------------------------------------------------------------

const JOBS = ['job-1', 'job-2', 'ж 1', 'a/b', 'x?y#z', '', 'job:1', '0', 'null', 'a b']
const KEYS = ['u1', 'u2', 'clip_1.mp4', 'clip_2_старый.mp4', 'a b', 'x/y?z#w', '100%', '%E0', '', '0', 'ж', 'a:b', '\ud800', 'a\udfffb']
const CANDIDATES = [undefined, undefined, null, '', 'm7', 'c4', 0, '0', 'ж', 'a b']
const CLIP_ADD = '/clips'

/** encodeURIComponent, который не бросает: для того, чтобы построить путь в данных случая. */
const safe = (/** @type {string} */ s) => {
  try {
    return encodeURIComponent(s)
  } catch {
    return s
  }
}

/** @param {Rng} r @param {unknown} key */
function genLastClips(r, key) {
  if (r.chance(0.04)) return r.pick([null, undefined, 'abc', {}])
  /** @type {unknown[]} */
  const clips = []
  for (let i = r.int(5); i > 0; i--) {
    if (r.chance(0.1)) clips.push(r.pick([null, undefined, '', 'x']))
    else if (r.chance(0.5)) clips.push({ uid: r.chance(0.5) ? key : r.pick(KEYS) })
    else clips.push({ clip: r.chance(0.4) ? key : r.pick(KEYS) })
  }
  return clips
}

/** @param {Rng} r */
function genExtension(r) {
  const k = r.f()
  if (k < 0.35) return null
  if (k < 0.4) return undefined
  /** @type {Record<string, unknown>} */
  const ext = {}
  if (r.chance(0.8)) ext.status = r.pick(['queued', 'running', 'running', 'done', 'error', '', undefined, null])
  if (r.chance(0.85)) {
    ext.ops = Array.from({ length: r.int(4) }, () => ({
      id: r.pick(['a', 'b', 'c', 'op1']),
      op: r.pick(['add', 'replace']),
      state: r.pick(['pending', 'working', 'done', 'failed']),
      target: r.pick([null, 'u1']),
    }))
  }
  if (r.chance(0.3)) ext.id = 'e0'
  return ext
}

/** Заголовки режима разработчика: пустые, настоящие, мешающие Content-Type, мусор и сбой. @param {Rng} r */
function genDev(r) {
  const k = r.f()
  if (k < 0.45) return { value: {} }
  if (k < 0.75) return { value: { 'X-Peakclip-Dev': '1' } }
  if (k < 0.82) return { value: { 'Content-Type': 'text/plain' } }
  if (k < 0.87) return { value: null }
  if (k < 0.91) return { value: undefined }
  if (k < 0.94) return { value: 'ab' }
  return { throws: true, error: r.pick([new Error('режим разработчика не прочитан'), 'storage']) }
}

/** Тело запроса дорезки: настоящее, пустое и такое, которое в JSON не собирается. @param {Rng} r */
function genBody(r) {
  const k = r.f()
  if (k < 0.3) return { count: r.pick([1, 2, 20, 0, -1, 3.5, NaN, '2', null]) }
  if (k < 0.45) return { candidate_id: r.pick(['m7', 'c4', '', null, undefined, 5]) }
  if (k < 0.55) return {}
  if (k < 0.6) return undefined
  if (k < 0.64) return null
  if (k < 0.68) {
    /** @type {Record<string, unknown>} */
    const loop = {}
    loop.self = loop
    return loop
  }
  if (k < 0.71) return { big: 1n }
  if (k < 0.74) return { toJSON() { throw new Error('toJSON сломан') } }
  if (k < 0.77) return { toJSON: () => ({ count: 4 }) }
  if (k < 0.8) return 'строка'
  if (k < 0.83) return [1, 2]
  if (k < 0.85) return () => 1
  return { count: 1 }
}

/** Ответ без функций: то, что печатается как «вход» при расхождении. @param {Record<string, unknown>} answer */
const printable = (answer) => ({ ...answer, error: answer.error })

/**
 * Состояние страницы и ответ сервера — общие для всех функций среза. Всё, что
 * зависит от стороны (журнал, песочница), берётся из env; случайные значения
 * строятся одинаково на обеих сторонах.
 * @param {Rng} r @param {Env} env @param {'delete' | 'ops'} family @param {unknown} job @param {unknown} key
 */
function common(r, env, family, job, key) {
  const { cur, world } = env
  const answer = genAnswer(r, family)
  cur.fetch = makeFetch(answer, env)
  cur.extendAllowed = r.weighted([[true, 9], [false, 1], [0, 0.2], [undefined, 0.2]])
  cur.replaceAllowed = r.weighted([[true, 9], [false, 1], [1, 0.2], [null, 0.2]])
  cur.replacing = new Set(r.chance(0.15) ? [key] : [])
  cur.hidden = r.weighted([[false, 9], [true, 1], [0, 0.2], ['x', 0.1]])
  cur.dev = genDev(r)
  cur.tr = r.pick([{}, {}, {}, { js_ops_added: 'Добавлено' }])
  cur.field = null
  Object.assign(world, {
    CURRENT_JOB: job,
    LAST_CLIPS: genLastClips(r, key),
    LAST_PARTIAL: r.pick([false, false, true, undefined, 0, 'x']),
    PENDING_DELETES: new Map(),
    GONE_CLIPS: new Set(),
    EXTENSION: genExtension(r),
    OP_STATES: new Map(r.chance(0.5) ? [['a', 'pending']] : []),
    EXT_SEEN: r.pick(['', 'sig']),
    MOMENTS_LIST: null,
    // Появились после 36d452c: отпечаток вошедшего (удаление снимается только
    // при смене человека, здесь он не меняется) и замены в пути (после вызова
    // набор обязан снова быть пустым — сверяется снимком).
    deleteOwner: 'owner',
    REPLACE_SENDING: new Set(),
  })
  cur.initialOps = Array.isArray(world.EXTENSION?.ops) ? [...world.EXTENSION.ops] : []
  cur.initialOpStates = new Map(world.OP_STATES)
  return answer
}

/** Состояние страницы, которое функции могли изменить, — читается после вызова. @param {Env} env */
const snapshot = (env) => () => {
  const w = env.world
  return {
    PENDING_DELETES: w.PENDING_DELETES, GONE_CLIPS: w.GONE_CLIPS, LAST_CLIPS: w.LAST_CLIPS, LAST_PARTIAL: w.LAST_PARTIAL,
    CURRENT_JOB: w.CURRENT_JOB, EXTENSION: w.EXTENSION, OP_STATES: w.OP_STATES, EXT_SEEN: w.EXT_SEEN, MOMENTS_LIST: w.MOMENTS_LIST,
    REPLACE_SENDING: w.REPLACE_SENDING,
  }
}

/** @type {Record<string, (r: Rng, env: Env) => import('../lib/engine.mjs').Made>} */
const cases = {
  commitClipDelete(r, env) {
    const jobId = r.pick(JOBS)
    const key = r.pick(KEYS)
    const pkey = r.chance(0.85) ? `${jobId}:${key}` : r.pick(['job-1:u1', 'x', ''])
    const page = r.weighted([[jobId, 8], ['job-OTHER', 2], [null, 0.4], [undefined, 0.3], ['', 0.3]])
    const answer = common(r, env, 'delete', page, key)
    const pending = new Map()
    const mode = r.f()
    if (mode < 0.86) pending.set(pkey, { timer: 7, toast: { remove: () => env.cur.log.push(['toast.remove']) } })
    else if (mode < 0.89) pending.set(pkey, { timer: 7, toast: {} })
    else if (mode < 0.92) pending.set(pkey, { timer: 7 })
    // иначе записи нет: успели отменить
    if (r.chance(0.2)) pending.set('other:key', { timer: 1, toast: { remove: () => {} } })
    env.world.PENDING_DELETES = pending
    if (r.chance(0.2)) env.world.GONE_CLIPS.add(pkey)
    return { args: [pkey, jobId, key], input: { pkey, jobId, key, page, answer: printable(answer) }, after: snapshot(env) }
  },

  requestClipOps(r, env) {
    const job = r.weighted([...JOBS.map((j) => /** @type {[unknown, number]} */ ([j, 1])), [null, 0.5], [undefined, 0.3], [5, 0.2]])
    const key = r.pick(KEYS)
    const answer = common(r, env, 'ops', job, key)
    const route = r.weighted([[CLIP_ADD, 4], [`/clips/${safe(key)}/replace`, 3], ['', 0.4], ['/x?y=1', 0.4], [null, 0.3], [undefined, 0.3], [5, 0.2], [Symbol('p'), 0.15]])
    const body = genBody(r)
    return { args: [route, body], input: { route, body, job, answer: printable(answer) }, after: snapshot(env) }
  },

  requestClipReplace(r, env) {
    const job = r.weighted([...JOBS.map((j) => /** @type {[unknown, number]} */ ([j, 1])), [null, 0.3]])
    const key = r.weighted([...KEYS.map((k) => /** @type {[unknown, number]} */ ([k, 1])), [null, 0.3], [undefined, 0.3], [0, 0.2]])
    const answer = common(r, env, 'ops', job, key)
    const candidate = r.pick(CANDIDATES)
    const args = r.chance(0.3) ? [key] : [key, candidate]
    return { args, input: { args, job, answer: printable(answer) }, after: snapshot(env) }
  },

  requestClipAdd(r, env) {
    const job = r.weighted([...JOBS.map((j) => /** @type {[unknown, number]} */ ([j, 1])), [null, 0.3]])
    const answer = common(r, env, 'ops', job, 'u1')
    env.cur.field = r.chance(0.08) ? null : { value: r.pick(['1', '2', '20', '25', '0', '-3', 'abc', '', '3.7', ' 4 ', '1e2', undefined, 5]) }
    const button = r.weighted([[{ disabled: false }, 8], [{ disabled: true }, 1], [null, 1], [undefined, 0.5]])
    return { args: [button], input: { job, field: env.cur.field, button, answer: printable(answer) }, after: () => ({ ...snapshot(env)(), button }) }
  },

  pickMoment(r, env) {
    const job = r.weighted([...JOBS.map((j) => /** @type {[unknown, number]} */ ([j, 1])), [null, 0.3]])
    const answer = common(r, env, 'ops', job, 'u1')
    const note = (/** @type {unknown[]} */ ...entry) => { env.cur.log.push(entry) }
    const field = r.chance(0.1) ? null : { value: r.pick(['u1', '', 'clip_2_старый.mp4', 'ж', 'a b']), focus: () => note('field.focus') }
    const controls = Array.from({ length: r.int(3) }, () => ({ disabled: false }))
    const row = r.chance(0.06) ? null : {
      dataset: { candidateId: r.pick(['c7', 'm7', '', undefined, '5']) },
      querySelector: (/** @type {string} */ sel) => { note('row.querySelector', sel); return field },
      querySelectorAll: (/** @type {string} */ sel) => { note('row.querySelectorAll', sel); return controls },
    }
    const button = { closest: (/** @type {string} */ sel) => { note('button.closest', sel); return row } }
    const kind = r.pick(['replace', 'add', 'add', 'other', undefined])
    env.world.MOMENTS_LIST = r.chance(0.6) ? [{ candidate_id: 'c7' }, { candidate_id: 'm7' }, { candidate_id: 5 }] : null
    return {
      args: [button, kind],
      input: { job, kind, row, field, controls, answer: printable(answer) },
      after: () => ({ ...snapshot(env)(), controls, field }),
    }
  },
}

/** Ветки, которые прошёл случай: по записям журнала. */
const SHOWN_IN_REPORT = new Set(['json', 'console.error', 'askToSignIn', 'showClipToast', 'clipOpsRefusal', 'deleteRefusalText', 'renderClips', 'watchExtension', 'renderMomentList', 'toast.remove'])

/** @type {import('../lib/engine.mjs').Slice} */
export default {
  id: 5,
  title: 'запросы к клипам прогона (shared/api/clipOps, shared/api/http)',
  base: '36d452c',
  modules: ['features/clips/clipRules.ts', 'shared/api/clipOps.ts'],
  oldModules: ['features/clips/clipRules.ts'],
  functions: ['commitClipDelete', 'requestClipOps', 'requestClipReplace', 'requestClipAdd', 'pickMoment'],
  async: true,
  hostScope(side) {
    const realFetch = globalThis.fetch
    const realError = console.error
    globalThis.fetch = /** @type {typeof fetch} */ ((...args) => side.cur.fetch(...args))
    console.error = (...args) => { side.cur.log.push(['console.error', ...args]) }
    return () => {
      globalThis.fetch = realFetch
      console.error = realError
    }
  },
  stubs(tools) {
    const cur = tools.cur
    const rawT = tools.realFunction('t')
    const note = (/** @type {unknown[]} */ ...entry) => { cur.log.push(entry) }
    return {
      console: { error: (/** @type {unknown[]} */ ...args) => note('console.error', ...args) },
      fetch: (/** @type {unknown[]} */ ...args) => cur.fetch(...args),
      Date: { now: () => 1700000000000 },
      $: (/** @type {string} */ id) => { note('$', id); return cur.field },
      currentTr: () => { note('currentTr'); return cur.tr },
      t: (/** @type {any} */ tr, /** @type {string} */ key, /** @type {unknown} */ fallback) => { note('t', key, fallback); return rawT(tr, key, fallback) },
      askToSignIn: () => note('askToSignIn'),
      renderClips: (/** @type {unknown} */ clips, /** @type {unknown} */ partial) => note('renderClips', clips, partial),
      renderMomentList: (/** @type {unknown} */ list) => note('renderMomentList', list),
      showClipToast: (/** @type {unknown} */ text, /** @type {unknown} */ opts) => note('showClipToast', text, opts),
      deleteRefusalText: (/** @type {unknown} */ code) => { note('deleteRefusalText', code); return 'D:' + String(code) },
      clipOpsRefusal: (/** @type {unknown} */ status, /** @type {unknown} */ detail) => { note('clipOpsRefusal', status, detail); return 'O:' + String(status) },
      extendAllowed: () => { note('extendAllowed'); return cur.extendAllowed },
      replaceAllowed: () => { note('replaceAllowed'); return cur.replaceAllowed },
      replacingTargets: () => { note('replacingTargets'); return cur.replacing },
      clipHidden: (/** @type {unknown} */ clip) => { note('clipHidden', clip); return cur.hidden },
      devHeaders: () => {
        note('devHeaders')
        if (cur.dev.throws) throw cur.dev.error
        return cur.dev.value
      },
      watchExtension: () => note('watchExtension'),
    }
  },
  cases,
  knownDifferences: [{
    id: 'durable-clip-ops-replay',
    reason: 'P 815003f added Idempotency-Key and preserved already observed operations on replay.',
    accepted: 'The projection checks that every new POST has a nonempty key; on the old side it removes only replayed ops already present before the call and restores their prior state. All other request and UI effects are compared. Replay deduplication is covered by legacy.clips.test.ts.',
  }],
  project(_label, observed, env) {
    const log = observed.log.map(entry => {
      if (entry[0] !== 'fetch' || entry[2]?.method !== 'POST') return entry
      const headers = { ...entry[2].headers }
      if (env.side === 'new' && typeof headers['Idempotency-Key'] !== 'string') {
        throw new Error('POST операции не содержит Idempotency-Key')
      }
      delete headers['Idempotency-Key']
      return [entry[0], entry[1], { ...entry[2], headers }]
    })
    let after = observed.after
    if (env.side === 'old' && Array.isArray(after?.EXTENSION?.ops)) {
      const initial = env.cur.initialOps
      const seen = new Set(initial.map(op => op?.id))
      const added = after.EXTENSION.ops.slice(initial.length)
      const repeated = added.filter(op => seen.has(op?.id))
      if (repeated.length) {
        const states = new Map(after.OP_STATES)
        for (const op of repeated) {
          if (env.cur.initialOpStates.has(op?.id)) states.set(op?.id, env.cur.initialOpStates.get(op?.id))
          else states.delete(op?.id)
        }
        after = { ...after, EXTENSION: { ...after.EXTENSION,
          ops: [...after.EXTENSION.ops.slice(0, initial.length), ...added.filter(op => !seen.has(op?.id))] },
        OP_STATES: states }
      }
    }
    return { ...observed, after, log }
  },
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
    return ['commitClipDelete', 'requestClipOps', 'requestClipReplace']
      .filter((name) => /\bfetch\s*\(/.test(String(newSide.sandbox[name])))
      .map((name) => `в новом legacy.js ${name} сам зовёт fetch: запрос должен быть в shared/api/clipOps`)
  },
  mutations: [
    // --- clipOps.ts
    {
      id: 'ops-delete-404-refused',
      file: 'shared/api/clipOps.ts',
      from: '(res.status === 204 || res.status === 404)',
      to: '(res.status === 204)',
    },
    {
      id: 'ops-body-before-401',
      file: 'shared/api/clipOps.ts',
      from: "  if (res && res.status === 401) {\n    clearClipOpsAttempt(attempt)\n    return { kind: 'signin' }\n  }\n  const data = (await readJson(res)) as ClipOpsAnswer | null\n",
      to: "  const data = (await readJson(res)) as ClipOpsAnswer | null\n  if (res && res.status === 401) {\n    clearClipOpsAttempt(attempt)\n    return { kind: 'signin' }\n  }\n",
    },
    {
      id: 'ops-delete-reads-reason-early',
      file: 'shared/api/clipOps.ts',
      from: '  let code: Promise<string> | undefined\n',
      to: '  let code: Promise<string> | undefined = refusalCode(res)\n',
    },
    {
      id: 'ops-replace-path-not-encoded',
      file: 'shared/api/clipOps.ts',
      from: "return '/clips/' + encodeURIComponent(serverKey) + '/replace'",
      to: "return '/clips/' + serverKey + '/replace'",
    },
    // --- http.ts
    {
      id: 'http-read-json-unprotected',
      file: 'shared/api/http.ts',
      from: '  try {\n    return res ? await res.json() : null\n  } catch {\n    return null\n  }\n',
      to: '  return res ? await res.json() : null\n',
    },
  ],
}
