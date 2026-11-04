import { flushSync } from 'react-dom'
import { footageSelectionStore } from './footageSelectionStore'
import { footageCanvasStore } from './footageCanvasStore'
import { footageLayoutKey } from './footageLayout'

export function compositeParts(card) {
  const box = card.querySelector('.clip__preview-box')
  return {
    box,
    player: card.querySelector('.clip__player'),
    canvas: box && box.querySelector('.clip__composite'),
    video: box && box.querySelector('.clip__footage'),
  }
}

/** The page supplies only effects tied to the current job and subtitle view. */
export function createFootageMediaActions({ cleanSourceUrl, applyColorPreview, applySubtitlePreview, prepareFootage }) {
  function handleVideoError(card, video) {
    const key = card.dataset.clipKey
    const current = footageSelectionStore.getSnapshot(key).pick
    if (!current || !current.ready || video.dataset.retried === current.id) return
    video.dataset.retried = current.id
    video.dataset.src = ''
    footageSelectionStore.updatePick(key, { ready: false })
    prepareFootage(card)
  }

  function swapBase(player, clean) {
    const base = player.dataset.footBase
    const at = Math.max(0.1, player.currentTime || 0)
    if (!clean) {
      if (!base) return
      delete player.dataset.footBase
      applyColorPreview(player.closest('.clip'))
      player.src = base.split('#')[0] + '#t=' + at
      player.load()
      return
    }
    if (base) return
    const current = player.getAttribute('src') || ''
    const cleanUrl = cleanSourceUrl(player.closest('.clip'), player)
    if (!cleanUrl) return
    player.dataset.footBase = current
    applyColorPreview(player.closest('.clip'))
    player.addEventListener('error', () => {
      if (player.dataset.footBase !== current) return
      delete player.dataset.footBase
      applyColorPreview(player.closest('.clip'))
      player.src = current
      player.load()
    }, { once: true })
    player.src = cleanUrl + '#t=' + at
    player.load()
  }

  function applyPreview(card) {
    const { box, player } = compositeParts(card)
    if (!box || !player) return
    const key = card.dataset.clipKey
    const state = footageSelectionStore.getSnapshot(key)
    const pick = state.pick
    const show = !!pick && card.classList.contains('clip--v') && state.burned !== footageLayoutKey(pick)
    if (!show) {
      if (!footageCanvasStore.getSnapshot(key)) return
      flushSync(() => footageCanvasStore.set(key, false))
      if (!player.dataset.liveBase) swapBase(player, false)
      applySubtitlePreview(card)
      return
    }
    flushSync(() => footageCanvasStore.set(key, true))
    swapBase(player, true)
    applySubtitlePreview(card)
  }

  return { handleVideoError, swapBase, applyPreview }
}
