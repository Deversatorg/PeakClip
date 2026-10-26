import { afterEach, describe, expect, it, vi } from 'vitest'
import { SubtitlePreviewController, type SubtitlePreviewOverlay } from './subtitlePreview'
import type { SubtitleState } from './subtitleModel'

function fixture() {
  const card = document.createElement('article')
  card.dataset.clipKey = 'clip-a'
  card.dataset.words = '1'
  card.className = 'clip clip--v'
  card.innerHTML = '<video class="clip__player"></video><input class="clip__title-input" data-clip-id="clip-a" data-url="%2Ffiles%2Fclip-a.mp4"><div class="clip__preview-box"></div>'
  document.body.append(card)
  const player = card.querySelector<HTMLVideoElement>('.clip__player')!
  let active: HTMLElement | null = card
  let state: SubtitleState = { enabled: true, style: 'marker_box', position: 'middle' }
  let clean = true
  let unbaked = true
  let on = false
  const notes: string[] = []
  const overlay: SubtitlePreviewOverlay = {
    show: vi.fn(async () => { on = true; return 'shown' as const }),
    hide: vi.fn(() => { on = false }),
    isOn: vi.fn(() => on),
  }
  const swapBase = vi.fn()
  const applyColor = vi.fn()
  const controller = new SubtitlePreviewController({
    overlay,
    isCurrent: candidate => candidate === active,
    selection: () => state,
    hasBaseline: () => true,
    isCleanFile: () => clean,
    hasUnbaked: () => unbaked,
    clipUrl: () => '%2Ffiles%2Fclip-a.mp4',
    swapBase,
    applyColor,
    setNote: (_card, note) => notes.push(note),
    translate: (_key, fallback) => fallback,
  })
  return { card, player, overlay, swapBase, applyColor, notes, controller,
    setActive: (next: HTMLElement | null) => { active = next },
    setState: (next: SubtitleState) => { state = next },
    setClean: (next: boolean) => { clean = next },
    setUnbaked: (next: boolean) => { unbaked = next } }
}

afterEach(() => { document.body.innerHTML = '' })

describe('SubtitlePreviewController', () => {
  it('shows one canvas over a clean live source and reuses its track', async () => {
    const f = fixture()
    f.card.querySelector<HTMLInputElement>('.clip__title-input')!.dataset.url = '/files/stale.mp4'
    await f.controller.update(f.card)
    expect(f.card).toHaveClass('is-live')
    expect(f.overlay.show).toHaveBeenCalledWith(f.player, {
      clip: '%2Ffiles%2Fclip-a.mp4', style: 'marker_box', position: 'middle', target: 'vertical',
    })
    await f.controller.update(f.card)
    expect(f.overlay.show).toHaveBeenCalledTimes(1)
    expect(f.applyColor).toHaveBeenCalledTimes(2)
  })

  it('hides the canvas on a baked version and restores the file base', async () => {
    const f = fixture()
    f.setClean(false)
    f.setUnbaked(false)
    f.player.dataset.liveBase = '1'
    await f.controller.update(f.card)
    expect(f.card).toHaveClass('is-baked')
    expect(f.card).not.toHaveClass('is-live')
    expect(f.swapBase).toHaveBeenCalledWith(f.player, false)
    expect(f.overlay.hide).toHaveBeenCalledOnce()
    expect(f.notes.at(-1)).toBe('')
  })

  it('does not draw over a baked file when the clean master is unavailable or footage is shown', async () => {
    const f = fixture()
    f.setClean(false)
    await f.controller.update(f.card)
    expect(f.overlay.show).not.toHaveBeenCalled()
    expect(f.notes.at(-1)).toContain('Не открылся исходник')

    f.card.querySelector('.clip__preview-box')!.classList.add('has-footage')
    await f.controller.update(f.card)
    expect(f.overlay.show).not.toHaveBeenCalled()
    expect(f.notes.at(-1)).toContain('Со вставкой')

    f.setState({ enabled: false, style: 'marker_box', position: 'middle' })
    await f.controller.update(f.card)
    expect(f.notes.at(-1)).toBe('')
  })

  it('ignores a late overlay result after the editor closes', async () => {
    const f = fixture()
    let finish!: (value: 'failed') => void
    const pending = new Promise<'failed'>(resolve => { finish = resolve })
    f.overlay.show = vi.fn(() => pending)
    const update = f.controller.update(f.card)
    f.setActive(null)
    f.controller.close()
    finish('failed')
    await update
    expect(f.notes).not.toContain(expect.stringContaining('Предпросмотр субтитров не загрузился'))
    expect(f.player.dataset.subsSig).toBeUndefined()
    expect(f.overlay.hide).toHaveBeenCalledOnce()
  })
})
