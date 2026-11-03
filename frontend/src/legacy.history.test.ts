// @vitest-environment node
import { beforeEach, expect, it } from 'vitest'
import { clipDomKey } from './features/clips/clipRules'
import { fetchJob } from './shared/api/jobs'
import { serve } from './test/fakeApi'
import { sliceLegacy } from './test/legacySlice'

// Открытие прогона из истории (openRunForEditing в legacy.js, внутри initLegacy):
// вкладка истории в профиле зовёт её по нажатию на клип, окно правки открывается
// поверх страницы. Проверяется то, что человек видит при быстрых нажатиях: ответов
// ждут, а решает последнее нажатие. Первый клик, чей ответ пришёл позже второго
// (или раньше него, но после второго нажатия), не должен ни перерисовать окно, ни
// показать баннер, ни позвать окно входа. Запрос идёт через настоящий fetchJob
// (shared/api/jobs) и подменённый fetch (test/fakeApi.ts); функция вырезается из
// legacy.js и запускается в vm (test/legacySlice.ts), страница вокруг неё — заглушки,
// только их и записывает тест.

interface Clip {
  candidate_id: string
  uid: string
}

interface RunData {
  status: string
  run_id: string
  clips: Clip[]
}

interface Scope {
  CURRENT_JOB: string | null
  CURRENT_RUN_ID: string | null
  STAGE_KEYS: string[]
  titleMetaReady: Promise<void>
  colorGrades: Map<string, unknown>
  colorPreviewStore: { clearAll(): void }
  openRunForEditing(jobId: string, candidateId: string | null, intent?: string | null): Promise<void>
}

let scope: Scope
let banners: string[]
let signins: number
let rendered: string[][]
let opened: string[]
let settled: string[]
let accountEpoch: number

beforeEach(() => {
  banners = []
  signins = 0
  rendered = []
  opened = []
  settled = []
  accountEpoch = 0
  scope = sliceLegacy<Scope>(['openRunForEditing'], {
    // `let editTicket = 0` стоит в legacy.js рядом с функцией, а не внутри неё.
    editTicket: 0,
    fetchJob,
    runStore: { getSnapshot: () => ({ epoch: accountEpoch }) },
    clipDomKey,
    CURRENT_JOB: null,
    CURRENT_RUN_ID: null,
    LAST_VERTICAL: undefined,
    RENDERED_CLIPS: 0,
    STAGE_KEYS: [],
    titleMetaReady: Promise.resolve(),
    titleStyles: new Map(),
    titleOff: new Map(),
    versionStore: { clearAll: () => {} },
    clipFileLinksStore: { clearAll: () => {} },
    clipTitleStore: { clearAll: () => {} },
    clipTitleProfileStore: { clearAll: () => {} },
    titleOverlayViewStore: { clearAll: () => {} },
    exportUiStore: { clearAll: () => {}, setBatchBusy: () => {} },
    exportActions: { isBatchBurning: false },
    colorGrades: new Map(),
    colorPreviewStore: { clearAll: () => {} },
    musicPicks: new Map(),
    musicLaneStore: { clear: () => {} },
    footageSelectionStore: { clearAll: () => {} },
    framingStore: { clear: () => {} },
    subtitleStates: new Map(),
    subtitleNoteStore: { clear: () => {} },
    bakedDecor: new Map(),
    discardJobCards: () => {},
    clearVoteControllers: () => {},
    // Подпись — сам ключ: тест видит, какой именно баннер показан.
    tk: (key: string) => key,
    showBanner: (text: string) => {
      banners.push(text)
    },
    askToSignIn: () => {
      signins++
    },
    settleRun: (data: RunData) => {
      settled.push(data.run_id)
    },
    isNativeVertical: () => false,
    renderClips: (clips: Clip[]) => {
      rendered.push(clips.map((c) => c.candidate_id))
      scope.STAGE_KEYS = clips.map((c, i) => clipDomKey(c, i))
    },
    openStage: (key: string) => {
      opened.push(key)
    },
    stageCard: () => null,
  })
})

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status })

