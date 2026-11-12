import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { clipDomKey, clipServerKey } from '../clips/clipRules'
import { deckStore } from '../clips/deckStore'
import { createRunFlags, type RunFlagsStore } from '../clips/runFlags'
import type { ClipDeletes } from '../clips/clipDeletes'
import type { ClipExtension } from '../clips/clipExtension'
import type { EditorRunSnapshotStore } from '../run/editorRunSnapshot'
import { createEditorPageActions, type LegacyActionPageApi } from './editorPageActions'
import { createEditorPageCards } from './editorPageCards'
import { createEditorPageManage } from './editorPageManage'
import { createEditorProvider } from './editorProvider'
import { createPageText } from './editorPageText'
import type { EditorPageContext } from './editorPageContext'
import type { EditorSession } from './editorSession'
import type { StageCard } from './stageController'

// Удаление, дорезка и замена клипов на странице редактора (план управления
// клипами, этапы 2 и 6). Обещание человеку про удаление одно: «Отменить» в
// течение DELETE_DELAY ничего не удаляет. Сервер удаляет навсегда, поэтому всё,
// что отделяет случайный клик от потери клипа, — то, что запрос не ушёл.
// Проверяется именно это: когда уходит запрос, куда, и что видит человек, если
// сервер отказал.
//
// Перенесено из legacy.clips.test.ts (6.6г-г2). Там функции вырезались из
// legacy.js и шли в vm; здесь — настоящие editorPageActions (удаление и дорезка
// с портами страницы) и editorPageManage (правила набора, запросы, опрос). Как и
// раньше, подменены только края страницы: перерисовка колоды, тосты, просьба
// войти, карточки и окно, таймеры, fetch и заголовок режима разработчика.
// Правила и тексты отказов — clipRules.test.ts, clipRefusals.test.ts; адреса,
// заголовки и тела запросов — clipOps.test.ts.
//
// Раньше все эти проверки жили в app/tests/test_clip_manage_ui.cjs.

const env = vi.hoisted(() => ({
  devHeaders: (): Record<string, string> => ({}),
  toasts: [] as {
    text: string; removed: boolean; remove(): void; undoKey: string; error: boolean
  }[],
}))

vi.mock('../../quotaForm.js', async (original) => ({
  ...(await original<Record<string, unknown>>()),
  devHeaders: () => env.devHeaders(),
  quotaRefusal: () => 'тариф',
}))

// Тосты рисует React (ClipToasts); здесь — что и с какими кнопками показано.
vi.mock('../clips/clipToastPage.jsx', () => ({
  showClipToastPage: (text: string, opts: { undoKey?: string; error?: boolean } = {}) => {
    const toast = {
      text, removed: false, remove: () => { toast.removed = true }, undoKey: opts.undoKey || '', error: !!opts.error,
    }
    env.toasts.push(toast)
    return toast
  },
}))

// Клип набора: ключ на сервере — uid, у прогонов до него — имя файла.
interface Clip {
  uid?: string
  clip?: string
  candidate_id?: string
}

// Операция дорезки, как её присылает сервер.
interface Op {
  id: string
  op: string
  state: string
  target: string | null
  candidate_id?: string
  result_uid?: string
  error?: string
}

interface Extension {
  id: string
  status: string
  ops: Op[]
}

interface RunUpdate {
  clips: Clip[]
  extension: Extension
}

type Translations = Record<string, string>

// Отложенный вызов или опрос, который поставила страница; тест запускает его сам.
interface Timer {
  fn: () => unknown
  ms: number
  cleared: boolean
}

interface Request {
  url: string
  init: { method: string; body: string; headers?: Record<string, string> }
}

interface Answer {
  status: number
  json: () => Promise<unknown>
}

