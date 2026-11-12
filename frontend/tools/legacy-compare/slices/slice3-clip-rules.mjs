/* Срез 3: правила клипов и тексты отказов (features/clips/clipRules,
   shared/api/clipRefusals).

   Что сверяется: 11 функций. clipServerKey, clipDomKey и extensionActive
   пришли из модуля как есть; clipHidden, manageAllowed, extendAllowed,
   replaceAllowed, extensionBusy, pendingTiles, deleteRefusalText и
   clipOpsRefusal остались в legacy.js обёртками, которые читают переменные
   страницы (флаги прогона, колоду, дорезку) и перевод.

   Заглушки страницы: $, currentTr, t, esc, isNativeVertical, quotaRefusal и
   errorText пишут свои вызовы в журнал, поэтому сравнивается и то, что
   функция спрашивала у страницы, и в каком порядке. Флаги прогона берут
   true, false, 0, 1, '', null, undefined, NaN; клипы — без полей, с мусором в
   ключах и самим клипом null; дорезка — без ops, с дырами среди операций;
   коды отказа — constructor, __proto__, toString и прочее, чего нет в таблице. */

/** @typedef {import('../lib/observe.mjs').Rng} Rng */

/** @param {Rng} r */
const flagTrue = (r) => r.weighted([[true, 10], [false, 2], [0, 0.4], [1, 0.4], ['', 0.3], ['yes', 0.3], [null, 0.5], [undefined, 0.5], [NaN, 0.3]])
/** @param {Rng} r */
const flagFalse = (r) => r.weighted([[false, 10], [true, 2], [0, 0.4], [1, 0.4], ['', 0.3], ['yes', 0.3], [null, 0.5], [undefined, 0.5], [NaN, 0.3]])
/** @param {Rng} r */
const genJob = (r) => r.weighted([['job-1', 8], ['job-2', 3], [null, 2], [undefined, 1], ['', 1], [0, 0.5], [NaN, 0.3], ['a:b', 1]])
/** @param {Rng} r */
const genKeyField = (r) => r.weighted([[undefined, 25], ['u1', 12], ['u2', 5], ['clip_1.mp4', 10], ['a b', 3], ['старый.mp4', 5], ['x<y"z&', 2], ['0', 1], ['', 5], [' ', 1], [null, 4], [NaN, 3], [0, 3], [1, 2], [true, 2]])

/** @param {Rng} r */
function genClip(r) {
  /** @type {Record<string, unknown>} */
  const c = {}
  for (const f of ['uid', 'clip', 'candidate_id', 'url', 'vertical_url', 'vertical_mode']) {
    if (r.chance(0.5)) c[f] = f === 'vertical_mode' ? r.pick(['native', 'blend', '', undefined, null]) : genKeyField(r)
  }
  return c
}

/** @param {Rng} r */
function genClipish(r) {
  const k = r.f()
  if (k < 0.08) return null
  if (k < 0.12) return undefined
  if (k < 0.14) return ''
  if (k < 0.16) return 0
  if (k < 0.18) return 'u1'
  return genClip(r)
}

const genFallback = (/** @type {Rng} */ r) => r.pick([0, 1, 5, -1, NaN, undefined, null, '3', '', 1.5])
const POOL = ['job-1:u1', 'job-1:clip_1.mp4', 'job-2:u1', 'job-1:u2', 'job-1:0', 'job-1:a b', 'job-1:старый.mp4', 'job-2:clip_1.mp4', 'null:u1', 'undefined:u1', ':u1', 'job-1:', 'NaN:u1']
const genKeys = (/** @type {Rng} */ r) => Array.from({ length: Math.floor(r.f() * 5) }, () => r.pick(POOL))
const genPending = (/** @type {Rng} */ r) => new Map(genKeys(r).map((k) => [k, { timer: 1 }]))
const genGone = (/** @type {Rng} */ r) => new Set(genKeys(r))

