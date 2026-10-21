/* Исходники для стенда: старая сторона читается из git, новая — из рабочей
   копии; из текста вырезаются функции и константы; модули на TypeScript
   загружаются без сборки.

   Переводы строк. В рабочей копии на Windows файлы с CRLF, в git — с LF
   (core.autocrlf), поэтому всё, что читается отсюда, приводится к LF. Вырезка и
   поломки работают с одним видом текста.

   Модули на TypeScript. Типы стирает module.stripTypeScriptTypes (Node 22.13 и
   новее), результат грузится как ES-модуль по data:-адресу; относительные
   импорты между модулями заменяются адресами уже собранных зависимостей.
   Файлов на диске не появляется, а поломка — это замена текста в памяти до
   стирания типов. */

import { execFileSync } from 'node:child_process'
import fs from 'node:fs'
import * as nodeModule from 'node:module'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const HERE = path.dirname(fileURLToPath(import.meta.url))

/** Папка frontend/ */
export const FRONTEND_DIR = path.resolve(HERE, '..', '..', '..')
/** Папка frontend/src/ */
export const SRC_DIR = path.join(FRONTEND_DIR, 'src')

/** @param {string} text */
const toLf = (text) => text.replace(/\r\n/g, '\n')

/** @param {string[]} args */
function git(args) {
  return execFileSync('git', args, {
    cwd: FRONTEND_DIR,
    encoding: 'utf8',
    maxBuffer: 1 << 28,
    stdio: ['ignore', 'pipe', 'pipe'],
  })
}

/**
 * Читатель файлов frontend/src: путь — от src/, текст — с LF.
 * @typedef {object} Reader
 * @property {string} label            как назвать источник в отчёте
 * @property {(rel: string) => string} read
 * @property {(rel: string) => boolean} has
 */

/**
 * Файлы src/ на коммите rev (старая сторона). Нужна полная история git.
 * @param {string} rev
 * @returns {Reader}
 */
export function gitReader(rev) {
  let commit
  try {
    commit = git(['rev-parse', '--verify', '--quiet', `${rev}^{commit}`]).trim()
  } catch {
    throw new Error(
      `Коммита ${rev} нет в этом клоне. Стенду нужна полная история git ` +
        '(в CI — actions/checkout с fetch-depth: 0, локально — git fetch --unshallow). ' +
        'Если коммит пропал из истории после rebase или squash, укажите другой старый коммит через --base.',
    )
  }
  const prefix = git(['rev-parse', '--show-prefix']).trim()
  const spec = (/** @type {string} */ rel) => `${commit}:${prefix}src/${rel}`
  /** @type {Map<string, string>} */
  const cache = new Map()
  return {
    label: commit.startsWith(rev) ? rev : `${rev} (${commit.slice(0, 7)})`,
    read(rel) {
      let text = cache.get(rel)
      if (text === undefined) {
        try {
          text = toLf(git(['show', spec(rel)]))
        } catch {
          throw new Error(`На коммите ${rev} нет файла ${prefix}src/${rel}`)
        }
        cache.set(rel, text)
      }
      return text
    },
    has(rel) {
      try {
        git(['cat-file', '-e', spec(rel)])
        return true
      } catch {
        return false
      }
    },
  }
}

/**
 * Файлы рабочей копии (новая сторона).
 * @returns {Reader}
 */
export function diskReader() {
  /** @type {Map<string, string>} */
  const cache = new Map()
  return {
    label: 'рабочая копия',
    read(rel) {
      let text = cache.get(rel)
      if (text === undefined) {
        text = toLf(fs.readFileSync(path.join(SRC_DIR, rel), 'utf8'))
        cache.set(rel, text)
      }
      return text
    },
    has: (rel) => fs.existsSync(path.join(SRC_DIR, rel)),
  }
}

/**
 * Намеренная поломка: в файле file фрагмент from заменяется на to.
 * @typedef {object} Mutation
 * @property {string} id
 * @property {string} file   путь от frontend/src: legacy.js или модуль
 * @property {string} from   встречается в файле ровно один раз
 * @property {string} to
 */

/**
 * Заменить фрагмент, который обязан встретиться ровно один раз: если исходник
 * ушёл вперёд и поломка устарела, стенд скажет об этом, а не промолчит.
 * @param {string} text
 * @param {Mutation} m
 */
export function applyMutation(text, m) {
  const at = text.indexOf(m.from)
  if (at === -1) {
    throw new Error(`Поломка ${m.id}: фрагмента нет в ${m.file} (исходник изменился — обновите поломку): ${JSON.stringify(m.from)}`)
  }
  if (text.indexOf(m.from, at + 1) !== -1) {
    throw new Error(`Поломка ${m.id}: фрагмент встречается в ${m.file} больше одного раза: ${JSON.stringify(m.from)}`)
  }
  return text.slice(0, at) + m.to + text.slice(at + m.from.length)
}

/**
 * Тот же читатель, но с одной поломкой.
 * @param {Reader} reader
 * @param {Mutation} m
 * @returns {Reader}
 */
