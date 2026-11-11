import { afterEach, expect, it, vi } from 'vitest'
import { createClipTabClear } from './clipTabClear'
import { normalizeSubState } from './subtitleModel'

afterEach(() => { document.body.replaceChildren() })

function card(key: string) {
  const node = document.createElement('article')
  node.className = 'clip'
  node.dataset.clipKey = key
  node.innerHTML = `<input class="clip__title-input" data-clip-id="${key}">
    <button class="clip__tab" data-tab="title"></button>
    <button class="clip__tab-x" data-tab-clear="title"></button>`
  document.body.append(node)
  return node
}

function setup() {
  const main = card('chat-c1')
  const twin = card('ml-c1')
  const defaults = { brightness: 0, contrast: 1 }
  const deps = {
    twinCards: vi.fn(() => [twin]),
    titleStyles: { setOff: vi.fn() },
    subtitleStates: { get: vi.fn(() => normalizeSubState({ enabled: true, style: 'marker_box' })) },
    storeSubtitleState: vi.fn(),
    applySubtitlePreview: vi.fn(),
    colorGrades: { get: vi.fn(() => defaults), set: vi.fn() },
    colorDefaults: vi.fn(() => defaults),
    syncTwinColor: vi.fn(),
    applyColorPreview: vi.fn(),
    isMusicPlaying: vi.fn(() => true),
    stopMusic: vi.fn(),
    saveMusicPick: vi.fn(),
    syncMusicPick: vi.fn(),
    footageSelectionStore: { setPick: vi.fn() },
    commitFootage: vi.fn(),
    syncFootagePick: vi.fn(),
    syncDownloadCta: vi.fn(),
  }
  return { main, twin, deps }
}

it('clears shared title, subtitle and color choices for the pair and returns focus to the tab', () => {
  const { main, twin, deps } = setup()
  const clear = createClipTabClear(deps)
  const button = main.querySelector<HTMLButtonElement>('.clip__tab-x')!
  button.focus()
  clear(main, 'title', button)
  expect(deps.titleStyles.setOff).toHaveBeenCalledWith('chat-c1', true)
  expect(deps.titleStyles.setOff).toHaveBeenCalledWith('ml-c1', true)
  expect(main.dataset.touched).toBe('1')
  expect(twin.dataset.touched).toBe('1')
  expect(document.activeElement).toBe(main.querySelector('.clip__tab'))

  clear(main, 'subs', button)
  expect(deps.storeSubtitleState).toHaveBeenCalledTimes(2)
  expect(deps.storeSubtitleState.mock.calls[0]?.[1]).toMatchObject({ enabled: false })
  expect(deps.applySubtitlePreview).toHaveBeenCalledWith(main)

  clear(main, 'color', button)
  expect(deps.colorGrades.set).toHaveBeenCalledWith('chat-c1', { brightness: 0, contrast: 1 })
  expect(deps.syncTwinColor).toHaveBeenCalledWith(main, { brightness: 0, contrast: 1 })
  expect(deps.applyColorPreview).toHaveBeenCalledWith(main)
})

it('stops playback before clearing music and removes the footage pick', () => {
  const { main, deps } = setup()
  const clear = createClipTabClear(deps)
  const button = main.querySelector<HTMLButtonElement>('.clip__tab-x')!
  clear(main, 'music', button)
  expect(deps.stopMusic).toHaveBeenCalledOnce()
  expect(deps.saveMusicPick).toHaveBeenCalledWith(main, null)
  expect(deps.syncMusicPick).toHaveBeenCalledWith(main)

  clear(main, 'footage', button)
  expect(deps.footageSelectionStore.setPick).toHaveBeenCalledWith('chat-c1', null)
  expect(deps.commitFootage).toHaveBeenCalledWith(main)
  expect(deps.syncFootagePick).toHaveBeenCalledWith(main)
})

it('leaves a card without a title field untouched', () => {
  const { main, deps } = setup()
  main.querySelector('.clip__title-input')?.remove()
  createClipTabClear(deps)(main, 'title', null)
  expect(deps.titleStyles.setOff).not.toHaveBeenCalled()
})
