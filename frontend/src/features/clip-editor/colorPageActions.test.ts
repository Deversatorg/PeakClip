import { expect, it, vi } from 'vitest'
import { ColorGradeStore } from './colorGradeStore'
import { ColorPreviewStore } from './colorPreviewStore'
import { createColorPageActions } from './colorPageActions'

it('uses late metadata and keeps the selected file baseline while syncing the pair', () => {
  const grades = new ColorGradeStore()
  const previewStore = new ColorPreviewStore()
  const chat = document.createElement('article')
  const ml = document.createElement('article')
  chat.dataset.clipKey = 'chat-clip'
  ml.dataset.clipKey = 'ml-clip'
  chat.innerHTML = '<video class="clip__player" data-foot-base="/clean.mp4"></video>'
  let metadata: unknown = null
  const syncDownload = vi.fn()
  const actions = createColorPageActions({
    grades, previewStore, metadata: () => metadata,
    twins: card => card === chat ? [ml] : [],
    preview: card => actions.applyPreview(card),
    syncDownload,
  })

  expect(actions.state('chat-clip', { brightness: 0.3 })).toBeNull()
  metadata = { color_grade: { defaults: { brightness: 0, contrast: 1, saturation: 1, gamma: 1 } } }
  expect(actions.state('chat-clip', { brightness: 0.3 })?.brightness).toBe(0.3)
  actions.change(chat, 'brightness', 0.4)
  expect(grades.get('ml-clip')?.brightness).toBe(0.4)
  expect(ml.dataset.touched).toBe('1')
  expect(previewStore.getSnapshot('chat-clip').cleanBase).toBe(true)
  expect(syncDownload).toHaveBeenCalledWith(ml)
  actions.restoreVersion(chat, { color_grade: { brightness: 0.2 } })
  expect(grades.get('chat-clip')?.brightness).toBe(0.2)
})
