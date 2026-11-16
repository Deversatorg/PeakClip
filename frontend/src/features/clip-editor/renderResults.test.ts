// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'
import { colorGradeStore } from './colorGradeStore'
import { ensureColorGrade } from './colorGradeState'
import { createRenderResults } from './renderResults'
import type { EditorPageContext } from './editorPageContext'
import { deckStore } from '../clips/deckStore'
import { createEditorRunSnapshot } from '../run/editorRunSnapshot'
import { clipDomKey } from '../clips/clipRules'
import * as versionStore from './versionStore'

afterEach(() => {
  vi.restoreAllMocks()
  colorGradeStore.clear()
  versionStore.clearAll()
  document.body.innerHTML = ''
})

it('lays out a server snapshot before deck and stage effects, then keeps a touched video on a later reply', () => {
  document.body.innerHTML = '<section id="clips-section" class="hidden"></section>'
    + '<div id="clipsVerdict"></div><div id="clipsList"></div><dialog id="clipStage" open></dialog>'
  const list = document.getElementById('clipsList') as HTMLElement
  const trace: string[] = []
  const snapshot = createEditorRunSnapshot()
  snapshot.setJob('job-1')
  const setClips = snapshot.setClips
  vi.spyOn(snapshot, 'setClips').mockImplementation((clips, partial) => {
    trace.push('snapshot')
    setClips(clips, partial)
  })
  const setItems = deckStore.setItems
  vi.spyOn(deckStore, 'setItems').mockImplementation((items, orientation) => {
    trace.push('deck')
    setItems(items, orientation)
  })
  const selected = { key: null as string | null, tab: null as string | null }
  let metadata: unknown = null
  const stageCard = (key: string | null | undefined): HTMLElement | null =>
    key ? Array.from(list.children).find(node => (node as HTMLElement).dataset.clipKey === key) as HTMLElement || null : null
  const page = {
    run: { snapshot },
    view: {
      session: {
        getSnapshot: () => ({ selectedKey: selected.key, tab: selected.tab }),
        replaceClips: (keys: string[], follow: string | null) => {
          trace.push('session')
          if (follow) selected.key = follow
          else if (!keys.includes(selected.key || '')) selected.key = keys[0] || null
        },
      },
      cardShells: {
        make: ({ key, sig }: { key: string; sig: string }) => {
          trace.push('make')
          const card = document.createElement('article')
          card.className = 'clip'
          card.dataset.clipKey = key
          card.dataset.clipSig = sig
          card.innerHTML = '<video class="clip__player"></video><input class="clip__title-input">'
          return card
        },
        dispose: () => trace.push('dispose'),
        mediaChanged: () => false,
        update: () => { trace.push('update'); return true },
      },
    },
    actions: {
      runResults: { runId: 'run-1', wantVertical: false },
      editorOperations: { clipDeletes: { pending: new Map(), gone: new Set() },
        titleBurn: { pending: () => false } },
      stage: { sync: () => trace.push('stage') },
      stageMedia: { active: null, activate: () => trace.push('activate') },
    },
    cards: {
      titleStyle: { ensure: () => trace.push('pair') },
      color: {
        state: (key: string, initial: unknown) => ensureColorGrade(colorGradeStore, key, metadata, initial),
        applyPreview: () => trace.push('color-preview'),
      },
      cardPage: {
        prepareClipEditorState: (_clip: unknown, key: string) => {
          trace.push('prepare')
          ensureColorGrade(colorGradeStore, key, metadata, null)
        },
        clipCardModel: (clip: { url: string }, _rank: number, _tr: unknown, key: string) => ({
          domKey: key, mainUrl: clip.url, mainFmt: 'h', media: {
            src: clip.url, bakedGrade: '', isVertical: false, fileId: '',
          },
        }),
        syncClipHeaderState: () => trace.push('header'),
        renderClipMedia: () => trace.push('media'),
      },
      bakedDecor: { has: () => false },
      decor: {
        syncDetails: () => trace.push('export'),
        setBusy: () => trace.push('busy'),
        markBaked: () => trace.push('baked'),
      },
      footageMedia: { applyPreview: () => trace.push('footage-preview') },
      // Данные клипа для починки ссылок (clipStore) — editorPageCardResults.test.
      cardResults: { storeClipData: () => undefined },
      footagePicks: { sync: () => trace.push('footage-pick') },
      music: { fillMusicList: () => trace.push('music') },
    },
    late: {
      api: { titleStyleMeta: () => metadata },
      actions: {
        currentTr: () => ({}),
        t: (_tr: unknown, _key: string, fallback: string) => fallback,
        stageCard,
        applySubtitlePreview: () => trace.push('subtitles'),
      },
    },
  } as unknown as EditorPageContext
  const renderResults = createRenderResults(page, {
    renderVerdict: () => trace.push('verdict'),
    pendingTiles: () => { trace.push('pending'); return [] },
    syncManage: () => trace.push('manage'),
  })
  const clip = { uid: 'clip-1', clip: 'clip-1.mp4', url: '/files/clip-1.mp4', title: 'First', duration_s: 8 }
  const key = clipDomKey(clip, 0)
  renderResults([clip], true, key)
  const card = list.firstElementChild as HTMLElement
  const video = card.querySelector('video') as HTMLVideoElement
  video.currentTime = 7
  card.dataset.touched = '1'

  const order = ['snapshot', 'prepare', 'make', 'deck', 'session', 'update', 'header', 'media',
    'stage', 'manage', 'export', 'baked', 'color-preview', 'footage-pick', 'activate']
  expect(trace).toEqual(expect.arrayContaining(order))
  expect(order.map(name => trace.indexOf(name))).toEqual([...order.map(name => trace.indexOf(name))].sort((a, b) => a - b))
  expect(trace).not.toContain('verdict')
  expect(snapshot.partial).toBe(true)
  expect(deckStore.getSnapshot().items[0]?.kind).toBe('tile')

  metadata = { color_grade: { defaults: { brightness: 0, contrast: 1, saturation: 1, gamma: 1 } } }
  trace.length = 0
  const updated = { ...clip, title: 'Later' }
  renderResults([updated], false, key)
  expect(list.firstElementChild).toBe(card)
  expect(card.querySelector('video')).toBe(video)
  expect(video.currentTime).toBe(7)
  expect(trace).toContain('verdict')
  expect(trace).not.toContain('make')
  expect(trace).not.toContain('baked')
  expect(snapshot.partial).toBe(false)
  expect(colorGradeStore.get(card.dataset.clipKey as string)?.brightness).toBe(0)
})
