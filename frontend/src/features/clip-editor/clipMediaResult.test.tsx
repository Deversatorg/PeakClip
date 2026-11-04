import { render } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import ClipMedia from './ClipMedia'
import { applyClipMediaResult } from './clipMediaResult'
import { clipMediaStore } from './clipMediaStore'
import { colorPreviewStore } from './colorPreviewStore'

afterEach(() => {
  clipMediaStore.delete('clip-1')
  colorPreviewStore.clearAll()
})

it('applies a burned file and color to the same mounted video at its old clock', () => {
  const { container } = render(<article data-clip-key="clip-1"><ClipMedia domKey="clip-1"
    isVertical={false} fileId="v1" bakedGrade="" preload="metadata" src="/old.mp4" /></article>)
  const card = container.querySelector<HTMLElement>('article')!
  const video = card.querySelector<HTMLVideoElement>('video')!
  const load = vi.spyOn(video, 'load').mockImplementation(() => {})
  video.currentTime = 5
  video.dataset.liveBase = 'old'
  const applyColor = vi.fn()

  applyClipMediaResult(card, { url: '/new.mp4', files: { horizontal: 'v2' },
    color_grade: { brightness: 0.3 } }, { wideUrl: '/new.mp4' }, applyColor)

  expect(card.querySelector('video')).toBe(video)
  expect(video).toHaveAttribute('src', '/new.mp4#t=5')
  expect(video).toHaveAttribute('data-file-id', 'v2')
  expect(video).toHaveAttribute('data-baked-grade', '{"brightness":0.3}')
  expect(video.dataset.liveBase).toBeUndefined()
  expect(load).toHaveBeenCalled()
  expect(applyColor).toHaveBeenCalledWith(card)
})
