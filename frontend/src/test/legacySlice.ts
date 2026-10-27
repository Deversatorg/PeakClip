/* Вырезка функций из legacy.js для тестов — на время перехода.

   legacy.js нельзя импортировать: он тянет страницу целиком. Пока часть функций
   живёт в нём (например footageState — она держит состояние страницы), их тесты
   берут текст функции из файла и запускают в vm. Контекст пустой: в нём есть
   только то, что тест положил в globals. Чего функции не хватает, о том она
   сообщит ReferenceError, а не возьмёт молча глобал среды.

   Что legacy.js импортирует из модулей, тест подставляет в globals под теми же
   именами — настоящими функциями из этих модулей, не копиями.

   Помощник нужен, пока в legacy.js есть что вырезать; когда состояние страницы
   уйдёт в React (этап 4 и дальше), вместе с ним уйдут и эти тесты. */

import { createContext, runInContext } from 'node:vm'
import legacySource from '../legacy.js?raw'

/**
 * Текст функции верхнего уровня: от `function name(` (или `async function
 * name(`) до закрывающей скобки её тела. Скобки считаются как есть, без
 * разбора строк, регулярных выражений и комментариев: фигурные скобки внутри
 * вырезаемой функции должны быть парными.
 */
export function cutFunction(name: string, source: string = legacySource): string {
  const escaped = name.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
  const found = new RegExp(`(async )?function ${escaped}\\(`).exec(source)
  if (!found) throw new Error(`Function not found in legacy.js: ${name}`)
  const open = source.indexOf('{', source.indexOf(')', found.index))
  let depth = 0
  for (let i = open; open !== -1 && i < source.length; i++) {
    if (source[i] === '{') depth++
    else if (source[i] === '}') {
      depth--
      if (depth === 0) return source.slice(found.index, i + 1)
    }
  }
  throw new Error(`Could not parse function body: ${name}`)
}

/**
 * Вырезать функции из legacy.js и выполнить их в пустом контексте поверх
 * globals. Возвращает сам объект globals: вырезанные функции лежат в нём под
 * своими именами, а тест видит и всё, что положил туда сам (Map состояния,
 * заглушки). Scope — форма этого объекта для тестов; names принимает только
 * её ключи.
 */
export function sliceLegacy<Scope extends object>(
  names: readonly (keyof Scope & string)[],
  globals: object,
): Scope {
  createContext(globals)
  for (const name of names) runInContext(cutFunction(name), globals)
  return globals as Scope
}
