// @vitest-environment node
import { expect, it } from 'vitest'
import { clipOpsRefusal, deleteRefusalText, type RefusalTexts, type Say } from './clipRefusals'

// Словаря страницы нет: перевод отдаёт запасной текст, как t() без ключа в словаре.
const say: Say = (_key, fallback) => fallback

const texts = (over: Partial<RefusalTexts> = {}): RefusalTexts => ({
  say,
  quota: () => 'тариф',
  serverText: () => '',
  ...over,
})

it('причины отказа по кодам сервера', () => {
  expect(deleteRefusalText('run_active', say)).toMatch(/нарезки/)
  expect(deleteRefusalText('comparison', say)).toMatch(/слепом/)
  expect(deleteRefusalText('что-то новое', say)).toMatch(/Попробуйте ещё раз/)
  expect(deleteRefusalText('render_pending', say)).toMatch(/перерисовывается/)
  expect(deleteRefusalText('clip_busy', say)).toMatch(/заменяется/)
})

it('причина удаления берётся из словаря страницы по ключу', () => {
  const dictionary: Record<string, string> = { js_del_err_run_active: 'Перевод', js_del_err: 'Общий' }
  const translated: Say = (key, fallback) => dictionary[key] ?? fallback
  expect(deleteRefusalText('run_active', translated)).toBe('Перевод')
  expect(deleteRefusalText('что-то новое', translated)).toBe('Общий')
  expect(deleteRefusalText('comparison', translated)).toMatch(/слепом/)
})

it('отказы сервера — словами, лимиты тарифа с числом', () => {
  expect(clipOpsRefusal(402, { code: 'plan_clip_ops', allowed: 3 }, texts())).toMatch(/до 3 замен/)
  expect(clipOpsRefusal(409, { code: 'moment_unavailable' }, texts())).toMatch(/занят/)
  // P 12f8a22: файлы прогона удаляются по сроку хранения.
  expect(clipOpsRefusal(409, { code: 'run_expired' }, texts())).toMatch(/Срок хранения файлов прогона истёк/)
  expect(clipOpsRefusal(429, 'Слишком часто', texts())).toMatch(/несколько минут/)
  expect(clipOpsRefusal(500, null, texts())).toMatch(/попробуйте ещё раз/)
})

it('лимит тарифа по коду идёт раньше текста отказа по тарифу', () => {
  expect(clipOpsRefusal(402, { code: 'plan_clips', allowed: 5, requested: 6 }, texts())).toMatch(/до 5 клипов/)
  expect(clipOpsRefusal(402, { allowed: 5 }, texts()), '402 без кода — текст тарифа').toBe('тариф')
})

it('строка-код: текст формы входа, а если форма её не знает — общий отказ', () => {
  const known = texts({ serverText: (code) => (code === 'known' ? 'Текст формы' : '') })
  expect(clipOpsRefusal(400, 'known', known)).toBe('Текст формы')
  expect(clipOpsRefusal(400, 'run_active', known), 'таблица кодов — для объекта, не для строки').toBe(
    'Не получилось — попробуйте ещё раз.',
  )
  expect(clipOpsRefusal(409, { code: 'busy' }, known)).toMatch(/другая нарезка/)
})

it('отказ по тарифу без числа — тот же смысл без числа, а не «до undefined клипов»', () => {
  for (const allowed of [undefined, null, '', 'много', Number.NaN]) {
    const clips = clipOpsRefusal(402, { code: 'plan_clips', allowed: allowed as number }, texts())
    const ops = clipOpsRefusal(402, { code: 'plan_clip_ops', allowed: allowed as number }, texts())
    expect(clips, String(allowed)).toBe('По тарифу в этот прогон больше клипов не добавить.')
    expect(ops, String(allowed)).toBe('Замены и добавления по тарифу в этом прогоне закончились.')
  }
  // Число строкой и ноль — это число.
  expect(clipOpsRefusal(402, { code: 'plan_clips', allowed: '4' as unknown as number }, texts())).toMatch(/до 4 клипов/)
  expect(clipOpsRefusal(402, { code: 'plan_clip_ops', allowed: 0 }, texts())).toMatch(/до 0 замен/)
  const dictionary: Record<string, string> = { js_ops_err_plan_ops_any: 'Перевод' }
  const translated: Say = (key, fallback) => dictionary[key] ?? fallback
  expect(clipOpsRefusal(402, { code: 'plan_clip_ops' }, texts({ say: translated }))).toBe('Перевод')
})
