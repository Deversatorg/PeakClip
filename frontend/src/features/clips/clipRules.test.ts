// @vitest-environment node
import { expect, it } from 'vitest'
import {
  clipDomKey,
  clipHidden,
  clipServerKey,
  extendAllowed,
  extensionActive,
  extensionBusy,
  manageAllowed,
  pendingTiles,
  replaceAllowed,
  type ClipKeys,
  type ExtensionOp,
  type PendingTileReaders,
  type RunFacts,
} from './clipRules'

// Прогон, в котором можно всё: сервис, конец прогона, обычный набор, колода на месте.
const run = (over: Partial<RunFacts> = {}): RunFacts => ({
  serviceMode: true,
  settled: true,
  comparison: false,
  job: 'job-1',
  union: false,
  single: false,
  sequential: false,
  deck: () => ({}),
  ...over,
})

// Читатели страницы для заготовок: esc обрамляет текст скобками, чтобы было видно,
// что через него прошли и id операции, и подпись.
const readers = (ops: ExtensionOp[], nativeVertical = false): PendingTileReaders => ({
  openOps: () => ops,
  isNativeVertical: () => nativeVertical,
  label: (working) => (working ? 'Режу' : 'Ждёт'),
  esc: (text) => `[${String(text)}]`,
})

it('ключ клипа: uid, а у прогонов до него — имя файла', () => {
  expect(clipServerKey({ uid: 'u1', clip: 'a.mp4' })).toBe('u1')
  expect(clipServerKey({ clip: 'a.mp4' })).toBe('a.mp4')
  expect(clipServerKey({})).toBe('')
  expect(clipServerKey(null)).toBe('')
})

it('клип спрятан, пока ждёт срока удаления или уже удалён на сервере', () => {
  const pending = new Set(['job-1:u1'])
  const gone = new Set(['job-1:clip_2.mp4'])
  expect(clipHidden({ uid: 'u1' }, 'job-1', pending, gone), 'ждёт срока').toBe(true)
  expect(clipHidden({ clip: 'clip_2.mp4' }, 'job-1', pending, gone), 'удалён на сервере').toBe(true)
  expect(clipHidden({ uid: 'u2' }, 'job-1', pending, gone)).toBe(false)
  expect(clipHidden({ uid: 'u1' }, 'job-2', pending, gone), 'ключ старого прогона новый не прячет').toBe(
    false,
  )
  expect(clipHidden({ uid: 'u1' }, null, pending, gone), 'прогона нет').toBe(false)
  expect(clipHidden({}, 'job-1', pending, gone), 'у клипа нет ключа').toBe(false)
})

it('ключ карточки: от candidate_id, потом имени файла и адреса, а без них — по номеру', () => {
  // Хеш прежний: 'k3hocj' даёт тот же алгоритм, что стоял в legacy.js.
  expect(clipDomKey({ candidate_id: 'm1', clip: 'a.mp4' }, 0)).toBe('k3hocj')
  expect(clipDomKey({ candidate_id: 'm1', clip: 'other.mp4' }, 7), 'номер на ключ не влияет').toBe('k3hocj')
  expect(clipDomKey({ clip: 'a.mp4' }, 0)).not.toBe('k3hocj')
  expect(clipDomKey({ url: '/files/a.mp4' }, 0)).toMatch(/^k[0-9a-z]+$/)
  expect(clipDomKey({}, 3)).toBe('i3')
})

it('удалять можно только у сервиса, после конца прогона и не в слепом сравнении', () => {
  expect(manageAllowed(run())).toBe(true)
  const refusals: [string, Partial<RunFacts>][] = [
    ['SERVICE_MODE', { serviceMode: false }],
    ['RUN_SETTLED', { settled: false }],
    ['RUN_COMPARISON', { comparison: true }],
    ['CURRENT_JOB', { job: null }],
  ]
  for (const [flag, over] of refusals) expect(manageAllowed(run(over)), flag).toBe(false)
  // Окно из истории: колоды нет.
  expect(manageAllowed(run({ deck: () => null })), 'без колоды').toBe(false)
})

