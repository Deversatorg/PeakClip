/* Словарь страницы редактора (порция 6.6г-г1). Раньше — функции legacy.js с
   теми же именами; словари языков страница берёт из window.translations один
   раз при сборке, как и прежде. */

export type Tr = Record<string, string>
type Translations = Record<string, Tr | undefined>

export function createPageText(translations: Translations) {
  function t(tr: Tr, key: string, fallback: string): string {
    return tr[key] !== undefined ? tr[key] : fallback
  }

  // Тот же перевод функцией (key, fallback) — так его берут модули окна клипа.
  function sayIn(tr: Tr): (key: string, fallback: string) => string {
    return (key, fallback) => t(tr, key, fallback)
  }

  /* Цепочка запасных вариантов ru -> en -> выбранный: ключа, которого нет в
     выбранном языке, на экране иначе было бы написано буквально «undefined». */
  function currentTr(): Tr {
    const lang = localStorage.getItem('ui_lang') || 'ru'
    return Object.assign({}, translations['ru'], translations['en'], translations[lang] || {})
  }

  /** Строка из словаря по ключу: нет перевода — запасной текст, нет и его — ключ. */
  function tk(key: string, fallback?: string): string {
    const value = currentTr()[key]
    return value !== undefined ? value : (fallback !== undefined ? fallback : key)
  }

  return { t, sayIn, currentTr, tk }
}

export type PageText = ReturnType<typeof createPageText>
