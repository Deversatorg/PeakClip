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
    }, null)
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

  it('does not draw over a baked file when the clean master is unavailable', async () => {
    const f = fixture()
    f.setClean(false)
    await f.controller.update(f.card)
    expect(f.overlay.show).not.toHaveBeenCalled()
    expect(f.notes.at(-1)).toContain('Не открылся исходник')
  })

  it('P 086a6c8: footage draws even the burned style on its own layer over the composite', async () => {
    const f = fixture()
    const box = f.card.querySelector('.clip__preview-box')!
    box.classList.add('has-footage')
    box.innerHTML = '<div class="clip__title-overlay"></div>'
    f.setClean(false)
    f.setUnbaked(false)
    f.overlay.show = vi.fn(async (_video, _params, createCanvas) => { createCanvas?.(); return 'shown' as const })
    await f.controller.update(f.card)
    expect(f.overlay.show).toHaveBeenCalledOnce()
    const canvas = box.firstElementChild
    expect(canvas).toHaveClass('clip__subtitle-composite')
    expect(canvas).toHaveAttribute('aria-hidden', 'true')
    expect(canvas?.nextElementSibling).toHaveClass('clip__title-overlay')
    expect(f.notes.at(-1)).toBe('')

    f.setState({ enabled: false, style: 'marker_box', position: 'middle' })
    await f.controller.update(f.card)
    expect(f.overlay.show).toHaveBeenCalledOnce()
    expect(f.notes.at(-1)).toBe('')
  })

  it.each([
    ['shown', 'Статичный предпросмотр'],
    ['failed', 'не загрузился'],
  ] as const)('P 9d3f9e4: a failed renderer falls back to a server frame (%s)', async (frame, note) => {
    const f = fixture()
    f.overlay.show = vi.fn(async () => 'failed' as const)
    const fallback = vi.fn(async (_v: HTMLVideoElement, _p: Record<string, string>, _b: HTMLElement,
      onError: (failed: boolean) => void) => { onError(frame === 'failed'); return frame })
    f.overlay.fallback = fallback
    await f.controller.update(f.card)
    expect(fallback).toHaveBeenCalledWith(f.player, expect.objectContaining({ style: 'marker_box' }),
      f.card.querySelector('.clip__preview-box'), expect.any(Function))
    expect(f.notes.at(-1)).toContain(note)
  })

  // Какой исход превью — такие и слова подписи. Браузерный сценарий панели
  // сверяет только, есть ли подпись: слова зависят от того, загрузился ли
  // в браузере движок субтитров (test_subtitle_panel_browser.cjs).
  it.each([
    ['empty', 'В этом клипе не нашлось речи для субтитров.'],
    ['failed', 'не загрузился'],
    ['shown', ''],
  ] as const)('the preview outcome %s gives its own note', async (outcome, note) => {
    const f = fixture()
    f.overlay.show = vi.fn(async () => outcome)
    await f.controller.update(f.card)
    if (note) expect(f.notes.at(-1)).toContain(note)
    else expect(f.notes.at(-1)).toBe('')
    expect(f.notes.at(-1) === 'В этом клипе не нашлось речи для субтитров.').toBe(outcome === 'empty')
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
