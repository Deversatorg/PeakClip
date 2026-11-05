import { act, useEffect, useState } from 'react'
import { expect, it, vi } from 'vitest'
import { createClipCardShellHost } from './clipCardShellHost'
import { reconcileClips } from '../clips/reconcileClips'
import { applyClipMediaResult } from './clipMediaResult'
import { ExportUiStore } from './exportUiStore'
import { clipMediaStore } from './clipMediaStore'
import { footageCanvasStore } from './footageCanvasStore'

it('renders export controls in the card root without a separately mounted island', () => {
  const host = createClipCardShellHost()
  const store = new ExportUiStore()
  const model = { ...islandModel(), exportControls: {
    store, domKey: 'clip-1', getOtherUnbakedCount: () => 0,
    onPrimary: () => {}, onBurn: () => {}, onBurnAll: () => {}, onSource: () => {},
  } }
  const card = host.make({ sig: 'v1', model })
  expect(card.querySelector('.clip__export-mount .clip__download')).toHaveAttribute('href', model.mainUrl)
  expect(host.island(card, 'export')).toBeNull()
  host.dispose(card)
  expect(store.getSnapshot('clip-1')).toBeNull()
})

it('keeps the replacement card export link and busy state when the old card is disposed', () => {
  const host = createClipCardShellHost()
  const store = new ExportUiStore()
  const list = document.createElement('div')
  const actions = { store, domKey: 'clip-1', getOtherUnbakedCount: () => 0,
    onPrimary: () => {}, onBurn: () => {}, onBurnAll: () => {}, onSource: () => {} }
  const firstModel = { ...islandModel(), exportControls: actions, mainUrl: '/one.mp4' }
  const options = { make: host.make, dispose: host.dispose }
  const first = reconcileClips(list, [{ key: 'clip-1', sig: 'v1', model: firstModel }], options)[0]!
  store.setBusy('clip-1', true)
  const next = reconcileClips(list, [{ key: 'clip-1', sig: 'v2',
    model: { ...firstModel, mainUrl: '/two.mp4' } }], options)[0]!
  expect(next).not.toBe(first)
  expect(store.getSnapshot('clip-1')).toMatchObject({ href: '/two.mp4', busy: true })
  expect(next.querySelector('.clip__download')).toHaveAttribute('href', '/two.mp4')
  expect(next.querySelector('.clip__download')).toHaveClass('is-busy')
  store.setBusy('clip-1', false)
  store.setOpen('clip-1', true)
  expect(store.getSnapshot('clip-1')?.open).toBe(true)
  reconcileClips(list, [{ key: 'clip-1', sig: 'v3',
    model: { ...firstModel, mainUrl: '/three.mp4' } }], options)
  expect(store.getSnapshot('clip-1')).toMatchObject({ href: '/three.mp4', open: false })
  host.disposeAll(list)
})

it('mounts a replacement card from its new media instead of the old card stores', () => {
  const host = createClipCardShellHost()
  const list = document.createElement('div')
  const first = { ...islandModel(), media: { isVertical: false, fileId: 'one', bakedGrade: '',
    preload: 'metadata' as const, src: '/one.mp4', onVersionSwitch: () => {} } }
  const options = { make: host.make, dispose: host.dispose }
  reconcileClips(list, [{ key: 'clip-1', sig: 'v1', model: first }], options)
  clipMediaStore.set('clip-1', '/old-live.mp4', 'old-live', false)
  footageCanvasStore.set('clip-1', true)
  let sourceDuringMake = ''
  let canvasDuringMake = false
  const nextModel = { ...first, mainUrl: '/two.mp4', media: { ...first.media, src: '/two.mp4', fileId: 'two' } }
  reconcileClips(list, [{ key: 'clip-1', sig: 'v2', model: nextModel }], {
    make: entry => {
      const card = host.make(entry)
      sourceDuringMake = card.querySelector('.clip__player')?.getAttribute('src') || ''
      canvasDuringMake = !!card.querySelector('.clip__preview-box.has-footage')
      return card
    },
    dispose: host.dispose,
  })
  expect(sourceDuringMake).toBe('/two.mp4')
  expect(canvasDuringMake).toBe(false)
  host.disposeAll(list)
})

