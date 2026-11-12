// @vitest-environment node
import { expect, it } from 'vitest'
import { footageStoreKey } from './footageStore'

// Ключ памяти выбора вставки. До 6.6г-г2 его держал только срез 2 стенда
// compare:legacy (ловушка M09); чтение записи проверяет editorPageCards.footage.test.

it('без момента (пустой candidate) ключ берётся по карточке', () => {
  expect(footageStoreKey('run1', 'cand1', 'k1')).toBe('peakclip:footage:run1:cand1')
  expect(footageStoreKey('run1', '', 'k1')).toBe('peakclip:footage:run1:k1')
  expect(footageStoreKey(null, null, 'k1')).toBe('peakclip:footage::k1')
})
