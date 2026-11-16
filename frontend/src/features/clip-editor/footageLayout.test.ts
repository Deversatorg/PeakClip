// @vitest-environment node
import { expect, it } from 'vitest'
import type { FootagePick } from '../../shared/media/footage'
import { footageForBurn, footageLayoutKey } from './footageLayout'

// Вкладка «Вставка» (features/clip-editor/footageLayout.ts): раскладка одной
// строкой — по ней видно, совпадает ли выбор с тем, что уже вшито в файл.
// Сводка и тело прожига зависят от состояния страницы, их проверки — в
// legacy.footage.test.ts.

const pick: FootagePick = {
  id: 'p_gta5_mega_ramp',
  title: 'GTA 5',
  position: 'bottom',
  share: 0.45,
  focus: 0.5,
  start: 12,
  volume: 0,
}

it('раскладка в одну строку различает всё, что меняет файл', () => {
  const key = footageLayoutKey(pick)
  expect(key).toBe('p_gta5_mega_ramp|bottom|0.45|0.50|12.0|0.00')
  const changes: Partial<FootagePick>[] = [
    { id: 'p_soap' },
    { position: 'top' },
    { share: 0.5 },
    { focus: 0.4 },
    { start: 12.5 },
    { volume: 0.2 },
  ]
  for (const change of changes) {
    expect(footageLayoutKey({ ...pick, ...change }), JSON.stringify(change)).not.toBe(key)
  }
  expect(
    footageLayoutKey({ ...pick, title: 'Другое имя', ready: true }),
    'название и готовность файл не меняют',
  ).toBe(key)
})

// До 6.6г-г2 держал только срез 2 стенда compare:legacy (ловушка M16).
it('громкость вставки без числа уходит в прожиг нулём, а не NaN', () => {
  const burn = footageForBurn({ id: 'a', title: 'A', position: 'bottom', share: 0.4, focus: 0.5, start: 0, volume: undefined as never }, () => true)
  expect(burn?.volume).toBe(0)
})