it('a new page mounts the same clip without media or canvas from the previous page', () => {
  const previous = createClipCardShellHost()
  const current = createClipCardShellHost()
  const exportStore = new ExportUiStore()
  const actions = { store: exportStore, domKey: 'clip-1', getOtherUnbakedCount: () => 0,
    onPrimary: () => {}, onBurn: () => {}, onBurnAll: () => {}, onSource: () => {} }
  const media = { isVertical: false, fileId: 'old', bakedGrade: '', preload: 'metadata' as const,
    src: '/old.mp4', onVersionSwitch: () => {} }
  const old = previous.make({ sig: 'old', model: { ...islandModel(), media,
    mainUrl: '/old.mp4', exportControls: actions } })
  const oldPageList = document.createElement('div')
  oldPageList.append(old)
  clipMediaStore.set('clip-1', '/old-live.mp4', 'old-live', false)
  footageCanvasStore.set('clip-1', true)
  exportStore.setBusy('clip-1', true)
  oldPageList.replaceChildren() // Route unmounts its list before the old editor host is disposed.

  const card = current.make({ sig: 'fresh', model: { ...islandModel(), media: { ...media,
    fileId: 'fresh', src: '/fresh.mp4' }, mainUrl: '/fresh.mp4', exportControls: actions } })
  expect(card.querySelector('.clip__player')).toHaveAttribute('src', '/fresh.mp4')
  expect(card.querySelector('.clip__preview-box')).not.toHaveClass('has-footage')
  expect(exportStore.getSnapshot('clip-1')).toMatchObject({ href: '/fresh.mp4', busy: false })
  previous.disposeOwned()
  expect(card.querySelector('.clip__player')).toHaveAttribute('src', '/fresh.mp4')
  expect(exportStore.getSnapshot('clip-1')?.href).toBe('/fresh.mp4')
  current.disposeOwned()
  expect(exportStore.getSnapshot('clip-1')).toBeNull()
})

it('mounts the shell in a stable article and releases it when the list resets', () => {
  const host = createClipCardShellHost()
  const list = document.createElement('div')
  const card = host.make({ sig: 'signature-1', model: {
    domKey: 'clip-1', className: 'clip clip--v', serverKey: 'server-1',
    candidate: 'candidate-1', runId: 'run-1', rank: 2, sourceName: 'Chat',
    eventSeconds: 25, words: true, mainUrl: '/clip.mp4', mainFmt: '9:16',
    tabs: [], activeTab: null, missingPanelText: '', hasExtras: false,
    rating: null, vote: false, music: {}, footage: {},
  } })
  list.append(card)

  expect(card.dataset.clipSig).toBe('signature-1')
  expect(card.dataset.clipKey).toBe('clip-1')
  expect(card.dataset.rank).toBe('2')
  expect(card.querySelector('.clip__media-mount')).toBeTruthy()
  expect(card.querySelector('.clip__export-mount')?.getAttribute('data-href')).toBe('/clip.mp4')

  host.disposeAll(list)
  expect(card.childElementCount).toBe(0)
  host.dispose(card)
})

it('reuses the mounted React card until its signature changes', () => {
  const host = createClipCardShellHost()
  const list = document.createElement('div')
  const model = {
    domKey: 'clip-1', className: 'clip clip--h', serverKey: '', candidate: '',
    runId: '', rank: 1, sourceName: '', eventSeconds: 0, words: false,
    mainUrl: '/one.mp4', mainFmt: '16:9', tabs: [], activeTab: null,
    missingPanelText: '', hasExtras: false, rating: null, vote: false,
    music: {}, footage: {},
  }
  const options = { make: host.make, dispose: host.dispose }
  const first = reconcileClips(list, [{ key: 'clip-1', sig: 'v1', model }], options)[0]!
  expect(reconcileClips(list, [{ key: 'clip-1', sig: 'v1', model }], options)).toEqual([])
  expect(list.firstElementChild).toBe(first)

  const second = reconcileClips(list, [{ key: 'clip-1', sig: 'v2', model }], options)[0]!
  expect(second).not.toBe(first)
  expect(first.childElementCount).toBe(0)
  expect(second.querySelector('.clip__media-mount')).toBeTruthy()
  host.disposeAll(list)
})

