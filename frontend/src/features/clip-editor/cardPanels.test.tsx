import { act, fireEvent, render as renderReact, screen } from '@testing-library/react'
import type { ReactElement } from 'react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { deletePreset, listPresets, savePreset } from '../../titleStyle'
import { CardColorPanel, CardFramePanel, CardSubtitlePanel, CardTitlePanel } from './cardPanels'
import type { PanelActions } from './clipCardModel'
import { colorGradeStore } from './colorGradeStore'
import { EditorSession, EditorSessionContext } from './editorSession'
import { subtitleNoteStore } from './subtitleNoteStore'
import * as framingStore from './framingStore'
import { titleStyleMetaStore } from './titleStyleMetaStore'
import { titleStyleStore } from './titleStyleStore'

// Панели заголовка, цвета и кадра, которые рисует сама карточка (порция
// 5.6.5а). Что правка значит для пары и превью — страница (actions); на
// странице — test_clip_panels_browser.cjs и сценарии редактора.

const VALUES = { colour: '#ffffff', size: 1, outline: 4, shadow: 2, plate: false, plate_colour: '#000000',
  plate_alpha: 0.5, plate_radius: 16, duration: 2.5, mode: 'intro', position: 'center' }

const editorSession = new EditorSession()
const render = (ui: ReactElement) => renderReact(
  <EditorSessionContext.Provider value={editorSession}>{ui}</EditorSessionContext.Provider>)

// Пресеты живут в памяти браузера: у каждого теста своя.
beforeEach(() => {
  const entries = new Map<string, string>()
  vi.stubGlobal('localStorage', {
    getItem: (key: string) => entries.get(key) ?? null,
    setItem: (key: string, value: string) => { entries.set(key, value) },
    removeItem: (key: string) => { entries.delete(key) },
  })
})

afterEach(() => {
  titleStyleStore.clear(); colorGradeStore.clear(); framingStore.clear(); subtitleNoteStore.clear()
  editorSession.replaceClips([])
  titleStyleMetaStore.set(null); titleStyleMetaStore.begin()
  for (const preset of listPresets()) deletePreset(preset.id)
  deletePreset('')
  vi.unstubAllGlobals()
})

const actions = (): PanelActions & Record<string, ReturnType<typeof vi.fn>> => ({
  titleChange: vi.fn(), titleReturn: vi.fn(), titleReset: vi.fn(), titlePreset: vi.fn(),
  colorChange: vi.fn(), colorReset: vi.fn(), frameRerender: vi.fn(), subtitleChange: vi.fn(),
})

it('title: silent while the settings load, explains when they did not come, then the panel', () => {
  const { container } = render(<CardTitlePanel domKey="k" clipSeconds={30} actions={actions()} />)
  expect(container).toBeEmptyDOMElement()
  act(() => titleStyleMetaStore.set(null))
  expect(container).toHaveTextContent('Настройки не загрузились. Обновите страницу.')
  act(() => { titleStyleStore.ensure('k', VALUES, null) })
  expect(screen.getByRole('slider', { name: /Кегль/ })).toHaveValue('1')
  act(() => titleStyleMetaStore.begin())
  expect(screen.getByRole('slider', { name: /Кегль/ }), 'the panel stays while settings reload').toHaveValue('1')
})

it('title: edits go to the page with the card key; bounds come from the settings and the clip length', () => {
  const page = actions()
  titleStyleStore.ensure('k', VALUES, null)
  titleStyleMetaStore.set({ bounds: { size: { min: 0.5, max: 2 }, duration: { min: 1, max: 6 } } })
  const { container } = render(<CardTitlePanel domKey="k" clipSeconds="4.2" actions={page} />)
  const size = container.querySelector<HTMLInputElement>('[data-knob="size"]')!
  expect([size.min, size.max]).toEqual(['0.5', '2'])
  const duration = container.querySelector<HTMLInputElement>('[data-knob="duration"]')!
  expect([duration.min, duration.max]).toEqual(['1', '4.5'])
  fireEvent.change(size, { target: { value: '1.4' } })
  expect(page.titleChange).toHaveBeenCalledWith('k', { kind: 'knob', name: 'size', value: 1.4 })
  fireEvent.click(container.querySelector('[data-title-return]')!)
  expect(page.titleReturn).toHaveBeenCalledWith('k')
  fireEvent.click(container.querySelector('.clip__title-reset')!)
  expect(page.titleReset).toHaveBeenCalledWith('k')
})