export function withMutation(reader, m) {
  return {
    label: `${reader.label} + поломка ${m.id}`,
    read: (rel) => (rel === m.file ? applyMutation(reader.read(rel), m) : reader.read(rel)),
    has: (rel) => reader.has(rel),
  }
}

/**
 * Текст функции верхнего уровня: от `function name(` (или `async function
 * name(`) до закрывающей скобки тела. Скобки считаются как есть, без разбора
 * строк и комментариев — так же вырезали функции прежние .cjs-тесты и помощник
 * frontend/src/test/legacySlice.ts.
 * @param {string} source
 * @param {string} name
 */
export function cutFunction(source, name) {
  const escaped = name.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
  const found = new RegExp(`(async )?function ${escaped}\\(`).exec(source)
  if (!found) throw new Error(`Функция ${name} не найдена`)
  const open = source.indexOf('{', source.indexOf(')', found.index))
  let depth = 0
  for (let i = open; open !== -1 && i < source.length; i++) {
    if (source[i] === '{') depth++
    else if (source[i] === '}') {
      depth--
      if (depth === 0) return source.slice(found.index, i + 1)
    }
  }
  throw new Error(`Не удалось разобрать тело функции ${name}`)
}

/**
 * Есть ли в тексте функция или константа верхнего уровня с таким именем.
 * @param {string} source
 * @param {string} name
 */
export function declares(source, name) {
  try {
    cutFunction(source, name)
    return true
  } catch {
    return new RegExp(`^(?:const|let|var) ${name}\\b`, 'm').test(source)
  }
}

/**
 * Правая часть `const name = …;` — одним выражением. Строки с кавычками внутри
 * кавычек не поддерживаются (в вырезаемых константах их нет).
 * @param {string} source
 * @param {string} name
 */
export function cutConst(source, name) {
  const found = new RegExp(`^[ \\t]*(?:const|let|var) ${name}\\s*=\\s*`, 'm').exec(source)
  if (!found) throw new Error(`Константа ${name} не найдена`)
  const start = found.index + found[0].length
  let depth = 0
  for (let i = start; i < source.length; i++) {
    const ch = /** @type {string} */ (source[i])
    if (ch === "'" || ch === '"' || ch === '`') {
      const end = source.indexOf(ch, i + 1)
      if (end === -1) break
      i = end
    } else if ('([{'.includes(ch)) depth++
    else if (')]}'.includes(ch)) depth--
    else if (ch === ';' && depth === 0) return source.slice(start, i)
  }
  throw new Error(`Не удалось разобрать константу ${name}`)
}

/**
 * Что файл импортирует: `import { a, b as c } from './x'`.
 * @param {string} source
 * @returns {{ from: string, names: { name: string, alias: string }[] }[]}
 */
export function parseImports(source) {
  const out = []
  for (const m of source.matchAll(/^import\s*\{([^}]*)\}\s*from\s*'([^']+)'/gm)) {
    const names = /** @type {string} */ (m[1])
      .replace(/\/\/[^\n]*/g, '')
      .split(',')
      .map((part) => part.trim())
      .filter(Boolean)
      .map((part) => {
        const [name = '', alias] = part.split(/\s+as\s+/)
        return { name, alias: alias ?? name }
      })
    out.push({ from: /** @type {string} */ (m[2]), names })
  }
  return out
}

const IMPORT_RE = /^(import\s[^'";]*?\bfrom\s*)'(\.{1,2}\/[^']+)'/gm

/**
 * Загрузчик TypeScript-модулей из читателя. Один загрузчик — один набор
 * модулей: модуль, загруженный дважды, был бы двумя разными модулями.
 * @param {Reader} reader
 */
export function createLoader(reader) {
  if (typeof nodeModule.stripTypeScriptTypes !== 'function') {
    throw new Error('Нужен Node 22.13 или новее: типы стираются через module.stripTypeScriptTypes.')
  }
  /** @type {Map<string, Promise<{ url: string, exports: Record<string, any> }>>} */
  const built = new Map()

  const resolve = (/** @type {string} */ from, /** @type {string} */ spec) => {
    const base = path.posix.join(path.posix.dirname(from), spec)
    const found = [`${base}.ts`, `${base}.js`, `${base}/index.ts`].find((rel) => reader.has(rel))
    if (!found) throw new Error(`Не найден модуль ${spec} (импорт из ${from})`)
    return found
  }

  /** @param {string} rel */
  function build(rel) {
    let done = built.get(rel)
    if (!done) {
      done = (async () => {
        const text = reader.read(rel)
        const code = rel.endsWith('.ts') ? nodeModule.stripTypeScriptTypes(text) : text
        /** @type {Map<string, string>} */
        const urls = new Map()
        for (const m of code.matchAll(IMPORT_RE)) {
          const spec = /** @type {string} */ (m[2])
          if (!urls.has(spec)) urls.set(spec, (await build(resolve(rel, spec))).url)
        }
        const linked = code.replace(IMPORT_RE, (_, head, spec) => `${head}'${urls.get(spec)}'`)
        const url = `data:text/javascript;base64,${Buffer.from(linked, 'utf8').toString('base64')}`
        return { url, exports: await import(url) }
      })()
      built.set(rel, done)
    }
    return done
  }

  return { load: build }
}