// Всё, что тест берёт у собранной страницы или подменяет на её краях.
interface Scope {
  runFlags: RunFlagsStore
  editorSession: EditorSession
  runSnapshot: EditorRunSnapshotStore
  clipExtension: ClipExtension
  clipDeletes: ClipDeletes
  $: (id: string) => unknown
  stageCard: (key: string) => unknown
  openStage: (key: string) => void
  devHeaders: () => Record<string, string>
  focused?: unknown
  askedToSignIn?: boolean
  clipHidden(c: Clip): boolean
  requestClipDelete(serverKey: string, focusNext: boolean): void
  undoClipDelete(pkey: string): void
  openOps(): Op[]
  extensionBusy(): boolean
  replacingTargets(): Set<string>
  adoptExtension(ext: Extension, announce: boolean): unknown
  pendingTiles(tr: Translations, clips: Clip[]): { key: string }[]
  requestClipOps(path: string, body: object): Promise<unknown>
  requestClipReplace(serverKey: string, candidateId?: string): Promise<unknown>
  applyRunUpdate(update: RunUpdate): void
}

// eslint-disable-next-line @typescript-eslint/no-explicit-any
type Loose = any

let scope: Scope
let timers: Timer[]
let intervals: Timer[]
let fetches: Request[]
let renders: string[][]
// С каким ключом окна (follow) шла каждая перерисовка.
let follows: (string | null)[]
let toasts: typeof env.toasts
let fetchAnswer: Answer

/* Окно сцены — настоящий <dialog id="clipStage">: открыто, когда тест так говорит. */
function syncStageDialog(open: boolean): void {
  document.getElementById('clipStage')?.remove()
  if (!open) return
  const dialog = document.createElement('dialog')
  dialog.id = 'clipStage'
  dialog.setAttribute('open', '')
  document.body.append(dialog)
}

