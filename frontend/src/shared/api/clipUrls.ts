/* Ссылки на файлы клипа: что считается ссылкой, а что нет.

   Поле карточки или ответ сервера бывают пустыми, а после склейки из пустого
   поля ссылка превращается в строку «undefined» или «null». Такую ссылку
   нельзя отправлять в запрос и нельзя класть в карточку: сервер не найдёт
   клип, а плеер получит мусор. Обе проверки зовёт весь код карточки до
   запроса и после ответа; legacy.js же отдаёт их странице как
   window.isNonEmptyString и window.isValidClipUrl.

   Только чистые функции — без DOM и глобалов. */

/** Непустая строка: не только пробелы и не «undefined» или «null» словами. */
export function isNonEmptyString(val: unknown): boolean {
  return typeof val === 'string' && val.trim().length > 0 && val !== 'undefined' && val !== 'null'
}

/**
 * Годная ссылка на файл клипа: непустая строка, которая и после раскодирования
 * %-кодов не пуста и не «undefined» или «null» ('%75ndefined' — это 'undefined',
 * '%20' — пробел). Ссылка, которую раскодировать не удаётся (оборванный %-код),
 * годной остаётся: подписанные ссылки хранилища кодируются по-своему, и
 * отвергать их на этом основании нельзя.
 */
export function isValidClipUrl(url: unknown): boolean {
  if (!isNonEmptyString(url)) return false
  try {
    const d = decodeURI(url as string).trim()
    if (d === '' || d === 'undefined' || d === 'null') return false
  } catch {
    // Не раскодируется — не повод отвергать ссылку.
  }
  return true
}

/* Ссылка на файл клипа, готовая для атрибута src или href.

   Бывает двух видов. Путь /files/... — локальный инструмент: имена файлов с
   кириллицей и пробелами, и кодировать их обязательно. Полная ссылка
   https://... — подписанная ссылка хранилища: она уже закодирована, и
   повторное кодирование превращает % в %25, после чего подпись не сходится и
   хранилище отвечает 403. */
export function mediaUrl(url: unknown): string {
  if (!url) return ''
  return /^https?:\/\//i.test(url as string) ? url as string : encodeURI(url as string)
}
