/* График пиков: чистые вычисления (этап 5, порция 5.4а).

   Вынесено из legacy.js без изменений поведения; равенство со старым кодом
   до 6.6г-г2 проверял срез 12 стенда compare:legacy, теперь — peakChart.test.ts.
   Отрисовку и обработчики графика держит React (PeaksIsland, 5.4б). */

/** Момент из прогресса задания. Поля приходят от анализатора как есть. */
export interface Moment {
  at?: unknown
  time?: unknown
  z?: unknown
  mode?: unknown
  span?: unknown
  from?: unknown
  to?: unknown
  [field: string]: unknown
}

/* Геометрия графика в единицах viewBox (0..1000 по x, 0..100 по y).

   Номера моментов живут в своей полосе над кривой (.peakchart__pins), поэтому
   сверху нужен только воздух под кружок самой высокой точки: он сидит НА
   кривой, и без запаса его срезал бы край. Снизу столько же — под основание. */
export const CHART_TOP = 7
export const CHART_BASE = 97

/* Наименьшая видимая ширина окна клипа: сорок секунд на четырёхчасовой записи —
   0.29% ширины, честный отрезок уходил в пол видимости. Это метка места, а не
   длительность (её говорит строка подробностей). */
export const CLIP_MIN = 4   // единицы viewBox: ~4px при ширине графика 1000

/* Таймкод в секунды. Момент и карточка клипа приходят из разных мест и
   записывают время по-разному — «1:50:00» и число секунд встречаются оба, — а
   связать их нужно. Общая единица снимает вопрос о формате. */
export function toSeconds(value: unknown): number {
  if (typeof value === 'number' && isFinite(value)) return value
  const parts = String(value == null ? '' : value).split(':').map(Number)
  if (!parts.length || parts.some(n => !isFinite(n))) return 0
  return parts.reduce((acc, n) => acc * 60 + n, 0)
}

/* Секунды события. Анализатор отдаёт их числом в `at`; у старых прогонов и у
   части источников есть только строка времени, поэтому она разбирается. */
export function momentSeconds(m: Moment): number {
  if (typeof m.at === 'number' && isFinite(m.at)) return m.at
  return toSeconds(m.time)
}

/* Сила момента ОТНОСИТЕЛЬНО остальных в этом же прогоне.

   Абсолютная шкала здесь бесполезна, и это свойство самих данных, а не
   оформления: z считается по центрированному окну (analyzer.py), всплеск
   попадает внутрь собственного окна и поднимает свой же rolling_std, поэтому
   сильные пики упираются в потолок и различаются во втором знаке. Нормировка
   на размах прогона возвращает различимость: маркер во всю высоту рядом с
   маркером в 60% читается мгновенно, «×2.9» рядом с «×2.6» — нет. */
export function momentLevels(list: Moment[]): number[] {
  const values = list.map(m => {
    const z = typeof m.z === 'number' ? m.z : parseFloat(m.z as string) || 0
    return m.mode === 'sequential' ? 0 : z
  })
  const max = Math.max.apply(null, values)
  const min = Math.min.apply(null, values)
  const span = max - min
  // Без разброса (хронологический режим, один момент) все маркеры равны —
  // честнее, чем рисовать разницу, которой в данных нет.
  if (!(span > 0.01)) return values.map(() => 1)
  // Пол в 0.28: самый слабый момент всё равно попал в отбор, и маркер в ноль
  // высотой сказал бы о нём неправду.
  return values.map(v => 0.28 + 0.72 * ((v - min) / span))
}

export function chartY(value: unknown): number {
  const v = Math.max(0, Math.min(1, Number(value) || 0))
  return CHART_BASE - v * (CHART_BASE - CHART_TOP)
}

/* Кривая строится ломаной по реально измеренным точкам, без сглаживания.
   Сглаживание дорисовало бы промежуточные значения, которых не измеряли, и
   сместило бы вершину относительно отметки пика над ней. */
export function chartPaths(values: unknown[] | null | undefined): { line: string; area: string } | null {
  if (!values || values.length < 2) return null
  const step = 1000 / (values.length - 1)
  const points = values.map((v, i) => `${(i * step).toFixed(2)},${chartY(v).toFixed(2)}`)
  const line = 'M' + points.join(' L')
  const area = `${line} L1000,${CHART_BASE} L0,${CHART_BASE} Z`
  return { line, area }
}

