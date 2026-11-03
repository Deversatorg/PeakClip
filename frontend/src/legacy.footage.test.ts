// @vitest-environment node
import { beforeEach, expect, it } from 'vitest'
import {
  footageForBurn as footageForBurnOf,
  footageLayoutKey,
  footageSummary as footageSummaryOf,
  type FootageBurn,
} from './features/clip-editor/footageLayout'
import type { FootagePick } from './shared/media/footage'
import { footageStoreKey, readFootageState } from './shared/storage/footageStore'
import { FootageSelectionStore, type FootageSelectionSnapshot } from './features/clip-editor/footageSelectionStore'
import { sliceLegacy } from './test/legacySlice'
import { footagePositionLabel as footagePositionLabelOf } from './features/clip-editor/tabSummary'

// Вкладка «Вставка» в legacy.js: обёртки, которые читают состояние из
// FootageSelectionStore, карточку клипа и перевод: footageForBurn,
// footageSummary, restoreFootageState. Функции вырезаются из legacy.js и запускаются в vm
// (test/legacySlice.ts); то, что legacy.js импортирует из shared/ и
// features/clip-editor, подставляется настоящими функциями из модулей. Сами
// вычисления проверены рядом с модулями: footage.test.ts, footageLayout.test.ts.
//
// Раньше все эти проверки жили в app/tests/test_footage_ui.cjs. Теперь у каждого
// теста свой чистый стенд: прежний файл делил состояние между тестами.

// Карточка клипа, как её читает legacy.js: ключ в data-clip-key и класс clip--v у вертикальной.
interface Card {
  dataset: { clipKey: string; runId?: string; candidate?: string }
  classList: { contains(name: string): boolean }
}

type Translations = Record<string, string>

// Всё, что тест берёт у вырезанного legacy.js.
interface Scope {
  sayIn(tr: Translations): (key: string, fallback: string) => string
  footageState(domKey: string): FootageSelectionSnapshot
  footagePositionLabel(tr: Translations, position: string): string
  footageSummary(pick: FootagePick | null, tr: Translations): string
  footageForBurn(card: Card): FootageBurn | null
  restoreFootageState(domKey: string, runId: string, candidate: string): void
  storeFootage(card: Card): void
}

const card = (key: string, vertical = true): Card => ({
  dataset: { clipKey: key },
  classList: { contains: (name) => vertical && name === 'clip--v' },
})

const pick: FootagePick = {
  id: 'p_gta5_mega_ramp',
  title: 'GTA 5',
  position: 'bottom',
  share: 0.45,
  focus: 0.5,
  start: 12,
  volume: 0,
}

let stored: Map<string, string>
let scope: Scope
let selectionStore: FootageSelectionStore

beforeEach(() => {
  stored = new Map()
  selectionStore = new FootageSelectionStore()
  scope = sliceLegacy<Scope>(
    [
      'footageState',
      'sayIn',
      'footagePositionLabel',
      'footageSummary',
      'footageForBurn',
      'restoreFootageState',
      'storeFootage',
    ],
    {
      footageSelectionStore: selectionStore,
      t: (tr: Translations | null, key: string, fallback: string) => (tr && tr[key]) || fallback,
      localStorage: {
        getItem: (key: string) => (stored.has(key) ? stored.get(key) : null),
        setItem: (key: string, value: string) => stored.set(key, value),
        removeItem: (key: string) => stored.delete(key),
      },
      // Импорты legacy.js из модулей — под теми же именами.
      footageForBurnOf,
      footageSummaryOf,
      footagePositionLabelOf,
      readFootageState,
      footageStoreKey,
    },
  )
})

it('в прожиг уходит ролик и раскладка, без лишних полей', () => {
  selectionStore.setPick('a', { ...pick, ready: true, duration: 60, kind: 'preset' })
  expect({ ...scope.footageForBurn(card('a')) }).toStrictEqual({
    id: 'p_gta5_mega_ramp',
    position: 'bottom',
    share: 0.45,
    focus: 0.5,
    start: 12,
    volume: 0,
    scale: 1,
  })
})