it('updates a retained card model without replacing its mounted media', () => {
  const host = createClipCardShellHost()
  const model = { ...islandModel(), className: 'clip clip--h', mainUrl: '/v1.mp4', mainFmt: '16:9',
    footage: { vertical: false } }
  const card = host.make({ sig: 'v1', model })
  const media = card.querySelector('.clip__media-mount')!
  const log: string[] = []
  host.mountIsland(card, 'media', media, <Counter label="player" log={log} />, { sync: true })
  const player = media.querySelector('button')!
  act(() => player.click())
  expect(player.textContent).toBe('player 1')
  expect(host.update(card, { ...model, className: 'clip clip--v clip--hero', words: true,
    runId: 'other-run', mainUrl: '/v2.mp4', mainFmt: '9:16', footage: { vertical: true } },
  { preserveMedia: true })).toBe(true)
  expect(card.querySelector('.clip__media-mount')).toBe(media)
  expect(media.querySelector('button')).toBe(player)
  expect(player.textContent).toBe('player 1')
  expect(card.querySelector('.clip__export-mount')).toHaveAttribute('data-href', '/v1.mp4')
  expect(card.querySelector('.clip__export-mount')).toHaveAttribute('data-fmt', '16:9')
  expect(card).toHaveClass('clip--h', 'clip--hero')
  expect(card).not.toHaveClass('clip--v')
  expect(card.dataset.runId).toBe('')
  expect(card.dataset.words).toBe('1')
  expect(log).toEqual(['mount player'])
  host.dispose(card)
})

it('renders the player in the card root and changes a retained card to a new server file', () => {
  const host = createClipCardShellHost()
  const firstMedia = { isVertical: false, fileId: 'file-v1', bakedGrade: '', preload: 'metadata' as const,
    src: '/v1.mp4', onVersionSwitch: () => {} }
  const model = { ...islandModel(), className: 'clip clip--h', media: firstMedia,
    footage: { vertical: false } }
  const card = host.make({ sig: 'v1', model })
  const player = card.querySelector<HTMLVideoElement>('.clip__player')!
  expect(host.island(card, 'media')).toBeNull()
  expect(player).toHaveAttribute('src', '/v1.mp4')
  host.update(card, { ...model, className: 'clip clip--v', media: { ...firstMedia,
    isVertical: true, fileId: 'file-v2', src: '/v2.mp4' }, footage: { vertical: true } },
  { preserveMedia: true })
  expect(card.querySelector('.clip__player')).toBe(player)
  expect(player).toHaveAttribute('src', '/v2.mp4#t=0.1')
  expect(player).toHaveAttribute('data-file-id', 'file-v2')
  expect(card).toHaveClass('clip--v')
  host.dispose(card)
})

it('keeps a newly burned vertical view coherent across a later old server snapshot', () => {
  const host = createClipCardShellHost()
  const media = { isVertical: false, fileId: 'wide-v1', bakedGrade: '', preload: 'metadata' as const,
    src: '/wide-v1.mp4', onVersionSwitch: () => {} }
  const model = { ...islandModel(), className: 'clip clip--h', media,
    mainUrl: '/wide-v1.mp4', mainFmt: '16:9', footage: { vertical: false },
    extras: { description: '', rows: [], files: [], labels: { moreFiles: 'Files' } } }
  const card = host.make({ sig: 'v1', model })
  const player = card.querySelector('.clip__player')
  host.setMediaView(card, { isVertical: true, activeUrl: '/vertical-v2.mp4', wideUrl: '/wide-v2.mp4' })
  expect(card).toHaveClass('clip--v')
  expect(player).toHaveClass('clip__player--v')
  expect(card.querySelector('.clip__export-mount')).toHaveAttribute('data-fmt', '9:16')
  expect(card.querySelector('.clip__files a')).toHaveAttribute('href', '/wide-v2.mp4')
  host.update(card, { ...model, rank: 2 }, { preserveMedia: true })
  expect(card.querySelector('.clip__player')).toBe(player)
  expect(card).toHaveClass('clip--v')
  expect(player).toHaveClass('clip__player--v')
  expect(card.querySelector('.clip__export-mount')).toHaveAttribute('data-fmt', '9:16')
  expect(card.querySelector('.clip__files a')).toHaveAttribute('href', '/wide-v2.mp4')
  host.dispose(card)
})

