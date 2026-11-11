// @vitest-environment node
import { expect, it } from 'vitest'
import { frameWidthOf, watchFrameWidth } from './frameWidth'

// Ширина кадра для кегля превью заголовка. На странице —
// test_frame_render_browser.cjs (окно уже — кегль меньше, и обратно).

function el(width: number) {
  const node = { width, getBoundingClientRect: () => ({ width: node.width }) }
  return node as unknown as Element & { width: number }
}

class FakeObserver {
  static last: FakeObserver | null = null
  watched: Element[] = []
  disconnected = false
  readonly callback: () => void
  constructor(callback: () => void) { this.callback = callback; FakeObserver.last = this }
  observe(target: Element) { this.watched.push(target) }
  disconnect() { this.disconnected = true }
}

it('the player width, else the box width; nothing below two pixels', () => {
  expect(frameWidthOf(el(320), el(600))).toBe(320)
  expect(frameWidthOf(el(0), el(600))).toBe(600)
  expect(frameWidthOf(null, el(600))).toBe(600)
  expect(frameWidthOf(el(0), el(1))).toBeNull()
  expect(frameWidthOf(null, null)).toBeNull()
})

it('measures at once, then only when the whole-pixel width changes', () => {
  const box = el(600)
  const player = el(320.2)
  const widths: number[] = []
  const stop = watchFrameWidth(box, player, width => widths.push(width), FakeObserver as unknown as typeof ResizeObserver)
  const observer = FakeObserver.last!
  expect(observer.watched).toEqual([box, player])
  expect(widths).toEqual([320.2])
  player.width = 320.4
  observer.callback()
  expect(widths, 'the same whole pixel — no loop through its own size change').toEqual([320.2])
  player.width = 0
  box.width = 0
  observer.callback()
  expect(widths, 'hidden — the last size stays').toEqual([320.2])
  player.width = 200
  observer.callback()
  expect(widths).toEqual([320.2, 200])
  player.width = 0
  box.width = 610
  observer.callback()
  expect(widths, 'no player width yet — the box').toEqual([320.2, 200, 610])
  stop()
  expect(observer.disconnected).toBe(true)
})

it('without a player it watches the box; without ResizeObserver it measures once', () => {
  const box = el(500)
  const widths: number[] = []
  watchFrameWidth(box, null, width => widths.push(width), FakeObserver as unknown as typeof ResizeObserver)
  expect(FakeObserver.last!.watched).toEqual([box])
  const stop = watchFrameWidth(el(450), null, width => widths.push(width), undefined)
  expect(widths).toEqual([500, 450])
  expect(stop()).toBeUndefined()
})