beforeEach(() => {
  timers = []
  intervals = []
  fetches = []
  renders = []
  follows = []
  env.toasts.length = 0
  toasts = env.toasts
  env.devHeaders = () => ({})
  fetchAnswer = { status: 204, json: async () => ({}) }
  vi.stubGlobal('fetch', async (url: string, init: Request['init']) => {
    fetches.push({ url, init })
    return fetchAnswer
  })
  // Язык сообщений (announceOps) — из памяти браузера; в тесте её нет.
  vi.stubGlobal('localStorage', { getItem: () => null, setItem: () => undefined, removeItem: () => undefined })
  vi.stubGlobal('setTimeout', (fn: () => unknown, ms: number) => {
    timers.push({ fn, ms, cleared: false })
    return timers.length - 1
  })
  vi.stubGlobal('clearTimeout', (id: number) => {
    const timer = timers[id]
    if (timer) timer.cleared = true
  })
  vi.stubGlobal('setInterval', (fn: () => unknown, ms: number) => {
    intervals.push({ fn, ms, cleared: false })
    return intervals.length
  })
  vi.stubGlobal('clearInterval', (id: number) => {
    const timer = intervals[id - 1]
    if (timer) timer.cleared = true
  })
  // Колода — React (5.5б): соседа и фокус ведёт её хранилище.
  vi.spyOn(deckStore, 'neighbour').mockImplementation(() => '')
  vi.spyOn(deckStore, 'focus').mockImplementation((serverKey: string | null | undefined) => { scope.focused = { serverKey } })

  const provider = createEditorProvider()
  // Задание и последний ответ сервера — снимок провайдера страницы (6.1б).
  provider.runSnapshot.setJob('job-1')
  provider.runSnapshot.setClips([{ uid: 'u1', clip: 'clip_1.mp4' }, { clip: 'clip_2_старый.mp4' }] as Loose, false)
  // Флаги прогона (6.3): законченный обычный прогон.
  const flags = createRunFlags()
  flags.settle({})
  const text = createPageText({})
  const late = { api: null, actions: null as LegacyActionPageApi | null }
  const cards = createEditorPageCards(provider, late, text)
  const actions = createEditorPageActions(provider, late, cards)
  const t = (_tr: Translations, _key: string, fallback: string) => fallback
  let stageCard: Scope['stageCard'] = () => null
  let openStage: Scope['openStage'] = () => undefined
  let element: Scope['$'] = (id: string) => (id === 'clipDeck' ? { classList: { toggle: () => undefined } } : null)
  const page = {
    provider,
    run: { snapshot: provider.runSnapshot, flags },
    actions,
    view: { session: provider.session },
  } as unknown as EditorPageContext
  const renderClips = (clips: Clip[], follow: string | null = null) => {
    renders.push(clips.filter((c) => !manage.clipHidden(c as Loose)).map((c) => clipServerKey(c)))
    follows.push(follow)
  }
  const manage = createEditorPageManage(page, {
    element: id => element(id) as HTMLElement | null,
    currentTr: () => ({}), t, tk: (_key, fallback) => fallback,
    stageCard: key => stageCard(key as string) as HTMLElement | null,
    renderClips: (clips, _partial, follow) => renderClips(clips as Clip[], follow ?? null),
    openStage: key => openStage(key),
  })
  manage.setServiceMode(true)
  // Порты долгих операций читают функции страницы через поздний слот.
  late.actions = {
    showClipToast: manage.showClipToast, t, currentTr: () => ({}),
    deleteRefusalText: manage.deleteRefusalText,
    renderClips: (clips: Clip[]) => renderClips(clips),
    askToSignIn: () => { scope.askedToSignIn = true },
    logAt: () => 0, applyRunUpdate: manage.applyRunUpdate, clipOpsRefusal: manage.clipOpsRefusal,
    stageCard: (key: string) => stageCard(key), stageLabel: () => '',
    applySubtitlePreview: () => undefined, subtitlePreviewClose: () => undefined, tabOpened: () => undefined,
    syncOpsMarks: manage.syncOpsMarks, closeDownloadMenu: () => undefined, stopMusic: () => undefined,
  } as unknown as LegacyActionPageApi
  syncStageDialog(false)
  scope = {
    runFlags: flags,
    editorSession: provider.session,
    runSnapshot: provider.runSnapshot,
    clipExtension: actions.editorOperations.clipExtension,
    clipDeletes: actions.editorOperations.clipDeletes,
    get $() { return element },
    set $(next) { element = next; syncStageDialog(!!(next('clipStage') as { open?: boolean } | null)?.open) },
    get stageCard() { return stageCard },
    set stageCard(next) { stageCard = next },
    get openStage() { return openStage },
    set openStage(next) { openStage = next },
    get devHeaders() { return env.devHeaders },
    set devHeaders(next) { env.devHeaders = next },
    clipHidden: c => manage.clipHidden(c as Loose),
    requestClipDelete: (key, focusNext) => manage.requestClipDelete(key, focusNext),
    undoClipDelete: key => manage.undoClipDelete(key),
    openOps: () => manage.openOps() as Op[],
    extensionBusy: () => !!manage.extensionBusy(),
    replacingTargets: () => manage.replacingTargets(),
    adoptExtension: (ext, announce) => manage.adoptExtension(ext as Loose, announce),
    pendingTiles: (tr, clips) => manage.pendingTiles(tr, clips as Loose) as { key: string }[],
    requestClipOps: (path, body) => manage.requestClipOps(path, body),
    requestClipReplace: (key, candidate) => manage.requestClipReplace(key, candidate ?? null),
    applyRunUpdate: update => manage.applyRunUpdate(update as Loose),
  }
})

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
  syncStageDialog(false)
})

// Карточка окна: ключ сервера, остальное окну не нужно.
const stageCardOf = (serverKey: string): StageCard =>
  ({ hidden: true, dataset: { serverKey }, querySelector: () => null })

function at<T>(list: readonly T[], index: number): T {
  const item = list.at(index)
  if (item === undefined) throw new Error(`Нет элемента ${index}`)
  return item
}

// Окно открыто, колода на месте.
const stageOpen = (id: string) =>
  id === 'clipStage' ? { open: true } : id === 'clipDeck' ? { classList: { toggle: () => undefined } } : null

