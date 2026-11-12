// @vitest-environment node
import { expect, it } from 'vitest'
import {
  footageBand,
  footageCatchUp,
  footageCleanUrl,
  footageClock,
  footageCover,
  footageDrift,
  footageGeometry,
  footagePlacement,
} from './footage'

// Вкладка «Вставка» (shared/media/footage.ts): то, что считается без браузера.
// Где должен быть ролик вставки на каждой секунде клипа, как предпросмотр режет
// кадр на холсте и где лежит чистый мастер вертикали. Раньше эти проверки
// вырезали функции из legacy.js (app/tests/test_footage_ui.cjs); теперь функции
// чистые, и тест вызывает их напрямую.

it('ролик вставки идёт по кругу с выбранной секунды', () => {
  expect(footageClock(12, 5, 60)).toBe(17)
  expect(footageClock(12, 50, 60), 'второй круг').toBe(2)
  expect(footageClock(0, 130, 60)).toBe(10)
  expect(footageClock(5, 1), 'длина ещё не известна — минута').toBe(6)
})

it('чистый мастер вертикали — сосед файла клипа', () => {
  expect(footageCleanUrl('/files/run/clip_1_vertical.mp4?t=17#t=0.1')).toBe(
    '/files/run/clip_1_vertical.clean.mp4',
  )
  expect(footageCleanUrl('/files/run/clip_1_vertical.clean.mp4'), 'уже чистый').toBe('')
  expect(
    footageCleanUrl('https://storage.example/b/runs/1/v2/clip.mp4?X-Amz-Signature=1'),
    'подписанную ссылку хранилища не переделать',
  ).toBe('')
  expect(footageCleanUrl('')).toBe('')
})

// Холст предпросмотра обязан резать кадр так же, как ffmpeg при прожиге
// (jobs/rerender.py: split_heights, footage_graph), иначе предпросмотр врёт.
const close = (got: number, want: number, what: string) =>
  expect(Math.abs(got - want) < 0.51, `${what}: ${got} ≈ ${want}`).toBe(true)

it('холст: вставка снизу и сверху делят кадр так же, как прожиг', () => {
  const bottom = footageGeometry(1080, 1920, { share: 0.45, position: 'bottom' })
  close(bottom.clipH, 1056, 'полоса клипа')
  close(bottom.footH, 864, 'вставка')
  expect(bottom.clipY).toBe(0)
  close(bottom.footY, 1056, 'вставка под клипом')
  const top = footageGeometry(1080, 1920, { share: 0.45, position: 'top' })
  close(top.clipY, 864, 'клип под вставкой')
  expect(top.footY).toBe(0)
})

it('холст: полоса клипа — как crop в ffmpeg', () => {
  // Прожиг: crop=1080:1056:0:(1920-1056)*focus на кадре 1080x1920.
  for (const focus of [0, 0.3, 0.5, 1]) {
    const band = footageBand(1080, 1920, 1080, 1056, focus)
    expect([band.sx, band.sw]).toStrictEqual([0, 1080])
    close(band.sh, 1056, 'высота полосы')
    close(band.sy, (1920 - 1056) * focus, `сдвиг при focus=${focus}`)
  }
  // Холст в окне меньше кадра — та же доля кадра, другой масштаб.
  const small = footageBand(720, 1280, 281, ((281 * 16) / 9) * 0.55, 0.5)
  close(small.sh, 1280 * 0.55, 'на маленьком холсте полоса — та же доля кадра')
})

it('холст: ролик заполняет свою часть с обрезкой по центру', () => {
  // 4K 16:9 в полосу 1080x864: по высоте целиком, бока срезаны поровну.
  const wide = footageCover(3840, 2160, 1080, 864)
  close(wide.sh, 2160, 'высота')
  close(wide.sw, 2700, 'ширина')
  close(wide.sx, 570, 'срез слева')
  expect(wide.sy).toBe(0)
  // Вертикальный ролик в ту же полосу: по ширине целиком, срез сверху и снизу.
  const tall = footageCover(1080, 1920, 1080, 864)
  expect(tall.sx).toBe(0)
  close(tall.sh, 864, 'высота')
  close(tall.sy, 528, 'срез сверху')
})

it('масштаб вставки: по центру, как в прожиге (footage_placement)', () => {
  // Те же случаи, что в test_footage.py: ролик 1920x1080 в полосе 1080x864.
  const full = footagePlacement(1920, 1080, 1080, 864, 1)
  close(full.dw, 1536, '100%: ширина')
  close(full.dh, 864, '100%: высота')
  close(full.dx, -228, '100%: поровну за края')
  expect(full.fill).toBe(false)
  const big = footagePlacement(1920, 1080, 1080, 864, 1.5)
  close(big.dw, 2304, '150%')
  close(big.dy, -216, '150%: и сверху, и снизу')
  expect(big.fill).toBe(false)
  const small = footagePlacement(1920, 1080, 1080, 864, 0.5)
  close(small.dw, 768, '50%')
  close(small.dx, 156, '50%: по центру')
  close(small.dy, 216, '50%: по центру')
  expect(small.fill, 'по краям — размытая подложка').toBe(true)
  expect(footagePlacement(1920, 1080, 1080, 864, undefined).fill, 'без масштаба — 100%').toBe(false)
})

it('ролик догоняет клип скоростью, а не перемоткой', () => {
  close(footageDrift(10.3, 10, 60), 0.3, 'отстаёт')
  close(footageDrift(0.1, 59.9, 60), 0.2, 'стык круга — это рядом, а не минута')
  close(footageDrift(59.9, 0.1, 60), -0.2, 'и в обратную сторону')
  expect(footageCatchUp(0.01), 'в пределах кадра — как есть').toBe(1)
  expect(footageCatchUp(0.3) > 1 && footageCatchUp(-0.3) < 1).toBe(true)
  expect(footageCatchUp(5), 'не быстрее +40%').toBe(1.4)
  expect(footageCatchUp(-5), 'не медленнее −40%').toBe(0.6)
})

// Границы, которые до 6.6г-г2 держал только срез 2 стенда compare:legacy
// (ловушки M03, M04, M05, M08).
it('доля вставки 0 или мусор — по умолчанию 45% кадра', () => {
  expect(footageGeometry(1080, 1000, { share: 0, position: 'bottom' }).footH).toBe(450)
  expect(footageGeometry(1080, 1000, { share: 'x' as never, position: 'bottom' }).footH).toBe(450)
})

it('расхождение по кругу: больше половины ролика — значит, с другой стороны', () => {
  expect(footageDrift(40, 0, 60)).toBe(-20)
  expect(footageDrift(25, 0, 60)).toBe(25)
})

it('расхождение меньше 0,04 с не трогает скорость, ровно 0,04 — уже догоняет', () => {
  expect(footageCatchUp(0.039)).toBe(1)
  expect(footageCatchUp(0.04)).not.toBe(1)
})

it('размытая подложка нужна, только когда ролик не достаёт до края больше чем на полпикселя', () => {
  // Ролик 100x100 в окне 100x100 при масштабе 0,9955: недостаёт 0,45 px — подложки нет.
  expect(footagePlacement(100, 100, 100, 100, 0.9955).fill).toBe(false)
  expect(footagePlacement(100, 100, 100, 100, 0.994).fill).toBe(true)
})