/** @param {Rng} r */
function genOp(r) {
  /** @type {Record<string, unknown>} */
  const op = {
    id: r.pick(['a', 'b', 'c', 'x<y', '"q"&', 1, '', undefined, null]),
    op: r.pick(['add', 'replace', 'add', 'add', 'ADD', '', undefined, null]),
    state: r.pick(['pending', 'working', 'done', 'failed', 'pending', 'working', '', undefined, null]),
  }
  if (r.chance(0.3)) op.target = r.pick(['u1', null, undefined])
  return op
}

/** @param {Rng} r */
function genOps(r) {
  const k = r.f()
  if (k < 0.04) return undefined
  if (k < 0.07) return null
  if (k < 0.09) return 'ops'
  if (k < 0.11) return 5
  if (k < 0.13) return {}
  /** @type {unknown[]} */
  const ops = []
  const n = Math.floor(r.f() * 5)
  for (let i = 0; i < n; i++) {
    const kk = r.f()
    if (kk < 0.04) ops.push(null)
    else if (kk < 0.07) ops.push(undefined)
    else if (kk < 0.09) ops.push(7)
    else if (kk < 0.11) ops.push('op')
    else if (kk < 0.13) ops.length++
    else ops.push(genOp(r))
  }
  return ops
}

/** @param {Rng} r */
function genExtension(r) {
  const k = r.f()
  if (k < 0.1) return null
  if (k < 0.14) return undefined
  if (k < 0.16) return 0
  if (k < 0.18) return ''
  if (k < 0.2) return 'running'
  /** @type {Record<string, unknown>} */
  const ext = {}
  if (r.chance(0.9)) ext.status = r.pick(['queued', 'running', 'running', 'done', 'error', 'Running', '', undefined, null, 5])
  if (r.chance(0.85)) ext.ops = genOps(r)
  if (r.chance(0.3)) ext.id = 'e1'
  return ext
}

const TR_KEYS = ['js_del_err_run_active', 'js_del_err', 'js_ops_err_plan_clips', 'js_ops_err_plan_ops', 'js_ops_err_rate', 'js_ops_err', 'js_ops_err_busy', 'js_clip_cutting', 'js_clip_queued', 'js_ops_err_moment', 'js_del_err_busy']

/** @param {Rng} r */
function genTr(r) {
  if (r.chance(0.03)) return r.pick([null, undefined])
  /** @type {Record<string, unknown>} */
  const tr = {}
  if (r.chance(0.4)) {
    for (let i = Math.floor(r.f() * 4); i > 0; i--) tr[r.pick(TR_KEYS)] = r.pick(['Перевод {n} шт', 'Tr', '', 5, null, '$&{n}'])
  }
  return tr
}

const genDeck = (/** @type {Rng} */ r) => r.weighted([[{}, 10], [null, 1.5], [undefined, 1], [0, 0.4], ['', 0.4], [{ classList: {} }, 1]])

/** @param {Rng} r */
function genClips(r) {
  if (r.chance(0.1)) return r.pick([null, undefined, 'abc', 5, {}])
  /** @type {unknown[]} */
  const clips = []
  for (let i = Math.floor(r.f() * 6); i > 0; i--) {
    const k = r.f()
    if (k < 0.05) clips.push(null)
    else if (k < 0.08) clips.push(undefined)
    else if (k < 0.1) clips.length++
    else clips.push(genClip(r))
  }
  return clips
}

const OPS_CODES = ['run_active', 'busy', 'comparison', 'union', 'sequential_replace', 'single_clip', 'clip_not_found', 'clip_busy', 'moment_unavailable', 'queue']
const genCode = (/** @type {Rng} */ r) =>
  r.weighted([
    ...['run_active', 'comparison', 'render_pending', 'clip_busy', 'busy', 'union', 'queue'].map((c) => /** @type {[unknown, number]} */ ([c, 3])),
    ['что-то новое', 2], ['', 1], [undefined, 1], [null, 1], [5, 1], ['constructor', 1], ['__proto__', 1], ['toString', 1],
    ['hasOwnProperty', 1], ['Run_Active', 1], [' run_active', 1],
  ])