const accepted = (ops: Op[], id = 'e1'): Answer => ({
  status: 202,
  json: async () => ({ extension_id: id, ops }),
})
const op = (id: string, kind: string, state: string, extra: Partial<Op> = {}): Op => ({
  id,
  op: kind,
  state,
  target: null,
  ...extra,
})
const tileKeys = () => Array.from(scope.pendingTiles({}, scope.runSnapshot.clips as Clip[]), (entry) => entry.key)
const activePollers = () => intervals.filter((i) => !i.cleared).length

it('клип исчезает сразу, а запрос уходит только через DELETE_DELAY', async () => {
  scope.requestClipDelete('u1', true)
  expect(renders.at(-1), 'плитка убрана сразу').toEqual(['clip_2_старый.mp4'])
  expect(fetches.length, 'до срока на сервер ничего не ушло').toBe(0)
  expect(timers.length).toBe(1)
  expect(at(timers, 0).ms).toBe(5000)
  expect(at(toasts, 0).undoKey, 'у сообщения есть «Отменить»').toBe('job-1:u1')

  await at(timers, 0).fn()
  expect(fetches.length).toBe(1)
  expect(at(fetches, 0).init.method).toBe('DELETE')
  expect(at(fetches, 0).url).toBe('/api/jobs/job-1/clips/u1')
  expect(scope.clipDeletes.gone.has('job-1:u1')).toBe(true)
  expect(scope.clipDeletes.pending.size).toBe(0)
  expect(at(toasts, 0).removed, 'сообщение с «Отменить» убрано').toBe(true)
  expect((scope.runSnapshot.clips as Clip[]).map((c) => clipServerKey(c))).toEqual(['clip_2_старый.mp4'])
})

it('«Отменить» возвращает клип и не отправляет запрос вовсе', async () => {
  scope.requestClipDelete('u1', true)
  scope.undoClipDelete('job-1:u1')
  expect(at(timers, 0).cleared, 'таймер снят').toBe(true)
  expect(renders.at(-1), 'клип на месте').toEqual(['u1', 'clip_2_старый.mp4'])
  expect(scope.focused, 'фокус вернулся к клипу').toEqual({ serverKey: 'u1' })
  // Даже если снятый таймер всё-таки сработает — удаления не будет.
  await at(timers, 0).fn()
  expect(fetches.length).toBe(0)
  expect(scope.clipDeletes.gone.size).toBe(0)
})

it('имя файла старого прогона уходит в адрес закодированным', async () => {
  scope.requestClipDelete('clip_2_старый.mp4', true)
  await at(timers, 0).fn()
  expect(at(fetches, 0).url).toBe('/api/jobs/job-1/clips/' + encodeURIComponent('clip_2_старый.mp4'))
})

it('отказ сервера возвращает клип и объясняет причину', async () => {
  fetchAnswer = { status: 409, json: async () => ({ detail: { code: 'render_pending' } }) }
  scope.requestClipDelete('u1', true)
  await at(timers, 0).fn()
  expect(renders.at(-1), 'клип вернулся').toEqual(['u1', 'clip_2_старый.mp4'])
  expect(scope.clipDeletes.gone.size).toBe(0)
  const error = toasts.find((toast) => toast.error)
  expect(error, 'есть сообщение об ошибке').toBeTruthy()
  expect(error?.text).toMatch(/перерисовывается/)
})

it('404 — клипа на сервере уже нет: это успех, а не ошибка', async () => {
  fetchAnswer = { status: 404, json: async () => ({ detail: { code: 'clip_not_found' } }) }
  scope.requestClipDelete('u1', true)
  await at(timers, 0).fn()
  expect(scope.clipDeletes.gone.has('job-1:u1')).toBe(true)
  expect(toasts.filter((toast) => toast.error).length).toBe(0)
})

