/* Этап 5, порция 5.5в: удаление клипа с «Отменить» (features/clips/clipDeletes).

   Что сверяется: удаление целиком, как его видит страница. Старая сторона —
   legacy.js на 9448f68 (конец 5.5б): ожидание, запрос и ответ жили там же, в
   PENDING_DELETES, GONE_CLIPS и deleteOwner. Новая — legacy.js рабочей копии,
   где они в модуле, а requestClipDelete, undoClipDelete и setDeleteOwner — его
   проводка к странице.

   Случай — последовательность шагов: нажать «удалить» (с плитки или в окне),
   «Отменить», сработал таймер, ответы сервера пришли, вошёл человек (первый
   известный отпечаток — как loadAccount в legacy.js — или смена), на экране
   другой прогон, окно клипа открыто на другом клипе, удалять стало нельзя.
   Ответ сервера бывает отложен: пока он идёт, можно сменить человека и прогон.
   Ответы — эталоны frontend/test/fixtures/api/m/clips/ (DELETE), случайные
   статусы и тела, обрыв сети.

   Журнал: всё, что страница сделала (колода, окно, фокус, сообщения и их
   снятие, таймеры, запрос, вход), — по шагам. После случая: какие клипы
   скрыты в каждом из прогонов и что осталось в последнем ответе. */

import fs from 'node:fs'
import path from 'node:path'
import { FRONTEND_DIR } from '../lib/source.mjs'
import { stageOver } from '../lib/stage.mjs'

/** @typedef {import('../lib/observe.mjs').Rng} Rng */

const FIXTURES_DIR = path.join(FRONTEND_DIR, 'test', 'fixtures', 'api', 'm', 'clips')
const DELETE_FIXTURES = fs.readdirSync(FIXTURES_DIR).filter(name => name.endsWith('.json')).sort()
  .map(name => JSON.parse(fs.readFileSync(path.join(FIXTURES_DIR, name), 'utf8')))
  .filter(fixture => fixture.meta.route.startsWith('DELETE '))
  .map(fixture => ({ status: fixture.response.status,
    text: fixture.response.body === null ? null : JSON.stringify(fixture.response.body) }))
if (!DELETE_FIXTURES.length) throw new Error(`В ${FIXTURES_DIR} нет эталонов удаления`)

const NO_BODY = new Set([204, 205, 304])
const STATUSES = [200, 204, 400, 401, 403, 404, 409, 410, 422, 429, 500, 502, 503]
const BODIES = ['', 'null', '{}', '{"detail":null}', '{"detail":{"code":"render_pending"}}',
  '{"detail":{"code":"run_active"}}', '{"detail":{"code":5}}', '<html>502</html>', '{"detail":{"co']

/** Ответ, у которого журнал видит чтение тела: причина отказа читается после того, как клип вернулся. */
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

const JOBS = ['job-1', 'job-2', 'ж 1']
const KEYS = ['u1', 'u2', 'clip_3.mp4', 'ж б', 'a:b']
const OWNERS = ['anna', 'boris', null, undefined, '']

/** @param {Rng} r */
function genAnswer(r) {
  const k = r.f()
  /** @type {Record<string, unknown>} */
  const answer = { deferred: r.chance(0.35) }
  if (k < 0.08) answer.fail = r.pick(['sync', 'async'])
  else if (k < 0.7) Object.assign(answer, r.pick(DELETE_FIXTURES))
  else {
    answer.status = r.pick(STATUSES)
    answer.text = NO_BODY.has(/** @type {number} */ (answer.status)) ? null : r.pick(BODIES)
  }
  return answer
}

/** @param {Rng} r */
function genClips(r) {
  return Array.from({ length: 1 + r.int(4) }, () => {
    const key = r.pick(KEYS)
    return r.chance(0.6) ? { uid: key, clip: `clip_${key}.mp4` } : { clip: key }
  })
}

/** @param {Rng} r */
function genStep(r) {
  const k = r.f()
  if (k < 0.3) return ['press', r.chance(0.9) ? r.pick(KEYS) : r.pick(['', null]), r.chance(0.7)]
  if (k < 0.5) return ['fire', r.int(5)]
  if (k < 0.62) return ['undo', r.chance(0.85) ? `${r.pick(JOBS)}:${r.pick(KEYS)}` : r.pick(['x', '', 'job-1:'])]
  if (k < 0.72) return ['settle']
  if (k < 0.78) return ['owner', r.pick(OWNERS)]
  if (k < 0.83) return ['know', r.pick(OWNERS)]
  if (k < 0.88) return ['job', r.weighted([[r.pick(JOBS), 6], [null, 1]])]
  if (k < 0.95) return ['stage', r.chance(0.6), r.pick(['a', 'b', 'c', null])]
  return ['allow', r.chance(0.7)]
}

