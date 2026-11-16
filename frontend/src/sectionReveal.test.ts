import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { startSectionReveal } from './sectionReveal'

/* Блок .reveal прозрачен, пока не получит класс in (index.css, раздел MOTION).
   Класс ставит sectionReveal — с первого экрана приложения, без редактора. */

let frames: Array<() => void> = []
let stop: (() => void) | null = null
const runFrames = () => { const due = frames; frames = []; due.forEach(run => run()) }
// MutationObserver отвечает микрозадачей: ждём её и отдаём кадр.
const settle = async () => { await Promise.resolve(); await Promise.resolve(); runFrames() }

function block(top: number): HTMLElement {
  const el = document.createElement('section')
  el.className = 'reveal'
  el.getBoundingClientRect = () => ({ top } as DOMRect)
  return el
}

beforeEach(() => {
  frames = []
  vi.stubGlobal('requestAnimationFrame', (run: () => void) => { frames.push(run); return frames.length })
  vi.stubGlobal('matchMedia', () => ({ matches: false }))
  Object.defineProperty(window, 'innerHeight', { value: 1000, configurable: true })
})

afterEach(() => {
  stop?.()
  stop = null
  document.body.innerHTML = ''
})

describe('sectionReveal', () => {
  it('блок на экране проявляется сразу, блок ниже экрана ждёт прокрутки', () => {
    const seen = block(100)
    const below = block(2400)
    document.body.append(seen, below)
    stop = startSectionReveal()
    runFrames()
    expect(seen.classList.contains('in')).toBe(true)
    expect(below.classList.contains('in')).toBe(false)

    below.getBoundingClientRect = () => ({ top: 900 } as DOMRect)
    window.dispatchEvent(new Event('scroll'))
    runFrames()
    expect(below.classList.contains('in')).toBe(true)
  })

  it('граница — 92 % высоты окна, как у прежнего кода страницы', () => {
    const edge = block(920)
    const inside = block(919)
    document.body.append(edge, inside)
    stop = startSectionReveal()
    runFrames()
    expect(edge.classList.contains('in')).toBe(false)
    expect(inside.classList.contains('in')).toBe(true)
  })

  it('блок, появившийся позже (ленивая форма, другая страница), тоже проявляется', async () => {
    stop = startSectionReveal()
    runFrames()
    const late = block(300)
    const wrap = document.createElement('div')
    wrap.append(late)
    document.body.append(wrap)
    await settle()
    expect(late.classList.contains('in')).toBe(true)
  })

  it('на изменение размера окна блоки проверяются заново', () => {
    const below = block(2400)
    document.body.append(below)
    stop = startSectionReveal()
    runFrames()
    Object.defineProperty(window, 'innerHeight', { value: 3000, configurable: true })
    window.dispatchEvent(new Event('resize'))
    runFrames()
    expect(below.classList.contains('in')).toBe(true)
  })

  it('при сниженной анимации блоки видны и так: ничего не слушаем и не трогаем', () => {
    vi.stubGlobal('matchMedia', () => ({ matches: true }))
    const seen = block(100)
    document.body.append(seen)
    stop = startSectionReveal()
    runFrames()
    window.dispatchEvent(new Event('scroll'))
    runFrames()
    expect(seen.classList.contains('in')).toBe(false)
    expect(frames).toHaveLength(0)
  })

  it('после остановки новые блоки не трогает', async () => {
    stop = startSectionReveal()
    runFrames()
    stop()
    const late = block(300)
    document.body.append(late)
    await settle()
    window.dispatchEvent(new Event('scroll'))
    runFrames()
    expect(late.classList.contains('in')).toBe(false)
  })
})
