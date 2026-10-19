/* Лента под рамкой клипа, вкладка «Музыка»: арифметика выбора фрагмента.

   Только числа и чистые функции — без DOM и глобалов. Длина клипа, пик
   реакции, длина звука и форма трека приходят аргументами. Прочитать их из
   карточки — дело вызывающего: в legacy.js это тонкие обёртки с прежними
   именами, которые читают карточку и зовут функции отсюда.

   Выбор хранится тремя числами: start — секунда трека, length — длина,
   offset — секунда клипа, где музыка вступает. Положение ленты — их разность:
   p = offset − start, секунда клипа, на которую приходится начало трека.

   slipTo, trimTo, dropUnderPeak и seatFragment пишут результат прямо в выбор
   (pick), а не возвращают новый: выбор лежит в памяти страницы, и его держат
   по ссылке. */

/** Длина превью Deezer, секунды; её же берём, когда настоящей длины не знаем. */
export const PREVIEW_SECONDS = 30
const MIN_FRAGMENT = 3 // короче трёх секунд трек не «читается»
export const LANE_MARGIN = 0.1 // поля дорожки по бокам от рамки клипа; в index.css те же 10%

/** Форма звука: громкость столбиками на всю длину трека. */
export interface PeakShape {
  /** Длина звука, секунды. */
  duration: number
  peaks: readonly number[]
}

/** Форма, загруженная для трека: по id видно, для какого выбора она считана. */
export interface TrackShape extends PeakShape {
  id: string
}

/** Выбор трека для клипа — только то, от чего зависит фрагмент. */
export interface FragmentPick {
  id?: string
  /** Длина звука, от которого считан фрагмент, — запоминается в выборе. */
  duration?: number | null
  /** Секунда трека, с которой звучит фрагмент. */
  start?: number | null
  length?: number | null
  /** Секунда клипа, где музыка вступает. */
  offset?: number | null
}

/** Длины, от которых считается фрагмент, секунды. */
export interface LaneSize {
  trackLen: number
  clipLen: number
}

/** Выбор, приведённый к границам, и длины, от которых он считан. */
export interface LaneFragment extends LaneSize {
  start: number
  length: number
  offset: number
  maxLen: number
  minLen: number
}

/** С чего начинается жест; см. slipBase. */
export interface SlipBase extends LaneSize {
  a: number
  b: number
  p: number
  minLen: number
  glueL: boolean
  glueR: boolean
}

/**
 * Куда ставить дроп: длины, форма звука (null — ленты ещё нет) и пик клипа
 * (null — пика нет). Ядро читает форму первой, а пик — только когда форма есть,
 * и обращается к ним по ходу расчёта, а не заранее. Кто берёт их из карточки,
 * может отдать геттеры: карточка тогда читается в прежнем порядке.
 */
export interface DropTarget extends LaneSize {
  shape: PeakShape | null | undefined
  peak: number | null
}

/**
 * Элемент массива чисел. За краем массива — NaN: в арифметике JS undefined
 * давал именно его, и расчёты ниже не должны менять результат от того, что
 * типы теперь требуют проверки индекса.
 */
function cell(list: readonly number[], i: number): number {
  const v = list[i]
  return v === undefined ? NaN : v
}

export function clampTo(value: number, low: number, high: number): number {
  return Math.min(Math.max(value, low), high)
}

/** Секунды с десятыми: шаг подгонки — 0,1 с, и подпись должна его показывать. */
export function clockFine(value: number): string {
  const tenths = Math.max(0, Math.round((+value || 0) * 10))
  const s = Math.floor((tenths % 600) / 10)
  return `${Math.floor(tenths / 600)}:${String(s).padStart(2, '0')}.${tenths % 10}`
}

/**
 * Длина звука, от которого считан фрагмент. Лента загружена (shape того же
 * трека, что выбран) — говорит она; иначе — длина, запомненная в выборе:
 * прожиг с вкладки «Заголовок» не должен обрезать секунду начала по тридцати
 * секундам превью, пока «Музыку» у этого клипа ещё не открывали.
 */