/* Обычный уровень записи — медиана кривой. Без него «высоко» читается только
   в сравнении с соседями, а с ним видно, насколько пик поднялся над фоном.
   Медиана, а не среднее: среднее тянут вверх те самые пики, которые с ним и
   сравнивают. */
export function chartMedian(values: unknown[] | null | undefined): number {
  const sorted = (values || []).map(Number).filter(v => isFinite(v)).sort((a, b) => a - b)
  if (!sorted.length) return 0
  const mid = sorted.length >> 1
  return sorted.length % 2 ? sorted[mid]! : (sorted[mid - 1]! + sorted[mid]!) / 2
}

/* Шкала: основание, обычный уровень и три вертикали на четвертях записи — тех
   же, что подписаны на оси времени. Горизонтальной сетки нет: высоту читают
   относительно обычного уровня. Разметка SVG — строкой, как её вставляет
   legacy.js (до 5.4б). */
export function chartGrid(median: number): string {
  const quarters = [250, 500, 750].map(x =>
    `<line class="peakchart__grid" x1="${x}" y1="0" x2="${x}" y2="${CHART_BASE}"
      vector-effect="non-scaling-stroke"/>`).join('')
  const base = `<line class="peakchart__base" x1="0" y1="${CHART_BASE}" x2="1000" y2="${CHART_BASE}"
      vector-effect="non-scaling-stroke"/>`
  if (!(median > 0)) return quarters + base
  const y = chartY(median).toFixed(2)
  return quarters + base + `<line class="peakchart__typical" x1="0" y1="${y}" x2="1000" y2="${y}"
      vector-effect="non-scaling-stroke"/>`
}

/* Окно клипа: отрезок записи [from, to], который стал клипом, в единицах
   viewBox. Окно реакции (clip_start..clip_end) — настоящее измерение, но шире
   CLIP_MIN рисуется только окно, которое и правда шире. */
export function momentWindow(m: Moment, total: number): { x: number; w: number } {
  const at = momentSeconds(m)
  let from = typeof m.from === 'number' ? m.from : null
  let to = typeof m.to === 'number' ? m.to : null
  if (from === null || to === null || !(to > from)) {
    const span = Number(m.span) || 0
    from = at - span / 2
    to = at + span / 2
  }
  const w = Math.max(CLIP_MIN, ((to - from) / total) * 1000)
  const centre = ((from + to) / 2 / total) * 1000
  return { x: Math.max(0, Math.min(1000 - w, centre - w / 2)), w }
}

/* Окна клипов вырезают из кривой яркий дубль заливки и линии: на записи видно,
   какие её куски стали клипами, и это та же кривая, а не полоса поверх неё. */
export function clipWindows(list: Moment[], total: number): string {
  if (!(total > 0)) return ''
  const rects = list.map(m => {
    const { x, w } = momentWindow(m, total)
    return `<rect x="${x.toFixed(2)}" y="0" width="${w.toFixed(2)}" height="100"/>`
  }).join('')
  return `<defs><clipPath id="peakClipWin">${rects}</clipPath></defs>`
}

/* Раскладка номеров по рядам. Два момента в минуте друг от друга на
   четырёхчасовой записи — это семь пикселей, и номера легли бы друг на друга.
   Тогда соседний номер поднимается рядом выше, а ножка удлиняется до своей
   точки. Рядов до трёх: двух не хватает на телефоне, где восемь моментов
   делят 290 пикселей. Считается в пикселях — заново при каждой смене ширины. */
export const PIN_GAP = 24      // ширина номера с зазором, px
export const PIN_LANES = 3

/** Ряд для каждого номера (в порядке входа) и сколько рядов занято. */
export function pinLanes(xs: number[], gap = PIN_GAP, maxLanes = PIN_LANES): { lanes: number[]; count: number } {
  const order = xs.map((x, i) => ({ x, i })).sort((a, b) => a.x - b.x)
  const last = new Array<number>(maxLanes).fill(-Infinity)
  const lanes = new Array<number>(xs.length).fill(0)
  let count = 1
  for (const pin of order) {
    let lane = last.findIndex(x => pin.x - x >= gap)
    // Не влез ни в один ряд (очень плотная запись на узком экране): кладём
    // туда, где сосед дальше. Кольцо цветом подложки разведёт два номера.
    if (lane < 0) lane = last.indexOf(Math.min(...last))
    last[lane] = pin.x
    lanes[pin.i] = lane
    count = Math.max(count, lane + 1)
  }
  return { lanes, count }
}
