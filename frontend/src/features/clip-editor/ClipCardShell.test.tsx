import { render, screen } from '@testing-library/react'
import { act } from 'react'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import ClipCardShell from './ClipCardShell'
import { editorSession } from './editorSession'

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

describe('ClipCardShell', () => {
  // Открытая вкладка — одна на окно, её держит editorSession.
  beforeEach(() => { editorSession.selectTab('title') })
  afterEach(() => { editorSession.selectTab(null) })

  it('renders the restore control in the footer, hidden unless the clip is restorable', () => {
    const view = render(<article><ClipCardShell {...common} restore={{ visible: false, label: 'Вернуть исходное видео' }} /></article>)
    const button = view.container.querySelector('.clip__foot .clip__restore')
    expect(button).toHaveTextContent('Вернуть исходное видео')
    expect(button).toHaveClass('hidden')
    expect(button).toHaveAttribute('data-clip-id', 'clip-a')
    view.unmount()
    const shown = render(<article><ClipCardShell {...common} restore={{ visible: true, label: 'Вернуть' }} /></article>)
    expect(shown.container.querySelector('.clip__restore')).not.toHaveClass('hidden')
    shown.unmount()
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
