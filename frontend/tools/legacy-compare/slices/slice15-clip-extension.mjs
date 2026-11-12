/* Этап 5, порция 5.5г: дорезка и замена клипов (features/clips/clipExtension).

   Что сверяется: дорезка целиком, как её видит страница. Старая сторона —
   legacy.js на 4491859 (сценарий 5.5г на старом коде): дорезка, состояния
   операций, подпись опроса, замены в пути и опрос жили там же (EXTENSION,
   OP_STATES, EXT_SEEN, REPLACE_SENDING, EXT_POLLER, pollExtension). Новая —
   legacy.js рабочей копии, где они в модуле, а requestClipOps, adoptExtension,
   openOps, extensionBusy, replacingTargets, watchExtension и stopExtensionWatch
   — обёртки над ним. Срезы 5 (запросы дорезки) и 6 (опрос) сверяли эти функции
   по одной с заданным снаружи состоянием; с 5.5г состояние внутри модуля, и
   они сверяются здесь, шагами, а их поломки переехали сюда.

   Случай — последовательность шагов: «+ Ещё клип» (с разным числом в поле),
   «Заменить» (с моментом и без, дважды подряд), момент из панели («Добавить» и
   «Поставить вместо»), тик опроса, первое знакомство с прогоном (adopt без
   сообщений), ответ опроса напрямую, запуск и остановка опроса, другой прогон,
   ход времени (удержание принятой операции), окно клипа на заменяемом клипе,
   открытая панель моментов, запрет дорезки и замены. Ответы сервера бывают
   отложены: пока POST или GET идёт, можно нажать ещё раз или сменить прогон.
   POST — эталоны frontend/test/fixtures/api/m/clips/ и принятые операции со
   случайными состояниями; GET — снимки прогона со случайным набором клипов и
   дорезкой, 401, 404, 500, тело не JSON, обрыв сети.

   Журнал: всё, что страница сделала (колода с заготовками, сообщения, окно,
   вход, панель моментов, таймеры опроса, запросы и чтение тел), — по шагам.
   После случая: дорезка как есть (с удержанными операциями и их временем),
   открытые операции, занятость, заменяемые клипы, открытый клип окна. */

import fs from 'node:fs'
import path from 'node:path'
import { stageOver } from '../lib/stage.mjs'
import { FRONTEND_DIR } from '../lib/source.mjs'

/** @typedef {import('../lib/observe.mjs').Rng} Rng */

const CLIPS_DIR = path.join(FRONTEND_DIR, 'test', 'fixtures', 'api', 'm', 'clips')
const OPS_FIXTURES = fs.readdirSync(CLIPS_DIR).filter(name => name.startsWith('post__') && name.endsWith('.json')).sort()
  .map(name => JSON.parse(fs.readFileSync(path.join(CLIPS_DIR, name), 'utf8')).response)
  .filter(response => response.status !== 202)
  .map(response => ({ status: response.status, text: response.body === null ? null : JSON.stringify(response.body) }))
if (!OPS_FIXTURES.length) throw new Error(`В ${CLIPS_DIR} нет отказов дорезки`)

const NO_BODY = new Set([204, 205, 304])
const ODD = ['', 'null', '{}', '[]', '{"detail":null}', '<html>502</html>', '{"ops":null}', '{"ops":5}', '{"extension_id":"e"}', '{"clips":5}']

const JOBS = ['job-1', 'job-2']
const KEYS = ['u1', 'u2', 'x/y ж', 'n1']
const OP_IDS = ['a', 'b', 'r', 'x']
const CLIPS = KEYS.map(key => ({ uid: key, candidate_id: 'c-' + key, title: 'Клип ' + key, clip: key + '.mp4' }))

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

/** @param {Rng} r */
function genOp(r) {
  const kind = r.weighted([['add', 3], ['replace', 2]])
  return {
    id: r.pick(OP_IDS), op: kind,
    target: kind === 'replace' ? r.pick(KEYS) : null,
    candidate_id: r.pick([null, 'm1', 'm2']),
    state: r.weighted([['pending', 3], ['working', 2], ['done', 2], ['failed', 1]]),
    error: r.pick(['', '', 'Свободных моментов не осталось']),
    result_uid: r.pick([null, 'n1', 'u3']),
  }
}