it('где что можно: «подряд» — без замены, два топа — только удаление', () => {
  expect(extendAllowed(run())).toBe(true)
  expect(replaceAllowed(run())).toBe(true)
  const sequential = run({ sequential: true })
  expect(extendAllowed(sequential)).toBe(true)
  expect(replaceAllowed(sequential)).toBe(false)
  const union = run({ union: true })
  expect(extendAllowed(union)).toBe(false)
  expect(manageAllowed(union), 'удалять по-прежнему можно').toBe(true)
  // Готовый Twitch Clip: момент один, дорезать и заменить нечем.
  const single = run({ single: true })
  expect(extendAllowed(single)).toBe(false)
  expect(replaceAllowed(single)).toBe(false)
  expect(manageAllowed(single), 'готовый клип тоже можно удалить').toBe(true)
  // Пока прогон идёт, набор не меняется вовсе.
  expect(extendAllowed(run({ settled: false })), 'пока прогон идёт').toBe(false)
})

it('дорезка занята, пока идёт сама или есть несделанные операции', () => {
  expect(extensionActive(null)).toBe(false)
  expect(extensionActive({})).toBe(false)
  expect(extensionActive({ status: 'queued' })).toBe(true)
  expect(extensionActive({ status: 'running' })).toBe(true)
  expect(extensionActive({ status: 'done' })).toBe(false)
  let asked = 0
  const ops = (list: ExtensionOp[]) => () => {
    asked++
    return list
  }
  expect(extensionBusy({ status: 'running' }, ops([]))).toBe(true)
  expect(asked, 'операции не спрашивались: дорезка и так идёт').toBe(0)
  expect(extensionBusy({ status: 'done' }, ops([{ id: 'a', op: 'add', state: 'working' }]))).toBe(true)
  expect(extensionBusy(null, ops([]))).toBe(false)
})

it('заготовки: по одной на добавление, ключ — id операции, замена заготовки не даёт', () => {
  const ops: ExtensionOp[] = [
    { id: 'a', op: 'add', state: 'pending' },
    { id: 'b', op: 'add', state: 'working' },
    { id: 'r', op: 'replace', state: 'pending' },
  ]
  const tiles = pendingTiles([], run(), readers(ops))
  expect(tiles.map((tile) => tile.key)).toEqual(['op-a', 'op-b'])
  expect(tiles.map((tile) => tile.sig)).toEqual(['op|pending', 'op|working'])
  expect(tiles[0]?.html).toContain('data-clip-key="op-[a]"')
  expect(tiles[0]?.html).toContain('<span class="cliptile__name">[Ждёт]</span>')
  expect(tiles[0]?.html).not.toContain('is-working')
  expect(tiles[1]?.html).toContain('cliptile--pending is-working')
  expect(tiles[1]?.html).toContain('<span class="cliptile__name">[Режу]</span>')
})

it('заготовка вертикальная, когда вертикальных клипов в наборе больше половины', () => {
  const ops: ExtensionOp[] = [{ id: 'a', op: 'add', state: 'pending' }]
  const html = (clips: ClipKeys[], nativeVertical = false) =>
    pendingTiles(clips, run(), readers(ops, nativeVertical))[0]?.html
  expect(html([])).toContain('cliptile__frame--h')
  expect(html([{ vertical_url: '/v/1.mp4' }, { vertical_url: '/v/2.mp4' }])).toContain('cliptile__frame--v')
  expect(html([{ vertical_url: '/v/1.mp4' }, {}]), 'ровно половина — не больше').toContain(
    'cliptile__frame--h',
  )
  expect(html([{}, {}], true), 'снят вертикально, отдельного файла нет').toContain('cliptile__frame--v')
})

it('заготовок нет, пока набор менять нельзя, и операции при этом не спрашиваются', () => {
  let asked = 0
  const ops: ExtensionOp[] = [{ id: 'a', op: 'add', state: 'pending' }]
  const spy: PendingTileReaders = {
    ...readers(ops),
    openOps: () => {
      asked++
      return ops
    },
  }
  expect(pendingTiles([], run({ settled: false }), spy)).toEqual([])
  expect(asked).toBe(0)
})