it('без выбора и без вертикали вставки нет', () => {
  expect(scope.footageForBurn(card('empty'))).toBeNull()
  selectionStore.setPick('wide', { ...pick })
  expect(scope.footageForBurn(card('wide', false)), 'горизонтальный клип').toBeNull()
})

it('сводка на кнопке вкладки', () => {
  // Без вставки кнопка вкладки чистая — ни «без вставки», ни других надписей.
  expect(scope.footageSummary(null, {})).toBe('')
  expect(scope.footageSummary(pick, {})).toBe('GTA 5 · снизу 45%')
  expect(scope.footageSummary({ ...pick, position: 'top', share: 0.3 }, {})).toBe(
    'GTA 5 · сверху 30%',
  )
})

it('выбор и отметка «вшито» возвращаются после перезагрузки', () => {
  stored.set(
    'peakclip:footage:run1:cand1',
    JSON.stringify({
      pick: { id: 'u_abc', title: 'Моё', share: 0.5 },
      burned: 'u_abc|bottom|0.50|0.50|0.0|0.00',
    }),
  )
  scope.restoreFootageState('k1', 'run1', 'cand1')
  const state = scope.footageState('k1')
  expect(state.pick?.id).toBe('u_abc')
  expect(state.pick?.position, 'недостающее — из умолчаний').toBe('bottom')
  expect(state.burned, 'та же раскладка уже в файле').toBe(
    state.pick && footageLayoutKey(state.pick),
  )
})

it('отметка «вшито» без масштаба не меняется, с масштабом — различается', () => {
  expect(footageLayoutKey({ ...pick, scale: 1 })).toBe(footageLayoutKey(pick))
  expect(footageLayoutKey({ ...pick, scale: 1.5 })).not.toBe(footageLayoutKey(pick))
  selectionStore.setPick('a', { ...pick })
  expect(scope.footageForBurn(card('a'))?.scale).toBe(1)
})

it('мусор в памяти браузера не ломает вкладку', () => {
  stored.set('peakclip:footage:run1:bad', '{не json')
  scope.restoreFootageState('k2', 'run1', 'bad')
  expect(scope.footageState('k2')).toMatchObject({ pick: null, burned: null })
  stored.set('peakclip:footage:run1:odd', JSON.stringify({ pick: { title: 'без id' }, burned: 42 }))
  scope.restoreFootageState('k3', 'run1', 'odd')
  expect(scope.footageState('k3')).toMatchObject({ pick: null, burned: null })
})

it('статичное фото во вставке сохраняет media_type в состоянии и уходит в прожиг', () => {
  selectionStore.setPick('photo_clip', {
    ...pick,
    media_type: 'image',
    hasAudio: false,
    duration: 5,
  })
  const forBurn = scope.footageForBurn(card('photo_clip'))
  expect(forBurn?.id).toBe(pick.id)
  expect(forBurn?.position).toBe('bottom')
  expect(forBurn?.share).toBe(0.45)
  // Восстановление из памяти сохраняет media_type
  stored.set(
    'peakclip:footage:run1:photo',
    JSON.stringify({ pick: { id: 'u_photo', title: 'Фото', share: 0.5, media_type: 'image' } }),
  )
  scope.restoreFootageState('k_photo', 'run1', 'photo')
  expect(scope.footageState('k_photo').pick?.media_type).toBe('image')
})

it('сохраняет только выбор и вшитую раскладку, без временного статуса', () => {
  selectionStore.setState('card', { pick, burned: 'burn-key' })
  selectionStore.setStatus('card', { text: 'Готовлю', kind: 'busy' })
  const selected = card('card')
  selected.dataset.runId = 'run1'
  selected.dataset.candidate = 'cand1'
  scope.storeFootage(selected)
  expect(JSON.parse(stored.get('peakclip:footage:run1:cand1')!)).toEqual({ pick, burned: 'burn-key' })

  selectionStore.setState('card', { pick: null, burned: null })
  scope.storeFootage(selected)
  expect(stored.has('peakclip:footage:run1:cand1')).toBe(false)
})