/** @type {import('../lib/engine.mjs').Slice} */
export default {
  id: 14,
  title: 'удаление клипа с «Отменить» (features/clips/clipDeletes)',
  base: '9448f68',
  modules: ['features/clips/clipManagePage.ts', 'features/clips/clipDeletePage.ts', 'shared/api/clipOps.ts'],
  directModules: ['features/clips/clipRules.ts', 'features/clips/clipDeletes.ts', 'features/clip-editor/stageController.ts'],
  runSnapshot: true,
  editorSession: true,
  oldModules: ['features/clips/clipRules.ts', 'shared/api/clipOps.ts'],
  functions: ['requestClipDelete', 'undoClipDelete', 'setDeleteOwner'],
  helpers: ['clipHidden', 'clipDeletePorts', 'stageKeys', 'stageKey'],
  oldHelpers: ['clipHidden', 'commitClipDelete'],
  async: true,
  hostScope(side) {
    const realFetch = globalThis.fetch
    const realError = console.error
    globalThis.fetch = /** @type {typeof fetch} */ ((...args) => side.cur.fetch(...args))
    console.error = (...args) => { side.cur.log.push(['console.error', String(args[0])]) }
    return () => {
      globalThis.fetch = realFetch
      console.error = realError
    }
  },
  stubs(tools) {
    const cur = tools.cur
    const old = tools.kind === 'old'
    const note = (/** @type {unknown[]} */ ...entry) => { cur.log.push(entry) }
    /** @type {Record<string, any>} */
    const box = {
      createClipDeletes: (...args) => tools.exported('createClipDeletes')(...args),
      createStageController: (...args) => tools.exported('createStageController')(...args),
      clipServerKey: (...args) => tools.exported('clipServerKey')(...args),
      DELETE_DELAY: 5000,
      console: { error: (/** @type {unknown} */ what) => note('console.error', String(what)) },
      manageAllowed: () => { note('manageAllowed'); return cur.allowed },
      $: (/** @type {string} */ id) => (id === 'clipStage' ? cur.dialog : null),
      stageCard: (/** @type {string} */ key) => cur.cards[key] ?? null,
      openStage: (/** @type {string} */ key) => { note('openStage', key); box.STAGE_KEY = key },
      closeStage: () => { note('closeStage'); cur.dialog = { open: false } },
      deckStore: {
        neighbour: (/** @type {string} */ key) => { note('neighbour', key); return cur.neighbours[key] ?? '' },
        focus: (/** @type {string} */ key) => note('focus', key),
      },
      currentTr: () => { note('currentTr'); return {} },
      t: (/** @type {unknown} */ _tr, /** @type {string} */ key, /** @type {string} */ fallback) => { note('t', key); return fallback },
      showClipToast: (/** @type {string} */ text, /** @type {unknown} */ options) => {
        const id = ++cur.toasts
        note('showClipToast', id, text, options)
        return { remove: () => note('toast.remove', id) }
      },
      setTimeout: (/** @type {() => unknown} */ fn, /** @type {number} */ ms) => {
        cur.timers.push(fn)
        note('setTimeout', cur.timers.length - 1, ms)
        return cur.timers.length - 1
      },
      clearTimeout: (/** @type {unknown} */ id) => { note('clearTimeout', id); cur.timers[/** @type {number} */ (id)] = null },
      renderClips: (/** @type {any[]} */ clips, /** @type {unknown} */ partial) =>
        note('renderClips', clips.filter(c => !box.clipHidden(c)).map(c => box.clipServerKey(c)), partial),
      askToSignIn: () => note('askToSignIn'),
      deleteRefusalText: (/** @type {unknown} */ code) => { note('deleteRefusalText', code); return 'D:' + String(code) },
      // Шаги случая. «know» — то, что legacy.js делает, когда загрузился
      // аккаунт (loadAccount): первый известный отпечаток, без смены.
      //
      // Ответы приходят по одному. Старая функция жила в песочнице, а модуль
      // новой стороны — в основном контуре: обещания из чужого контура ждут
      // на несколько микрозадач дольше, и порядок двух ответов, пришедших в
      // одну микрозадачу, зависел бы от стенда, а не от кода. На странице
      // ответ приходит своей задачей — так и здесь: сработавший таймер
      // доходит либо до конца, либо до отложенного ответа сервера, и только
      // потом идёт следующий шаг.
      async runFlow(/** @type {any[][]} */ steps) {
        const finish = (/** @type {Promise<unknown>} */ done) =>
          done.then(() => undefined, (/** @type {unknown} */ e) => note('rejected', String(e)))
        const fire = async (/** @type {number} */ index) => {
          const fn = cur.timers[index]
          cur.timers[index] = null
          if (!fn) return
          const before = cur.waiting.length
          const done = Promise.resolve(fn())
          if (cur.waiting.length > before) cur.waiting[cur.waiting.length - 1].done = done
          else await finish(done)
        }
        const settle = async () => {
          while (cur.waiting.length) {
            const next = cur.waiting.shift()
            next.release()
            await finish(next.done ?? Promise.resolve())
          }
        }
        for (const [kind, a, b] of steps) {
          note('step', kind, a, b)
          if (kind === 'press') box.requestClipDelete(a, b)
          else if (kind === 'undo') box.undoClipDelete(a)
          else if (kind === 'fire') await fire(a)
          else if (kind === 'settle') await settle()
          else if (kind === 'owner') box.setDeleteOwner(a)
          else if (kind === 'know') {
            if (old) { if (box.deleteOwner === undefined) box.deleteOwner = a }
            else box.clipDeletes.knowOwner(a)
          } else if (kind === 'job') box.CURRENT_JOB = a
          else if (kind === 'stage') { cur.dialog = { open: a }; box.STAGE_KEY = b }
          else if (kind === 'allow') cur.allowed = a
        }
        // Таймеры, которые так и не сработали, срабатывают в конце: «Отменить»
        // истекло — что ушло на сервер и что видно после.
        note('end')
        for (let index = 0; index < cur.timers.length; index++) await fire(index)
        await settle()
      },
    }
    return box
  },
  cases: {
    deleteFlow(r, env) {
      const { world, cur } = env
      const clips = genClips(r)
      const job = r.pick(JOBS)
      const cards = Object.fromEntries(['a', 'b', 'c'].map(key => [key, { dataset: { serverKey: r.pick(KEYS) } }]))
      const neighbours = Object.fromEntries(KEYS.map(key => [key, r.chance(0.5) ? r.pick(KEYS) : '']))
      const answers = Array.from({ length: 8 }, () => genAnswer(r))
      const steps = Array.from({ length: 1 + r.int(12) }, () => genStep(r))
      const owner = r.pick([undefined, undefined, 'anna'])
      Object.assign(world, { CURRENT_JOB: job, LAST_CLIPS: clips.map(c => ({ ...c })), LAST_PARTIAL: r.pick([false, true]),
        STAGE_KEY: r.pick(['a', 'b', null]), STAGE_KEYS: ['a', 'b', 'c'] })
      if (env.side === 'old') Object.assign(world, { PENDING_DELETES: new Map(), GONE_CLIPS: new Set(), deleteOwner: owner })
      else {
        world.clipDeletes = world.createClipDeletes(world.clipDeletePorts())
        world.clipDeletes.knowOwner(owner)
        // Куда уходит окно после удаления открытого клипа — stageController (6.3г).
        world.stage = stageOver(world)
      }
      Object.assign(cur, { allowed: r.chance(0.92), dialog: { open: r.chance(0.3) }, cards, neighbours,
        timers: [], waiting: [], toasts: 0, fetches: 0 })
      cur.fetch = (/** @type {unknown} */ url, /** @type {any} */ init) => {
        cur.log.push(['fetch', url, init?.method])
        const answer = answers[cur.fetches++ % answers.length]
        if (answer.fail === 'sync') throw new TypeError('Failed to fetch')
        const reply = () => answer.fail ? Promise.reject(new TypeError('Failed to fetch'))
          : Promise.resolve(new LoggedResponse(/** @type {string | null} */ (answer.text), /** @type {number} */ (answer.status), cur))
        if (!answer.deferred) return reply()
        return new Promise((resolve, reject) => { cur.waiting.push({ release: () => reply().then(resolve, reject) }) })
      }
      return {
        fn: 'runFlow',
        args: [steps],
        input: { clips, job, owner, cards, neighbours, answers, steps, allowed: cur.allowed, dialog: cur.dialog },
        watch: null,
        after: () => {
          const now = world.CURRENT_JOB
          const hidden = Object.fromEntries(JOBS.map(id => {
            world.CURRENT_JOB = id
            return [id, clips.map(c => world.clipHidden(c))]
          }))
          world.CURRENT_JOB = now
          return { hidden, LAST_CLIPS: world.LAST_CLIPS, CURRENT_JOB: now }
        },
      }
    },
  },
  tags: (_label, obs) => {
    const seen = new Set()
    for (const entry of /** @type {any[]} */ (obs.log[1])) {
      const name = entry[1]?.[0]?.[1]
      if (['fetch', 'askToSignIn', 'deleteRefusalText', 'focus', 'openStage', 'closeStage', 'clearTimeout'].includes(name)) seen.add(name)
    }
    return [...seen]
  },
  mutations: [
    // --- shared/api/clipOps.ts (до 5.5в — в срезе 5)
    {
      id: 'ops-delete-404-refused',
      file: 'shared/api/clipOps.ts',
      from: '(res.status === 204 || res.status === 404)',
      to: '(res.status === 204)',
    },
    {
      id: 'ops-delete-reads-reason-early',
      file: 'shared/api/clipOps.ts',
      from: '  let code: Promise<string> | undefined\n',
      to: '  let code: Promise<string> | undefined = refusalCode(res)\n',
    },
    // --- features/clips/clipDeletes.ts
    { id: 'deletes-owner-change-ignored', file: 'features/clips/clipDeletes.ts',
      from: 'if (by !== owner) {', to: 'if (false) {' },
    { id: 'deletes-first-owner-is-change', file: 'features/clips/clipDeletes.ts',
      from: 'const changed = owner !== undefined && next !== owner', to: 'const changed = next !== owner' },
    { id: 'deletes-gone-other-run-redraws', file: 'features/clips/clipDeletes.ts',
      from: '      if (here) {\n        deps.drop', to: '      if (true) {\n        deps.drop' },
    { id: 'deletes-refusal-other-run-redraws', file: 'features/clips/clipDeletes.ts',
      from: '    if (here) deps.rerender()', to: '    deps.rerender()' },
    { id: 'deletes-undo-other-run', file: 'features/clips/clipDeletes.ts',
      from: "if (pkey.slice(0, sep) !== deps.job()) return ''", to: '' },
    { id: 'deletes-twice', file: 'features/clips/clipDeletes.ts',
      from: 'return pending.has(pkey) || gone.has(pkey)', to: 'return pending.has(pkey)' },
    { id: 'deletes-signin-silent', file: 'features/clips/clipDeletes.ts',
      from: "if (reply.kind === 'signin') { deps.signIn(); return }", to: "if (reply.kind === 'signin') { return }" },
    { id: 'deletes-delay', file: 'features/clips/clipDeletes.ts',
      from: 'deps.delay)', to: '0)' },
    { id: 'deletes-toast-stays', file: 'features/clips/clipDeletes.ts',
      from: '    waiting.toast.remove()\n    // Пока', to: '    // Пока' },
    { id: 'deletes-neighbour-focus-lost', file: 'features/clips/clipDeletePage.ts',
      from: '  if (neighbourKey) ports.focus(neighbourKey)', to: '' },
    { id: 'deletes-owner-change-no-redraw', file: 'features/clips/clipDeletePage.ts',
      from: 'if (ports.setOwner(owner) && ports.job()) ports.rerender()', to: 'if (ports.setOwner(owner) && false) ports.rerender()' },
    // --- features/clip-editor/stageController.ts (6.3г)
    { id: 'stage-leave-other-clip', file: 'features/clip-editor/stageController.ts',
      from: "if (!card || card.dataset.serverKey !== serverKey) return", to: 'if (!card) return' },
    { id: 'stage-leave-same-clip-next', file: 'features/clip-editor/stageController.ts',
      from: 'return other && other.dataset.serverKey !== serverKey', to: 'return other' },
    { id: 'stage-leave-backwards', file: 'features/clip-editor/stageController.ts',
      from: 'keys.slice(at + 1).concat(keys.slice(0, at))', to: 'keys.slice(0, at).reverse().concat(keys.slice(at + 1).reverse())' },
    { id: 'stage-leave-last-stays', file: 'features/clip-editor/stageController.ts',
      from: '    if (next) open(next)\n    else close()', to: '    if (next) open(next)' },
    { id: 'deletes-drop-keeps-clip', file: 'legacy.js',
      from: 'drop: serverKey => runSnapshot.dropClip(serverKey),', to: 'drop: () => {},' },
  ],
}