type Answer = 'ok' | 'empty' | 401 | 500 | 'network'

const run = (id: string, clips = true): RunData => ({
  status: 'done',
  run_id: `run-${id}`,
  clips: clips ? [{ candidate_id: `c-${id}`, uid: `u-${id}` }] : [],
})

const reply = (answer: Answer, id: string): Response | Error => {
  if (answer === 'ok') return json(run(id))
  if (answer === 'empty') return json(run(id, false))
  if (answer === 'network') return new TypeError('Failed to fetch')
  return json({ detail: 'x' }, answer)
}

/** Ответ сервера, который тест выпускает сам: запрос висит, пока его не выпустят. */
function gate() {
  let settle!: (answer: Response | Error) => void
  const promise = new Promise<Response>((resolve, reject) => {
    settle = (answer) => (answer instanceof Error ? reject(answer) : resolve(answer))
  })
  return { promise, settle }
}

/**
 * Два нажатия подряд: сначала на клип прогона A, потом на клип прогона B. Ответы
 * приходят в порядке first: B первым и A последним — гонка из жизни; A первым —
 * ответ первого нажатия приходит, когда второе уже сделано.
 */
async function twoClicks(a: Answer, b: Answer, first: 'A' | 'B') {
  const gates = { A: gate(), B: gate() }
  serve((c) => (c.url === '/api/jobs/job-A' ? gates.A.promise : gates.B.promise))
  const clicks = {
    A: scope.openRunForEditing('job-A', 'c-A'),
    B: scope.openRunForEditing('job-B', 'c-B'),
  }
  const answers = { A: reply(a, 'A'), B: reply(b, 'B') }
  for (const who of first === 'A' ? (['A', 'B'] as const) : (['B', 'A'] as const)) {
    gates[who].settle(answers[who])
    await clicks[who]
  }
}

const keyOf = (id: string) => clipDomKey({ candidate_id: `c-${id}` }, 0)
const nothingShown = () => {
  expect(rendered, 'окно не перерисовано').toEqual([])
  expect(opened, 'клип не открыт').toEqual([])
  expect(settled).toEqual([])
}

const ARRIVES: ('A' | 'B')[] = ['B', 'A']

// --- Последний клик побеждает ------------------------------------------------

it.each(ARRIVES.flatMap((first) => (['ok', 'empty', 401, 500, 'network'] as const).map((a) => [first, a] as const)))(
  'A, затем B: первым приходит ответ %s, ответ A — «%s»; открыт B, баннера и окна входа нет',
  async (first, answerA) => {
    await twoClicks(answerA, 'ok', first)
    expect(scope.CURRENT_JOB).toBe('job-B')
    expect(scope.CURRENT_RUN_ID).toBe('run-B')
    expect(rendered, 'окно перерисовано один раз и прогоном B').toEqual([['c-B']])
    expect(opened, 'открыт клип B').toEqual([keyOf('B')])
    expect(settled).toEqual(['run-B'])
    expect(banners).toEqual([])
    expect(signins).toBe(0)
  },
)

it('B нажат, пока A ждёт ручки оформления: окно перерисовывает только B', async () => {
  let ready!: () => void
  scope.titleMetaReady = new Promise<void>((resolve) => {
    ready = resolve
  })
  serve((c) => json(run(c.url.endsWith('job-A') ? 'A' : 'B')))
  const clickA = scope.openRunForEditing('job-A', 'c-A')
  await new Promise((resolve) => setTimeout(resolve, 0))
  const clickB = scope.openRunForEditing('job-B', 'c-B')
  await new Promise((resolve) => setTimeout(resolve, 0))
  expect(rendered, 'пока ручки не готовы, окно не трогали').toEqual([])
  ready()
  await Promise.all([clickA, clickB])
  expect(scope.CURRENT_JOB).toBe('job-B')
  expect(rendered).toEqual([['c-B']])
  expect(opened).toEqual([keyOf('B')])
  expect(banners).toEqual([])
})

