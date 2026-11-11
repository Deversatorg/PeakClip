import { afterEach, expect, it } from 'vitest'
import { ColorGradeStore } from './colorGradeStore'
import { ensureFrameState, createFramePagePorts } from './framePageActions'
import * as framingStore from './framingStore'
import { RestoreStore } from './restoreStore'
import { createVersionPageActions, seedVersions, setCardVersions, switchVersionOnCard, syncCardRestore } from './versionPageActions'
import * as versionStore from './versionStore'

afterEach(() => {
  versionStore.clearAll()
  framingStore.clear()
  document.body.innerHTML = ''
})

it('seeds the server history, follows the active answer, and updates Restore visibility', () => {
  const card = document.createElement('article')
  card.dataset.clipKey = 'clip-1'
  const versions = [{ version_id: 'v1' }, { version_id: 'v2', active: true }]
  seedVersions(versionStore, 'clip-1', { versions, active_version: 'v1' })
  expect(versionStore.getSnapshot('clip-1')?.activeVersion).toBe('v1')
  setCardVersions(versionStore, card, versions, null)
  expect(versionStore.getSnapshot('clip-1')?.activeVersion).toBe('v2')
  const restores = new RestoreStore()
  syncCardRestore(restores, card, { versions, active_version: 'v2' })
  expect(restores.getSnapshot('clip-1').visible).toBe(true)
  syncCardRestore(restores, card, { versions, active_version: 'v1' })
  expect(restores.getSnapshot('clip-1').visible).toBe(false)
})

it('reads the current color for framing and restores style, color, then frame on a version switch', async () => {
  const grades = new ColorGradeStore()
  grades.set('clip-1', { brightness: 0.3 })
  const framePorts = createFramePagePorts({
    grades, job: () => 'job-1', store: framingStore, links: () => null,
    recover: () => null, validUrl: () => true, waitForRender: async () => ({}),
    cardForKey: () => null, twins: () => [], title: () => '',
    applyBurn: () => {}, sessionExpired: () => {}, t: (_tr, _key, fallback) => fallback,
  })
  expect(framePorts.colorGrade('clip-1')).toEqual({ brightness: 0.3 })
  grades.change('clip-1', 'brightness', 0.4)
  expect(framePorts.colorGrade('clip-1')).toEqual({ brightness: 0.4 })
  expect(ensureFrameState(framingStore, 'clip-1', { vertical_template: 'manual' }).mode).toBe('manual')

  const card = document.createElement('article')
  card.dataset.clipKey = 'clip-1'
  document.body.append(card)
  const order: string[] = []
  const actions = createVersionPageActions({
    job: () => 'job-1', versions: versionStore, restores: new RestoreStore(),
    links: () => ({ wideUrl: '/files/clip.mp4' }), recover: () => null,
    validUrl: url => typeof url === 'string' && url.startsWith('/files/'),
    switchVersion: async () => ({ kind: 'switched', data: { title: ' Version two ', title_style: { font: 1 } } }),
    restoreTitle: async () => ({ kind: 'lost', status: null }),
    fetchJob: async () => ({ kind: 'failed', reason: 'network', status: 500 }),
    serverKey: () => '', twins: () => [], title: () => 'Draft',
    restoreStyle: (_card, style) => { order.push(`style:${JSON.stringify(style)}`) },
    restoreColor: () => { order.push('color') },
    applyFrame: (_card, _data, title) => { order.push(`frame:${title}`) },
    applyRestored: () => {}, sessionExpired: () => {},
    t: (_tr, _key, fallback) => fallback,
  })
  await switchVersionOnCard(actions, card, 'v2', {})
  expect(order).toEqual(['style:{"font":1}', 'color', 'frame:Version two'])
})
