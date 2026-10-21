/* В1: старая полоса, часы, шаги и статистика против новых чистых функций.
 * DOM представлен заглушками; сравниваем записи, их порядок и состояние. */

const functions = ['humanElapsed', 'stepEnd', 'drawBar', 'setBar', 'creepBar', 'renderStats', 'renderSteps']
const numbers = [0, -0, 0.005, 0.01, 0.1, 1, 3, 40, 55, 58, 59, 64, 98, 99, 100,
  -20, 120, 1000, NaN, Infinity, -Infinity, 12.3, 12.7]
const stages = ['idle', 'resolving', 'scanning', 'scoring', 'refining', 'moments', 'cutting',
  'done', 'error', 'cancelled', 'publishing', 'unknown', 'toString', undefined]

function snapshot(r) {
  const p = { stage: r.pick(stages), percent: r.pick(numbers) }
  if (r.chance(0.7)) p.scan = { done: r.pick(numbers), total: r.pick([0, 1, 2, 10, 100]),
    messages: r.pick([0, 1, 1234, 123456]), phase: r.pick(['refine', 'scan', undefined]) }
  if (r.chance(0.7)) p.cutting = { current: r.pick(numbers), total: r.pick([0, 1, 2, 10]),
    step: r.pick(['', 'audio', 'video', undefined]) }
  if (r.chance(0.6)) p.vod = { duration: r.pick(numbers) }
  if (r.chance(0.6)) p.coverage = r.pick([null, undefined, 0, 33.3, 100])
  return p
}

const cases = {
  humanElapsed(r) { return { args: [r.pick([0, 999, 59000, 3600000, -1, NaN, Infinity, ...numbers.map(n => n * 1000)])] } },
  stepEnd(r) { return { args: [snapshot(r)] } },
  drawBar(r, { world: w, cur }) {
    cur.els = {}
    w.barShown = r.pick(numbers)
    return { args: [r.pick(numbers)], after: () => ({ shown: w.barShown,
      label: cur.els.stagePct?.textContent }) }
  },
  setBar(r, { world: w, cur }) {
    cur.els = {}
    w.barShown = r.pick(numbers); w.barTarget = r.pick(numbers)
    return { args: [snapshot(r)], after: () => ({ shown: w.barShown, target: w.barTarget,
      label: cur.els.stagePct?.textContent }) }
  },
  creepBar(r, { world: w, cur }) {
    cur.els = {}
    w.barShown = r.pick(numbers); w.barTarget = r.pick(numbers)
    return { args: [], after: () => ({ shown: w.barShown, target: w.barTarget,
      label: cur.els.stagePct?.textContent }) }
  },
  renderStats(r, { cur }) {
    cur.els = {}; cur.lang = r.pick(['ru', 'en', 'de'])
    return { args: [snapshot(r)], after: () => cur.els.stats?.innerHTML }
  },
  renderSteps(r, { world: w, cur }) {
    w.lastLiveStage = r.pick(stages)
    cur.chips = ['resolving', 'scanning', 'scoring', 'refining', 'cutting', 'done'].map(stage => ({
      dataset: { stage }, classList: { remove: (...args) => cur.log.push(['remove', stage, ...args]),
        add: (...args) => cur.log.push(['add', stage, ...args]) },
    }))
    return { args: [r.pick(stages)], after: () => ({ lastLive: w.lastLiveStage }) }
  },
}

export default {
  id: 7, title: 'модель прогресса и статусов', base: 'b0d7815',
  modules: ['features/run/progress.ts'], functions, cases,
  oldConsts: ['STAGE_ORDER', 'STAGE_SPAN', 'CREEP_SHARE', 'CREEP_LEAD', 'CREEP_RATE'],
  sameConsts: ['STAGE_ORDER', 'STAGE_SPAN', 'CREEP_SHARE', 'CREEP_LEAD', 'CREEP_RATE'],
  stubs({ cur }) {
    cur.els = {}
    return {
      barShown: 0, barTarget: 0, lastLiveStage: null,
      $: id => {
        cur.log.push(['$', id])
        return cur.els[id] ??= id === 'barFill'
          ? { style: { setProperty: (...args) => cur.log.push(['setProperty', ...args]) } }
          : { textContent: '', innerHTML: '' }
      },
      document: { querySelectorAll: selector => { cur.log.push(['querySelectorAll', selector]); return cur.chips ?? [] } },
      tk: key => { cur.log.push(['tk', key]); return `text:${key}` },
      localStorage: { getItem: key => { cur.log.push(['getItem', key]); return cur.lang } },
    }
  },
  mutations: [
    { id: 'range-cutting', file: 'features/run/progress.ts', from: 'cutting: [58, 100],', to: 'cutting: [58, 90],' },
    { id: 'scan-next', file: 'features/run/progress.ts', from: 'part(scan.done + 1, scan.total)', to: 'part(scan.done, scan.total)' },
    { id: 'creep-share', file: 'features/run/progress.ts', from: 'CREEP_SHARE = 0.9', to: 'CREEP_SHARE = 0.8' },
    { id: 'creep-lead', file: 'features/run/progress.ts', from: 'CREEP_LEAD = 6', to: 'CREEP_LEAD = 3' },
    { id: 'creep-rate', file: 'features/run/progress.ts', from: 'CREEP_RATE = 0.05', to: 'CREEP_RATE = 0.1' },
    { id: 'bar-reverse', file: 'features/run/progress.ts', from: 'real > shown ? real : null', to: 'real >= 0 ? real : null' },
    { id: 'hour-format', file: 'features/run/progress.ts', from: "String(m).padStart(2, '0')", to: 'String(m)' },
    { id: 'moments-chip', file: 'features/run/progress.ts', from: "stage === 'moments' ? 'refining' : stage", to: 'stage' },
    { id: 'error-chip', file: 'features/run/progress.ts', from: "stage === 'error'", to: "stage === 'cancelled'" },
    { id: 'coverage-zero', file: 'features/run/progress.ts', from: 'p.coverage !== null && p.coverage !== undefined', to: 'p.coverage' },
    { id: 'clip-on-done', file: 'features/run/progress.ts', from: "p.cutting && p.stage !== 'done'", to: 'p.cutting' },
    { id: 'locale', file: 'features/run/progress.ts', from: 'toLocaleString(language())', to: "toLocaleString('en')" },
    { id: 'bar-label', file: 'features/run/progress.ts', from: "Math.floor(value) + '%'", to: "Math.round(value) + '%'" },
  ],
}
