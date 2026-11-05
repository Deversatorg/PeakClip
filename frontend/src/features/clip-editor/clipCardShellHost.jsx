import { createElement, Fragment, useSyncExternalStore } from 'react'
import { createPortal, flushSync } from 'react-dom'
import { createRoot } from 'react-dom/client'
import ClipCardShell from './ClipCardShell'
import { EditorSession, EditorSessionContext } from './editorSession'
import { footageCanvasStore } from './footageCanvasStore'
import { clipMediaStore } from './clipMediaStore'

/* Панели карточки, которые legacy.js ещё рисует по своим поводам. Это
   порталы внутри корня карточки, а не отдельные корни: снятие карточки
   снимает их вместе с ней, и порядок «сначала панели, потом карточка»
   больше никому не нужно помнить. */
function createIslandStore() {
  const islands = new Map()
  const listeners = new Set()
  let snapshot = []
  const publish = () => {
    snapshot = Array.from(islands.values())
    listeners.forEach(listener => listener())
  }
  return {
    islands,
    publish,
    subscribe(listener) {
      listeners.add(listener)
      return () => listeners.delete(listener)
    },
    getSnapshot: () => snapshot,
  }
}

function CardIslands({ store }) {
  const islands = useSyncExternalStore(store.subscribe, store.getSnapshot)
  return islands.map(island => createElement(Fragment, { key: island.name },
    createPortal(island.element, island.host)))
}

function releaseAll(entries, phase) {
  entries.forEach(island => island[phase]?.())
}

// The media, canvas and export stores are module-wide. A card key can outlive
// one page host while the next page mounts the same clip.
const liveOwners = new Map()

/** Mounts a React card body while the result list still owns article ordering.
 * Panels mounted with mountIsland live and die with the card.
 */
