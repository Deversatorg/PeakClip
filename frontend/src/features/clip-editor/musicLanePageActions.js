/* Загрузка формы звука, выбор фрагмента и головка дорожки. Плеер и список
   принадлежат странице; их действия приходят портами и читаются при вызове. */
import { musicLaneStore } from './musicLaneStore'
import { musicPicks, setMusicPick } from './musicPickStore'
import { musicLane, musicFragment, seatFragment } from './musicLanePage.js'

const MUSIC_SOURCES = { youtube: 'YouTube', soundcloud: 'SoundCloud' }

export function createMusicLanePageActions(ports) {
  const musicShapes = new Map() // `${kind}:${id}` -> Promise формы звука
  const alive = ports.alive || (() => true)

  function loadShape(kind, trackId) {
    const key = `${kind}:${trackId}`
    if (!musicShapes.has(key)) {
      const url = (kind === 'full' ? '/api/music/full/' : '/api/music/peaks/') + encodeURIComponent(trackId)
      musicShapes.set(key, ports.fetchJson(url)
        .then(data => ({ kind, id: trackId, duration: Number(data.duration) || ports.previewSeconds,
          peaks: (data.peaks || []).map(v => Math.max(0.06, Number(v) || 0)),
          title: data.title || '', source: data.source || '' }))
        .catch(err => { musicShapes.delete(key); throw err }))
    }
    return musicShapes.get(key)
  }

  function setLaneState(card, state, text) {
    musicLaneStore.set(card.dataset.clipKey, { state, text })
  }

  async function loadLaneAudio(card, pick) {
    if (!alive()) return
    const key = card.dataset.clipKey
    if (!musicLane(card) || musicLaneStore.getSnapshot(key).track === pick.id) return
    const tr = ports.currentTr()
    musicLaneStore.set(key, { track: pick.id, shape: null })
    const wantFull = await ports.musicFullAllowed()
    if (!alive() || !card.isConnected || musicLaneStore.getSnapshot(key).track !== pick.id) return
    setLaneState(card, 'loading', wantFull
      ? ports.t(tr, 'js_music_full_loading', 'Загружаю полный трек: обычно это 5–15 секунд…') : '')
    let shape = null
    if (wantFull) shape = await loadShape('full', pick.id).catch(() => null)
    if (!shape) shape = await loadShape('preview', pick.id).catch(() => null)
    // Пока ждали, выбрали другой трек или сняли выбор.
    const current = musicPicks.get(card.dataset.clipKey)
    if (!alive() || !card.isConnected || musicLaneStore.getSnapshot(key).track !== pick.id || !current || current.id !== pick.id) return
    musicLaneStore.set(key, { shape })
    const kind = shape ? shape.kind : 'preview'
    const duration = shape ? shape.duration : ports.previewSeconds
    if (current.source !== kind || current.start === undefined) {
      current.source = kind
      current.duration = duration
      seatFragment(card, current)
      ports.saveMusicPick(card, current)
    } else if (current.duration !== duration) {
      current.duration = duration
      ports.saveMusicPick(card, current)
    }
    let note
    if (!shape) note = ports.t(tr, 'js_music_shape_missing', 'Форма звука не загрузилась. Фрагмент можно выбрать на слух.')
    else if (kind === 'full') {
      note = ports.t(tr, 'js_music_full_ready', 'Полный трек, {source}: {title}')
        .replace('{source}', MUSIC_SOURCES[shape.source] || shape.source).replace('{title}', shape.title)
    } else {
      note = wantFull
        ? ports.t(tr, 'js_music_full_missing', 'Полный трек не нашёлся. Доступно превью, 30 секунд.')
        : ports.t(tr, 'js_music_preview_only', 'Превью трека, 30 секунд.')
    }
    setLaneState(card, 'ready', note)
  }

  function applyFragment(card, pick, commit) {
    const f = musicFragment(card, pick)
    pick.start = f.start
    pick.length = f.length
    pick.offset = f.offset
    if (!commit) { setMusicPick(card.dataset.clipKey, pick); return }
    ports.saveMusicPick(card, pick)
    const playing = ports.musicPlay.card === card ? ports.musicPlay.mode : null
    if (playing === 'try') { ports.stopMusic(); ports.tryOnClip(card) }
    if (playing === 'solo') { ports.stopMusic(); ports.soloFragment(card) }
  }

  function syncLaneHead() {
    const { audio, card, player, mode } = ports.musicPlay
    if (!card) return
    const pick = musicPicks.get(card.dataset.clipKey)
    if (!pick) return
    const f = musicFragment(card, pick)
    let clipAt = null, trackAt = null
    if (mode === 'try' && player) {
      clipAt = player.currentTime
      if (audio && !audio.paused) trackAt = audio.currentTime
    } else if (mode === 'solo' && audio) {
      trackAt = audio.currentTime
      clipAt = f.offset - f.start + trackAt
    }
    musicLaneStore.set(card.dataset.clipKey, { clipAt, trackAt })
  }

  return { loadShape, setLaneState, loadLaneAudio, applyFragment, syncLaneHead }
}