export function trackDuration(
  shape: TrackShape | null | undefined,
  pick: FragmentPick | null | undefined,
): number {
  if (shape && pick && shape.id === pick.id) return shape.duration
  return Number(pick && pick.duration) || PREVIEW_SECONDS
}

/**
 * Длина клипа из атрибута карточки (data-duration). Нет, ноль или не число —
 * как у превью: тридцать секунд.
 */
export function clipDuration(raw: string | number | null | undefined): number {
  return Number(raw) || PREVIEW_SECONDS
}

/**
 * Секунда клипа, на которую пришёлся пик реакции, из атрибута карточки
 * (data-peak). Пустой атрибут — пика нет, null.
 */
export function clipPeak(raw: string | undefined): number | null {
  return raw === '' || raw === undefined ? null : Number(raw)
}

/** Место на дорожке для секунды клипа: доля ширины с учётом полей. */
export function laneAt(clipTime: number, clipLen: number): number {
  return LANE_MARGIN + (clipTime / clipLen) * (1 - 2 * LANE_MARGIN)
}

/**
 * Выбор, приведённый к границам: фрагмент не длиннее трека и клипа и не
 * короче трёх секунд, начало внутри трека, место — внутри клипа.
 */
export function musicFragment(pick: FragmentPick, { trackLen, clipLen }: LaneSize): LaneFragment {
  const maxLen = Math.max(0.5, Math.min(trackLen, clipLen))
  const minLen = Math.min(MIN_FRAGMENT, maxLen)
  const length = clampTo(Number(pick.length) || maxLen, minLen, maxLen)
  const start = clampTo(Number(pick.start) || 0, 0, Math.max(0, trackLen - length))
  const offset = clampTo(Number(pick.offset) || 0, 0, Math.max(0, clipLen - length))
  const round = (v: number) => Math.round(v * 10) / 10
  return {
    start: round(start),
    length: round(length),
    offset: round(offset),
    trackLen,
    clipLen,
    maxLen,
    minLen,
  }
}

/**
 * С чего начинается жест: где музыка звучит в клипе (a…b), где лежит лента
 * (p) и какие края области «приклеены» к концам трека. Приклеенный край едет
 * вместе с лентой — так короткое превью целиком двигается по длинному клипу;
 * неприклеенный стоит в клипе, и под ним просто меняется кусок трека.
 */
export function slipBase(pick: FragmentPick, size: LaneSize): SlipBase {
  const f = musicFragment(pick, size)
  const a = f.offset
  const b = f.offset + f.length
  const near = 0.05
  return {
    a,
    b,
    p: f.offset - f.start,
    trackLen: f.trackLen,
    clipLen: f.clipLen,
    minLen: f.minLen,
    glueL: f.start <= near && a > near,
    glueR: f.start + f.length >= f.trackLen - near && b < f.clipLen - near,
  }
}

/**
 * Лента на новом месте p. Конец трека, заехавший в рамку, укорачивает
 * область — музыка кончается вместе с треком, и это видно; совсем увезти
 * ленту нельзя: в рамке остаётся не меньше minLen.
 */
export function slipTo(pick: FragmentPick, base: SlipBase, p: number): void {
  const low = base.minLen + (base.glueL ? 0 : base.a) - base.trackLen
  const high = (base.glueR ? base.clipLen : base.b) - base.minLen
  p = clampTo(p, low, high)
  const a = base.glueL ? Math.max(0, p) : Math.max(base.a, p)
  const b = base.glueR
    ? Math.min(base.clipLen, p + base.trackLen)
    : Math.min(base.b, p + base.trackLen)
  pick.offset = a
  pick.start = a - p
  pick.length = b - a
}

