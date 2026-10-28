import { useCallback, useEffect, useRef, useState } from 'react'
import { useI18n } from '../../useI18n'
import { colorGradeStore } from './colorGradeStore'
import { colorPreviewStore } from './colorPreviewStore'

const VOLUME_ON_ICON = <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true"><path d="M2 6h3l4-3v10L5 10H2z" fill="currentColor"/><path d="M11 5.5a3.5 3.5 0 0 1 0 5M12.8 3.5a6 6 0 0 1 0 9" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round"/></svg>
const VOLUME_OFF_ICON = <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true"><path d="M2 6h3l4-3v10L5 10H2z" fill="currentColor"/><path d="M11 6l4 4M15 6l-4 4" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round"/></svg>
const PLAY_ICON = <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true"><path d="M4 2.5v11l9-5.5z" fill="currentColor"/></svg>
const PAUSE_ICON = <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true"><path d="M3 2h3.5v12H3zM9.5 2H13v12H9.5z" fill="currentColor"/></svg>

function readPlayer(player) {
  if (!player) return { currentTime: 0, duration: 0, paused: true, ended: false, muted: false }
  return {
    currentTime: Number.isFinite(player.currentTime) ? player.currentTime : 0,
    duration: Number.isFinite(player.duration) ? player.duration : 0,
    paused: player.paused,
    ended: player.ended,
    muted: player.muted,
  }
}

/** @param {{ domKey?: string, player: any, formatTime: any, canHearFootage: any, onFrame: any, onVideoError: any }} props */
export default function FootageComposite({ domKey, player, formatTime, canHearFootage, onFrame, onVideoError }) {
  const { t } = useI18n()
  const videoRef = useRef(null)
  const playerRef = useRef(player)
  const callbacksRef = useRef({ canHearFootage, onFrame })
  const [media, setMedia] = useState(() => readPlayer(player))
  const sync = useCallback(() => setMedia(readPlayer(player)), [player])

  useEffect(() => {
    playerRef.current = player
    callbacksRef.current = { canHearFootage, onFrame }
  }, [player, canHearFootage, onFrame])

  useEffect(() => {
    if (!player) return undefined
    const playerEvents = ['play', 'pause', 'ended', 'timeupdate', 'seeked', 'durationchange', 'volumechange', 'loadeddata']
    const onPlayerEvent = event => {
      sync()
      if (event.type === 'volumechange' && videoRef.current) {
        videoRef.current.muted = !callbacksRef.current.canHearFootage(player)
      }
      if (event.type === 'loadeddata' || event.type === 'seeked') callbacksRef.current.onFrame?.()
    }
    playerEvents.forEach(name => player.addEventListener(name, onPlayerEvent))

    const video = videoRef.current
    const onFootageFrame = () => callbacksRef.current.onFrame?.()
    video?.addEventListener('loadeddata', onFootageFrame)
    video?.addEventListener('seeked', onFootageFrame)

    const previewBox = player.parentElement
    const observer = typeof ResizeObserver === 'undefined' || !previewBox
      ? null
      : new ResizeObserver(() => callbacksRef.current.onFrame?.())
    observer?.observe(previewBox)
    return () => {
      playerEvents.forEach(name => player.removeEventListener(name, onPlayerEvent))
      video?.removeEventListener('loadeddata', onFootageFrame)
      video?.removeEventListener('seeked', onFootageFrame)
      observer?.disconnect()
      if (video) {
        video.pause()
        video.removeAttribute('src')
        video.load()
      }
    }
  }, [player, sync])

  // The clip band is drawn with the card's color filter. A paused player sends
  // no media events, so a knob change has to redraw the frame on its own.
  useEffect(() => {
    if (!domKey) return undefined
    const redraw = () => callbacksRef.current.onFrame?.()
    const stopGrade = colorGradeStore.subscribe(domKey, redraw)
    const stopPreview = colorPreviewStore.subscribe(domKey, redraw)
    return () => { stopGrade(); stopPreview() }
  }, [domKey])

  const playing = !media.paused && !media.ended
  const time = `${formatTime(media.currentTime)} / ${formatTime(media.duration)}`
  const seekValue = media.duration ? Math.round((media.currentTime / media.duration) * 1000) : 0

  const togglePlayback = () => {
    const active = playerRef.current
    if (!active) return
    if (active.paused || active.ended) active.play()?.catch?.(() => {})
    else active.pause()
    sync()
  }
  const toggleMute = () => {
    const active = playerRef.current
    if (!active) return
    active.muted = !active.muted
    if (videoRef.current) videoRef.current.muted = !callbacksRef.current.canHearFootage(active)
    sync()
  }
  const seek = event => {
    const active = playerRef.current
    if (!active || !Number.isFinite(active.duration)) return
    active.currentTime = (Number(event.currentTarget.value) / 1000) * active.duration
    sync()
    callbacksRef.current.onFrame?.()
  }

  return <>
    <video ref={videoRef} className="clip__footage" muted loop playsInline preload="auto" tabIndex={-1}
      aria-hidden="true" onError={onVideoError} />
    <canvas className="clip__composite" aria-hidden="true" onClick={togglePlayback} />
    <div className="clip__compbar">
      <button type="button" className="clip__compbtn clip__compplay" aria-label={t(playing ? 'js_foot_pause' : 'js_foot_play', playing ? 'Пауза' : 'Смотреть')}
        data-state={String(playing)} onClick={togglePlayback}>
        {playing ? PAUSE_ICON : PLAY_ICON}
      </button>
      <span className="clip__comptime">{time}</span>
      <input type="range" className="clip__compseek" min="0" max="1000" step="1" value={seekValue}
        aria-label={t('js_foot_seek', 'Перемотка')} aria-valuetext={time} onChange={seek} />
      <button type="button" className="clip__compbtn clip__compmute" aria-pressed={String(media.muted)}
        aria-label={t('js_foot_mute', 'Без звука')} data-state={String(media.muted)} onClick={toggleMute}>
        {media.muted ? VOLUME_OFF_ICON : VOLUME_ON_ICON}
      </button>
    </div>
  </>
}
