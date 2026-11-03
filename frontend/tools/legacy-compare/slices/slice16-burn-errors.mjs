/* Этап 5, порция 5.6.2: тексты отказов работы с клипом (features/clip-editor/burnErrors).

   Что сверяется: workRefusalText и burnErrorText. Старая сторона — legacy.js на
   5fc8b78 (конец 5.6.1): функции принимали словарь страницы и звали t(tr, …).
   Новая — функции модуля, которым перевод приходит функцией (с 5.6.3 их зовут
   versionActions и titleBurn; обёрток в legacy.js больше нет). Случаи зовут
   pageWorkRefusalText и pageBurnErrorText: старая сторона отдаёт словарь,
   новая — перевод из того же словаря настоящим t этой стороны.

   Входы: ошибки без статуса, со статусами отказов и сбоев (в том числе строкой
   и NaN), с причинами очереди и паузы, с типом ожидания; не объекты; словари,
   где ключ есть, пустой и где его нет. */

const statuses = [undefined, null, 0, 400, 401, 402, 403, 404, 409, 429, 500, 502, 503, '500', '404', NaN, -1]
const messages = [undefined, '', 'pilot_paused', 'disk_space_low', 'render_queue_full', 'render_already_queued',
  'Название слишком длинное', 'ffmpeg failed']
const types = [undefined, '', 'stuck', 'busy', 'admission-busy', 'other']

function error(r) {
  const roll = r.pick(['err', 'err', 'err', 'err', 'null', 'undefined', 'zero', 'string', 'Error'])
  if (roll === 'null') return null
  if (roll === 'undefined') return undefined
  if (roll === 'zero') return 0
  if (roll === 'string') return 'HTTP 500'
  const err = roll === 'Error' ? new Error(r.pick(messages) ?? '') : {}
  if (r.chance(0.85)) err.status = r.pick(statuses)
  if (r.chance(0.8)) err.message = r.pick(messages)
  if (r.chance(0.4)) err.errorType = r.pick(types)
  return err
}

const dictionary = r => r.pick([
  {},
  { js_burn_err_net: 'no connection', quota_storage_empty: 'Storage full', js_pilot_paused: 'Paused' },
  { js_render_queue_full: '', js_burn_err_gone: 'Gone', auth_err_session_expired: 'Sign in again' },
])

export default {
  id: 16, title: 'тексты отказов работы с клипом (features/clip-editor/burnErrors)', base: '5fc8b78',
  // legacy.js сам burnErrors не импортирует: тексты зовут versionActions и titleBurn.
  modules: [],
  directModules: ['features/clip-editor/burnErrors.ts'],
  functions: ['workRefusalText', 'burnErrorText'],
  stubs(tools) {
    const cur = tools.cur
    const realT = tools.realFunction('t')
    /** @type {Record<string, any>} */
    const box = {
      t: (/** @type {any} */ tr, /** @type {string} */ key, /** @type {unknown} */ fallback) => {
        cur.log.push(['t', key])
        return realT(tr, key, fallback)
      },
    }
    const page = (/** @type {string} */ name) => (/** @type {unknown} */ err, /** @type {unknown} */ tr) =>
      tools.kind === 'old' ? box[name](err, tr)
        : box[name](err, (/** @type {string} */ key, /** @type {string} */ fallback) => box.t(tr, key, fallback))
    box.pageWorkRefusalText = page('workRefusalText')
    box.pageBurnErrorText = page('burnErrorText')
    return box
  },
  cases: {
    workRefusalText(r) { return { fn: 'pageWorkRefusalText', args: [error(r), dictionary(r)] } },
    burnErrorText(r) { return { fn: 'pageBurnErrorText', args: [error(r), dictionary(r)] } },
  },
  mutations: [
    { id: 'refusal-storage', file: 'features/clip-editor/burnErrors.ts',
      from: 'if (status === 402) return', to: 'if (status === 403) return' },
    { id: 'refusal-paused-any-503', file: 'features/clip-editor/burnErrors.ts',
      from: "if (status === 503 && err!.message === 'pilot_paused')", to: "if (status === 503)" },
    { id: 'burn-stuck-ignored', file: 'features/clip-editor/burnErrors.ts',
      from: "if (err && err.errorType === 'stuck') return err.message", to: '' },
    { id: 'burn-busy-404', file: 'features/clip-editor/burnErrors.ts',
      from: "if (err && err.errorType === 'busy' && status === 404)", to: "if (err && status === 404 && err.errorType)" },
    { id: 'burn-queue-full', file: 'features/clip-editor/burnErrors.ts',
      from: "if (err.message === 'render_queue_full') return", to: "if (err.message === 'render_already_queued') return" },
    { id: 'burn-401-order', file: 'features/clip-editor/burnErrors.ts',
      from: "  if (status === 401) return say('auth_err_session_expired', 'Сессия закончилась — войдите заново')\n", to: '' },
    { id: 'burn-400-retold', file: 'features/clip-editor/burnErrors.ts',
      from: 'if (status === 400) return err!.message', to: "if (status === 400) return say('js_burn_err_encode', '')" },
    { id: 'burn-5xx-boundary', file: 'features/clip-editor/burnErrors.ts',
      from: 'if (status >= 500) return', to: 'if (status > 500) return' },
  ],
}
