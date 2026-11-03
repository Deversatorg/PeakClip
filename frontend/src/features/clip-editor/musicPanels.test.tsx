import { act, fireEvent, render } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import type { MusicPort } from './clipCardModel'
import type { MusicCatalogController, MusicCatalogState } from './musicCatalogController'
import { musicLaneStore } from './musicLaneStore'
import { musicPanelStore } from './musicPanelStore'
import { CardMusicPanel } from './musicPanels'
import { musicPicks } from './musicPickStore'

// Вкладка «Музыка», которую рисует сама карточка (порция 5.6.5в). Плеер,
// память выбора и ленту ведёт страница (port); на странице —
// test_music_panel_browser.cjs и сценарии музыки редактора.

const MUSIC = { duration: 30, peak: 10, peakClock: '0:10', hint: 'Подсказка', peakLabel: 'пик' }
const TRACKS = Array.from({ length: 12 }, (_, i) => ({ id: `t${i + 1}`, artist: 'Mira', title: `Track ${i + 1}`,
  position: i + 1, preview: `/a${i + 1}.mp3` }))
const PICK = { id: 't1', artist: 'Mira', title: 'Track 1', volume: 0.6, clipVolume: 1, burn: true,
  tiktok: 'https://www.tiktok.com/music/x', source: 'preview', duration: 30, start: 5, length: 20, offset: 2 }

afterEach(() => {
  musicPicks.clear(); musicLaneStore.clear()
  musicPanelStore.setPlaying(null, null, null); musicPanelStore.setBurn(null)
})

function fakeCatalog(): MusicCatalogController {
  const state: MusicCatalogState = { query: '', tracks: TRACKS, loadedQuery: '', filled: true, loading: false,
    error: null, heading: 'Сейчас популярно', source: null, showAll: false }
  const known = new Set<string>()
  return {
    ensure: vi.fn((key: string) => { known.add(key); return state }),
    getSnapshot: (key: string) => (known.has(key) ? state : undefined),
    subscribe: () => () => {},
  } as unknown as MusicCatalogController
}

function port(): MusicPort & Record<string, ReturnType<typeof vi.fn>> {
  return {
    catalog: fakeCatalog(), release: vi.fn(), query: vi.fn(), more: vi.fn(), pick: vi.fn(), listen: vi.fn(),
    volume: vi.fn(), fragment: vi.fn(), solo: vi.fn(), tryOn: vi.fn(), copy: vi.fn(async () => true), burn: vi.fn(),
  } as unknown as MusicPort & Record<string, ReturnType<typeof vi.fn>>
}

it('the catalog: tracks, listening and picking, search and more go to the page with the card key', () => {
  const page = port()
  const { container } = render(<CardMusicPanel domKey="k" music={MUSIC} port={page} />)
  expect(page.catalog.ensure).toHaveBeenCalledWith('k')
  expect(container.querySelectorAll('.clip__track')).toHaveLength(10)
  expect(container.querySelector('.clip__music-pick')).toHaveProperty('hidden', true)
  act(() => musicPanelStore.setPlaying('listen', 'other', 't3'))
  expect(container.querySelector('.clip__track[data-track-id="t3"]'), 'one player for the whole window')
    .toHaveClass('is-playing')
  act(() => musicPanelStore.setPlaying('try', 'k', 't1'))
  expect(container.querySelector('.clip__track.is-playing')).toBeNull()
  fireEvent.click(container.querySelector('.clip__track[data-track-id="t2"] .clip__track-play')!)
  expect(page.listen).toHaveBeenCalledWith('k', 't2')
  fireEvent.click(container.querySelector('.clip__track[data-track-id="t2"] .clip__track-pick')!)
  expect(page.pick).toHaveBeenCalledWith('k', 't2')
  fireEvent.change(container.querySelector('.clip__music-q')!, { target: { value: 'ab' } })
  expect(page.query).toHaveBeenCalledWith('k', 'ab')
  fireEvent.click(container.querySelector('.clip__music-all')!)
  expect(page.more).toHaveBeenCalledWith('k')
})

