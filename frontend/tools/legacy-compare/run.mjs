/* Сверка старого legacy.js с новым на случайных входах — команда запуска.
   Что это и как читать отчёт — в README.md рядом. */

import { parseArgs } from 'node:util'
import { compareSlice, openSlice, printRows, runMutations, sideProblems } from './lib/engine.mjs'
import slice1 from './slices/slice1-music-lane.mjs'
import slice2 from './slices/slice2-footage.mjs'
import slice3 from './slices/slice3-clip-rules.mjs'
import slice4 from './slices/slice4-clip-links.mjs'
import slice9 from './slices/slice9-subtitles.mjs'
import slice10 from './slices/slice10-color-state.mjs'
import slice11 from './slices/slice11-color-actions.mjs'
import slice12 from './slices/slice12-peak-chart.mjs'
import slice13 from './slices/slice13-deck-model.mjs'
import slice14 from './slices/slice14-clip-deletes.mjs'
import slice15 from './slices/slice15-clip-extension.mjs'
import slice16 from './slices/slice16-burn-errors.mjs'
import slice17 from './slices/slice17-title-duration.mjs'

// 6b, 7 и 8 сверяли функции старой формы запуска; она удалена в этапе 5
// (порция 5.3), последний полный отчёт с ними — на 50bc558. 5 и 6 сверяли
// запросы дорезки и опрос по одной функции с состоянием страницы снаружи; с
// порции 5.5г это состояние в features/clips/clipExtension, и дорезку целиком
// сверяет срез 15 (последний отчёт с 5 и 6 — на 4491859).
const SLICES = [slice1, slice2, slice3, slice4, slice9, slice10, slice11, slice12, slice13, slice14, slice15, slice16, slice17]
const DEFAULT_RUNS = 2000
const DEFAULT_SEED = 20261020

const USAGE = `Сверка старого legacy.js с новым на случайных входах.

  npm run compare:legacy -- [--slice 1|2|3|4|9|10|11|12|13|14|15|16|17|all] [--runs N] [--seed S] [--base <sha>]
                            [--mutations] [--fn имя[,имя]] [--case N] [--strict-messages]

  --slice             какой срез сверять (по умолчанию all)
  --runs N            случаев на функцию (по умолчанию ${DEFAULT_RUNS})
  --seed S            сид прогона (по умолчанию ${DEFAULT_SEED}): с ним входы одни и те же
  --base <sha>        коммит со старым legacy.js вместо коммита перед срезом (только с одним срезом)
  --mutations         после сверки проверить стенд намеренными поломками: каждая должна дать расхождение
  --fn имя[,имя]      только эти функции (имена из таблицы отчёта)
  --case N            только случай с номером N (вместе с --fn и --seed повторяет расхождение из отчёта)
  --strict-messages   различие только в тексте исключения тоже считать расхождением

Код выхода: 0 — расхождений нет и все поломки пойманы; 1 — есть расхождение или поломка не поймана;
2 — стенд не смог запуститься (нет коммита, устарела поломка, неверные флаги).`

/** @param {string} message */
function usageError(message) {
  console.error(`${message}\n\n${USAGE}`)
  process.exit(2)
}

/** @type {Record<string, any>} */
let values
try {
  ;({ values } = parseArgs({
    options: {
      slice: { type: 'string', default: 'all' },
      runs: { type: 'string' },
      seed: { type: 'string' },
      base: { type: 'string' },
      mutations: { type: 'boolean', default: false },
      fn: { type: 'string' },
      case: { type: 'string' },
      'strict-messages': { type: 'boolean', default: false },
      help: { type: 'boolean', default: false },
    },
    allowPositionals: false,
  }))
} catch (e) {
  usageError(e instanceof Error ? e.message : String(e))
}
if (values.help) {
  console.log(USAGE)
  process.exit(0)
}

/**
 * @param {string} name
 * @param {number | undefined} fallback
 * @param {number} min
 */
function intOption(name, fallback, min) {
  const raw = values[name]
  if (raw === undefined) return fallback
  const n = Number(raw)
  if (!Number.isInteger(n) || n < min) usageError(`--${name}: нужно целое число не меньше ${min}, получено «${raw}»`)
  return n
}

const wanted = values.slice === 'all' ? SLICES : SLICES.filter((slice) => String(slice.id) === values.slice)
if (!wanted.length) usageError(`--slice: 1, 2, 3, 4, 5, 6, 9, 10, 11, 12, 13 или all, получено «${values.slice}»`)
if (values.base && wanted.length > 1) usageError('--base задаётся для одного среза: у каждого среза своя база')
if (values.mutations && values.case !== undefined) usageError('--case повторяет один случай сверки и с --mutations не совмещается')

