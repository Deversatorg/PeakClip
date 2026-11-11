import { fireEvent, render as renderReact, screen } from '@testing-library/react'
import { act, type ReactElement } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import ClipCardShell from './ClipCardShell'
import { EditorSession, EditorSessionContext } from './editorSession'
import { restoreStore } from './restoreStore'
import { colorGradeStore } from './colorGradeStore'
import * as framingStore from './framingStore'
import { titleStyleStore } from './titleStyleStore'
import { footageSelectionStore } from './footageSelectionStore'

const common = {
  domKey: 'clip-a', mainUrl: '/media/a.mp4', mainFmt: '16:9', onTabSelect: () => {}, onTabClear: () => {},
  hasExtras: false, rating: null, vote: false, missingPanelText: 'Unavailable',
  music: { duration: 12, peak: 4.5, peakClock: '00:04', hint: 'Music hint', peakLabel: 'Peak label' },
  footage: { vertical: false, hint: 'Footage hint', noVertical: 'No vertical version' },
  tabs: [
    { id: 'title', labelKey: 'js_tab_title', label: 'Title', content: <div className="clip__title-mount" /> },
    { id: 'subs', labelKey: 'js_tab_subs', label: 'Subs', content: null },
    { id: 'music', labelKey: 'js_tab_music', label: 'Music', content: <span>ignored legacy panel</span> },
    { id: 'footage', labelKey: 'js_tab_footage', label: 'Footage', content: null },
  ],
}

const editorSession = new EditorSession()
const render = (ui: ReactElement) => renderReact(
  <EditorSessionContext.Provider value={editorSession}>{ui}</EditorSessionContext.Provider>)