/** Подрезка: край области встаёт на секунду клипа at, лента под ним не едет. */
export function trimTo(pick: FragmentPick, base: SlipBase, edge: 'a' | 'b', at: number): void {
  let a = base.a
  let b = base.b
  if (edge === 'a') a = clampTo(at, Math.max(0, base.p), base.b - base.minLen)
  else b = clampTo(at, base.a + base.minLen, Math.min(base.clipLen, base.p + base.trackLen))
  pick.offset = a
  pick.start = a - base.p
  pick.length = b - a
}

/**
 * Дроп — место, где громкость резче всего выросла и удержалась: средняя за
 * две секунды после минус средняя за две секунды до. Секунда трека или null.
 */
export function findDrop(shape: PeakShape, from: number, to: number): number | null {
  const peaks = shape.peaks
  const n = peaks.length
  const per = n / shape.duration
  const span = Math.max(2, Math.round(2 * per))
  const sums = [0]
  let total = 0
  peaks.forEach((v) => {
    total += v
    sums.push(total)
  })
  let best = -Infinity
  let at: number | null = null
  const first = Math.max(span, Math.ceil(from * per))
  const last = Math.min(n - span, Math.floor(to * per))
  for (let i = first; i <= last; i++) {
    const rise = cell(sums, i + span) - 2 * cell(sums, i) + cell(sums, i - span)
    if (rise > best) {
      best = rise
      at = i / per
    }
  }
  return at
}

/**
 * Поставить дроп трека под пик реакции (нет пика — на первую треть клипа).
 * Сначала ищем дроп там, откуда его можно довезти до пика, не укоротив
 * музыку: перед ним должно хватить трека до начала клипа, после — до конца.
 * Формы звука нет — ничего не делаем и пик не читаем.
 */
export function dropUnderPeak(pick: FragmentPick, target: DropTarget): void {
  const { shape } = target
  if (!shape) return
  const base = slipBase(pick, target)
  const { peak } = target
  const anchor = peak === null ? base.clipLen / 3 : peak
  const spare = base.trackLen - base.clipLen
  const from = spare >= 0 ? anchor : anchor + spare
  const to = spare >= 0 ? anchor + spare : anchor
  let at = findDrop(shape, Math.max(0, from), Math.min(base.trackLen, to))
  if (at === null) at = findDrop(shape, 0, base.trackLen)
  if (at !== null) slipTo(pick, base, anchor - at)
}

/**
 * Новый выбор: музыка на весь клип (или весь трек, если он короче клипа) и
 * дроп под пиком.
 */
export function seatFragment(pick: FragmentPick, target: DropTarget): void {
  pick.start = 0
  pick.offset = 0
  pick.length = undefined
  pick.length = musicFragment(pick, target).length
  dropUnderPeak(pick, target)
  const f = musicFragment(pick, target)
  pick.start = f.start
  pick.length = f.length
  pick.offset = f.offset
}

/**
 * Громкость на отрезке трека: самый громкий столбик отрезка. Если отрезок
 * уже одного столбика (короткий клип, лента растянута) — плавно между
 * соседними, иначе лента шла бы лесенкой. Формы нет — ровная полоса.
 */
export function loudnessAt(shape: PeakShape | null | undefined, from: number, to: number): number {
  if (!shape) return 0.18
  const peaks = shape.peaks
  const n = peaks.length
  const a = (from / shape.duration) * n
  const b = (to / shape.duration) * n
  if (b - a <= 1) {
    const mid = clampTo((a + b) / 2 - 0.5, 0, n - 1)
    const i = Math.floor(mid)
    const next = Math.min(n - 1, i + 1)
    return cell(peaks, i) + (cell(peaks, next) - cell(peaks, i)) * (mid - i)
  }
  let top = 0
  for (let i = Math.max(0, Math.floor(a)); i < Math.min(n, Math.ceil(b)); i++) {
    top = Math.max(top, cell(peaks, i))
  }
  return top
}