it('сессия кончилась — клип возвращается, человеку предлагают войти', async () => {
  fetchAnswer = { status: 401, json: async () => ({}) }
  scope.requestClipDelete('u1', true)
  await at(timers, 0).fn()
  expect(scope.askedToSignIn).toBe(true)
  expect(renders.at(-1)).toEqual(['u1', 'clip_2_старый.mp4'])
})

it('новый прогон во время задержки: удаление уходит в старый, новый не перерисовывается', async () => {
  scope.requestClipDelete('u1', true)
  const before = renders.length
  scope.runSnapshot.setJob('job-2')
  scope.runSnapshot.setClips([{ uid: 'n1', clip: 'clip_1.mp4' }], false)
  await at(timers, 0).fn()
  expect(at(fetches, 0).url, 'адрес — прогона, где нажали').toBe('/api/jobs/job-1/clips/u1')
  expect(renders.length, 'список нового прогона не тронут').toBe(before)
  expect(scope.clipDeletes.gone.has('job-1:u1')).toBe(true)
  expect(scope.clipHidden({ uid: 'u1' }), 'ключ старого прогона новый не прячет').toBe(false)
})

it('нельзя удалять — ничего не происходит', () => {
  scope.runFlags.reset()
  scope.requestClipDelete('u1', true)
  expect(timers.length).toBe(0)
  expect(renders.length).toBe(0)
  expect(toasts.length).toBe(0)
})

it('фокус уходит на соседнюю плитку, найденную уже после перерисовки', () => {
  // У соседа меняется место, и перерисовка заменяет его плитку новой. Сосед
  // поэтому запоминается ключом (хранилище колоды, 5.5б), а фокус колода
  // ставит по ключу уже после своей отрисовки.
  vi.mocked(deckStore.neighbour).mockImplementation(key => key === 'u1' ? 'clip_2_старый.mp4' : '')
  scope.requestClipDelete('u1', true)
  expect(scope.focused).toEqual({ serverKey: 'clip_2_старый.mp4' })
})

it('повторное нажатие на уже удаляемый клип не ставит второй запрос', () => {
  scope.requestClipDelete('u1', true)
  scope.requestClipDelete('u1', true)
  expect(timers.length).toBe(1)
})

it('удаление открытого на сцене клипа открывает следующий', () => {
  const cards: Record<string, StageCard> = { a: stageCardOf('u1'), b: stageCardOf('clip_2_старый.mp4') }
  scope.editorSession.replaceClips(['a', 'b'])
  scope.editorSession.open('a')
  scope.stageCard = (key) => cards[key] || null
  scope.$ = stageOpen
  scope.requestClipDelete('u1', false)
  expect(scope.editorSession.getSnapshot().selectedKey).toBe('b')
  expect(at(timers, 0).ms, 'удаление отложено как обычно').toBe(5000)
})

// --- Дорезка и замена (этап 6) ---------------------------------------------

it('«+ Ещё клип»: запрос, заготовки в конце и опрос дорезки', async () => {
  fetchAnswer = accepted([op('a', 'add', 'pending'), op('b', 'add', 'pending')])
  const data = await scope.requestClipOps('/clips', { count: 2 })
  expect(data).toBeTruthy()
  expect(at(fetches, 0).url).toBe('/api/jobs/job-1/clips')
  expect(at(fetches, 0).init.method).toBe('POST')
  expect(JSON.parse(at(fetches, 0).init.body)).toEqual({ count: 2 })
  expect(tileKeys(), 'две заготовки').toEqual(['op-a', 'op-b'])
  expect(renders.length, 'колода перерисована сразу, не дожидаясь опроса').toBe(1)
  expect(activePollers(), 'опрос дорезки запущен').toBe(1)
  expect(at(intervals, 0).ms).toBe(2000)
})

it('повтор принятой операции не дублирует заготовку и не откатывает её состояние', async () => {
  fetchAnswer = accepted([op('a', 'add', 'pending')])
  await scope.requestClipOps('/clips', { count: 1 })
  // Опрос уже видел её в работе.
  scope.adoptExtension({ id: 'e1', status: 'running', ops: [op('a', 'add', 'working')] }, true)
  fetchAnswer = accepted([op('a', 'add', 'pending')])
  await scope.requestClipOps('/clips', { count: 1 })
  expect(scope.clipExtension.current?.ops).toHaveLength(1)
  expect(scope.openOps().map((o) => o.state)).toEqual(['working'])
})