/** @param {Rng} r */
function genExt(r) {
  const k = r.f()
  if (k < 0.15) return r.pick([null, undefined])
  /** @type {Record<string, unknown>} */
  const ext = { id: r.pick(['e1', 'e2']), ops: Array.from({ length: r.int(4) }, () => genOp(r)) }
  if (r.chance(0.85)) ext.status = r.pick(['queued', 'running', 'done', 'error'])
  return ext
}

/** @param {Rng} r */
function genSnapshot(r) {
  return { status: 'done', clips: CLIPS.filter(() => r.chance(0.7)), extension: genExt(r) }
}

/** POST дорезки: принято (202), отказ из эталонов, странное тело, обрыв. @param {Rng} r */
function genPost(r) {
  const k = r.f()
  /** @type {Record<string, unknown>} */
  const answer = { deferred: r.chance(0.3) }
  if (k < 0.06) answer.fail = true
  else if (k < 0.6) {
    answer.status = 202
    answer.text = JSON.stringify({ extension_id: r.pick(['e1', 'e2']), ops: Array.from({ length: 1 + r.int(2) }, () => ({ ...genOp(r), state: 'pending' })) })
  } else if (k < 0.9) Object.assign(answer, r.pick(OPS_FIXTURES))
  else {
    answer.status = r.pick([202, 400, 401, 500])
    answer.text = r.pick(ODD)
  }
  return answer
}

/** GET прогона: снимок, 401, 404, 500, не JSON, обрыв. @param {Rng} r */
function genGet(r) {
  const k = r.f()
  /** @type {Record<string, unknown>} */
  const answer = { deferred: r.chance(0.3) }
  if (k < 0.05) answer.fail = true
  else if (k < 0.8) { answer.status = 200; answer.text = JSON.stringify(genSnapshot(r)) }
  else {
    answer.status = r.pick([401, 404, 500, 200])
    answer.text = NO_BODY.has(/** @type {number} */ (answer.status)) ? null : r.pick(ODD)
  }
  return answer
}

/** @param {Rng} r */
function genStep(r) {
  const k = r.f()
  if (k < 0.16) return ['add', r.pick(['1', '2', '25', '', 'x', '0'])]
  if (k < 0.3) return ['replace', r.pick(KEYS), r.pick([null, 'm1'])]
  if (k < 0.36) return ['pick', r.pick(['add', 'replace']), r.pick(['m1', 'm2']), r.pick(['u1', 'u2', ''])]
  if (k < 0.52) return ['tick', r.int(3)]
  if (k < 0.58) return ['adopt', genExt(r)]
  if (k < 0.64) return ['apply', genSnapshot(r)]
  if (k < 0.7) return ['finish', r.weighted([['done', 3], ['failed', 1]])]
  if (k < 0.76) return ['settle']
  if (k < 0.78) return ['watch']
  if (k < 0.8) return ['stop']
  if (k < 0.83) return ['job', r.weighted([[r.pick(JOBS), 6], [null, 1]])]
  if (k < 0.87) return ['time', r.pick([1000, 16000])]
  if (k < 0.92) return ['stage', r.chance(0.6), r.pick(KEYS)]
  if (k < 0.96) return ['moments', r.chance(0.5)]
  return ['allow', r.chance(0.8), r.chance(0.8)]
}

