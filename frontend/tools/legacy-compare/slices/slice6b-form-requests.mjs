/* Б2: реальные обёртки legacy.js и quotaForm.js до/после выноса запросов.
 * Включая их состояние, порядок чтения тела, DOM-вызовы и запоздалые ответы.
 * Никаких нормализованных отличий: новое поведение строгих API проверяет Vitest. */
const functions = ['checkHealth', 'loadStagedModel', 'fetchYoutubeInfo', 'needsAccount', 'refreshQuota', 'lookupDuration']

const cases = Object.fromEntries(functions.map(name => [name, (r, { world: w, cur }) => {
  cur.els = {}
  cur.timer = null
  cur.status = r.pick([200, 200, 401, 403, 429, 500, 503])
  cur.body = r.pick([null, {}, { duration: 120, id: 'video', audio_tracks: [], heatmap: [1] },
    { available: true, allowed: true, reason: 'ready' }, { available: true, allowed: false },
    { ok: true, auth: true, asr: true, local_ml: { available: true } },
    { ok: false, missing_tools: ['ffmpeg'], faces: false, asr: false },
    { ok: true, asd: false, asd_problems: { missing: 'mfcc' } }, { duration: '60' }])
  cur.fail = r.chance(0.12)
  cur.badJson = r.chance(0.12)
  cur.stale = r.chance(0.2)
  cur.missing = r.chance(0.15)
  cur.account = r.pick([null, { email: 'owner' }])
  cur.dev = r.pick([{}, { 'X-Peakclip-Dev': '1' }])
  cur.platform = r.pick(['youtube', 'twitch', 'kick'])
  cur.clip = cur.platform === 'twitch' && r.chance(0.5)
  cur.url = cur.clip ? 'https://clips.twitch.tv/FixtureClip'
    : cur.platform === 'youtube' ? 'https://youtu.be/video?x=1&z=2'
      : cur.platform === 'kick' ? 'https://kick.com/user/videos/11111111-2222-4333-8444-555555555555'
        : 'https://twitch.tv/videos/123'
  if (r.chance(0.15)) cur.url = r.pick(['', 'invalid'])
  Object.assign(w, { stagedToken: 0, seqFetchToken: 0, durationToken: 0, durationTimer: null,
    seqVideo: null, STAGED_MODEL: null, SERVICE_MODE: false, LOCAL_ML_OK: null,
    QUOTA: r.chance(0.8) ? { plan: {} } : null, DURATION: null, durationUrl: '' })
  return {
    fn: name === 'lookupDuration' ? '__duration' : name,
    args: name === 'fetchYoutubeInfo' ? [cur.url] : [],
    input: { status: cur.status, body: cur.body, fail: cur.fail, badJson: cur.badJson, stale: cur.stale, url: cur.url },
    after: () => ({ els: cur.els, model: w.STAGED_MODEL, video: w.seqVideo, service: w.SERVICE_MODE,
      localMl: w.LOCAL_ML_OK, quota: w.QUOTA, duration: w.DURATION, durationUrl: w.durationUrl }),
  }
}]))

export default {
  id: '6b', title: 'остальные запросы формы', base: '8d92f67', async: true,
  sources: ['legacy.js', 'quotaForm.js'],
  modules: ['shared/api/health.ts', 'shared/api/modelStatus.ts', 'shared/api/sourceInfo.ts', 'shared/api/account.ts'],
  functions, cases,
  hostScope(side) {
    const original = globalThis.fetch
    globalThis.fetch = side.sandbox.fetch
    return () => { globalThis.fetch = original }
  },
  stubs({ cur }) {
    const note = (...args) => cur.log.push(args)
    const w = {
      fetch: async (url, init) => {
        note('fetch', url, init)
        if (cur.stale) { w.stagedToken++; w.seqFetchToken++; w.durationToken++ }
        if (cur.fail) throw new TypeError('network')
        return { status: cur.status, ok: cur.status >= 200 && cur.status < 300,
          json: async () => {
            note('json')
            if (cur.badJson) throw new SyntaxError('json')
            return structuredClone(cur.body)
          } }
      },
      $: id => {
        note('$', id)
        if (id === 'mlModelBox' && cur.missing) return null
        return cur.els[id] ??= { value: cur.url, disabled: false, textContent: '',
          classList: { toggle: (...args) => note('toggle', id, ...args) } }
      },
      devHeaders: () => cur.dev,
      loadAccount: async () => cur.account,
      platform: () => cur.platform,
      clipMode: () => cur.clip,
      setTimeout: (fn, ms) => { note('timer', ms); cur.timer = fn; return 1 },
      clearTimeout: id => note('clearTimer', id),
      seqStartSeconds: 12,
    }
    for (const name of ['syncMethod', 'syncManage', 'showBanner', 'showStartError', 'lockSubtitles',
      'noteFacesUnavailable', 'noteAsdUnavailable', 'setDubTracks', 'renderSeqTimeline', 'setSeqStart', 'applyLimits', 'renderLine']) {
      w[name] = (...args) => note(name, ...args)
    }
    w.__duration = async () => { w.lookupDuration(); if (cur.timer) await cur.timer() }
    return w
  },
  mutations: [
    { id: 'model-no-dev', file: 'shared/api/modelStatus.ts', from: '{ headers })', to: '{})' },
    { id: 'model-ignore-status', file: 'shared/api/modelStatus.ts', from: 'response.ok ? await response.json() as ModelStatus : {}', to: 'await response.json() as ModelStatus' },
    { id: 'source-unescaped-url', file: 'shared/api/sourceInfo.ts', from: '${encodeURIComponent(url)}', to: '${url}' },
    { id: 'source-read-error', file: 'shared/api/sourceInfo.ts', from: 'response.ok || readOnError ?', to: 'true ?' },
    { id: 'quota-ignore-status', file: 'shared/api/account.ts', from: 'response.ok ? await response.json() as Quota : null', to: 'await response.json() as Quota' },
    { id: 'me-ignore-status-only', file: 'shared/api/account.ts', from: '!statusOnly && response.ok ?', to: 'response.ok ?' },
    { id: 'health-discard-failure-body', file: 'shared/api/health.ts', from: 'data: await response.json() as unknown', to: 'data: response.ok ? await response.json() as unknown : null' },
    { id: 'model-stale-response', file: 'legacy.js', from: "if (token !== stagedToken || !$('mlModelBox')) return;", to: "if (!$('mlModelBox')) return;" },
    { id: 'duration-stale-response', file: 'quotaForm.js', from: 'if (token !== durationToken) return;\n      DURATION = data', to: 'DURATION = data' },
  ],
}
