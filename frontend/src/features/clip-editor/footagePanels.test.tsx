import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import type { FootagePort } from './clipCardModel'
import { FootageCatalogController } from './footageCatalogController'
import { footageLayoutKey } from './footageLayout'
import { CardFootagePanel } from './footagePanels'
import { footageSelectionStore } from './footageSelectionStore'
import type { FootagePick } from '../../shared/media/footage'

// Вкладка «Вставка», которую рисует сама карточка (порция 5.6.5г). Подготовку
// ролика, память выбора и кадр поверх плеера ведёт страница (port); на
// странице — test_footage_panel_browser.cjs и сценарии вставки.

const FOOTAGE = { vertical: true, hint: 'Подсказка', noVertical: 'Нет вертикали' }
const ITEMS = [
  { id: 'preset-1', title: 'Rain Loop', category: 'games', kind: 'preset', media_type: 'video', duration: 18, ready: true },
  { id: 'own-1', title: 'My Loop', category: 'own', kind: 'own', media_type: 'video', duration: 10, ready: true },
]
const PICK = { id: 'preset-1', title: 'Rain Loop', kind: 'preset', media_type: 'video', duration: 18, ready: true,
  position: 'top', share: 0.5, focus: 0.5, start: 0, volume: 0, scale: 1 } as FootagePick

afterEach(() => { footageSelectionStore.clearAll(); vi.unstubAllGlobals() })

function port(): FootagePort & Record<string, ReturnType<typeof vi.fn>> {
  const catalog = new FootageCatalogController({ fetchCatalog: async () => ({ items: ITEMS, upload_mb: 500, links: true }) })
  vi.spyOn(catalog, 'ensure')
  return { catalog, release: vi.fn(), added: vi.fn(), pick: vi.fn(), remove: vi.fn(), position: vi.fn(),
    value: vi.fn(), clear: vi.fn() } as unknown as FootagePort & Record<string, ReturnType<typeof vi.fn>>
}

it('the library: tiles, picking and deleting go to the page with the card key', async () => {
  const page = port()
  const { container } = render(<CardFootagePanel domKey="k" footage={FOOTAGE} port={page} />)
  expect(page.catalog.ensure).toHaveBeenCalledWith('k')
  await act(async () => { await page.catalog.load('k') })
  fireEvent.click(container.querySelector('.clip__foot-tilebtn[data-foot-id="preset-1"]')!)
  expect(page.pick).toHaveBeenCalledWith('k', 'preset-1')
  act(() => { page.catalog.setCategory('k', 'own') })
  const del = container.querySelector('.clip__foot-del[data-foot-id="own-1"]')!
  fireEvent.click(del)
  fireEvent.click(del)
  expect(page.remove).toHaveBeenCalledWith('k', 'own-1')
})

it('an own clip added by a link goes to the page with the card key', async () => {
  const page = port()
  vi.stubGlobal('fetch', vi.fn(async () => ({ ok: true, json: async () => ({ id: 'linked' }) })))
  render(<CardFootagePanel domKey="k" footage={FOOTAGE} port={page} />)
  await act(async () => { await page.catalog.load('k') })
  act(() => { page.catalog.setCategory('k', 'own'); page.catalog.setUploadOpen('k', true) })
  fireEvent.change(screen.getByLabelText('Ссылка на YouTube'), { target: { value: 'https://youtu.be/x' } })
  fireEvent.click(screen.getByRole('button', { name: 'Добавить по ссылке' }))
  await waitFor(() => expect(page.added).toHaveBeenCalledWith('k', { id: 'linked' }))
})

it('the pick: shown with its layout; position, values and removal go to the page', () => {
  const page = port()
  const { container } = render(<CardFootagePanel domKey="k" footage={FOOTAGE} port={page} />)
  act(() => { footageSelectionStore.setPick('k', { ...PICK }) })
  expect(container.querySelector('.clip__foot-pick-name')).toHaveTextContent('Rain Loop')
  fireEvent.click(container.querySelector('.clip__foot-posbtn[data-position="bottom"]')!)
  expect(page.position).toHaveBeenCalledWith('k', 'bottom')
  fireEvent.change(container.querySelector('[data-foot="share"]')!, { target: { value: '0.4' } })
  expect(page.value).toHaveBeenCalledWith('k', 'share', 0.4)
  fireEvent.click(container.querySelector('.clip__foot-remove')!)
  expect(page.clear).toHaveBeenCalledWith('k')
})

it('the note: the same layout is in the file; removed but still in the file; otherwise silent', () => {
  const page = port()
  const { container } = render(<CardFootagePanel domKey="k" footage={FOOTAGE} port={page} />)
  const note = container.querySelector('.clip__foot-state')!
  expect(note).toHaveTextContent(/^$/)
  act(() => { footageSelectionStore.setPick('k', { ...PICK }) })
  act(() => { footageSelectionStore.setBurned('k', footageLayoutKey(PICK)) })
  expect(note).toHaveTextContent('Эта вставка уже вшита в файл.')
  act(() => { footageSelectionStore.updatePick('k', { share: 0.4 }) })
  expect(note, 'another layout is not in the file yet').toHaveTextContent(/^$/)
  act(() => { footageSelectionStore.setPick('k', null) })
  expect(note).toHaveTextContent('Вставка убрана, но в файле она ещё есть.')
  act(() => { footageSelectionStore.setBurned('k', null) })
  expect(note).toHaveTextContent(/^$/)
})

it('a removed card releases its library and clears its status; no vertical — the reason', () => {
  const page = port()
  const { unmount } = render(<CardFootagePanel domKey="k" footage={FOOTAGE} port={page} />)
  act(() => { footageSelectionStore.setStatus('k', { text: 'Готовлю ролик', kind: 'busy' }) })
  unmount()
  expect(page.release).toHaveBeenCalledWith('k')
  expect(footageSelectionStore.getSnapshot('k').status).toBeNull()
  const flat = render(<CardFootagePanel domKey="j" footage={{ ...FOOTAGE, vertical: false }} port={page} />)
  expect(flat.container.querySelector('.clip__footpanel')).toHaveAttribute('data-vertical', '0')
  expect(flat.container.querySelector('.clip__panel-empty')).toHaveTextContent('Нет вертикали')
  expect(flat.container.querySelector('.clip__foot-catalog-mount')).toBeNull()
  const bare = render(<CardFootagePanel domKey="m" footage={FOOTAGE} />)
  expect(bare.container.querySelector('.clip__foot-catalog-mount')).toBeEmptyDOMElement()
  expect(bare.container.querySelector('.clip__foot-state')).toHaveTextContent(/^$/)
})
