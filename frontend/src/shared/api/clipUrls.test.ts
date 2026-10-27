// @vitest-environment node
import { expect, it } from 'vitest'
import { isNonEmptyString, isValidClipUrl } from './clipUrls'

// Раньше первая проверка жила в app/tests/test_framing_burn_regression.cjs
// (там её звали через вырезку legacy.js); остальные закрепляют, что делают
// обе функции с тем, что в них приходит из карточки и ответа сервера.

it('isNonEmptyString и isValidClipUrl валидируют ссылки и блокируют мусор', () => {
  expect(isNonEmptyString('/files/run/clip.mp4')).toBe(true)
  expect(isNonEmptyString('https://s3.local/users/1/video.mp4')).toBe(true)
  expect(isNonEmptyString('')).toBe(false)
  expect(isNonEmptyString('   ')).toBe(false)
  expect(isNonEmptyString(null)).toBe(false)
  expect(isNonEmptyString(undefined)).toBe(false)
  expect(isNonEmptyString('undefined')).toBe(false)
  expect(isNonEmptyString('null')).toBe(false)

  expect(isValidClipUrl('/files/run/clip%201.mp4')).toBe(true)
  expect(isValidClipUrl('undefined')).toBe(false)
  expect(isValidClipUrl('null')).toBe(false)
  expect(isValidClipUrl('')).toBe(false)
  expect(isValidClipUrl(undefined)).toBe(false)
})

it('isNonEmptyString: не строка — не ссылка, а «undefined» с пробелами строку не отсекает', () => {
  expect(isNonEmptyString(NaN)).toBe(false)
  expect(isNonEmptyString(0)).toBe(false)
  expect(isNonEmptyString({})).toBe(false)
  expect(isNonEmptyString([])).toBe(false)
  // Отсекается точное слово; с пробелами его отсеет уже isValidClipUrl.
  expect(isNonEmptyString(' undefined ')).toBe(true)
})

it('isValidClipUrl раскодирует %-коды; оборванный %-код — не повод отвергать ссылку', () => {
  expect(isValidClipUrl(' undefined ')).toBe(false)
  expect(isValidClipUrl('%75ndefined')).toBe(false)
  expect(isValidClipUrl('%6Eull')).toBe(false)
  expect(isValidClipUrl('%20')).toBe(false)
  expect(isValidClipUrl('/files/run/clip%E0%A4%A.mp4')).toBe(true)
  expect(isValidClipUrl(NaN)).toBe(false)
  expect(isValidClipUrl(42)).toBe(false)
})