describe('ClipCardShell', () => {
  // Открытая вкладка — одна на окно, её держит editorSession.
  beforeEach(() => { editorSession.selectTab('title') })
  afterEach(() => { editorSession.selectTab(null) })

  it('renders the restore control in the footer; whether it shows is the restore store', () => {
    restoreStore.reset('clip-a', false)
    const view = render(<article><ClipCardShell {...common} restore={{ visible: false, label: 'Вернуть исходное видео' }} /></article>)
    const button = view.container.querySelector('.clip__foot .clip__restore')
    expect(button).toHaveTextContent('Вернуть исходное видео')
    expect(button).toHaveClass('hidden')
    expect(button).toHaveAttribute('data-clip-id', 'clip-a')
    act(() => { restoreStore.setVisible('clip-a', true) })
    expect(button).not.toHaveClass('hidden')
    view.unmount()
    restoreStore.clear()
    expect(render(<article><ClipCardShell {...common} /></article>).container.querySelector('.clip__restore')).toBeNull()
  })

  it('renders children for mounting into an existing article and preserves tab hosts and visibility', () => {
    const { container } = render(<article><ClipCardShell {...common} /></article>)
    const article = container.querySelector('article')
    expect(article?.firstElementChild).toHaveClass('clip__body')
    expect(article?.children).toHaveLength(1)
    expect(article?.querySelector('.clip__media-mount')).toBeInTheDocument()
    expect(article?.querySelector('.clip__head-mount')).toBeInTheDocument()
    expect(article?.querySelector('.clip__tabs-mount')).toBeInTheDocument()
    expect(article?.querySelector('#clippanel-clip-a-title')).not.toHaveAttribute('hidden')
    expect(article?.querySelector('#clippanel-clip-a-subs')).toHaveAttribute('hidden')
    expect(article?.querySelector('.clip__panel[data-tab="title"]')).toHaveAttribute('aria-labelledby', 'cliptab-clip-a-title')
    expect(article?.querySelector('#cliptab-clip-a-title')).toHaveAttribute('aria-expanded', 'true')
    act(() => { editorSession.selectTab('subs') })
    expect(article?.querySelector('#clippanel-clip-a-title')).toHaveAttribute('hidden')
    expect(article?.querySelector('#clippanel-clip-a-subs')).not.toHaveAttribute('hidden')
    act(() => { editorSession.selectTab('frame') })
    expect(article?.querySelectorAll('.clip__panel:not([hidden])'), 'a tab this card lacks shows no panel').toHaveLength(0)
    expect(article?.querySelectorAll('.clip__tab[aria-expanded="true"]')).toHaveLength(0)
    expect(article?.querySelector('.clip__title-mount')).toBeInTheDocument()
    expect(screen.getByText('Unavailable')).toBeInTheDocument()
    expect(screen.getByText('No vertical version')).toBeInTheDocument()
    expect(article?.querySelector('.clip__music')).toHaveAttribute('data-duration', '12')
    expect(article?.querySelector('.clip__music')).toHaveAttribute('data-peak', '4.5')
    expect(screen.getByText('Peak label')).toBeInTheDocument()
    expect(screen.queryByText('ignored legacy panel')).not.toBeInTheDocument()
    expect(article?.querySelector('.clip__export-mount')).toHaveAttribute('data-href', '/media/a.mp4')
    expect(article?.querySelector('.clip__export-mount')).toHaveAttribute('data-fmt', '16:9')
  })

  it('panel hosts follow the clip: subtitles only with words, a warning without them, the clip length for the title', () => {
    const words = render(<article><ClipCardShell {...common} words panels={{ titleSeconds: 42, subsWarning: '' }} /></article>)
    expect(words.container.querySelector('.clip__subs-mount')).toBeInTheDocument()
    expect(words.container.querySelector('.clip__title-mount')).toHaveAttribute('data-clip-seconds', '42')
    words.unmount()
    const warned = render(<article><ClipCardShell {...common} panels={{ titleSeconds: '', subsWarning: 'нет речи' }} /></article>)
    expect(warned.container.querySelector('.clip__subs-mount')).toBeNull()
    expect(warned.container.querySelector('.clip__panel[data-tab="subs"] .is-warn')).toHaveTextContent('⚠ нет речи')
  })

  it('title, colour and frame panels of this card send their edits with its key', () => {
    const tabs = [{ id: 'title', labelKey: 'js_tab_title', label: 'Title' },
      { id: 'color', labelKey: 'js_tab_color', label: 'Colour' }, { id: 'frame', labelKey: 'js_tab_frame', label: 'Frame' }]
    titleStyleStore.ensure('clip-a', { colour: '#ffffff', size: 1, outline: 4, shadow: 2, plate: false,
      plate_colour: '#000000', plate_alpha: 0.5, plate_radius: 16, duration: 2.5, mode: 'intro', position: 'center' }, null)
    colorGradeStore.set('clip-a', { brightness: 0, contrast: 1, saturation: 1, gamma: 1 })
    framingStore.ensure('clip-a')
    const panelActions = { titleChange: vi.fn(), titleReturn: vi.fn(), titleReset: vi.fn(), titlePreset: vi.fn(),
      colorChange: vi.fn(), colorReset: vi.fn(), frameRerender: vi.fn(), subtitleChange: vi.fn() }
    try {
      const { container } = render(<article><ClipCardShell {...common} tabs={tabs} panelActions={panelActions}
        panels={{ titleSeconds: 3, subsWarning: '' }} /></article>)
      const duration = container.querySelector<HTMLInputElement>('.clip__title-mount [data-knob="duration"]')!
      expect(duration.max, 'the clip length bounds the title duration').toBe('3')
      fireEvent.change(duration, { target: { value: '2' } })
      expect(panelActions.titleChange).toHaveBeenCalledWith('clip-a', { kind: 'knob', name: 'duration', value: 2 })
      fireEvent.change(container.querySelector('.clip__color-mount [data-grade="brightness"]')!, { target: { value: '0.1' } })
      expect(panelActions.colorChange).toHaveBeenCalledWith('clip-a', 'brightness', 0.1)
      fireEvent.click(container.querySelector('.clip__framing-mount .btn--rerender-framing')!)
      expect(panelActions.frameRerender).toHaveBeenCalledWith('clip-a')
    } finally {
      titleStyleStore.clear(); colorGradeStore.clear(); framingStore.clear()
    }
    // Субтитры — у клипа со словами, открытого в окне.
    editorSession.replaceClips(['clip-a'])
    editorSession.open('clip-a')
    try {
      const { container } = render(<article><ClipCardShell {...common} words panelActions={panelActions} /></article>)
      fireEvent.click(container.querySelector('.clip__subs-mount .clip__subs-on')!)
      expect(panelActions.subtitleChange).toHaveBeenCalledWith('clip-a', { kind: 'toggle' })
    } finally {
      editorSession.replaceClips([])
    }
  })

  it('the music tab gets the page port: picking a track goes out with the card key', () => {
    const state = { query: '', tracks: [{ id: 't1', artist: 'Mira', title: 'One', position: 1 }], loadedQuery: '',
      filled: true, loading: false, error: null, heading: '', source: null, showAll: false }
    const pick = vi.fn()
    const musicPort = { catalog: { ensure: () => state, getSnapshot: () => state, subscribe: () => () => {} },
      release: vi.fn(), query: vi.fn(), more: vi.fn(), pick, listen: vi.fn(), volume: vi.fn(), fragment: vi.fn(),
      solo: vi.fn(), tryOn: vi.fn(), copy: vi.fn(), burn: vi.fn() } as never
    const { container } = render(<article><ClipCardShell {...common} musicPort={musicPort} /></article>)
    fireEvent.click(container.querySelector('.clip__panel[data-tab="music"] .clip__track-pick')!)
    expect(pick).toHaveBeenCalledWith('clip-a', 't1')
  })

  it('the footage tab gets the page port: removing the pick goes out with the card key', () => {
    footageSelectionStore.setPick('clip-a', { id: 'f1', title: 'Loop', position: 'top', share: 0.5, focus: 0.5,
      start: 0, volume: 0, scale: 1 })
    const clear = vi.fn()
    const state = { category: 'all', items: [], loading: false, error: false, data: null, uploadOpen: false, uploadStatus: null }
    const footagePort = { catalog: { ensure: () => state, getSnapshot: () => state, subscribe: () => () => {} },
      release: vi.fn(), added: vi.fn(), pick: vi.fn(), remove: vi.fn(), position: vi.fn(), value: vi.fn(), clear } as never
    try {
      const { container } = render(<article><ClipCardShell {...common} footage={{ ...common.footage, vertical: true }}
        footagePort={footagePort} /></article>)
      fireEvent.click(container.querySelector('.clip__panel[data-tab="footage"] .clip__foot-remove')!)
      expect(clear).toHaveBeenCalledWith('clip-a')
    } finally {
      footageSelectionStore.clearAll()
    }
  })

  it('adds rating and vote sections only when supplied, with optional vertical footage hosts', () => {
    const rating = {
      candidate: 'candidate-2', version: 'version-3', question: 'Rate it', hint: 'Rating hint',
      optional: 'Optional', grades: [{ value: 0, label: 'Poor' }, { value: 3, label: 'Great' }],
    }
    const { container } = render(<article><ClipCardShell {...common} hasExtras rating={rating} vote
      footage={{ ...common.footage, vertical: true }} /></article>)
    expect(container.querySelector('.clip__extra')).toBeInTheDocument()
    expect(container.querySelector('.clip__rating')).toHaveAttribute('data-candidate', 'candidate-2')
    expect(container.querySelector('[role="radiogroup"]')).toHaveAttribute('aria-label', 'Rate it')
    expect(container.querySelectorAll('.clip__grade')).toHaveLength(2)
    expect(container.querySelector('.clip__vote-mount')).toBeInTheDocument()
    expect(container.querySelector('.clip__foot-pick-mount')).toBeInTheDocument()
    expect(container.querySelector('.clip__foot-catalog-mount')).toBeInTheDocument()
    expect(container.querySelector('.clip__footpanel')).toHaveAttribute('data-vertical', '1')
  })
})
