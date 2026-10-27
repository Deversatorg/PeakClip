/* Г1: правила формы против legacy.js до переноса. Тело POST уже сравнивается
 * в срезе 6 (включая JSON запроса), а площадки — браузерным сценарием S1. */

const platforms = ['twitch', 'youtube', 'kick', '']
const modes = ['highlights', 'clip', 'sequential', '']
const methods = ['off', 'local_ml_only', 'local_ml', 'heuristic', 'ollama', 'unknown', '']

function prepare(r, env) {
  const cur = env.cur
  cur.radio = { platform: r.pick(platforms), mode: r.pick(modes),
    method: r.pick(methods), mlModel: r.pick(['active', 'staged_v3']) }
  cur.dual = r.chance(0.5)
  cur.dev = r.chance(0.5)
  cur.localMl = r.pick([null, false, true])
  cur.staged = r.chance(0.2) ? null : { available: r.chance(0.5), allowed: r.chance(0.5) }
  env.world.DEV_MODE = cur.dev
  env.world.LOCAL_ML_OK = cur.localMl
  return { ...cur.radio, dual: cur.dual, dev: cur.dev, localMl: cur.localMl, staged: cur.staged }
}

const state = cur => ({ platform: cur.radio.platform, mode: cur.radio.mode,
  method: cur.radio.method || 'off', dualCut: cur.dual, mlModel: cur.radio.mlModel })

const cases = {
  jobMode(r, env) {
    const input = prepare(r, env)
    return { args: env.side === 'old' ? [] : [state(env.cur)], input, watch: null }
  },
  usesChatScan(r, env) {
    const input = prepare(r, env)
    return { args: [], input }
  },
  rerankerValue(r, env) {
    const input = prepare(r, env)
    return { args: [], input }
  },
  poolBounds(r, env) {
    const input = prepare(r, env)
    const args = [r.pick(methods), r.pick([0, 1, 2, 5, 10, 20, 21, -1, 100])]
    return { args, input: { ...input, args } }
  },
  methodAvailable(r, env) {
    const input = prepare(r, env)
    const args = [r.pick(methods)]
    return { args, input: { ...input, args } }
  },
  modelTrackValue(r, env) {
    const input = prepare(r, env)
    return { args: env.side === 'old' ? [] : [state(env.cur), env.cur.dev, env.cur.staged], input, watch: null }
  },
}

export default {
  id: 8, title: 'правила формы запуска', base: '4ebcd92',
  modules: ['features/run/formModel.ts'],
  functions: Object.keys(cases), cases,
  project(label, data, env) {
    // Новые чистые функции не читают DOM, старые обёртки ещё читают. Сравниваем
    // значение и побочные эффекты, но сам факт чтения чекбокса не является ими.
    const clipMl = label === 'modelTrackValue' && env.side === 'new' &&
      env.cur.radio.platform === 'twitch' && env.cur.radio.mode === 'clip' &&
      ['local_ml', 'local_ml_only'].includes(env.cur.radio.method) && env.cur.dev &&
      env.cur.radio.mlModel === 'staged_v3' &&
      env.cur.staged?.available && env.cur.staged.allowed
    return { ...data,
      log: data.log.filter(entry => entry[0] !== '$'),
      // В скрытой карточке ML модель теперь не влияет на Twitch Clip. Старый
      // helper её читал; ожидаем именно active, и всё остальное сверяем.
      result: clipMl ? data.result === 'active' ? 'staged_v3'
        : ['unexpected clip model track', data.result] : data.result }
  },
  knownDifferences: [{
    id: 'clip-hidden-ml-model',
    reason: 'скрытый выбор ML и staged-модели не должен влиять на Twitch Clip',
    accepted: 'только active на новой стороне приводится к старому staged_v3 при доступной staged-модели и скрытом ML; остальные входы и эффекты сверяются без изменения',
  }],
  stubs({ cur }) {
    return {
      DEV_MODE: false, LOCAL_ML_OK: null,
      LOCAL_ML_MODES: ['local_ml', 'local_ml_only'],
      DEV_ONLY_METHODS: ['heuristic', 'ollama'],
      radioValue: name => cur.radio[name] || '',
      isClipMode: () => cur.radio.platform === 'twitch' && cur.radio.mode === 'clip',
      stagedModelOk: () => Boolean(cur.staged?.available && cur.staged?.allowed),
      $: id => { cur.log.push(['$', id]); return { checked: cur.dual } },
    }
  },
  mutations: [
    { id: 'form-chat-scan-youtube', file: 'features/run/formModel.ts',
      from: "state.platform !== 'youtube' && !(state.platform === 'twitch' && state.mode === 'clip')",
      to: "state.platform === 'youtube' && !(state.platform === 'twitch' && state.mode === 'clip')" },
    { id: 'form-youtube-reranker', file: 'features/run/formModel.ts',
      from: "if (state.platform === 'youtube' || (state.platform === 'twitch' && state.mode === 'clip')) return 'off'",
      to: "if (state.platform === 'kick') return 'off'" },
    { id: 'form-clip-hidden-ml', file: 'features/run/formModel.ts',
      from: "if (state.platform === 'youtube' || (state.platform === 'twitch' && state.mode === 'clip')) return 'off'",
      to: "if (state.platform === 'youtube') return 'off'" },
    { id: 'form-dev-method', file: 'features/run/formModel.ts',
      from: "if (method === 'heuristic' || method === 'ollama') return devMode",
      to: "if (method === 'heuristic' || method === 'ollama') return true" },
    { id: 'form-ml-pool', file: 'features/run/formModel.ts',
      from: 'return isMl(reranker) ? [Math.max(5, 2 * top), 10 * top] : [Math.max(5, top), 200]',
      to: 'return isMl(reranker) ? [Math.max(5, top), 200] : [Math.max(5, top), 200]' },
    { id: 'form-staged-access', file: 'features/run/formModel.ts',
      from: 'staged?.available && staged.allowed', to: 'staged?.available' },
  ],
}