it('title presets: save the card values, apply by id through the page, delete', () => {
  const page = actions()
  titleStyleStore.ensure('k', { ...VALUES, colour: '#00ff00' }, null)
  const { container } = render(<CardTitlePanel domKey="k" clipSeconds={30} actions={page} />)
  fireEvent.change(container.querySelector('.clip__preset-name')!, { target: { value: 'Зелёный' } })
  fireEvent.click(container.querySelector('.clip__preset-save-btn')!)
  const saved = listPresets().find((preset: { name: string }) => preset.name === 'Зелёный')
  expect(saved?.values?.colour).toBe('#00ff00')
  fireEvent.click(screen.getByRole('button', { name: 'Зелёный' }))
  expect(page.titlePreset).toHaveBeenCalledWith('k', saved?.values)
  fireEvent.click(container.querySelector('.clip__preset-del')!)
  expect(listPresets()).toEqual([])
})

it('title presets: a preset gone from the browser storage is not applied', () => {
  const page = actions()
  savePreset('Чужой', VALUES)
  titleStyleStore.ensure('k', VALUES, null)
  render(<CardTitlePanel domKey="k" clipSeconds={30} actions={page} />)
  // Другая вкладка стёрла пресеты, а список панели ещё прежний.
  localStorage.removeItem('peakclip_title_presets')
  fireEvent.click(screen.getByRole('button', { name: 'Чужой' }))
  expect(page.titlePreset).not.toHaveBeenCalled()
})

it('colour: values from the store, bounds from the settings, edits and reset to the page', () => {
  const page = actions()
  const { container } = render(<CardColorPanel domKey="k" actions={page} />)
  expect(container).toBeEmptyDOMElement()
  act(() => { colorGradeStore.set('k', { brightness: 0.1, contrast: 1, saturation: 1, gamma: 1 }) })
  act(() => titleStyleMetaStore.set({ color_grade: { bounds: { brightness: { min: -0.3, max: 0.4 } } } }))
  const brightness = container.querySelector<HTMLInputElement>('[data-grade="brightness"]')!
  expect([brightness.min, brightness.max, brightness.value]).toEqual(['-0.3', '0.4', '0.1'])
  fireEvent.change(brightness, { target: { value: '0.2' } })
  expect(page.colorChange).toHaveBeenCalledWith('k', 'brightness', 0.2)
  fireEvent.click(container.querySelector('.clip__color-reset')!)
  expect(page.colorReset).toHaveBeenCalledWith('k')
})

it('frame: rerender goes to the page; a removed card leaves no status behind', () => {
  const page = actions()
  framingStore.ensure('k')
  framingStore.setUi('k', { kind: 'refusal', text: 'нет' }, false)
  const { container, unmount } = render(<CardFramePanel domKey="k" actions={page} />)
  fireEvent.click(container.querySelector('.btn--rerender-framing')!)
  expect(page.frameRerender).toHaveBeenCalledWith('k')
  unmount()
  expect(framingStore.get('k')).toMatchObject({ status: null, busy: false })

  const gone = render(<CardFramePanel domKey="gone" actions={page} />)
  gone.unmount()
  expect(framingStore.has('gone'), 'no state is made for a card without one').toBe(false)
})

it('subtitles: only on the clip open in the window, with its note; a choice goes to the page', () => {
  const page = actions()
  editorSession.replaceClips(['k', 'other'])
  const { container } = render(<CardSubtitlePanel domKey="k" actions={page} />)
  expect(container).toBeEmptyDOMElement()
  act(() => { editorSession.open('other') })
  expect(container, 'another clip is open').toBeEmptyDOMElement()
  act(() => { editorSession.open('k') })
  const note = container.querySelector('.clip__subs-note')!
  expect(note).not.toBeVisible()
  act(() => subtitleNoteStore.set('other', 'чужая'))
  act(() => subtitleNoteStore.set('k', 'Речи нет'))
  expect(note).toHaveTextContent('Речи нет')
  fireEvent.click(container.querySelector('[data-sub-style="marker_box"]')!)
  expect(page.subtitleChange).toHaveBeenCalledWith('k', { kind: 'style', value: 'marker_box' })
  act(() => { editorSession.close() })
  expect(container, 'the window closed').toBeEmptyDOMElement()
})