for (const vertical of [false, true]) {
  const kind = vertical ? 'vertical' : 'horizontal'
  it(`keeps playback when the server snapshot catches up with a ${kind} burn`, async () => {
    const loaded: HTMLMediaElement[] = []
    const played: HTMLMediaElement[] = []
    const load = vi.spyOn(HTMLMediaElement.prototype, 'load').mockImplementation(function (this: HTMLMediaElement) {
      loaded.push(this)
    })
    const play = vi.spyOn(HTMLMediaElement.prototype, 'play').mockImplementation(function (this: HTMLMediaElement) {
      played.push(this)
      return Promise.resolve()
    })
    const host = createClipCardShellHost()
    const model = { ...islandModel(), className: 'clip clip--h',
      mainUrl: '/wide-v1.mp4', mainFmt: '16:9', footage: { vertical: false },
      media: { isVertical: false, fileId: 'wide-v1', bakedGrade: '', preload: 'metadata' as const,
        src: '/wide-v1.mp4#t=0.1', onVersionSwitch: () => {} } }
    const card = host.make({ sig: 'v1', model })
    document.body.append(card)
    const player = card.querySelector<HTMLVideoElement>('.clip__player')!
    Object.defineProperty(player, 'currentTime', { value: 7, writable: true, configurable: true })
    Object.defineProperty(player, 'paused', { value: false, configurable: true })
    const activeUrl = vertical ? '/vertical-v2.mp4' : '/wide-v2.mp4'
    const fileId = vertical ? 'vertical-v2' : 'wide-v2'
    const data = vertical
      ? { vertical_url: activeUrl, files: { vertical: fileId } }
      : { url: activeUrl, files: { horizontal: fileId } }
    const links = { wideUrl: '/wide-v2.mp4', verticalUrl: vertical ? activeUrl : '' }
    try {
      applyClipMediaResult(card, data, links, () => {})
      host.setMediaView(card, { isVertical: vertical, activeUrl, wideUrl: links.wideUrl })
      expect(player.getAttribute('src')).toBe(`${activeUrl}#t=7`)
      loaded.length = 0
      played.length = 0

      const snapshot = { ...model, className: vertical ? 'clip clip--v' : 'clip clip--h',
        mainUrl: activeUrl, mainFmt: vertical ? '9:16' : '16:9',
        footage: { vertical }, media: { ...model.media, isVertical: vertical,
          fileId, src: `${activeUrl}#t=0.1` } }
      expect(host.mediaChanged(card, snapshot)).toBe(false)
      act(() => { host.update(card, snapshot, { preserveMedia: true }) })
      expect(card.querySelector('.clip__player')).toBe(player)
      expect(player.getAttribute('src')).toBe(`${activeUrl}#t=7`)
      expect(loaded.filter(element => element === player)).toHaveLength(0)
      expect(played.filter(element => element === player)).toHaveLength(0)
    } finally {
      host.dispose(card)
      card.remove()
      load.mockRestore()
      play.mockRestore()
    }
  })

  it(`preserves playback when a genuinely new ${kind} file follows the burn`, async () => {
    const loaded: HTMLMediaElement[] = []
    const played: HTMLMediaElement[] = []
    const load = vi.spyOn(HTMLMediaElement.prototype, 'load').mockImplementation(function (this: HTMLMediaElement) {
      loaded.push(this)
    })
    const play = vi.spyOn(HTMLMediaElement.prototype, 'play').mockImplementation(function (this: HTMLMediaElement) {
      played.push(this)
      return Promise.resolve()
    })
    const host = createClipCardShellHost()
    const model = { ...islandModel(), className: 'clip clip--h',
      mainUrl: '/wide-v1.mp4', mainFmt: '16:9', footage: { vertical: false },
      media: { isVertical: false, fileId: 'wide-v1', bakedGrade: '', preload: 'metadata' as const,
        src: '/wide-v1.mp4#t=0.1', onVersionSwitch: () => {} } }
    const card = host.make({ sig: 'v1', model })
    document.body.append(card)
    const player = card.querySelector<HTMLVideoElement>('.clip__player')!
    Object.defineProperty(player, 'currentTime', { value: 7, writable: true, configurable: true })
    Object.defineProperty(player, 'paused', { value: false, configurable: true })
    const burnedUrl = vertical ? '/vertical-v2.mp4' : '/wide-v2.mp4'
    const burnedId = vertical ? 'vertical-v2' : 'wide-v2'
    try {
      applyClipMediaResult(card, vertical
        ? { vertical_url: burnedUrl, files: { vertical: burnedId } }
        : { url: burnedUrl, files: { horizontal: burnedId } },
      { wideUrl: '/wide-v2.mp4', verticalUrl: vertical ? burnedUrl : '' }, () => {})
      host.setMediaView(card, { isVertical: vertical, activeUrl: burnedUrl, wideUrl: '/wide-v2.mp4' })
      loaded.length = 0
      played.length = 0

      const nextUrl = vertical ? '/vertical-v3.mp4' : '/wide-v3.mp4'
      const nextId = vertical ? 'vertical-v3' : 'wide-v3'
      const snapshot = { ...model, className: vertical ? 'clip clip--v' : 'clip clip--h',
        mainUrl: nextUrl, mainFmt: vertical ? '9:16' : '16:9',
        footage: { vertical }, media: { ...model.media, isVertical: vertical,
          fileId: nextId, src: `${nextUrl}#t=0.1` } }
      expect(host.mediaChanged(card, snapshot)).toBe(true)
      act(() => { host.update(card, snapshot, { preserveMedia: true }) })
      expect(card.querySelector('.clip__player')).toBe(player)
      expect(player.getAttribute('src')).toBe(`${nextUrl}#t=7`)
      expect(loaded.filter(element => element === player)).toHaveLength(1)
      expect(played.filter(element => element === player)).toHaveLength(1)
    } finally {
      host.dispose(card)
      card.remove()
      load.mockRestore()
      play.mockRestore()
    }
  })
}

