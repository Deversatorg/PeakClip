// @vitest-environment node
import { expect, it } from 'vitest'
import {
  clipDuration,
  clipPeak,
  clockFine,
  dropUnderPeak,
  findDrop,
  laneAt,
  loudnessAt,
  musicFragment,
  seatFragment,
  slipBase,
  slipTo,
  trackDuration,
  trimTo,
  type FragmentPick,
  type TrackShape,
} from './musicLane'

// Лента под рамкой (вкладка «Музыка», shared/media/musicLane.ts): арифметика
// выбора фрагмента без браузера. Лента едет под неподвижной рамкой клипа, края
// области подрезаются, дроп встаёт под пик реакции — всё это числа
// start / length / offset, и проверяются они здесь. Раньше эти же 13 проверок
// вырезали функции из legacy.js и гоняли их на подставной карточке; теперь
// функции чистые, и карточку заменяют те же значения.

// Карточка клипа, как её читает legacy.js: длина клипа и пик реакции лежат в
// атрибутах data-duration и data-peak (пик пуст, если его нет), а форма звука
// трека — на дорожке, если лента загружена.
interface Card {
  shape: TrackShape | null
  clipLen: number
  peak: number | null
}

function card({
  clip,
  peak = null,
  shape = null,
}: {
  clip: number
  peak?: number | null
  shape?: TrackShape | null
}): Card {
  return {
    shape,
    clipLen: clipDuration(String(clip)),
    peak: clipPeak(peak === null ? '' : String(peak)),
  }
}

// Аргументы чистых функций из карточки — так же, как собирают их обёртки в legacy.js.
const sizeOf = (c: Card, pick: FragmentPick) => ({
  trackLen: trackDuration(c.shape, pick),
  clipLen: c.clipLen,
})
const targetOf = (c: Card, pick: FragmentPick) => ({
  ...sizeOf(c, pick),
  shape: c.shape,
  peak: c.peak,
})

// Трек: тихо до секунды drop, громко после. Шесть столбиков на секунду, как у сервера.
function shape(id: string, seconds: number, drop: number) {
  const peaks: number[] = Array.from({ length: seconds * 6 }, (_, i) => (i / 6 < drop ? 0.1 : 0.9))
  return { kind: 'full', id, duration: seconds, peaks }
}

const near = (got: number | null, want: number) =>
  expect(got !== null && Math.abs(got - want) < 0.051, `${got} ≈ ${want}`).toBe(true)

// Секунда клипа, на которую пришёлся дроп, лежащий на секунде dropAt трека.
const dropOnClip = (pick: FragmentPick, dropAt: number) =>
  Number(pick.offset) - Number(pick.start) + dropAt

it('фрагмент приводится к границам трека и клипа', () => {
  const c = card({ clip: 22, shape: shape('1', 200, 60) })
  const pick = { id: '1', start: 95.53, length: 80, offset: 9 }
  const f = musicFragment(pick, sizeOf(c, pick))
  expect([f.start, f.length, f.offset]).toEqual([95.5, 22, 0])
  const far = { id: '1', start: 500, length: 10, offset: 40 }
  const tail = musicFragment(far, sizeOf(c, far))
  expect([tail.start, tail.length, tail.offset]).toEqual([190, 10, 12])
})

it('пока лента не загружена, длину трека помнит сам выбор', () => {
  // Прожиг с вкладки «Заголовок»: «Музыку» не открывали, формы звука нет.
  const c = card({ clip: 22 })
  const pick = { id: '1', start: 95, length: 22, offset: 0, duration: 200 }
  const f = musicFragment(pick, sizeOf(c, pick))
  expect(f.start).toBe(95)
  const forgotten = { id: '1', start: 95, length: 22, offset: 0 }
  const old = musicFragment(forgotten, sizeOf(c, forgotten))
  expect(old.start, 'старый выбор без длины — это превью, 30 секунд').toBe(8)
})

it('длинный трек: лента едет, музыка остаётся на весь клип', () => {
  const c = card({ clip: 22, shape: shape('1', 200, 60) })
  const pick = { id: '1', start: 0, length: 22, offset: 0 }
  const base = slipBase(pick, sizeOf(c, pick))
  slipTo(pick, base, -50)
  expect([pick.start, pick.length, pick.offset]).toEqual([50, 22, 0])
  slipTo(pick, base, -500)
  expect(
    [pick.start, pick.length, pick.offset],
    'конец трека заехал в рамку — музыка кончается вместе с ним, но не короче трёх секунд',
  ).toEqual([197, 3, 0])
  slipTo(pick, base, 10)
  expect(
    [pick.start, pick.length, pick.offset],
    'начало трека заехало в рамку — музыка вступает позже',
  ).toEqual([0, 12, 10])
})

it('превью короче клипа: лента двигается по клипу целиком', () => {
  const c = card({ clip: 60, shape: shape('1', 30, 10) })
  const pick = { id: '1', start: 0, length: 30, offset: 10 }
  const base = slipBase(pick, sizeOf(c, pick))
  expect([base.glueL, base.glueR]).toEqual([true, true])
  slipTo(pick, base, 20)
  expect([pick.start, pick.length, pick.offset]).toEqual([0, 30, 20])
  slipTo(pick, base, 45)
  expect([pick.start, pick.length, pick.offset], 'хвост ушёл за конец клипа').toEqual([0, 15, 45])
  slipTo(pick, base, -10)
  expect(
    [pick.start, pick.length, pick.offset],
    'начало ушло за начало клипа',
  ).toEqual([10, 20, 0])
  // Обратно — и лента снова целая: приклеенные края едут вместе с ней.
  const back = slipBase(pick, sizeOf(c, pick))
  slipTo(pick, back, 5)
  expect([pick.start, pick.length, pick.offset]).toEqual([0, 30, 5])
})

