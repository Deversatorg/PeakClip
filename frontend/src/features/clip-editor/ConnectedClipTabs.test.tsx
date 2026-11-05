import { act, fireEvent, render as renderReact } from '@testing-library/react'
import type { ReactElement } from 'react'
import { afterEach, expect, it, vi } from 'vitest'
import ConnectedClipTabs from './ConnectedClipTabs'
import { colorGradeStore } from './colorGradeStore'
import { EditorSession, EditorSessionContext } from './editorSession'
import { footageSelectionStore } from './footageSelectionStore'
import * as framingStore from './framingStore'
import { musicPicks } from './musicPickStore'
import { subtitleSelectionStore } from './subtitleSelectionStore'
import { titleStyleStore } from './titleStyleStore'

const tabs = [
  { id: 'title', labelKey: 'js_tab_title', label: 'Заголовок' },
  { id: 'subs', labelKey: 'js_tab_subs', label: 'Субтитры' },
  { id: 'color', labelKey: 'js_tab_color', label: 'Цвет' },
  { id: 'frame', labelKey: 'js_tab_frame', label: 'Кадр 9:16' },
  { id: 'music', labelKey: 'js_tab_music', label: 'Музыка' },
  { id: 'footage', labelKey: 'js_tab_footage', label: 'Вставка' },
]

const editorSession = new EditorSession()
const render = (ui: ReactElement) => renderReact(
  <EditorSessionContext.Provider value={editorSession}>{ui}</EditorSessionContext.Provider>)

afterEach(() => {
  editorSession.selectTab(null)
  titleStyleStore.clear()
  colorGradeStore.clear()
  musicPicks.clear()
  footageSelectionStore.clear('tabs-a')
  subtitleSelectionStore.clear('tabs-a')
  framingStore.clear()
})

const value = (root: HTMLElement, id: string) => root.querySelector(`.clip__tab[data-tab="${id}"] .clip__tab-val`)!.textContent
const clear = (root: HTMLElement, id: string) => root.querySelector<HTMLButtonElement>(`.clip__tab-x[data-tab-clear="${id}"]`)!

it('each summary follows its store, and only this card is drawn again', () => {
  const { container } = render(<>
    <div data-card="a"><ConnectedClipTabs domKey="tabs-a" tabs={tabs} /></div>
    <div data-card="b"><ConnectedClipTabs domKey="tabs-b" tabs={tabs} /></div>
  </>)
  const a = container.querySelector<HTMLElement>('[data-card="a"]')!
  const b = container.querySelector<HTMLElement>('[data-card="b"]')!
  expect(['title', 'subs', 'color', 'music', 'footage'].map(id => value(a, id))).toEqual(['', '', '', '', ''])
  expect(value(a, 'frame')).toBe('Автоматически')
  expect(clear(a, 'color').hidden).toBe(true)

  act(() => {
    titleStyleStore.ensure('tabs-a', { position: 'top', size: 1, colour: '#fff' }, null, null)
    subtitleSelectionStore.set('tabs-a', { enabled: true, style: 'marker_box', position: 'middle' } as never)
    colorGradeStore.set('tabs-a', { brightness: 0.2, contrast: 1, saturation: 1, gamma: 1 })
    musicPicks.set('tabs-a', { id: 't', artist: 'A', title: 'B' } as never)
    footageSelectionStore.setPick('tabs-a', { id: 'f', title: 'Лес', position: 'bottom', share: 0.3, focus: 0.5 } as never)
    framingStore.ensure('tabs-a')
    framingStore.setMode('tabs-a', 'blur')
  })
  expect(value(a, 'title')).toBe('Сверху · ×1.00')
  expect(value(a, 'subs')).toMatch(/ · /)
  expect(value(a, 'color')).toBe('Яркость')
  expect(value(a, 'music')).toBe('A — B')
  expect(value(a, 'footage')).toBe('Лес · снизу 30%')
  expect(value(a, 'frame')).toBe('Полный кадр с размытием')
  expect(clear(a, 'color').hidden).toBe(false)
  expect(value(b, 'color'), 'another card keeps its own state').toBe('')

  act(() => { titleStyleStore.setOff('tabs-a', true) })
  expect(value(a, 'title')).toBe('')
  expect(clear(a, 'title').hidden).toBe(true)
})

it('the open tab is the window one; a card without it shows none; clicks report the card', () => {
  const onSelect = vi.fn()
  const onClear = vi.fn()
  const { container } = render(<ConnectedClipTabs domKey="tabs-c" tabs={tabs.slice(0, 3)} onSelect={onSelect} onClear={onClear} />)
  const expanded = () => [...container.querySelectorAll('.clip__tab[aria-expanded="true"]')].map(tab => (tab as HTMLElement).dataset.tab)
  expect(expanded()).toEqual([])
  act(() => { editorSession.selectTab('color') })
  expect(expanded()).toEqual(['color'])
  act(() => { editorSession.selectTab('frame') })
  expect(expanded(), 'frame is not on this card').toEqual([])

  fireEvent.click(container.querySelector('.clip__tab[data-tab="subs"]')!)
  expect(onSelect).toHaveBeenCalledWith('tabs-c', 'subs')
  act(() => { colorGradeStore.set('tabs-c', { brightness: 0.3, contrast: 1, saturation: 1, gamma: 1 }) })
  const x = clear(container, 'color')
  fireEvent.click(x)
  expect(onClear).toHaveBeenCalledWith('tabs-c', 'color', x)
})