const genStatus = (/** @type {Rng} */ r) => r.weighted([[402, 3], [429, 3], [409, 3], [500, 2], [400, 2], [200, 1], ['402', 1], [undefined, 1], [null, 1], [NaN, 1], [0, 1]])
const genAllowed = (/** @type {Rng} */ r) => r.pick([undefined, null, 0, 3, 5, NaN, '3', '$&', '$1', '', '{n}', 1e21, -0])

/** @param {Rng} r */
function genDetail(r) {
  const k = r.f()
  if (k < 0.06) return null
  if (k < 0.1) return undefined
  if (k < 0.12) return ''
  if (k < 0.26) return r.pick(['busy', 'run_active', 'known text', 'zero', 'null', 'нет'])
  if (k < 0.29) return r.pick([5, true, 0, NaN])
  if (k < 0.31) return []
  /** @type {Record<string, unknown>} */
  const d = {}
  if (r.chance(0.9)) {
    d.code = r.weighted([
      ['plan_clips', 3], ['plan_clip_ops', 3], ...OPS_CODES.map((c) => /** @type {[unknown, number]} */ ([c, 1.5])),
      ['constructor', 0.5], ['__proto__', 0.5], [undefined, 1], [null, 1], [5, 0.5], ['', 0.5],
    ])
  }
  if (r.chance(0.7)) d.allowed = genAllowed(r)
  if (r.chance(0.2)) d.requested = 6
  return d
}

/** Состояние страницы, которое читают правила. */
const commonGlobals = (/** @type {Rng} */ r) => ({
  SERVICE_MODE: flagTrue(r), RUN_SETTLED: flagTrue(r), RUN_COMPARISON: flagFalse(r), CURRENT_JOB: genJob(r),
  RUN_UNION: flagFalse(r), RUN_SINGLE: flagFalse(r), RUN_SEQUENTIAL: flagFalse(r),
  EXTENSION: genExtension(r), PENDING_DELETES: genPending(r), GONE_CLIPS: genGone(r),
})

/** @type {Record<string, (r: Rng) => unknown[]>} */
const ARGS = {
  clipServerKey: (r) => [genClipish(r)],
  clipHidden: (r) => [genClipish(r)],
  manageAllowed: () => [],
  clipDomKey: (r) => [genClipish(r), genFallback(r)],
  extendAllowed: () => [],
  replaceAllowed: () => [],
  extensionActive: (r) => [genExtension(r)],
  extensionBusy: () => [],
  pendingTiles: (r) => [genTr(r), genClips(r)],
  deleteRefusalText: (r) => [genCode(r)],
  clipOpsRefusal: (r) => [genStatus(r), genDetail(r)],
}

/**
 * Случай: аргументы, потом состояние страницы, колода и перевод. Состояние
 * кладётся в песочницу этой стороны, колоду и перевод отдают заглушки.
 * @param {string} fn
 * @returns {(r: Rng, env: import('../lib/engine.mjs').Env) => import('../lib/engine.mjs').Made}
 */
const build = (fn) => (r, env) => {
  const args = /** @type {(r: Rng) => unknown[]} */ (ARGS[fn])(r)
  const globals = commonGlobals(r)
  const deck = genDeck(r)
  const tr = genTr(r)
  Object.assign(env.world, globals)
  env.cur.deck = deck
  env.cur.tr = tr
  return {
    args,
    input: { args, globals, deck, tr },
    after: () => ({ PENDING_DELETES: env.world.PENDING_DELETES, GONE_CLIPS: env.world.GONE_CLIPS, EXTENSION: env.world.EXTENSION }),
  }
}

/** Обратное esc из legacy.js: в старой разметке id и подпись экранированы. */
const unesc = (/** @type {string} */ s) =>
  s.replace(/&quot;/g, '"').replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&amp;/g, '&')

/**
 * Старая заготовка — HTML-строка, новая — данные для React-плитки. Строка
 * разбирается в те же поля; всё, чего в ней нет или что не разобралось,
 * остаётся как было и даст расхождение.
 * @param {any} entry
 */