it('a picked track: shown, its volumes, try on this card only, burn only when the server allows', async () => {
  const page = port()
  musicPicks.set('k', { ...PICK })
  const { container } = render(<CardMusicPanel domKey="k" music={MUSIC} port={page} />)
  expect(container.querySelector('.clip__music-pick')).toHaveProperty('hidden', false)
  expect(container.querySelector('.clip__music-pick-name')).toHaveTextContent('Mira — Track 1')
  expect(container.querySelector('.clip__track[data-track-id="t1"] .clip__track-pick'))
    .toHaveAttribute('aria-pressed', 'true')
  fireEvent.change(container.querySelector('[data-music="volume"]')!, { target: { value: '0.4' } })
  expect(page.volume).toHaveBeenCalledWith('k', 'volume', 0.4)
  const tryOn = container.querySelector('.clip__music-try')!
  act(() => musicPanelStore.setPlaying('try', 'other', 't1'))
  expect(tryOn).toHaveAttribute('aria-pressed', 'false')
  act(() => musicPanelStore.setPlaying('try', 'k', 't1'))
  expect(tryOn).toHaveAttribute('aria-pressed', 'true')
  fireEvent.click(tryOn)
  expect(page.tryOn).toHaveBeenCalledWith('k')
  expect(container.querySelector('.clip__music-burn')).toBeNull()
  act(() => musicPanelStore.setBurn(false))
  expect(container.querySelector('.clip__music-burn')).toBeNull()
  act(() => musicPanelStore.setBurn(true))
  fireEvent.click(container.querySelector('[data-music-burn]')!)
  expect(page.burn).toHaveBeenCalledWith('k', false)
  await act(async () => { fireEvent.click(container.querySelector('.clip__music-copy')!) })
  expect(page.copy).toHaveBeenCalledWith('k')
  act(() => { musicPicks.delete('k') })
  expect(container.querySelector('.clip__music-pick')).toHaveProperty('hidden', true)
})

it('the lane: the clip length and peak from the card, solo and fragment edits go to the page', () => {
  const page = port()
  musicPicks.set('k', { ...PICK })
  musicLaneStore.set('k', { track: 't1', state: 'ready', text: '',
    shape: { kind: 'preview', id: 't1', duration: 30, peaks: [0.2, 0.8, 0.4], title: '', source: '' } })
  const { container } = render(<CardMusicPanel domKey="k" music={{ ...MUSIC, duration: 20 }} port={page} />)
  expect(container.querySelector('.clip__music')).toHaveAttribute('data-duration', '20')
  expect(container.querySelector('.clip__music')).toHaveAttribute('data-peak', '10')
  // Пик на 10-й секунде 20-секундного клипа — посередине дорожки (поля по 10%).
  expect((container.querySelector('.clip__music-peakmark') as HTMLElement).style.left).toBe('50%')
  expect(container.querySelector('.clip__music-drop')).toHaveProperty('hidden', false)
  fireEvent.click(container.querySelector('.clip__music-solo')!)
  expect(page.solo).toHaveBeenCalledWith('k')
  fireEvent.click(container.querySelectorAll('.clip__music-step')[1]!)
  expect(page.fragment).toHaveBeenCalledWith('k', expect.objectContaining({ id: 't1' }), true)

  const flat = render(<CardMusicPanel domKey="j" music={{ ...MUSIC, peak: null }} port={page} />)
  expect(flat.container.querySelector('.clip__music')).toHaveAttribute('data-peak', '')
  expect(flat.container.querySelector('.clip__music-drop'), 'no peak — nothing to drop under').toHaveProperty('hidden', true)
  expect(flat.container.querySelector('.clip__music-peak')).toBeNull()
})

it('a removed card releases its catalog; without the page only the static panel', () => {
  const page = port()
  const { unmount } = render(<CardMusicPanel domKey="k" music={MUSIC} port={page} />)
  expect(page.release).not.toHaveBeenCalled()
  unmount()
  expect(page.release).toHaveBeenCalledWith('k')
  const bare = render(<CardMusicPanel domKey="k" music={MUSIC} />)
  expect(bare.container.querySelector('.clip__music-pick')).toHaveProperty('hidden', true)
  expect(bare.container.querySelector('.clip__music-catalog-mount')).toBeEmptyDOMElement()
  expect(bare.container.querySelector('.clip__panel-hint')).toHaveTextContent('Подсказка')
})
