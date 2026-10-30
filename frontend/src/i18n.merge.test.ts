// @vitest-environment node
import { expect, it } from 'vitest'
import source from '../public/i18n.js?raw'

// Порция 6 слияния с production: ключи, которые изменили обе линии, решены
// явно (92-merge-log.md). Словарь — последовательность Object.assign, поэтому
// проверяется итоговое значение, а не строка в файле.
type Dict = Record<string, Record<string, string>>

function load(): Dict {
  const window: { translations?: Dict } = {}
  const document = { addEventListener() {}, querySelectorAll: () => [], documentElement: {} }
  const localStorage = { getItem: () => null, setItem() {} }
  new Function('window', 'document', 'localStorage', 'navigator', source)(
    window, document, localStorage, { language: 'ru' })
  return window.translations!
}

const dict = load()
const LANGS = ['ru', 'en', 'pl', 'uk', 'de', 'es', 'fr']

// Plural forms differ by language (CLDR): English has no few/many.
const PLURAL = /_(zero|one|two|few|many|other)$/
const plain = (lang: string) => Object.keys(dict[lang]!).filter(key => !PLURAL.test(key)).sort()

// Русский, английский и польский (язык пилота) полные. Украинский, немецкий,
// испанский и французский частичные с самого начала: недостающий ключ
// показывает запасной текст из кода. Их пробел не должен расти от слияния.
const PARTIAL_GAP = { uk: 607, de: 597, es: 607, fr: 607 } as const

it('ru, en and pl have the same keys apart from plural forms; partial languages do not lose more', () => {
  expect(Object.keys(dict).sort()).toEqual([...LANGS].sort())
  for (const lang of ['en', 'pl']) expect(plain(lang), lang).toEqual(plain('ru'))
  for (const [lang, gap] of Object.entries(PARTIAL_GAP)) {
    const missing = plain('ru').filter(key => !(key in dict[lang]!))
    expect(missing.length, lang).toBeLessThanOrEqual(gap)
  }
})

it.each([
  ['js_pilot_paused', 'Новые задачи временно приостановлены. Готовые клипы и история доступны.'],
  ['js_disk_space_low', 'На сервере мало свободного места. Новые задачи временно недоступны. Повторите позже.'],
  ['auth_invite_ph', 'Код приглашения обязателен'],
  ['js_foot_delete_err', 'Не удалось удалить файл. Повторите позже.'],
])('production wording: %s', (key, text) => {
  expect(dict.ru![key]).toBe(text)
})

it.each([
  ['auth_login_lede', 'Продолжим с того места, где остановились: история нарезки и готовые клипы ждут в аккаунте.'],
  ['auth_err_invite_required', 'Для регистрации нужен код приглашения'],
  ['auth_err_invite_mismatch', 'Приглашение выписано на другой адрес почты'],
  ['auth_err_invalid_input', 'Сервер не принял данные формы. Проверьте поля и попробуйте ещё раз'],
])('migration-line wording: %s', (key, text) => {
  expect(dict.ru![key]).toBe(text)
})

it.each([
  'set_storage_used', 'set_storage_cache', 'set_storage_free', 'set_clear_cache', 'set_clear_output',
  'set_storage_lede', 'set_clear_cache_note', 'set_clear_output_note', 'auth_forgot_note',
  'js_start_queue_full', 'js_start_queue_unavailable', 'js_subs_note_footage',
])('removed unused key %s stays removed in every language', key => {
  for (const lang of LANGS) expect(dict[lang]![key], lang).toBeUndefined()
})
