/* Этап 5, порция 5.4а: вычисления графика пиков (features/clips/peakChart).

   Что сверяется: девять функций графика и clock (подпись времени, порция 5.4б,
   shared/format/clock.ts). С 5.4б legacy.js графика не рисует и импортирует
   только momentSeconds, toSeconds и clock; остальные стенд берёт из модуля
   напрямую. Старая сторона — те же функции в legacy.js на 26ba72a
   (конец 5.3), с их константами CHART_TOP, CHART_BASE, CLIP_MIN.

   Входы: таймкоды числом, строкой «ч:мм:сс», «мм:сс», с мусором, пустые,
   null, undefined, NaN, Infinity, объекты; моменты со случайными at, time, z
   (число, строка, мусор), mode, span, from, to; кривые разной длины с
   значениями вне 0..1, строками и NaN; длины записи 0, отрицательные, дробные. */

const scalars = r => r.pick([
  0, 1, -1, 0.5, 12, 3599.5, 7200, NaN, Infinity, -Infinity, null, undefined, '', ' ', '0', '1:50:00',
  '05:07', '1:2:3:4', 'abc', '1:x', ':', '12:', '-1:30', '1e3', true, false, [], [1, 2], {}, { a: 1 },
])

const z = r => r.pick([0, 0.4, 1.2, 2.6, 2.9, 3.4, -0.5, '2.1', '3', 'x', null, undefined, NaN, Infinity])

function moment(r) {
  const m = {}
  if (r.chance(0.8)) m.at = r.pick([0, 10, 95.5, 1800, 7199, -5, NaN, '60', null, Infinity])
  if (r.chance(0.6)) m.time = r.pick(['0:10', '1:35', '30:00', '1:59:59', '', 'x', 90, null])
  if (r.chance(0.9)) m.z = z(r)
  if (r.chance(0.2)) m.mode = r.pick(['sequential', 'highlights', '', null])
  if (r.chance(0.7)) m.span = r.pick([0, 15, 45, 60.5, -10, '30', 'x', null, NaN])
  if (r.chance(0.5)) m.from = r.pick([0, 5, 100, 1795, -3, null, '5', NaN])
  if (r.chance(0.5)) m.to = r.pick([0, 20, 130, 1830, 7300, null, '20', NaN])
  return m
}

const moments = r => Array.from({ length: r.pick([0, 1, 1, 2, 3, 5, 8, 13]) }, () => moment(r))
const total = r => r.pick([0, -10, 1, 59.5, 600, 1800, 7200, 14400.25, NaN, null, undefined, Infinity, '600'])
const curve = r => r.pick([null, undefined, [], [0.5],
  Array.from({ length: r.pick([2, 3, 7, 50, 301]) }, () => r.pick([0, 0.1, 0.5, 0.99, 1, 1.4, -0.2, '0.3', 'x', null, NaN])),
])

export default {
  id: 12, title: 'вычисления графика пиков (features/clips/peakChart)', base: '26ba72a',
  // С 6.6г-г1 момент по графику ищет editorPageView, а не legacy.js.
  modules: ['shared/format/clock.ts'],
  directModules: ['features/clips/peakChart.ts'],
  functions: ['toSeconds', 'momentSeconds', 'momentLevels', 'chartY', 'chartPaths', 'chartMedian', 'chartGrid',
    'momentWindow', 'clipWindows', 'clock'],
  oldConsts: ['CHART_TOP', 'CHART_BASE', 'CLIP_MIN'],
  cases: {
    toSeconds(r) { return { args: [scalars(r)] } },
    momentSeconds(r) { return { args: [moment(r)] } },
    momentLevels(r) { return { args: [moments(r)] } },
    chartY(r) { return { args: [scalars(r)] } },
    chartPaths(r) { return { args: [curve(r)] } },
    chartMedian(r) { return { args: [curve(r)] } },
    chartGrid(r) { return { args: [r.pick([0, -1, 0.2, 0.5, 1, 1.5, NaN, null, undefined])] } },
    momentWindow(r) { return { args: [moment(r), total(r)] } },
    clipWindows(r) { return { args: [moments(r), total(r)] } },
    clock(r) { return { args: [r.pick([scalars(r), 0, 59.6, 3600, 3661.4, 86399, -30, '1:02:03', '0:30'])] } },
  },
  mutations: [
    { id: 'peak-level-floor', file: 'features/clips/peakChart.ts',
      from: 'return values.map(v => 0.28 + 0.72 * ((v - min) / span))', to: 'return values.map(v => 0.3 + 0.7 * ((v - min) / span))' },
    { id: 'peak-clip-min', file: 'features/clips/peakChart.ts',
      from: 'export const CLIP_MIN = 4', to: 'export const CLIP_MIN = 5' },
    { id: 'peak-median-even', file: 'features/clips/peakChart.ts',
      from: '(sorted[mid - 1]! + sorted[mid]!) / 2', to: 'sorted[mid]!' },
    { id: 'peak-timecode-base', file: 'features/clips/peakChart.ts',
      from: 'parts.reduce((acc, n) => acc * 60 + n, 0)', to: 'parts.reduce((acc, n) => acc * 100 + n, 0)' },
    { id: 'clock-hours-padding', file: 'shared/format/clock.ts',
      from: "const mm = h ? String(m).padStart(2, '0') : String(m)", to: 'const mm = String(m)' },
    { id: 'peak-window-clamp', file: 'features/clips/peakChart.ts',
      from: 'x: Math.max(0, Math.min(1000 - w, centre - w / 2))', to: 'x: Math.max(0, centre - w / 2)' },
  ],
}