it('одно нажатие: прогон открывается, нужный клип — в окне', async () => {
  serve(() => json(run('A')))
  await scope.openRunForEditing('job-A', 'c-A')
  expect(scope.CURRENT_JOB).toBe('job-A')
  expect(rendered).toEqual([['c-A']])
  expect(opened).toEqual([keyOf('A')])
  expect(banners).toEqual([])
})

it('другой прогон сбрасывает цвет карточек, повторное открытие того же — нет', async () => {
  let previewCleared = 0
  scope.colorGrades = new Map([['clip-of-another-run', { brightness: 0.3 }]])
  scope.colorPreviewStore = { clearAll: () => { previewCleared++ } }
  serve(() => json(run('A')))
  await scope.openRunForEditing('job-A', 'c-A')
  expect(scope.colorGrades.size, 'цвет прошлого прогона не переходит в новый').toBe(0)
  expect(previewCleared).toBe(1)
  scope.colorGrades.set(keyOf('A'), { brightness: 0.2 })
  await scope.openRunForEditing('job-A', 'c-A')
  expect(scope.colorGrades.get(keyOf('A')), 'правка цвета в том же прогоне остаётся').toEqual({ brightness: 0.2 })
  expect(previewCleared).toBe(1)
})

it('смена аккаунта во время ответа истории не показывает прежний клип', async () => {
  const pending = gate()
  serve(() => pending.promise)
  const click = scope.openRunForEditing('job-A', 'c-A')
  accountEpoch++
  pending.settle(json(run('A')))
  await click
  expect(scope.CURRENT_JOB).toBeNull()
  expect(signins).toBe(0)
  expect(banners).toEqual([])
  nothingShown()
})

// --- 401: вход только у актуального запроса ------------------------------------

it.each(ARRIVES)('401 у последнего нажатия (первым приходит ответ %s): окно входа один раз, прогон A не открывается', async (first) => {
  await twoClicks('ok', 401, first)
  expect(signins).toBe(1)
  expect(banners).toEqual([])
  expect(scope.CURRENT_JOB, 'страница не переключилась').toBe(null)
  nothingShown()
})

it('одно нажатие: 401 — окно входа, баннера нет', async () => {
  serve(() => json({ detail: 'Нужно войти' }, 401))
  await scope.openRunForEditing('job-A', 'c-A')
  expect(signins).toBe(1)
  expect(banners).toEqual([])
  nothingShown()
})

// --- Сбой: баннер только у последнего нажатия -----------------------------------

it.each(ARRIVES.flatMap((first) => ([500, 'network'] as const).map((b) => [first, b] as const)))(
  'сбой у последнего нажатия (первым приходит ответ %s, ответ B — «%s»): один баннер, успех A не открывается',
  async (first, answerB) => {
    await twoClicks('ok', answerB, first)
    expect(banners).toEqual(['err_edit_open'])
    expect(signins).toBe(0)
    nothingShown()
  },
)

it.each(ARRIVES)('сбой у обоих нажатий (первым приходит ответ %s): баннер один — за последнее', async (first) => {
  await twoClicks(500, 'network', first)
  expect(banners).toEqual(['err_edit_open'])
  nothingShown()
})

it.each(ARRIVES)('в прогоне B нет клипов (первым приходит ответ %s): баннер «клипов не осталось» один, окно не открывается', async (first) => {
  await twoClicks('ok', 'empty', first)
  expect(banners).toEqual(['err_edit_empty'])
  nothingShown()
})

it('одно нажатие: сбой — баннер, окно не открывается', async () => {
  serve(() => json({ detail: 'x' }, 500))
  await scope.openRunForEditing('job-A', 'c-A')
  expect(banners).toEqual(['err_edit_open'])
  nothingShown()
})