it('«Заменить»: пометка на клипе, повторное нажатие не шлёт второй запрос', async () => {
  fetchAnswer = accepted([op('r', 'replace', 'pending', { target: 'u1' })])
  await scope.requestClipReplace('u1')
  expect(at(fetches, 0).url).toBe('/api/jobs/job-1/clips/u1/replace')
  expect(JSON.parse(at(fetches, 0).init.body)).toEqual({})
  expect(scope.replacingTargets().has('u1')).toBe(true)
  expect(tileKeys(), 'замена не добавляет заготовку').toEqual([])
  await scope.requestClipReplace('u1')
  expect(fetches.length, 'клип уже заменяется').toBe(1)
})

it('ручной выбор: момент уходит в теле запроса замены', async () => {
  fetchAnswer = accepted([op('r', 'replace', 'pending', { target: 'u1', candidate_id: 'm7' })])
  await scope.requestClipReplace('u1', 'm7')
  expect(JSON.parse(at(fetches, 0).init.body)).toEqual({ candidate_id: 'm7' })
})

it('опрос: готовая операция — заготовку сменяет клип, сообщение «готов»', async () => {
  fetchAnswer = accepted([op('a', 'add', 'pending'), op('b', 'add', 'pending')])
  await scope.requestClipOps('/clips', { count: 2 })
  scope.applyRunUpdate({
    clips: [{ uid: 'u1' }, { clip: 'clip_2_старый.mp4' }, { uid: 'n1' }],
    extension: {
      id: 'e1',
      status: 'running',
      ops: [op('a', 'add', 'done', { result_uid: 'n1' }), op('b', 'add', 'working')],
    },
  })
  expect(renders.at(-1), 'новый клип в наборе').toEqual(['u1', 'clip_2_старый.mp4', 'n1'])
  expect(tileKeys(), 'осталась одна заготовка').toEqual(['op-b'])
  expect(toasts.some((toast) => /готов/.test(toast.text) && !toast.error)).toBe(true)
  expect(activePollers(), 'дорезка ещё идёт — опрос продолжается').toBe(1)
})

it('опрос: упавшая операция — заготовка уходит, причина в сообщении, опрос стоп', async () => {
  fetchAnswer = accepted([op('a', 'add', 'pending')])
  await scope.requestClipOps('/clips', { count: 1 })
  scope.applyRunUpdate({
    clips: [{ uid: 'u1' }, { clip: 'clip_2_старый.mp4' }],
    extension: {
      id: 'e1',
      status: 'error',
      ops: [op('a', 'add', 'failed', { error: 'Свободных моментов не осталось' })],
    },
  })
  expect(tileKeys()).toEqual([])
  const error = toasts.find((toast) => toast.error)
  expect(error, 'есть сообщение об ошибке').toBeTruthy()
  expect(error?.text).toMatch(/не получился/)
  expect(error?.text, 'причина сервера').toMatch(/Свободных моментов не осталось/)
  expect(activePollers(), 'опрос остановлен').toBe(0)
})

it('опрос, ушедший до приёма операции, не стирает её заготовку', async () => {
  fetchAnswer = accepted([op('a', 'add', 'pending')], 'e2')
  await scope.requestClipOps('/clips', { count: 1 })
  // Ответ без новой операции: в нём ещё прошлая, законченная дорезка.
  scope.applyRunUpdate({
    clips: [{ uid: 'u1' }],
    extension: { id: 'e1', status: 'done', ops: [op('old', 'add', 'done')] },
  })
  expect(tileKeys(), 'заготовка на месте').toEqual(['op-a'])
  expect(activePollers(), 'опрос не остановлен').toBe(1)
  expect(toasts.length, 'старый исход — не новость').toBe(0)
})

