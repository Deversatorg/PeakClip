// @vitest-environment node
import { expect, it } from 'vitest'
import { storedClipUrl, storeClipData as storeClipDataOf } from './features/clips/clipStore'
import * as framingStore from './features/clip-editor/framingStore'
import { createFramingActions } from './features/clip-editor/framingActions'
import { applyFrameResult } from './features/clip-editor/framePageActions'
import { applyBurnResultToCard } from './features/clip-editor/burnResultActions'
import { ExportUiStore } from './features/clip-editor/exportUiStore'
import { RestoreStore } from './features/clip-editor/restoreStore'
import { syncCardRestore } from './features/clip-editor/versionPageActions'
import { clipFileLinksStore, type ClipFileLinks } from './features/clip-editor/clipFileLinksStore'
import { clipTitleStore } from './features/clip-editor/clipTitleStore'
import {
  storeClipDataPage, clipTitlePage, setClipTitlePage, clipFileLinksPage,
  updateClipFileLinksPage, recoverClipUrlPage,
} from './features/clip-editor/clipLinksPage'
import legacySource from './legacy.js?raw'
import { isNonEmptyString, isValidClipUrl } from './shared/api/clipUrls'
import { sliceLegacy } from './test/legacySlice'

// Сохранение ссылки на исходный 16:9 клип при перерендере кадрирования,
// переключении версий и последующей правке заголовка, а также восстановление
// повреждённых карточек и проверка ссылок перед запросами.
//
// Функции вырезаются из legacy.js и запускаются в vm (test/legacySlice.ts);
// то, что legacy.js импортирует из shared/api и features/clips, подставляется
// настоящими функциями из модулей под теми же именами. Сами проверки ссылок
// и поиск в хранилище проверены рядом с модулями: clipUrls.test.ts,
// clipStore.test.ts. applyBurnResult теперь вызывает burnResultActions;
// applyFramingResult с 5.6.4 — обёртка над framingActions.apply, его здесь
// собирают на вырезанных функциях; recoverClipUrl и storeClipData — обёртки
// (карта страницы, прогон страницы, разбор карточки).
//
// Раньше все эти проверки жили в app/tests/test_framing_burn_regression.cjs.

interface Field {
  value: string
  dataset: Record<string, string>
}

interface Anchor {
  textContent: string
  href: string
  getAttribute(attr: string): string | null
}

interface Tile {
  dataset: { clipKey: string }
  querySelector(sel: string): { textContent: string } | null
}

interface Player {
  src: string
  currentTime: number
  paused: boolean
  dataset: Record<string, string>
  load(): void
  play(): Promise<void>
}

// Карточка клипа в той части, которую читают вырезанные функции.
interface Card {
  dataset: Record<string, string>
  field: Field
  player: Player
  cta: { href: string; download: string }
  _tile: Tile
  _twins: Card[]
  querySelector(sel: string): unknown
  querySelectorAll(sel: string): unknown[]
}

interface FramingState {
  mode: string
  active_version?: string
}

// Всё, что тест берёт у вырезанного legacy.js или подменяет в нём по ходу.
interface Scope {
  syncRestore: unknown
  CLIP_STORE: Map<string, { url: string }>
  runResults: { runId: string | null }
  framingState(key: string): FramingState
  twinCards(card: Card): Card[]
  recoverClipUrl(card: Card): string | null
  clipTitle(card: Card): string
  setClipTitle(card: Card, text: string): void
  clipFileLinks(card: Card): Readonly<ClipFileLinks> | null
  updateClipFileLinks(card: Card, change: Partial<ClipFileLinks>): Readonly<ClipFileLinks> | null
  storeClipData(c: object | null, i: number, runId?: string): void
  applyBurnResult(card: Card, data: object, title: string, tr: object): void
  applyFramingResult(card: Card, data: object, title: string, tr: object): void
}