function pendingFromHtml(entry) {
  if (!entry || typeof entry.html !== 'string') return entry
  const html = entry.html
  const key = /data-clip-key="([^"]*)"/.exec(html)
  const name = /<span class="cliptile__name">([\s\S]*?)<\/span>/.exec(html)
  if (!key || !name) return entry
  return {
    key: entry.key, sig: entry.sig,
    pending: {
      domKey: unesc(key[1]),
      working: /cliptile--pending is-working"/.test(html),
      vertical: /cliptile__frame--v"/.test(html),
      label: unesc(name[1]),
    },
  }
}

/** Что страница отвечает заглушке errorText: «текст формы» по коду. */
const FORM_TEXTS = new Map(/** @type {[string, unknown][]} */ ([['busy', 'Текст формы'], ['zero', 0], ['null', null], ['known text', 'Известный']]))

/** @type {import('../lib/engine.mjs').Slice} */
export default {
  id: 3,
  title: 'правила клипов и тексты отказов (features/clips/clipRules, shared/api/clipRefusals)',
  base: '9dee480',
  modules: ['features/clips/clipRules.ts', 'features/clips/clipManagePage.ts', 'features/clips/clipExtensionPage.ts', 'features/clips/clipDeletePage.ts'],
  directModules: ['features/clips/clipExtension.ts', 'features/clips/clipOpsPage.ts', 'shared/api/clipRefusals.ts'],
  runSnapshot: true,
  runFlags: true,
  functions: ['clipServerKey', 'clipHidden', 'manageAllowed', 'clipDomKey', 'extendAllowed', 'replaceAllowed',
    'extensionActive', 'extensionBusy', 'pendingTiles', 'deleteRefusalText', 'clipOpsRefusal'],
  project(label, data, env) {
    if (label !== 'pendingTiles') return data
    return {
      ...data,
      // Экранирует теперь React, а не esc страницы: вызовы esc — не эффект.
      log: data.log.filter((/** @type {any} */ entry) => !(Array.isArray(entry) && entry[0] === 'esc')),
      result: env.side === 'old' && Array.isArray(data.result) ? data.result.map(pendingFromHtml) : data.result,
    }
  },
  knownDifferences: [{
    id: 'pending-tiles-as-data',
    reason: 'заготовки добавления рисует React-плитка (PendingTile); модуль отдаёт данные, а не HTML-строку (замечание ревью этапа 2)',
    accepted: 'старая строка разбирается в domKey, working, vertical и label с обратным экранированием; вызовы esc из журнала pendingTiles убираются на обеих сторонах; ключ, подпись, порядок и всё остальное сверяются как раньше',
  }],
  helpers: ['runRules', 'openOps'],
  oldHelpers: ['openOps'],
  stubs(tools) {
    const cur = tools.cur
    // Настоящие t, esc и isNativeVertical из legacy.js этой стороны, но с записью вызовов.
    const rawT = tools.realFunction('t')
    // esc нужен только старой стороне: в новой legacy.js его нет с 5.4б
    // (номера графика рисует React), а заготовки и раньше шли без него.
    const rawEsc = tools.kind === 'old' ? tools.realFunction('esc') : (/** @type {unknown} */ s) => String(s)
    // С 5.6.1 isNativeVertical — однострочник в features/clip-editor/clipCardModel.ts
    // (clipCardModel.test.ts); модуль карточки срез не грузит, чтобы заглушка с
    // журналом осталась на месте импорта. Новая сторона делает ту же проверку.
    const rawNative = tools.kind === 'old' ? tools.realFunction('isNativeVertical')
      : (/** @type {any} */ c) => c.vertical_mode === 'native'
    /** @type {Record<string, any>} */
    const sandbox = {
      $: (/** @type {string} */ id) => { cur.log.push(['$', id]); return cur.deck },
      currentTr: () => { cur.log.push(['currentTr']); return cur.tr },
      t: (/** @type {any} */ tr, /** @type {string} */ key, /** @type {unknown} */ fallback) => {
        cur.log.push(['t', key, fallback, typeof tr])
        return rawT(tr, key, fallback)
      },
      esc: (/** @type {unknown} */ s) => { cur.log.push(['esc', s]); return rawEsc(s) },
      isNativeVertical: (/** @type {unknown} */ c) => { cur.log.push(['native']); return rawNative(c) },
      // С 5.5в ожидающие и удалённые держит features/clips/clipDeletes, а
      // clipHidden читает их у него. Здесь это те же наборы случая, что у
      // старой стороны в PENDING_DELETES и GONE_CLIPS.
      clipDeletes: {
        get pending() { return sandbox.PENDING_DELETES },
        get gone() { return sandbox.GONE_CLIPS },
      },
      // С 5.5г дорезку держит features/clips/clipExtension; extensionBusy и
      // pendingTiles спрашивают у него открытые операции и занятость. Здесь —
      // та же дорезка случая (EXTENSION старой стороны), а отбор операций и
      // занятость — функции модулей этой стороны (openOpsOf, extensionBusy), не копии.
      clipExtension: {
        openOps: () => tools.exported('openOpsOf')(sandbox.EXTENSION),
        busy: () => tools.exported('extensionBusy')(sandbox.EXTENSION, () => tools.exported('openOpsOf')(sandbox.EXTENSION)),
      },
      tk: function tk() {},
      quotaRefusal: (/** @type {any} */ d) => { cur.log.push(['quota', d]); return 'Q:' + (d && d.code) },
      errorText: (/** @type {unknown} */ a, /** @type {string} */ s) => {
        cur.log.push(['errorText', a === sandbox.tk, s])
        return FORM_TEXTS.has(s) ? FORM_TEXTS.get(s) : ''
      },
    }
    return sandbox
  },
  cases: Object.fromEntries(Object.keys(ARGS).map((fn) => [fn, build(fn)])),
  mutations: [
    // --- clipRules.ts
    {
      id: 'rules-server-key-order',
      file: 'features/clips/clipRules.ts',
      from: "return (c && (c.uid || c.clip)) || ''",
      to: "return (c && (c.clip || c.uid)) || ''",
    },
    { id: 'rules-manage-forgets-job', file: 'features/clips/clipRules.ts', from: ' && !!run.job', to: '' },
    {
      id: 'rules-hidden-ignores-gone',
      file: 'features/clips/clipRules.ts',
      from: 'return pending.has(pkey) || gone.has(pkey)',
      to: 'return pending.has(pkey)',
    },
    {
      id: 'rules-busy-asks-ops-early',
      file: 'features/clips/clipRules.ts',
      from: 'return extensionActive(ext) || openOps().length > 0',
      to: 'const open = openOps().length > 0\n  return extensionActive(ext) || open',
    },
    {
      id: 'rules-tiles-half-vertical',
      file: 'features/clips/clipRules.ts',
      from: '.length * 2 > clips.length',
      to: '.length * 2 >= clips.length',
    },
    {
      id: 'rules-tiles-label-swapped',
      file: 'features/clips/clipRules.ts',
      from: 'label: read.label(working)',
      to: 'label: read.label(!working)',
    },
    // --- clipRefusals.ts
    {
      id: 'refusals-no-429',
      file: 'shared/api/clipRefusals.ts',
      from: "  if (status === 429) return texts.say('js_ops_err_rate', 'Слишком часто — попробуйте через несколько минут.')\n",
      to: '',
    },
    {
      id: 'refusals-empty-allowed',
      file: 'shared/api/clipRefusals.ts',
      from: "клипов.')\n      .replace('{n}', `${d.allowed}`)",
      to: "клипов.')\n      .replace('{n}', `${d.allowed ?? ''}`)",
    },
    // --- legacy.js: обёртки
    {
      id: 'legacy-replace-calls-extend',
      file: 'legacy.js',
      from: 'return replaceAllowedPage(runRules());',
      to: 'return extendAllowedPage(runRules());',
    },
    { id: 'legacy-run-rules-single', file: 'legacy.js', from: 'single: runFlags.single', to: 'single: runFlags.union' },
    { id: 'legacy-refusal-loses-quota', file: 'legacy.js', from: 'quota: quotaRefusal', to: "quota: () => ''" },
  ],
}