it('первое знакомство с прогоном: прошлые исходы без сообщений, идущая дорезка видна', () => {
  scope.adoptExtension(
    {
      id: 'e1',
      status: 'running',
      ops: [op('x', 'add', 'failed', { error: 'сбой' }), op('y', 'add', 'working')],
    },
    false,
  )
  expect(tileKeys()).toEqual(['op-y'])
  expect(toasts.length).toBe(0)
  expect(scope.extensionBusy()).toBeTruthy()
})

it('окно открыто на заменённом клипе — переходит на замену', async () => {
  const cards: Record<string, StageCard> = { old: stageCardOf('u1') }
  scope.editorSession.replaceClips(['old'])
  scope.editorSession.open('old')
  scope.stageCard = (key) => cards[key] || null
  scope.$ = stageOpen
  let opened: string | null = null
  scope.openStage = (key) => {
    opened = key
  }
  fetchAnswer = accepted([op('r', 'replace', 'pending', { target: 'u1' })])
  await scope.requestClipReplace('u1')
  const fresh = { uid: 'n1', candidate_id: 'm9' }
  scope.applyRunUpdate({
    clips: [fresh, { clip: 'clip_2_старый.mp4' }],
    extension: {
      id: 'e1',
      status: 'done',
      ops: [op('r', 'replace', 'done', { target: 'u1', result_uid: 'n1' })],
    },
  })
  expect(opened).toBe(clipDomKey(fresh, 0))
  expect(toasts.some((toast) => /заменён/.test(toast.text))).toBe(true)
})

it('нельзя дорезать — запрос не уходит', async () => {
  scope.runFlags.settle({ ranking_groups: { mode: 'chat_ml_union' } })
  expect(await scope.requestClipOps('/clips', { count: 1 })).toBeNull()
  scope.runFlags.settle({ sequential: true })
  expect(await scope.requestClipReplace('u1')).toBeNull()
  expect(fetches.length).toBe(0)
})

it('отказы сервера — словами, лимиты тарифа с числом', async () => {
  fetchAnswer = {
    status: 402,
    json: async () => ({ detail: { code: 'plan_clips', allowed: 5, requested: 6 } }),
  }
  expect(await scope.requestClipOps('/clips', { count: 1 })).toBeNull()
  expect(at(toasts, -1).text).toMatch(/до 5 клипов/)
  expect(at(toasts, -1).error).toBe(true)
  expect(tileKeys(), 'отказ не оставляет заготовок').toEqual([])
  expect(activePollers()).toBe(0)
})

it('сессия кончилась — предложение войти, без сообщения об ошибке', async () => {
  fetchAnswer = { status: 401, json: async () => ({}) }
  expect(await scope.requestClipOps('/clips', { count: 1 })).toBeNull()
  expect(scope.askedToSignIn).toBe(true)
  expect(toasts.length).toBe(0)
})

it('новый прогон — опрос старой дорезки останавливается сам', async () => {
  fetchAnswer = accepted([op('a', 'add', 'pending')])
  await scope.requestClipOps('/clips', { count: 1 })
  scope.runSnapshot.setJob('job-2')
  await at(intervals, 0).fn()
  expect(activePollers()).toBe(0)
  expect(fetches.length, 'опрос в чужой прогон не ушёл').toBe(1)
})

// --- Запросы уходят из модуля: что видит человек, когда сеть или ответ не те --

it('обрыв сети при удалении: клип возвращается, причина — общим сообщением', async () => {
  const error = vi.spyOn(console, 'error').mockImplementation(() => undefined)
  vi.stubGlobal('fetch', async () => {
    throw new TypeError('Failed to fetch')
  })
  scope.requestClipDelete('u1', true)
  await at(timers, 0).fn()
  expect(error).toHaveBeenCalledWith('Clip delete failed', expect.any(TypeError))
  expect(scope.clipDeletes.gone.size).toBe(0)
  expect(scope.clipDeletes.pending.size, 'ожидание снято').toBe(0)
  expect(renders.at(-1), 'клип вернулся').toEqual(['u1', 'clip_2_старый.mp4'])
  expect(at(toasts, -1).error).toBe(true)
  expect(at(toasts, -1).text).toMatch(/Клип не удалён/)
})