export function createClipCardShellHost(session = new EditorSession()) {
  const cards = new WeakMap()
  const owners = new Map()
  const cardTree = (model, store) => createElement(EditorSessionContext.Provider, { value: session },
    createElement(Fragment, null,
      createElement(ClipCardShell, model),
      createElement(CardIslands, { store })))

  const mediaIdentity = src => String(src || '').split(/[?#]/, 1)[0]
  const sameMedia = (previous, next) => !!(previous && next
    && mediaIdentity(previous.src) === mediaIdentity(next.src)
    && previous.isVertical === next.isVertical
    && (!next.fileId || previous.fileId === next.fileId))
  function mediaChanged(card, model) {
    const mounted = card && cards.get(card)
    const shown = mounted?.viewModel.media
    const active = mounted && clipMediaStore.getSnapshot(mounted.model.domKey)
    const previous = active && shown ? { ...shown, src: active.src, fileId: active.fileId } : shown
    const next = model?.media
    // A poll may still contain the file from before a local burn. Keep the
    // active file until the server catches up or names a third, new file.
    return !!(previous && next && !sameMedia(previous, next)
      && !sameMedia(mounted.model.media, next))
  }

  function make(entry) {
    const model = entry.model
    const previousOwner = liveOwners.get(model.domKey)
    if (previousOwner) {
      // reconcileClips mounts a new article before disposing the old one.
      // A fresh card must not render the outgoing card's live media or canvas.
      footageCanvasStore.delete(model.domKey)
      clipMediaStore.delete(model.domKey)
      if (owners.get(model.domKey) === previousOwner && previousOwner.card.deref())
        model.exportControls?.store.setOpen(model.domKey, false)
      else model.exportControls?.store.delete(model.domKey)
    }
    model.exportControls?.store.ensure(model.domKey, model.mainUrl, model.mainFmt)
    const card = document.createElement('article')
    card.className = model.className
    card.dataset.clipKey = model.domKey
    card.dataset.serverKey = model.serverKey
    card.dataset.candidate = model.candidate
    card.dataset.runId = model.runId
    card.dataset.rank = String(model.rank)
    card.dataset.srcName = model.sourceName
    card.dataset.eventSec = String(model.eventSeconds)
    card.dataset.words = model.words ? '1' : ''
    card.dataset.clipSig = entry.sig
    const root = createRoot(card)
    const store = createIslandStore()
    flushSync(() => root.render(cardTree(model, store)))
    cards.set(card, { root, store, model, viewModel: model })
    const owner = { card: new WeakRef(card), exportStore: model.exportControls?.store }
    owners.set(model.domKey, owner)
    liveOwners.set(model.domKey, owner)
    return card
  }

  /** Refresh a retained card's server model without replacing its article,
   * video island, or locally edited stores. The result loop needs the new
   * panel hosts immediately after this call. */
  function update(card, model, { preserveMedia = false } = {}) {
    const mounted = card && cards.get(card)
    if (!mounted) return false
    // A touched card keeps its original video island and active file links.
    // Until media itself is refreshed, the shell must describe that same file.
    const classes = new Set(model.className.split(/\s+/))
    let viewModel = model
    const changedFile = preserveMedia && mediaChanged(card, model)
    const player = changedFile ? card.querySelector('.clip__player') : null
    const at = player?.currentTime || 0
    const wasPaused = player?.paused ?? true
    if (preserveMedia) {
      const original = mounted.viewModel
      const originalClasses = new Set(original.className.split(/\s+/))
      const retainedWideFiles = changedFile ? [] : (original.extras?.files || []).filter(file => file.kind === 'wide')
      const extras = model.extras && !changedFile ? {
        ...model.extras,
        files: [...retainedWideFiles, ...(model.extras.files || []).filter(file => file.kind !== 'wide')],
      } : model.extras
      if (!changedFile) {
        classes.delete('clip--v')
        classes.delete('clip--h')
        classes.add(originalClasses.has('clip--v') ? 'clip--v' : 'clip--h')
      }
      viewModel = {
        ...model,
        className: [...classes].join(' '),
        mainUrl: changedFile ? model.mainUrl : original.mainUrl,
        mainFmt: changedFile ? model.mainFmt : original.mainFmt,
        media: changedFile ? model.media : original.media,
        footage: { ...model.footage, vertical: changedFile ? model.footage.vertical : original.footage.vertical },
        extras,
        hasExtras: model.hasExtras || retainedWideFiles.length > 0,
        header: model.header && original.header ? {
          ...model.header,
          candidateId: original.header.candidateId,
          runId: original.header.runId,
        } : model.header,
      }
    }
    card.classList.toggle('clip--v', classes.has('clip--v'))
    card.classList.toggle('clip--h', classes.has('clip--h'))
    card.classList.toggle('clip--hero', classes.has('clip--hero'))
    card.dataset.serverKey = preserveMedia ? mounted.model.serverKey : model.serverKey
    card.dataset.candidate = preserveMedia ? mounted.model.candidate : model.candidate
    card.dataset.runId = preserveMedia ? mounted.model.runId : model.runId
    card.dataset.rank = String(model.rank)
    card.dataset.srcName = model.sourceName
    card.dataset.eventSec = String(model.eventSeconds)
    card.dataset.words = model.words ? '1' : ''
    flushSync(() => {
      if (changedFile && player) {
        delete player.dataset.footBase
        delete player.dataset.liveBase
        clipMediaStore.set(mounted.model.domKey,
          String(model.media.src).split('#')[0] + '#t=' + Math.max(0.1, at),
          model.media.fileId || player.dataset.fileId || '', !wasPaused)
      }
      mounted.root.render(cardTree(viewModel, mounted.store))
    })
    mounted.viewModel = viewModel
    if (changedFile) {
      mounted.model = { ...mounted.model, className: viewModel.className,
        mainUrl: viewModel.mainUrl, mainFmt: viewModel.mainFmt,
        media: viewModel.media, footage: viewModel.footage }
    }
    return true
  }

  /** A burn may introduce a vertical file without a new job snapshot. Keep
   * the mounted video's source, shell orientation, export and footage panel
   * on one view of that file until the server catches up. */
  function setMediaView(card, { isVertical, activeUrl, wideUrl }) {
    const mounted = card && cards.get(card)
    if (!mounted || !activeUrl) return false
    const previous = mounted.viewModel
    const classes = new Set(previous.className.split(/\s+/))
    classes.delete('clip--v')
    classes.delete('clip--h')
    classes.add(isVertical ? 'clip--v' : 'clip--h')
    const files = (previous.extras?.files || []).filter(file => file.kind !== 'wide')
    if (isVertical && wideUrl) files.unshift({ url: wideUrl, label: '16:9', kind: 'wide' })
    const extras = previous.extras && { ...previous.extras, files }
    const viewModel = {
      ...previous,
      className: [...classes].join(' '),
      mainUrl: activeUrl,
      mainFmt: isVertical ? '9:16' : '16:9',
      media: previous.media && { ...previous.media, isVertical, src: activeUrl,
        fileId: clipMediaStore.getSnapshot(previous.domKey)?.fileId || previous.media.fileId },
      footage: { ...previous.footage, vertical: isVertical },
      extras,
      hasExtras: !!(extras && (extras.description || extras.rows.length || files.length || previous.rating)),
    }
    card.classList.toggle('clip--v', isVertical)
    card.classList.toggle('clip--h', !isVertical)
    mounted.viewModel = viewModel
    flushSync(() => mounted.root.render(cardTree(viewModel, mounted.store)))
    return true
  }

  function commit(store, sync) {
    if (sync) flushSync(store.publish)
    else store.publish()
  }

  /** Mount or update one panel inside the card. A new host replaces the old
   * island; beforeRelease runs while the panel is still mounted, afterRelease
   * after it is gone. Returns the island record, or null for a released card.
   */
  function mountIsland(card, name, host, element, options = {}) {
    const mounted = card && cards.get(card)
    if (!mounted || !host) return null
    let island = mounted.store.islands.get(name)
    if (island && island.host !== host) {
      unmountIsland(card, name)
      island = null
    }
    if (!island) {
      island = { name, host }
      mounted.store.islands.set(name, island)
    }
    island.element = element
    island.beforeRelease = options.beforeRelease
    island.afterRelease = options.afterRelease
    commit(mounted.store, options.sync)
    return island
  }

  function island(card, name) {
    return (card && cards.get(card)?.store.islands.get(name)) || null
  }

  function unmountIsland(card, name) {
    const mounted = card && cards.get(card)
    const target = mounted?.store.islands.get(name)
    if (!target) return
    // A panel may sit inside another panel's markup (the footage canvas lives
    // in the player). The inner one goes first, while its host still exists.
    const inner = Array.from(mounted.store.islands.values())
      .filter(other => other !== target && target.host.contains(other.host))
    inner.forEach(other => unmountIsland(card, other.name))
    target.beforeRelease?.()
    mounted.store.islands.delete(name)
    flushSync(mounted.store.publish)
    target.afterRelease?.()
  }

  function unmountIslands(list, name) {
    list?.querySelectorAll('.clip').forEach(card => unmountIsland(card, name))
  }

  function dispose(card) {
    const mounted = cards.get(card)
    if (!mounted) return
    const key = mounted.model.domKey
    const ownsKey = liveOwners.get(key)?.card.deref() === card
    const islands = Array.from(mounted.store.islands.values())
    releaseAll(islands, 'beforeRelease')
    mounted.root.unmount()
    mounted.store.islands.clear()
    cards.delete(card)
    if (owners.get(key)?.card.deref() === card) owners.delete(key)
    if (ownsKey) {
      liveOwners.delete(key)
      footageCanvasStore.delete(key)
      clipMediaStore.delete(key)
      // reconcileClips makes the replacement before disposing its old article.
      // The old article must not delete the replacement's export snapshot.
      mounted.model.exportControls?.store.delete(key)
    }
    releaseAll(islands, 'afterRelease')
  }

  function disposeAll(list) {
    list?.querySelectorAll('.clip').forEach(dispose)
  }

  function disposeOwned() {
    for (const [key, owner] of owners) {
      const card = owner.card.deref()
      if (card && cards.has(card)) dispose(card)
      else {
        owners.delete(key)
        if (liveOwners.get(key) === owner) {
          liveOwners.delete(key)
          footageCanvasStore.delete(key)
          clipMediaStore.delete(key)
          owner.exportStore?.delete(key)
        }
      }
    }
  }

  return { make, update, setMediaView, mediaChanged, dispose, disposeAll, disposeOwned,
    mountIsland, island, unmountIsland, unmountIslands }
}
