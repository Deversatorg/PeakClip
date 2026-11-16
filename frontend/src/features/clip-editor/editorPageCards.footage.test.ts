import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { footageLayoutKey, type FootageBurn } from './footageLayout'
import type { FootagePick } from '../../shared/media/footage'
import { footageSelectionStore, type FootageSelectionSnapshot } from './footageSelectionStore'
import { createEditorPageCards } from './editorPageCards'
import { createEditorProvider } from './editorProvider'
import { createPageText } from './editorPageText'

// Память выбора вставки и что из неё уходит в прожиг: footageForBurn,
// restoreFootageState, storeFootage страницы редактора (editorPageCards).
// Перенесено из legacy.footage.test.ts (6.6г-г2): там эти функции вырезались
// из legacy.js и шли в vm; здесь — настоящие, собранные страницей. Сами
// вычисления проверены рядом с модулями: footage.test.ts, footageLayout.test.ts.
//
// Раньше эти проверки жили в app/tests/test_footage_ui.cjs. У каждого теста
// свой чистый стенд: хранилище выбора и память браузера сбрасываются.

// Карточка клипа, как её читает страница: ключ в data-clip-key и класс clip--v у вертикальной.
interface Card {
  dataset: { clipKey: string; runId?: string; candidate?: string }
  classList: { contains(name: string): boolean }
}

interface Scope {
  footageState(domKey: string): FootageSelectionSnapshot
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
const selectionStore = footageSelectionStore

beforeEach(() => {
  stored = new Map()
  selectionStore.clearAll()
  vi.stubGlobal('localStorage', {
    getItem: (key: string) => (stored.has(key) ? stored.get(key) : null),
    setItem: (key: string, value: string) => stored.set(key, value),
    removeItem: (key: string) => stored.delete(key),
  })
  const cards = createEditorPageCards(createEditorProvider(), { api: null }, createPageText({}))
  scope = {
    footageState: key => selectionStore.ensure(key),
    footageForBurn: target => cards.footageForBurn(target as unknown as HTMLElement) as FootageBurn | null,
    restoreFootageState: (key, runId, candidate) => cards.restoreFootageState(key, runId, candidate),
    storeFootage: target => cards.storeFootage(target as unknown as HTMLElement),
  }
})

afterEach(() => {
  vi.unstubAllGlobals()
  selectionStore.clearAll()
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

// Обёртка восстановления выбора. До 6.6г-г2 её держал срез 2 стенда
// compare:legacy (ловушки L03, L04, L05, L09 на legacy.js).
it('без записи в памяти карточка не получает пустого состояния — его позже займёт настоящее', () => {
  scope.restoreFootageState('fresh', 'run1', 'none')
  expect(selectionStore.has('fresh')).toBe(false)
})

it('уже выбранное в этой карточке память не перетирает', () => {
  selectionStore.setPick('k1', { ...pick, id: 'p_own' })
  stored.set('peakclip:footage:run1:cand1', JSON.stringify({ pick: { id: 'u_old', title: 'Старое' } }))
  scope.restoreFootageState('k1', 'run1', 'cand1')
  expect(scope.footageState('k1').pick?.id).toBe('p_own')
})

it('без момента запись ищется по ключу карточки', () => {
  stored.set('peakclip:footage:run1:k9', JSON.stringify({ pick: { id: 'u_by_card', title: 'По карточке' } }))
  scope.restoreFootageState('k9', 'run1', '')
  expect(scope.footageState('k9').pick?.id).toBe('u_by_card')
})

it('память браузера недоступна (приватный режим) — вкладка просто без памяти', () => {
  vi.stubGlobal('localStorage', {
    getItem: () => { throw new DOMException('denied', 'SecurityError') },
    setItem: () => { throw new DOMException('denied', 'SecurityError') },
    removeItem: () => { throw new DOMException('denied', 'SecurityError') },
  })
  expect(() => scope.restoreFootageState('k5', 'run1', 'cand1')).not.toThrow()
  selectionStore.setPick('k5', { ...pick })
  const target = card('k5')
  target.dataset.runId = 'run1'
  expect(() => scope.storeFootage(target)).not.toThrow()
})