const islandModel = (tabs: unknown[] = []) => ({
  domKey: 'clip-1', className: 'clip clip--v', serverKey: '', candidate: '',
  runId: '', rank: 1, sourceName: '', eventSeconds: 0, words: false,
  mainUrl: '/clip.mp4', mainFmt: '9:16', tabs, activeTab: null,
  missingPanelText: '', hasExtras: false, rating: null, vote: false,
  music: {}, footage: {},
})

function Counter({ label, log }: { label: string, log: string[] }) {
  const [clicks, setClicks] = useState(0)
  useEffect(() => {
    log.push(`mount ${label}`)
    return () => { log.push(`unmount ${label}`) }
  }, [label, log])
  return <button type="button" onClick={() => setClicks(n => n + 1)}>{label} {clicks}</button>
}

it('keeps panel state across updates and releases it with the card', () => {
  const host = createClipCardShellHost()
  const log: string[] = []
  const card = host.make({ sig: 'v1', model: islandModel() })
  const mount = card.querySelector('.clip__head-mount')!
  const release = {
    beforeRelease: () => log.push(`before: ${mount.textContent}`),
    afterRelease: () => log.push(`after: ${mount.textContent || 'empty'}`),
  }

  host.mountIsland(card, 'header', mount, <Counter label="head" log={log} />, { sync: true, ...release })
  act(() => (mount.querySelector('button') as HTMLButtonElement).click())
  host.mountIsland(card, 'header', mount, <Counter label="head" log={log} />, { sync: true, ...release })
  expect(mount.textContent).toBe('head 1')

  host.dispose(card)
  expect(log).toEqual(['mount head', 'before: head 1', 'unmount head', 'after: empty'])
  expect(host.island(card, 'header')).toBeNull()
  expect(host.mountIsland(card, 'header', mount, <Counter label="late" log={log} />)).toBeNull()
})