const opts = {
  runs: /** @type {number} */ (intOption('runs', DEFAULT_RUNS, 1)),
  seed: /** @type {number} */ (intOption('seed', DEFAULT_SEED, 0)),
  fn: values.fn ? String(values.fn).split(',').map((s) => s.trim()).filter(Boolean) : null,
  case: intOption('case', undefined, 0),
  strictMessages: Boolean(values['strict-messages']),
  base: values.base ? String(values.base) : undefined,
}

/** @param {number} ms */
const seconds = (ms) => `${(ms / 1000).toFixed(1)} с`

async function main() {
  console.log(`Node ${process.version}, случаев на функцию ${opts.runs}, сид ${opts.seed}`)
  const started = performance.now()
  let cases = 0
  let bad = 0
  let problems = 0
  let mutationsTotal = 0
  let mutationsCaught = 0
  for (const slice of wanted) {
    const sliceStarted = performance.now()
    const sides = await openSlice(slice, { base: values.base })
    console.log(`\n== Срез ${slice.id}: ${slice.title}`)
    console.log(`   старая сторона: legacy.js на ${sides.oldSide.label}; новая: ${sides.newSide.label}`)
    console.log(`   legacy.js импортирует из модулей среза: ${sides.newSide.imports.join(', ')}`)
    if (sides.newSide.moduleOnly.length) {
      console.log(`   из модуля напрямую (legacy.js их не использует): ${sides.newSide.moduleOnly.join(', ')}`)
    }
    const { rows } = await compareSlice(slice, sides, opts)
    printRows(rows)
    if (slice.knownDifferences?.length) {
      console.log(`  намеренные отличия среза ${slice.id} (сверяются иначе, всё остальное — как раньше):`)
      for (const known of slice.knownDifferences) console.log(`    ${known.id}: ${known.reason}\n      принимается так: ${known.accepted}`)
    }
    const found = sideProblems(slice, sides)
    for (const problem of found) console.log(`  ПРОБЛЕМА: ${problem}`)
    const sliceCases = rows.reduce((sum, row) => sum + row.cases, 0)
    const sliceBad = rows.reduce((sum, row) => sum + row.bad, 0)
    const sliceMessage = rows.reduce((sum, row) => sum + row.message, 0)
    console.log(
      `  итого по срезу ${slice.id}: сравнений ${sliceCases}, расхождений ${sliceBad}` +
        (sliceMessage ? ` (ещё ${sliceMessage}: отличается только текст исключения)` : '') +
        (found.length ? `, проблем ${found.length}` : '') +
        `, ${seconds(performance.now() - sliceStarted)}`,
    )
    cases += sliceCases
    bad += sliceBad
    problems += found.length

    if (values.mutations) {
      const mutationsStarted = performance.now()
      const results = await runMutations(slice, sides, opts)
      console.log(`\n  намеренные поломки среза ${slice.id} (${results.length}): каждая обязана дать расхождение`)
      for (const { mutation, first } of results) {
        mutationsTotal++
        if (first) {
          mutationsCaught++
          const where = first.index === null ? first.label : `${first.label}, случай ${first.index}, сид случая ${first.seed}`
          console.log(`    поймана     ${mutation.id}: ${where}`)
        } else {
          console.log(`    НЕ ПОЙМАНА  ${mutation.id}: ${opts.runs} случаев на функцию расхождений не дали`)
        }
      }
      const caught = results.filter((r) => r.first).length
      console.log(`  поймано ${caught} из ${results.length}, ${seconds(performance.now() - mutationsStarted)}`)
    }
  }
  console.log(
    `\nИТОГО: срезов ${wanted.length}, сравнений ${cases}, расхождений ${bad}, проблем ${problems}` +
      (values.mutations ? `, поломок поймано ${mutationsCaught} из ${mutationsTotal}` : '') +
      `, ${seconds(performance.now() - started)}`,
  )
  if (bad || problems || mutationsCaught < mutationsTotal) process.exitCode = 1
}

main().catch((e) => {
  console.error(`\nСтенд не смог отработать: ${e instanceof Error ? e.message : String(e)}`)
  if (process.env.LEGACY_COMPARE_DEBUG && e instanceof Error) console.error(e.stack)
  process.exitCode = 2
})