it('удаление: отказ с телом не в JSON — клип возвращается, сообщение общее', async () => {
  fetchAnswer = {
    status: 502,
    json: async () => {
      throw new SyntaxError('Unexpected token <')
    },
  }
  scope.requestClipDelete('u1', true)
  await at(timers, 0).fn()
  expect(renders.at(-1), 'клип вернулся').toEqual(['u1', 'clip_2_старый.mp4'])
  expect(at(toasts, -1).text).toMatch(/Клип не удалён/)
})

it('дорезка: ответ не в JSON — объяснение отказа, а не исключение', async () => {
  fetchAnswer = {
    status: 502,
    json: async () => {
      throw new SyntaxError('Unexpected token <')
    },
  }
  expect(await scope.requestClipOps('/clips', { count: 1 })).toBeNull()
  expect(at(toasts, -1).error).toBe(true)
  expect(at(toasts, -1).text).toMatch(/попробуйте ещё раз/)
  expect(tileKeys()).toEqual([])
})

it('дорезка: заголовок режима разработчика уходит вместе с запросом', async () => {
  scope.devHeaders = () => ({ 'X-Peakclip-Dev': '1' })
  fetchAnswer = accepted([op('a', 'add', 'pending')])
  await scope.requestClipOps('/clips', { count: 1 })
  expect(at(fetches, 0).init.headers).toEqual({ 'Content-Type': 'application/json',
    'Idempotency-Key': expect.any(String), 'X-Peakclip-Dev': '1' })
})

// --- То, что до 6.6г-г2 держал только стенд compare:legacy ------------------

it('замена открытого клипа: колода перерисовывается сразу с переходом окна на замену', async () => {
  const cards: Record<string, StageCard> = { old: stageCardOf('u1') }
  scope.editorSession.replaceClips(['old'])
  scope.editorSession.open('old')
  scope.stageCard = (key) => cards[key] || null
  scope.$ = stageOpen
  fetchAnswer = accepted([op('r', 'replace', 'pending', { target: 'u1' })])
  await scope.requestClipReplace('u1')
  const fresh = { uid: 'n1', candidate_id: 'm9' }
  scope.applyRunUpdate({
    clips: [fresh, { clip: 'clip_2_старый.mp4' }],
    extension: { id: 'e1', status: 'done', ops: [op('r', 'replace', 'done', { target: 'u1', result_uid: 'n1' })] },
  })
  expect(follows.at(-1), 'ключ замены уходит в перерисовку').toBe(clipDomKey(fresh, 0))
})

it('прогон одного клипа: дорезать нельзя', async () => {
  scope.runFlags.settle({ single_clip: true })
  expect(await scope.requestClipOps('/clips', { count: 1 })).toBeNull()
  expect(fetches.length).toBe(0)
})

it('402 без кода тарифа клипов — текст лимитов тарифа', async () => {
  fetchAnswer = { status: 402, json: async () => ({ detail: { code: 'storage' } }) }
  expect(await scope.requestClipOps('/clips', { count: 1 })).toBeNull()
  expect(at(toasts, -1).text).toBe('тариф')
})

it('заготовка в работе подписана «Режу клип…», в очереди — «Ждёт очереди…»', async () => {
  fetchAnswer = accepted([op('a', 'add', 'working'), op('b', 'add', 'pending')])
  await scope.requestClipOps('/clips', { count: 2 })
  const labels = scope.pendingTiles({}, scope.runSnapshot.clips as Clip[])
    .map(entry => (entry as unknown as { pending: { label: string } }).pending.label)
  expect(labels).toEqual(['Режу клип…', 'Ждёт очереди…'])
})
