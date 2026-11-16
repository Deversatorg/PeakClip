import { afterEach, expect, it, vi } from 'vitest'
import { healthStore, type RawHealth } from '../run/healthStore'
import { startEditorPageEffects, type EditorPageEffectPorts } from './editorPageEffects'
import type { EditorPageContext } from './editorPageContext'

afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
  document.body.innerHTML = ''
})

function setup(signal: AbortSignal, reducedMotion = false) {
  const ports: EditorPageEffectPorts = {
    reducedMotion,
    serviceMode: vi.fn(),
    syncManage: vi.fn(),
    syncStage: vi.fn(),
    syncCta: vi.fn(),
    startDownload: vi.fn(),
  }
  startEditorPageEffects({ view: { signal } } as EditorPageContext, ports)
  return ports
}

it('connects page effects and removes every listener when the page closes', async () => {
  document.body.innerHTML = '<div id="clipsList"></div><section class="reveal"></section>'
  const controller = new AbortController()
  vi.spyOn(healthStore, 'load').mockResolvedValue({ ok: true, status: 200, data: { auth: true } })
  const request = vi.fn(async () => new Response('{}'))
  vi.stubGlobal('fetch', request)
  const ports = setup(controller.signal)
  await vi.waitFor(() => expect(ports.syncManage).toHaveBeenCalledOnce())
  expect(ports.serviceMode).toHaveBeenCalledWith(true)
  expect(document.querySelector('.reveal')).toHaveClass('in')

  window.dispatchEvent(new Event('peakclip:lang'))
  expect(ports.syncStage).toHaveBeenCalledOnce()
  const link = document.createElement('a')
  link.href = '/files/clip.mp4'
  link.download = 'clip.mp4'
  document.body.append(link)
  const click = new MouseEvent('click', { bubbles: true, cancelable: true })
  link.dispatchEvent(click)
  expect(click.defaultPrevented).toBe(true)
  expect(ports.syncCta).toHaveBeenCalledWith(link)
  expect(ports.startDownload).toHaveBeenCalledWith(link)
  link.dispatchEvent(new Event('input', { bubbles: true }))
  expect(ports.syncCta).toHaveBeenCalledTimes(2)

  const video = document.createElement('video')
  video.dataset.fileId = 'clip-id'
  document.body.append(video)
  video.dispatchEvent(new Event('error'))
  await vi.waitFor(() => expect(request).toHaveBeenCalledWith('/api/clips/clip-id/url'))

  controller.abort()
  link.addEventListener('click', event => event.preventDefault())
  window.dispatchEvent(new Event('peakclip:lang'))
  link.dispatchEvent(new Event('input', { bubbles: true }))
  link.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true }))
  expect(ports.syncStage).toHaveBeenCalledOnce()
  expect(ports.syncCta).toHaveBeenCalledTimes(2)
  expect(ports.startDownload).toHaveBeenCalledOnce()
})

it('ignores a health reply that arrives after the page is gone', async () => {
  let finish!: (reply: RawHealth) => void
  vi.spyOn(healthStore, 'load').mockReturnValue(new Promise(resolve => { finish = resolve }))
  const controller = new AbortController()
  const ports = setup(controller.signal, true)
  controller.abort()
  finish({ ok: true, status: 200, data: { auth: true } })
  await Promise.resolve()
  expect(ports.serviceMode).not.toHaveBeenCalled()
  expect(ports.syncManage).not.toHaveBeenCalled()
})