/** @type {import('../lib/engine.mjs').Slice} */
export default {
  id: 15,
  title: 'дорезка и замена клипов (features/clips/clipExtension)',
  base: '4491859',
  modules: ['features/clips/clipRules.ts', 'features/clips/clipManagePage.ts', 'features/clips/clipExtensionPage.ts', 'shared/api/clipOps.ts', 'shared/api/jobs.ts'],
  // С 6.6г-б модель колоды импортирует renderResults, а не legacy.js.
  directModules: ['features/clips/clipExtension.ts', 'features/clips/clipOpsPage.ts', 'features/clip-editor/stageController.ts', 'features/clips/momentsPanelState.ts', 'features/clips/deckModel.ts'],
  runSnapshot: true,
  editorSession: true,
  oldModules: ['features/clips/clipRules.ts', 'shared/api/clipOps.ts', 'shared/api/jobs.ts', 'features/clips/deckModel.ts'],
  functions: ['requestClipOps', 'requestClipAdd', 'requestClipReplace', 'pickMoment', 'adoptExtension', 'applyRunUpdate',
    'announceOps', 'watchExtension', 'stopExtensionWatch', 'openOps', 'extensionBusy', 'replacingTargets', 'pendingTiles'],
  helpers: ['clipExtensionPorts', 'momentsPanelPorts', 'stageKeys', 'stageKey'],
  oldHelpers: ['pollExtension'],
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
    const note = (/** @type {unknown[]} */ ...entry) => { cur.log.push(entry) }
    /** @type {Record<string, any>} */
    const box = {
      createClipExtension: (...args) => tools.exported('createClipExtension')(...args),
      createStageController: (...args) => tools.exported('createStageController')(...args),
      createMomentsPanel: (...args) => tools.exported('createMomentsPanel')(...args),
      clipServerKey: (...args) => tools.exported('clipServerKey')(...args),
      LOCAL_OP_HOLD: 15000,
      EXT_POLL_MS: 2000,
      LOG_AT: 0,
      Date: { now: () => cur.clock },
      console: { error: (/** @type {unknown} */ what) => note('console.error', String(what)) },
      localStorage: { getItem: () => cur.lang },
      currentTr: () => ({}),
      t: (/** @type {unknown} */ _tr, /** @type {string} */ key, /** @type {string} */ fallback) => { note('t', key); return fallback },
      $: (/** @type {string} */ id) => (id === 'clipAddCount' ? cur.field : id === 'clipStage' ? cur.dialog : null),
      stageCard: (/** @type {string} */ key) => cur.cards[key] ?? null,
      openStage: (/** @type {string} */ key) => note('openStage', key),
      extendAllowed: () => { note('extendAllowed'); return cur.extend },
      replaceAllowed: () => { note('replaceAllowed'); return cur.replace },
      clipHidden: (/** @type {any} */ c) => { note('clipHidden', c?.uid); return false },
      runRules: () => ({ serviceMode: true, settled: true, comparison: false, job: box.CURRENT_JOB, union: false,
        single: false, sequential: false, deck: () => ({}) }),
      isNativeVertical: () => false,
      devHeaders: () => { note('devHeaders'); return {} },
      showClipToast: (/** @type {unknown} */ text, /** @type {unknown} */ options) => note('showClipToast', text, options),
      askToSignIn: () => note('askToSignIn'),
      clipOpsRefusal: (/** @type {unknown} */ status, /** @type {unknown} */ detail) => { note('clipOpsRefusal', status, detail); return 'O:' + String(status) },
      // С 6.2 окно идёт за заменой через третий аргумент: как настоящий
      // renderClips, заглушка отдаёт его сессии вместе с новым набором.
      renderClips: (/** @type {any[]} */ clips, /** @type {unknown} */ partial, /** @type {string | undefined} */ follow) => {
        note('renderClips', clips.map(c => box.clipServerKey(c)), partial,
          box.pendingTiles({}, clips).map((/** @type {any} */ e) => e.key))
        if (follow) box.STAGE_KEY = follow
      },
      loadMoments: () => note('loadMoments'),
      renderMomentList: (/** @type {any[]} */ list) => note('renderMomentList', list.map(m => m.candidate_id)),
      setInterval: (/** @type {() => unknown} */ fn, /** @type {number} */ ms) => {
        cur.intervals.push(fn)
        note('setInterval', cur.intervals.length, ms)
        return cur.intervals.length
      },
      clearInterval: (/** @type {number} */ id) => { note('clearInterval', id); cur.intervals[id - 1] = null },
      // Шаги случая. Ответы приходят по одному, как в срезе 14: обещания модуля
      // из основного контура ждут на несколько микрозадач дольше, чем вырезка
      // в песочнице. Шаг доходит либо до конца, либо до отложенного ответа.
      async runFlow(/** @type {any[][]} */ steps) {
        const finish = (/** @type {Promise<unknown>} */ done) =>
          done.then(() => undefined, (/** @type {unknown} */ e) => note('rejected', String(e)))
        const run = async (/** @type {() => unknown} */ fn) => {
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
        for (const [kind, a, b, c] of steps) {
          note('step', kind, kind === 'adopt' || kind === 'apply' ? '…' : a, b, c)
          if (kind === 'add') { cur.field = { value: a }; const button = { disabled: false }; await run(() => box.requestClipAdd(button)) }
          else if (kind === 'replace') await run(() => box.requestClipReplace(a, b))
          else if (kind === 'pick') {
            const controls = [{ disabled: false }]
            const field = { value: c, focus: () => note('field.focus') }
            const row = { dataset: { candidateId: b }, querySelector: () => field, querySelectorAll: () => controls }
            await run(() => box.pickMoment({ closest: () => row }, a))
            note('controls', controls.map(el => el.disabled))
          } else if (kind === 'tick') { const fn = cur.intervals[a]; if (fn) await run(fn) }
          else if (kind === 'adopt') note('adopted', box.adoptExtension(structuredClone(a), false))
          else if (kind === 'apply') box.applyRunUpdate(structuredClone(a))
          // Сервер закончил то, что у страницы открыто: замены встают на место
          // n1, добавления — в конец. Снимок строится из открытых операций
          // этой стороны: у равных сторон он один и тот же.
          else if (kind === 'finish') {
            const ops = box.openOps().map((/** @type {any} */ op) => ({ id: op.id, op: op.op, target: op.target ?? null,
              state: a, error: a === 'failed' ? 'Свободных моментов не осталось' : '', result_uid: a === 'done' ? 'n1' : null }))
            const clips = box.LAST_CLIPS.filter((/** @type {any} */ c) => !ops.some((/** @type {any} */ op) => op.target === c.uid))
            box.applyRunUpdate({ status: 'done', clips: [...clips, CLIPS[3]], extension: { id: 'e1', status: 'done', ops } })
          }
          else if (kind === 'settle') await settle()
          else if (kind === 'watch') box.watchExtension()
          else if (kind === 'stop') box.stopExtensionWatch()
          else if (kind === 'job') box.CURRENT_JOB = a
          else if (kind === 'time') cur.clock += a
          else if (kind === 'stage') { cur.dialog = { open: a }; box.STAGE_KEY = 's'; cur.cards = { s: { dataset: { serverKey: b } } } }
          else if (kind === 'moments') {
            const list = a ? [{ candidate_id: 'm1' }, { candidate_id: 'm2' }] : null
            // С 6.3б список панели держит momentsPanel страницы.
            if (!box.momentsPanel) box.MOMENTS_LIST = list
            else if (list) box.momentsPanel.show(list)
            else box.momentsPanel.close()
          }
          else if (kind === 'allow') { cur.extend = a; cur.replace = b }
        }
        note('end')
        await settle()
      },
    }
    return box
  },
  cases: {
    extensionFlow(r, env) {
      const { world, cur } = env
      const posts = Array.from({ length: 8 }, () => genPost(r))
      const gets = Array.from({ length: 10 }, () => genGet(r))
      const steps = Array.from({ length: 1 + r.int(14) }, () => genStep(r))
      const job = r.pick(JOBS)
      const lang = r.pick(['ru', 'ru', 'en', null])
      Object.assign(world, { CURRENT_JOB: job, LAST_CLIPS: CLIPS.slice(0, 3), LAST_PARTIAL: false, STAGE_KEY: null, MOMENTS_LIST: null })
      if (env.side === 'old') {
        Object.assign(world, { EXTENSION: null, OP_STATES: new Map(), EXT_POLLER: null, EXT_POLL_BUSY: false, EXT_SEEN: '',
          REPLACE_SENDING: new Set() })
      }
      Object.assign(cur, { clock: 1_000_000, lang, extend: true, replace: true, field: null, dialog: { open: false }, cards: {},
        intervals: [], waiting: [], posts: 0, gets: 0 })
      // Модуль новой стороны создаётся заново на каждый случай: время и таймеры
      // он берёт у страницы, а состояние начинается пустым, как и у старой.
      if (env.side === 'new') world.clipExtension = world.createClipExtension(world.clipExtensionPorts())
      // Панель моментов (6.3б) — тоже заново. Срез сверяет нажатия «Добавить» и
      // «Заменить», а не узел панели: порты узла и рисования здесь пустые,
      // остальные — настоящие порты страницы.
      if (env.side === 'new') {
        world.momentsPanel = world.createMomentsPanel({ ...world.momentsPanelPorts(),
          box: () => ({ hidden: false }), button: () => null, draw: () => undefined, clear: () => undefined,
          listView: () => null })
        // Что открыто в окне — stageController (6.3г).
        world.stage = stageOver(world)
      }
      cur.fetch = (/** @type {unknown} */ url, /** @type {any} */ init) => {
        const method = init?.method ?? 'GET'
        cur.log.push(['fetch', url, method, init?.body ?? null])
        const answer = method === 'GET' ? gets[cur.gets++ % gets.length] : posts[cur.posts++ % posts.length]
        const reply = () => answer.fail ? Promise.reject(new TypeError('Failed to fetch'))
          : Promise.resolve(new LoggedResponse(/** @type {string | null} */ (answer.text), /** @type {number} */ (answer.status), cur))
        if (!answer.deferred) return reply()
        return new Promise((resolve, reject) => { cur.waiting.push({ release: () => reply().then(resolve, reject) }) })
      }
      return {
        fn: 'runFlow',
        args: [steps],
        input: { job, lang, posts, gets, steps },
        watch: null,
        after: () => ({
          ext: env.side === 'old' ? world.EXTENSION : world.clipExtension.current,
          open: world.openOps(),
          busy: world.extensionBusy(),
          replacing: [...world.replacingTargets()],
          STAGE_KEY: world.STAGE_KEY,
          MOMENTS_LIST: env.side === 'old' ? world.MOMENTS_LIST : world.momentsPanel.list,
        }),
      }
    },
  },
  tags: (_label, obs) => {
    const seen = new Set()
    for (const entry of /** @type {any[]} */ (obs.log[1])) {
      const name = entry[1]?.[0]?.[1]
      if (['askToSignIn', 'clipOpsRefusal', 'openStage', 'setInterval', 'clearInterval', 'loadMoments', 'renderMomentList', 'console.error'].includes(name)) seen.add(name)
    }
    return [...seen]
  },
  mutations: [
    // --- shared/api/clipOps.ts (до 5.5г — в срезе 5)
    { id: 'ops-body-before-401', file: 'shared/api/clipOps.ts',
      from: "  if (res && res.status === 401) {\n    clearClipOpsAttempt(attempt)\n    return { kind: 'signin' }\n  }\n  const data = (await readJson(res)) as ClipOpsAnswer | null\n",
      to: "  const data = (await readJson(res)) as ClipOpsAnswer | null\n  if (res && res.status === 401) {\n    clearClipOpsAttempt(attempt)\n    return { kind: 'signin' }\n  }\n" },
    { id: 'ops-replace-path-not-encoded', file: 'shared/api/clipOps.ts',
      from: "return '/clips/' + encodeURIComponent(serverKey) + '/replace'", to: "return '/clips/' + serverKey + '/replace'" },
    // --- shared/api/jobs.ts (до 5.5г — в срезе 6)
    { id: 'jobs-state-reads-body-before-status', file: 'shared/api/jobs.ts',
      from: "      status = res.status\n      if (res.status === 404) return { kind: 'gone' }",
      to: "      status = res.status\n      await readJson(res)\n      if (res.status === 404) return { kind: 'gone' }" },
    // --- features/clips/clipExtension.ts
    { id: 'ext-hold-forever', file: 'features/clips/clipExtension.ts',
      from: '&& now - op.local < deps.holdMs)', to: ')' },
    { id: 'ext-announce-first-look', file: 'features/clips/clipExtension.ts',
      from: 'if (announce && prev && prev !== op.state) {', to: 'if (prev !== op.state) {' },
    { id: 'ext-default-status', file: 'features/clips/clipExtension.ts',
      from: "Object.assign({ status: 'queued' }, ext || {}", to: 'Object.assign({}, ext || {}' },
    { id: 'ext-seen-ignored', file: 'features/clips/clipExtension.ts',
      from: 'if (sig === seen && !news.done.length && !news.failed.length) return { news, changed: false }', to: '' },
    { id: 'ext-other-run-reply-applied', file: 'features/clips/clipExtension.ts',
      from: '      if (jobId !== deps.job()) return data\n', to: '' },
    { id: 'ext-duplicate-ops', file: 'features/clips/clipExtension.ts',
      from: '.filter(op => !known.has(op?.id))', to: '' },
    { id: 'ext-replace-twice', file: 'features/clips/clipExtension.ts',
      from: '      if (sending.has(key)) return null\n', to: '' },
    { id: 'ext-poll-overlaps', file: 'features/clips/clipExtension.ts',
      from: '      if (polling) return\n', to: '' },
    { id: 'ext-poll-other-run', file: 'features/clips/clipExtension.ts',
      from: "      if (jobId !== deps.job()) { api.stop(); return }", to: '' },
    { id: 'ext-signin-keeps-polling', file: 'features/clips/clipExtension.ts',
      from: "if (reply.kind === 'signin') { api.stop(); deps.signIn(); return }", to: "if (reply.kind === 'signin') { deps.signIn(); return }" },
    { id: 'ext-two-pollers', file: 'features/clips/clipExtension.ts',
      from: '      if (poller || !jobId) return\n', to: '      if (!jobId) return\n' },
    // --- features/clips/clipOpsPage.ts (6.3, page decisions after extension)
    { id: 'ops-page-loses-russian-reason', file: 'features/clips/clipOpsPage.ts',
      from: 'ports.toast(text + reason, { error: true })', to: 'ports.toast(text, { error: true })' },
    { id: 'ops-page-add-count-fixed', file: 'features/clips/clipOpsPage.ts',
      from: 'const count = Math.max(1, Math.min(20, parseInt(ports.count(), 10) || 1))', to: 'const count = 1' },
    { id: 'ops-page-replace-ignores-permission', file: 'features/clips/clipOpsPage.ts',
      from: 'if (!serverKey || !ports.allowed()) return null', to: 'if (!serverKey) return null' },
    { id: 'ops-page-replace-ignores-busy', file: 'features/clips/clipOpsPage.ts',
      from: 'if (ports.replacingTargets().has(serverKey) || ports.hidden(serverKey)) return null',
      to: 'if (ports.hidden(serverKey)) return null' },
    { id: 'ops-page-wrong-pending-label', file: 'features/clips/clipOpsPage.ts',
      from: "label: working => working ? say('js_clip_cutting', 'Режу клип…')",
      to: "label: working => working ? say('js_clip_queued', 'Ждёт очереди…')" },
    // --- features/clips/momentsPanelState.ts (6.3б)
    { id: 'moments-pick-keeps-picked', file: 'features/clips/momentsPanelState.ts',
      from: 'list.filter(m => String(m.candidate_id) !== candidate)',
      to: 'list.filter(m => String(m.candidate_id) === candidate)' },
    { id: 'moments-refusal-stays-disabled', file: 'features/clips/momentsPanelState.ts',
      from: '    } else {\n      controls.forEach(el => { el.disabled = false })\n    }\n', to: '    }\n' },
    { id: 'moments-replace-without-target', file: 'features/clips/momentsPanelState.ts',
      from: '      if (!target) { if (field && field.focus) field.focus(); return }\n', to: '' },
    // --- legacy.js
    { id: 'ext-follow-lost', file: 'features/clips/clipExtensionPage.ts',
      from: '    if (follow) ports.openStage(follow)', to: '' },
    // С 6.2 выбор карточки идёт в сессию вместе с перерисовкой: без follow окно
    // осталось бы на заменённом клипе.
    { id: 'legacy-replace-follow-lost', file: 'features/clips/clipExtensionPage.ts',
      from: '    ports.renderClips(clips, false, follow)', to: '    ports.renderClips(clips, false, null)' },
    { id: 'ext-not-stopped-when-idle', file: 'features/clips/clipExtensionPage.ts',
      from: '  if (!ports.extension.busy()) ports.stopWatch()', to: '' },
  ],
}