it('unmounts a nested panel before the panel that holds its host', () => {
  const host = createClipCardShellHost()
  const log: string[] = []
  const card = host.make({ sig: 'v1', model: islandModel() })
  const media = card.querySelector('.clip__media-mount')!
  host.mountIsland(card, 'media', media, <div className="inner"><Counter label="media" log={log} /></div>,
    { sync: true, afterRelease: () => log.push('released media') })
  const inner = media.querySelector('.inner')!
  host.mountIsland(card, 'overlay', inner, <Counter label="overlay" log={log} />,
    { sync: true, beforeRelease: () => log.push(`overlay host attached: ${media.contains(inner)}`) })

  host.unmountIsland(card, 'media')
  expect(log).toEqual(['mount media', 'mount overlay', 'overlay host attached: true',
    'unmount overlay', 'unmount media', 'released media'])
  expect(host.island(card, 'overlay')).toBeNull()
  expect(media.childElementCount).toBe(0)
  host.dispose(card)
})

it('a replaced card takes its panels with it while a touched card keeps them', () => {
  const host = createClipCardShellHost()
  const log: string[] = []
  const list = document.createElement('div')
  const options = { make: host.make, dispose: host.dispose }
  const entries = (sig: string) => [
    { key: 'a', sig, model: { ...islandModel(), domKey: 'a' } },
    { key: 'b', sig, model: { ...islandModel(), domKey: 'b' } },
  ]
  const [a, b] = reconcileClips(list, entries('v1'), options)
  host.mountIsland(a!, 'header', a!.querySelector('.clip__head-mount'), <Counter label="a" log={log} />,
    { sync: true, afterRelease: () => log.push('released a') })
  host.mountIsland(b!, 'header', b!.querySelector('.clip__head-mount'), <Counter label="b" log={log} />,
    { sync: true, afterRelease: () => log.push('released b') })
  b!.dataset.touched = '1'

  const fresh = reconcileClips(list, entries('v2'), options)
  expect(fresh).toHaveLength(1)
  expect(log).toEqual(['mount a', 'mount b', 'unmount a', 'released a'])
  expect(host.island(fresh[0]!, 'header')).toBeNull()
  expect(host.island(b!, 'header')?.host.textContent).toBe('b 0')

  host.disposeAll(list)
  expect(log.slice(-2)).toEqual(['unmount b', 'released b'])
})

it('moves a panel to a new host and unmounts one kind across a list', () => {
  const host = createClipCardShellHost()
  const log: string[] = []
  const list = document.createElement('div')
  const one = host.make({ sig: 'v1', model: { ...islandModel(), domKey: 'one' } })
  const two = host.make({ sig: 'v1', model: { ...islandModel(), domKey: 'two' } })
  list.append(one, two)
  host.mountIsland(one, 'vote', one.querySelector('.clip__head-mount'), <Counter label="one" log={log} />, { sync: true })
  host.mountIsland(one, 'vote', one.querySelector('.clip__media-mount'), <Counter label="one" log={log} />, { sync: true })
  expect(one.querySelector('.clip__head-mount')!.textContent).toBe('')
  expect(one.querySelector('.clip__media-mount')!.textContent).toBe('one 0')
  host.mountIsland(two, 'vote', two.querySelector('.clip__head-mount'), <Counter label="two" log={log} />, { sync: true })
  host.mountIsland(two, 'header', two.querySelector('.clip__media-mount'), <Counter label="keep" log={log} />, { sync: true })

  host.unmountIslands(list, 'vote')
  expect(log).toEqual(['mount one', 'unmount one', 'mount one', 'mount two', 'mount keep',
    'unmount one', 'unmount two'])
  expect(host.island(two, 'header')).not.toBeNull()
  host.disposeAll(list)
})