it('подрезка двигает край области, а лента под ним стоит', () => {
  const c = card({ clip: 22, shape: shape('1', 200, 60) })
  const pick = { id: '1', start: 50, length: 22, offset: 0 }
  const base = slipBase(pick, sizeOf(c, pick))
  trimTo(pick, base, 'a', 5)
  expect([pick.start, pick.length, pick.offset]).toEqual([55, 17, 5])
  trimTo(pick, base, 'a', 21)
  expect([pick.start, pick.length, pick.offset], 'не короче трёх секунд').toEqual([69, 3, 19])
  trimTo(pick, base, 'b', 10)
  expect([pick.start, pick.length, pick.offset]).toEqual([50, 10, 0])
  trimTo(pick, base, 'b', Infinity)
  expect([pick.start, pick.length, pick.offset], 'не дальше конца клипа').toEqual([50, 22, 0])
})

it('дроп — место, где громкость выросла и удержалась', () => {
  near(findDrop(shape('1', 200, 60), 0, 200), 60)
  expect(findDrop(shape('1', 200, 60), 199.9, 200), 'в отрезке негде искать').toBeNull()
})

it('«Дроп под пик» ставит дроп на секунду пика', () => {
  const c = card({ clip: 22, peak: 6, shape: shape('1', 200, 60) })
  const pick = { id: '1', start: 0, length: 22, offset: 0 }
  dropUnderPeak(pick, targetOf(c, pick))
  near(dropOnClip(pick, 60), 6)
  expect([pick.length, pick.offset], 'музыка по-прежнему на весь клип').toEqual([22, 0])
})

it('дроп у самого начала трека: ищем тот, что можно довезти до пика целиком', () => {
  // До дропа на 2-й секунде не хватает четырёх секунд трека: пик на 6-й.
  const early = shape('1', 200, 2)
  for (let i = 100 * 6; i < 110 * 6; i++) early.peaks[i] = 0.05 // провал и второй подъём на 110-й
  const c = card({ clip: 22, peak: 6, shape: early })
  const pick = { id: '1', start: 0, length: 22, offset: 0 }
  dropUnderPeak(pick, targetOf(c, pick))
  near(dropOnClip(pick, 110), 6)
  expect(pick.length).toBe(22)
})

it('новый выбор: музыка на весь клип, дроп под пиком', () => {
  const c = card({ clip: 22, peak: 6, shape: shape('1', 200, 60) })
  const pick: FragmentPick = { id: '1' }
  seatFragment(pick, targetOf(c, pick))
  expect([pick.start, pick.length, pick.offset]).toEqual([54, 22, 0])
})

it('новый выбор на превью короче клипа: всё превью, дроп под пиком', () => {
  const c = card({ clip: 60, peak: 40, shape: shape('1', 30, 10) })
  const pick: FragmentPick = { id: '1' }
  seatFragment(pick, targetOf(c, pick))
  expect([pick.start, pick.length, pick.offset]).toEqual([0, 30, 30])
})

it('клип без пика: дроп на первой трети клипа', () => {
  const c = card({ clip: 30, shape: shape('1', 200, 60) })
  const pick: FragmentPick = { id: '1' }
  seatFragment(pick, targetOf(c, pick))
  near(dropOnClip(pick, 60), 10)
})

it('подпись времени — с десятыми, поля дорожки — по 10%', () => {
  expect(clockFine(72.44)).toBe('1:12.4')
  expect(clockFine(59.96)).toBe('1:00.0')
  expect(laneAt(0, 22)).toBe(0.1)
  near(laneAt(22, 22), 0.9)
  near(laneAt(11, 22), 0.5)
})

it('громкость на отрезке ленты', () => {
  const s = { duration: 1, peaks: [0.2, 0.8, 0.4, 0.4, 0.4, 0.4] }
  expect(loudnessAt(s, 0, 0.5), 'отрезок из нескольких столбиков — самый громкий').toBe(0.8)
  near(loudnessAt(s, 0.125, 0.2084), 0.5) // между первым и вторым — плавно
  expect(loudnessAt(null, 0, 1), 'формы нет — ровная полоса').toBe(0.18)
})

// Границы, которые до 6.6г-г2 держал только срез 1 стенда compare:legacy
// (ловушки cell-nullish, glue-near, min-length).
it('дыра (null) в пиках с сервера читается тишиной, а не NaN', () => {
  const shape = { duration: 3, peaks: [0.2, null, 0.4] as unknown as number[] }
  expect(loudnessAt(shape, 1, 2)).toBe(0)
})

it('край ленты приклеен к концу трека, только если до конца не дальше 0,05 с', () => {
  // Фрагмент округляется до 0,1 с, длина трека — нет: зазор у правого края
  // меряется точно. Фрагмент 5–10 с, трек 10,04 с — приклеен; 10,055 с — нет.
  expect(slipBase({ start: 5, length: 5, offset: 0 }, { trackLen: 10.04, clipLen: 20 }).glueR).toBe(true)
  expect(slipBase({ start: 5, length: 5, offset: 0 }, { trackLen: 10.055, clipLen: 20 }).glueR).toBe(false)
})

it('самый короткий звук — полсекунды: короче трек фрагмент не урезает до полсекунды', () => {
  expect(musicFragment({ length: 0 }, { trackLen: 0.52, clipLen: 10 }).maxLen).toBe(0.52)
  expect(musicFragment({ length: 0 }, { trackLen: 0.2, clipLen: 10 }).maxLen).toBe(0.5)
})
