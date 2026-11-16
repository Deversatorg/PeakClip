import { afterEach, expect, it } from 'vitest'
import { createClipCardPageActions } from './clipCardPageActions'
import { clipTitleStore } from './clipTitleStore'
import { clipTitleProfileStore } from './clipTitleProfileStore'
import { clipFileLinksStore } from './clipFileLinksStore'
import { colorPreviewStore } from './colorPreviewStore'

afterEach(() => {
  clipTitleStore.clearAll()
  clipTitleProfileStore.clearAll()
  clipFileLinksStore.clearAll()
  colorPreviewStore.clearAll()
})

function card() {
  const node = document.createElement('article')
  node.dataset.clipKey = 'clip-1'
  node.innerHTML = '<input class="clip__title-input" value="First">'
  return node
}

it('keeps local title and file links on a retained card, then seeds a fresh card from the server', () => {
  const actions = createClipCardPageActions({})
  const node = card()
  actions.syncClipHeaderState(node, { clip: { title: 'First', url: '/files/first.mp4', title_profile: 'classic' } }, true)
  clipTitleStore.set('clip-1', 'Local edit')
  clipFileLinksStore.patch('clip-1', { wideUrl: '/files/local.mp4' })
  const next = { clip: { title: 'Second', url: '/files/second.mp4', title_profile: 'new' } }
  actions.syncClipHeaderState(node, next, false)
  expect(clipTitleStore.getSnapshot('clip-1')).toBe('Local edit')
  expect(clipFileLinksStore.getSnapshot('clip-1').wideUrl).toBe('/files/local.mp4')
  expect(clipTitleProfileStore.getSnapshot('clip-1')).toBe('classic')
  actions.syncClipHeaderState(card(), next, true)
  expect(clipTitleStore.getSnapshot('clip-1')).toBe('Second')
  expect(clipFileLinksStore.getSnapshot('clip-1').wideUrl).toBe('/files/second.mp4')
  expect(clipTitleProfileStore.getSnapshot('clip-1')).toBe('new')
})

it('seeds baked color once per media card and reseeds a replacement with the same key', () => {
  const actions = createClipCardPageActions({})
  const node = card()
  const entry = { clip: { color_grade: { brightness: 0.3, contrast: 1, saturation: 1, gamma: 1 } } }
  actions.renderClipMedia(node, entry)
  expect(colorPreviewStore.getSnapshot('clip-1').bakedGrade).toContain('0.3')
  colorPreviewStore.setBaked('clip-1', 'live burn')
  actions.renderClipMedia(node, entry)
  expect(colorPreviewStore.getSnapshot('clip-1').bakedGrade).toBe('live burn')
  actions.renderClipMedia(card(), entry)
  expect(colorPreviewStore.getSnapshot('clip-1').bakedGrade).toContain('0.3')
})

it('shares one vote controller across twin views and clears it for a new run', () => {
  const runSnapshot = { jobId: 'job-1', clips: [] }
  const actions = createClipCardPageActions({ runSnapshot, currentTr: () => ({}), t: () => '' })
  const clip = { candidate_id: 'candidate-1', uid: 'uid-1', rating: { grade: 2 } }
  const first = actions.clipVoteView(clip)
  expect(actions.clipVoteView({ ...clip }).controller).toBe(first.controller)
  actions.clearVoteControllers()
  expect(actions.clipVoteView(clip).controller).not.toBe(first.controller)
  actions.clearVoteControllers()
})