function createSandbox(): Scope {
  framingStore.clear()
  clipFileLinksStore.clearAll()
  clipTitleStore.clearAll()
  // Кадр карточки (framingActions, 5.6.4) на ссылках и раскладке вырезанного legacy.js.
  let framing: ReturnType<typeof createFramingActions> | null = null
  const sb = sliceLegacy<Scope>(
    ['clipTitle', 'setClipTitle', 'clipFileLinks', 'updateClipFileLinks', 'recoverClipUrl', 'storeClipData', 'syncRestore', 'applyBurnResult', 'applyFramingResult'],
    {
      console,
      CLIP_STORE: new Map(),
      // Прогон страницы с 6.1б — у runResults; обёрткам нужен только его id.
      runResults: { runId: null },
      // Export panel state is empty here; these tests exercise clip URLs and titles.
      exportUiStore: new ExportUiStore(),
      // «Вернуть исходное видео» с 5.6.3 — restoreStore (RestoreButton); ссылкам клипа не нужна.
      restoreStore: new RestoreStore(),
      syncCardRestore,
      titleStyles: new Map(),
      colorGrades: new Map(),
      framingStore,
      clipFileLinksStore,
      clipTitleStore,
      currentTr: () => ({}),
      t: (tr: Record<string, string> | undefined, key: string, def: string) => (tr && tr[key]) || def,
      esc: (s: unknown) => (s ? String(s).replace(/"/g, '&quot;') : ''),
      mediaUrl: (u: string) => u,
      applyColorPreview: () => undefined,
      // Player source is exercised by clipMediaResult.test.tsx and browser
      // scenarios. This legacy slice checks only links, titles and framing.
      applyClipMediaResult: () => undefined,
      clipCardShellHost: { setMediaView: () => undefined },
      applyBurnResultToCard,
      clearClipPicks: () => undefined,
      burnedSubtitles: () => null,
      subtitleStates: { applyVersion: () => undefined },
      syncTileTitle: (card: Card) => {
        if (card && card._tile && card.querySelector) {
          const inp = card.querySelector('.clip__title-input') as Field | null
          if (inp && card._tile.querySelector) {
            const name = card._tile.querySelector('.cliptile__name')
            if (name) name.textContent = inp.value
          }
        }
      },
      markTileBurned: () => undefined,
      unmarkTileBurned: () => undefined,
      // Вкладка «Вставка» после прожига отмечает, что теперь вшито в файл
      // (legacy.js: settleFootage). Ссылкам клипа это не нужно.
      settleFootage: () => undefined,
      // Полоса «Версии» под плеером (legacy.js: setClipVersions) — ссылкам не нужна.
      setClipVersions: () => undefined,
      // Export controls are page UI; the state transition under test is the
      // card's clip URL/title update.
      syncExportDetails: () => undefined,
      // Наложение субтитров в окне клипа (legacy.js: applySubtitlePreview) — ссылкам не нужно.
      applySubtitlePreview: () => undefined,
      // Отметка «что вшито в файл» для выбора перед скачиванием (legacy.js: markBaked).
      markBaked: () => undefined,
      burnTicker: () => () => undefined,
      pickStyle: () => 'tiktok_classic',
      pickColorGrade: () => null,
      framingState: (key: string) => framingStore.ensure(key),
      framingActions: { apply: (...args: Parameters<ReturnType<typeof createFramingActions>['apply']>) => framing!.apply(...args) },
      applyFrameResult,
      twinCards: (card: Card) => card._twins || [],
      // Вынесенное из legacy.js, под теми именами, под которыми оно его импортирует.
      isNonEmptyString,
      isValidClipUrl,
      storedClipUrl,
      storeClipDataOf,
      storeClipDataPage,
      clipTitlePage,
      setClipTitlePage,
      clipFileLinksPage,
      updateClipFileLinksPage,
      recoverClipUrlPage,
    },
  )
  const unused = () => { throw new Error('не нужно применению кадра') }
  framing = createFramingActions({
    job: () => null, store: framingStore, links: card => sb.clipFileLinks(card as unknown as Card),
    recover: card => sb.recoverClipUrl(card as unknown as Card), validUrl: isValidClipUrl, colorGrade: () => null,
    waitForRender: unused, cardForKey: () => null, twins: () => [], title: () => '',
    applyBurn: (card, data, title, tr) => sb.applyBurnResult(card as unknown as Card, data, title, tr),
    sessionExpired: unused, t: (_tr, _key, fallback) => fallback,
  })
  return sb
}

function createCard(
  id: string,
  clipUrl: string,
  vertUrl: string,
  title = 'Тестовый клип',
  origUrl: string | null = null,
): Card {
  const field: Field = {
    value: title,
    dataset: {
      clipId: id,
      url: clipUrl,
      origUrl: origUrl !== null ? origUrl : clipUrl,
      vurl: vertUrl,
      sub: '/files/test/clip.ass',
    },
  }
  const player: Player = {
    src: vertUrl,
    currentTime: 1.5,
    paused: true,
    dataset: {},
    load() {},
    play() {
      return Promise.resolve()
    },
  }
  const cta = { href: vertUrl, download: '' }
  const tileName = { textContent: title }
  const tile: Tile = {
    dataset: { clipKey: id },
    querySelector(sel) {
      if (sel === '.cliptile__name') return tileName
      return null
    },
  }
  const versionsContainer = {
    classList: {
      _classes: new Set(['hidden']),
      remove(c: string) {
        this._classes.delete(c)
      },
      add(c: string) {
        this._classes.add(c)
      },
      contains(c: string) {
        return this._classes.has(c)
      },
    },
  }
  const versionsPills = { innerHTML: '' }
  const badge = { textContent: '' }
  const files169: Anchor = {
    textContent: '16:9 оригинал',
    getAttribute(attr) {
      return attr === 'href' ? clipUrl : null
    },
    href: clipUrl,
  }
  const files916: Anchor = {
    textContent: '9:16 видео',
    getAttribute(attr) {
      return attr === 'href' ? vertUrl : null
    },
    href: vertUrl,
  }

  const card: Card = {
    dataset: {
      clipKey: id,
      candidate: id,
    },
    field,
    player,
    cta,
    _tile: tile,
    _twins: [],
    querySelector(sel) {
      if (sel === '.clip__title-input') return this.field
      if (sel === '.clip__player') return this.player
      if (sel === '.clip__cta a') return this.cta
      if (sel === '.clip__versions-container') return versionsContainer
      if (sel === '.clip__versions-pills') return versionsPills
      if (sel === '[data-framing-badge]') return badge
      return null
    },
    querySelectorAll(sel) {
      if (sel === '.clip__files a') return [files169, files916]
      return []
    },
  }

  return card
}

it('регрессия: ответ только с vertical_url сохраняет исходный dataset.url', () => {
  const sb = createSandbox()
  const card = createCard('c1', '/files/run/clip_1.mp4', '/files/run/clip_1_vertical.mp4')

  // Сервер при перерендере возвращает только vertical_url, version_id, versions
  const responseData = {
    ok: true,
    vertical_url: '/files/run/clip_1_vertical.v2.mp4?t=100',
    version_id: 'v2',
    versions: [
      { version_id: 'v1', active: false },
      { version_id: 'v2', active: true },
    ],
  }

  sb.applyBurnResult(card, responseData, 'Тестовый клип', {})

  expect(card.field.dataset.url, 'исходный dataset.url НЕ должен затираться при отсутствии url в ответе')
    .toBe('/files/run/clip_1.mp4')
  expect(card.field.dataset.vurl, 'vertical_url обязан обновиться на новую версию')
    .toBe('/files/run/clip_1_vertical.v2.mp4?t=100')
  expect(card.field.dataset.url, 'dataset.url не должен стать "undefined"').not.toBe('undefined')
})

it('два последовательных перерендера одной карточки без перезагрузки страницы', () => {
  const sb = createSandbox()
  const card = createCard('c2', '/files/run/clip_2.mp4', '/files/run/clip_2_vertical.mp4')

  // Первый перерендер: получение версии v2
  sb.applyFramingResult(card, {
    ok: true,
    vertical_url: '/files/run/clip_2_vertical.v2.mp4?t=101',
    version_id: 'v2',
    mode: 'crop',
    template: 'crop',
    versions: [
      { version_id: 'v1', mode: 'auto', active: false },
      { version_id: 'v2', mode: 'crop', active: true },
    ],
  }, card.field.value, {})

  expect(card.field.dataset.url, 'после 1-го перерендера исходный dataset.url сохранён')
    .toBe('/files/run/clip_2.mp4')
  expect(card.field.dataset.vurl).toBe('/files/run/clip_2_vertical.v2.mp4?t=101')
  expect(sb.framingState('c2').active_version).toBe('v2')

  // Второй перерендер на той же карточке без перезагрузки страницы: получение v3
  sb.applyFramingResult(card, {
    ok: true,
    vertical_url: '/files/run/clip_2_vertical.v3.mp4?t=102',
    version_id: 'v3',
    mode: 'smart',
    template: 'smart',
    versions: [
      { version_id: 'v1', mode: 'auto', active: false },
      { version_id: 'v2', mode: 'crop', active: false },
      { version_id: 'v3', mode: 'smart', active: true },
    ],
  }, card.field.value, {})

  expect(card.field.dataset.url, 'после 2-го перерендера исходный dataset.url по-прежнему сохранён')
    .toBe('/files/run/clip_2.mp4')
  expect(card.field.dataset.vurl).toBe('/files/run/clip_2_vertical.v3.mp4?t=102')
  expect(sb.framingState('c2').active_version).toBe('v3')
})

it('переключение v1 -> v2 и третий перерендер сохраняют исходную ссылку', () => {
  const sb = createSandbox()
  const card = createCard('c3', '/files/run/clip_3.mp4', '/files/run/clip_3_vertical.mp4')

  // Предыдущие версии v1 и v2 уже были отрендерены
  // 1. Переключение v1 -> v2 (вызов applyFramingResult из switchCardVersion)
  sb.applyFramingResult(card, {
    ok: true,
    active_version: 'v2',
    version_id: 'v2',
    vertical_url: '/files/run/clip_3_vertical.mp4?t=200',
    versions: [
      { version_id: 'v1', mode: 'auto', active: false },
      { version_id: 'v2', mode: 'crop', active: true },
    ],
  }, card.field.value, {})

  expect(card.field.dataset.url, 'при переключении версии на v2 исходный dataset.url сохранён')
    .toBe('/files/run/clip_3.mp4')
  expect(sb.framingState('c3').active_version).toBe('v2')

  // 2. Третий перерендер: получение версии v4 (например, в режиме blur)
  sb.applyFramingResult(card, {
    ok: true,
    vertical_url: '/files/run/clip_3_vertical.v4.mp4?t=201',
    version_id: 'v4',
    mode: 'blur',
    template: 'blur',
    versions: [
      { version_id: 'v1', mode: 'auto', active: false },
      { version_id: 'v2', mode: 'crop', active: false },
      { version_id: 'v4', mode: 'blur', active: true },
    ],
  }, card.field.value, {})

  expect(card.field.dataset.url, 'после третьего перерендера исходный dataset.url сохранён')
    .toBe('/files/run/clip_3.mp4')
  expect(card.field.dataset.vurl).toBe('/files/run/clip_3_vertical.v4.mp4?t=201')
  expect(sb.framingState('c3').active_version).toBe('v4')
})

it('последующая правка заголовка и карточка того же клипа в другом представлении', () => {
  const sb = createSandbox()
  const cardChat = createCard('cand_4', '/files/run/clip_4.mp4', '/files/run/clip_4_vertical.v2.mp4', 'Заголовок Чат')
  const cardMl = createCard('cand_4', '/files/run/clip_4.mp4', '/files/run/clip_4_vertical.v2.mp4', 'Заголовок ML')
  // Как в колоде двух топов: момент один (candidate), ключи карточек разные.
  cardChat.dataset.clipKey = cardChat.field.dataset.clipId = 'chat-cand_4'
  cardMl.dataset.clipKey = cardMl.field.dataset.clipId = 'ml-cand_4'

  cardChat._twins = [cardMl]
  cardMl._twins = [cardChat]

  // 1. Перерендер кадрирования на карточке Chat обновляет обе
  sb.applyFramingResult(cardChat, {
    ok: true,
    vertical_url: '/files/run/clip_4_vertical.v3.mp4?t=300',
    version_id: 'v3',
    versions: [{ version_id: 'v1' }, { version_id: 'v2' }, { version_id: 'v3' }],
  }, cardChat.field.value, {})

  sb.applyFramingResult(cardMl, {
    ok: true,
    vertical_url: '/files/run/clip_4_vertical.v3.mp4?t=300',
    version_id: 'v3',
    versions: [{ version_id: 'v1' }, { version_id: 'v2' }, { version_id: 'v3' }],
  }, cardChat.field.value, {})

  expect(cardChat.field.dataset.url).toBe('/files/run/clip_4.mp4')
  expect(cardMl.field.dataset.url).toBe('/files/run/clip_4.mp4')

  // 2. Последующая правка названия: burnSingleCard завершается успешно и зовёт applyBurnResult
  const newTitle = 'Новое проверенное название'
  // Набор в поле: ClipHeader пишет текст в хранилище названий (onChange).
  sb.setClipTitle(cardChat, newTitle)

  const burnResult = {
    ok: true,
    url: '/files/run/clip_4.mp4',
    vertical_url: '/files/run/clip_4_vertical.v3.mp4?t=301',
    title: newTitle,
    restorable: true,
  }

  ;[cardChat].concat(sb.twinCards(cardChat)).forEach((target) => {
    sb.applyBurnResult(target, burnResult, newTitle, {})
  })

  expect(cardChat.field.value).toBe(newTitle)
  expect(cardMl.field.value).toBe(newTitle)
  expect(cardChat.field.dataset.url).toBe('/files/run/clip_4.mp4')
  expect(cardMl.field.dataset.url).toBe('/files/run/clip_4.mp4')
  expect(cardChat._tile.querySelector('.cliptile__name')?.textContent).toBe(newTitle)
})

it('восстановление уже повреждённых карточек: строгая изоляция по run_id и запрет угадывания через _vertical', () => {
  const sb = createSandbox()

  // 1. Восстановление из data-orig-url
  const cardDamaged1 = createCard('c_dam_1', 'undefined', '/files/run/clip_5_vertical.mp4', 'Повреждённый 1', '/files/run/clip_5.mp4')
  expect(isValidClipUrl(cardDamaged1.field.dataset.url)).toBe(false)
  const rec1 = sb.recoverClipUrl(cardDamaged1)
  expect(rec1).toBe('/files/run/clip_5.mp4')
  expect(cardDamaged1.field.dataset.url).toBe('/files/run/clip_5.mp4')

  // 2. Восстановление из парной карточки (twin)
  const cardDamaged2 = createCard('c_dam_2', '', '/files/run/clip_6_vertical.mp4', 'Повреждённый 2', '')
  const twinValid = createCard('c_dam_2', '/files/run/clip_6.mp4', '/files/run/clip_6_vertical.mp4')
  cardDamaged2._twins = [twinValid]
  const rec2 = sb.recoverClipUrl(cardDamaged2)
  expect(rec2).toBe('/files/run/clip_6.mp4')
  expect(cardDamaged2.field.dataset.url).toBe('/files/run/clip_6.mp4')

  // 3. Строгая изоляция CLIP_STORE по run_id и candidate_id (исключение коллизий одинаковых имен между разными прогонами)
  sb.storeClipData({
    run_id: 'run_A',
    candidate_id: 'cand_1',
    clip: 'clip_common_name.mp4',
    url: '/files/run_A/clip_common_name.mp4',
    vertical_url: '/files/run_A/clip_common_name_vertical.mp4',
  }, 0, 'run_A')

  sb.storeClipData({
    run_id: 'run_B',
    candidate_id: 'cand_1',
    clip: 'clip_common_name.mp4',
    url: '/files/run_B/clip_common_name.mp4',
    vertical_url: '/files/run_B/clip_common_name_vertical.mp4',
  }, 0, 'run_B')

  // Карточка из прогона B должна получить URL из run_B, а не из run_A
  const cardRunB = createCard('cand_1', 'null', '/files/run_B/clip_common_name_vertical.mp4', 'Клип B', 'null')
  cardRunB.dataset.runId = 'run_B'
  cardRunB.field.dataset.runId = 'run_B'
  const recRunB = sb.recoverClipUrl(cardRunB)
  expect(recRunB, 'восстанавливает URL именно из своего run_id').toBe('/files/run_B/clip_common_name.mp4')

  // Карточка из неизвестного прогона C не должна подтянуть чужие данные
  const cardRunC = createCard('cand_1', 'null', '/files/run_C/clip_common_name_vertical.mp4', 'Клип C', 'null')
  cardRunC.dataset.runId = 'run_C'
  cardRunC.field.dataset.runId = 'run_C'
  const recRunC = sb.recoverClipUrl(cardRunC)
  expect(recRunC, 'не возвращает чужой URL при несовпадении run_id').toBeNull()

  // 4. ЗАПРЕТ УГАДЫВАНИЯ URL ЧЕРЕЗ УДАЛЕНИЕ _vertical:
  // Если у карточки есть только вертикальная ссылка (например, подписанный URL MinIO),
  // система НЕ ДОЛЖНА угадывать горизонтальную ссылку удалением _vertical
  const cardSignedMinio = createCard('cand_minio', 'undefined', 'https://minio.local/bucket/run_X/clip_1_vertical.mp4?token=xyz123', 'MinIO', '')
  cardSignedMinio.dataset.candidate = ''
  cardSignedMinio.dataset.clipKey = ''
  cardSignedMinio.querySelectorAll = () => []
  const recSigned = sb.recoverClipUrl(cardSignedMinio)
  expect(recSigned, 'угадывание ссылок удалением _vertical запрещено, возвращается null').toBeNull()

  // 5. Карточка без данных для восстановления возвращает null (пользователю предлагается обновить список)
  const cardHopeless = createCard('c_empty', 'undefined', '', 'Пустой', '')
  cardHopeless.querySelectorAll = () => []
  cardHopeless.dataset.candidate = ''
  const recHopeless = sb.recoverClipUrl(cardHopeless)
  expect(recHopeless, 'если достоверных данных нет, recoverClipUrl возвращает null').toBeNull()
})

it('обёртки: storeClipData берёт прогон страницы, recoverClipUrl ищет в карте страницы и по ссылкам в карточке', () => {
  const sb = createSandbox()
  const clip = { candidate_id: 'cand_9', clip: 'clip_9.mp4', url: '/files/p/clip_9.mp4' }

  // Прогон страницы ещё не открыт: записи общие
  sb.runResults.runId = null
  sb.storeClipData(clip, 0)
  expect(sb.CLIP_STORE.get('cand:cand_9')?.url).toBe('/files/p/clip_9.mp4')
  const cardNoRun = createCard('cand_9', 'undefined', '', 'Без прогона', '')
  cardNoRun.querySelectorAll = () => []
  expect(sb.recoverClipUrl(cardNoRun)).toBe('/files/p/clip_9.mp4')
  expect(cardNoRun.field.dataset.url, 'найденная ссылка записана в карточку').toBe('/files/p/clip_9.mp4')

  // Открыт прогон: запись идёт в него, карточка без своего прогона ищет в нём же
  sb.runResults.runId = 'run_P'
  sb.storeClipData({ ...clip, url: '/files/run_P/clip_9.mp4' }, 0)
  expect([...sb.CLIP_STORE.keys()].filter((key) => key.startsWith('run:run_P:cand:'))).toEqual(['run:run_P:cand:cand_9'])
  const cardPage = createCard('cand_9', 'undefined', '', 'Прогон страницы', '')
  cardPage.querySelectorAll = () => []
  expect(sb.recoverClipUrl(cardPage)).toBe('/files/run_P/clip_9.mp4')

  // Третий аргумент — прогон, под которым клип пришёл
  sb.storeClipData({ ...clip, url: '/files/run_Q/clip_9.mp4' }, 0, 'run_Q')
  expect(sb.CLIP_STORE.get('run:run_Q:cand:cand_9')?.url).toBe('/files/run_Q/clip_9.mp4')

  // В карте ничего нет — берётся ссылка 16:9 из самой карточки; вертикаль для этого не годится
  const cardLinks = createCard('cand_none', '/files/x/clip.mp4', '/files/x/clip_vertical.mp4', 'По ссылкам', '')
  cardLinks.dataset.runId = 'run_none'
  expect(sb.recoverClipUrl(cardLinks)).toBe('/files/x/clip.mp4')
  const cardVerticalOnly = createCard('cand_none', '/files/x/clip_vertical.mp4', '/files/x/clip_vertical.mp4', 'Только вертикаль', '')
  cardVerticalOnly.dataset.runId = 'run_none'
  expect(sb.recoverClipUrl(cardVerticalOnly)).toBeNull()
})

it('тестовые мосты window.* удалены, а проверки ссылок legacy.js берёт из модуля', () => {
  for (const name of [
    'applyBurnResult',
    'applyFramingResult',
    'recoverClipUrl',
    'isValidClipUrl',
    'isNonEmptyString',
    'CLIP_STORE',
    'storeClipData',
  ]) {
    expect(legacySource.includes(`window.${name} = ${name};`), `window.${name}`).toBe(false)
  }
  // Копии проверок ссылок в legacy.js не осталось: он импортирует их из shared/api.
  expect(legacySource).not.toMatch(/function (isNonEmptyString|isValidClipUrl)\(/)
  expect(legacySource).toMatch(/import \{ isNonEmptyString, isValidClipUrl, mediaUrl \} from '\.\/shared\/api\/clipUrls'/)
})
