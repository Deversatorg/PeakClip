import { useCallback, useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore } from 'react'
import { formatTitleForOverlay } from '../../titleOverlay.js'
import { baseSizeFor, emScaleOf, previewVars } from '../../titleStyle.js'
import { clipTitleStore } from './clipTitleStore'
import { clipTitleProfileStore } from './clipTitleProfileStore'
import { titleStyleStore } from './titleStyleStore'
import { titleStyleMetaStore } from './titleStyleMetaStore'
import { titleOverlayViewStore } from './titleOverlayViewStore'
import { colorGradeStore } from './colorGradeStore'
import { colorPreviewStore } from './colorPreviewStore'
import { previewColorFilter } from './previewColorFilter'
import ConnectedVersionStrip from './ConnectedVersionStrip'
import { watchFrameWidth } from './frameWidth'
import { footageCanvasStore } from './footageCanvasStore'
import FootageCanvas from './FootageCanvas.jsx'
import { clipMediaStore } from './clipMediaStore'

/** @param {{
 *   domKey: string,
 *   isVertical: boolean,
 *   fileId: string,
 *   bakedGrade: string,
 *   preload: 'metadata' | 'none',
 *   src: string,
 *   onVersionSwitch?: (versionId: string | number) => void,
 *   onFootageVideoError?: (video: HTMLVideoElement) => void,
 * }} props */
export default function ClipMedia({
  domKey,
  isVertical,
  fileId,
  bakedGrade,
  preload,
  src,
  onVersionSwitch = () => {},
  onFootageVideoError = () => {},
}) {
  const orientation = isVertical ? 'v' : 'h'
  // The overlay shows the same title that goes into the file (clipTitleStore).
  const subscribeTitle = useCallback(listener => clipTitleStore.subscribe(domKey, listener), [domKey])
  const readTitle = useCallback(() => clipTitleStore.getSnapshot(domKey), [domKey])
  const title = useSyncExternalStore(subscribeTitle, readTitle, readTitle)
  const subscribeProfile = useCallback(listener => clipTitleProfileStore.subscribe(domKey, listener), [domKey])
  const readProfile = useCallback(() => clipTitleProfileStore.getSnapshot(domKey), [domKey])
  const storedProfile = useSyncExternalStore(subscribeProfile, readProfile, readProfile)
  const styleId = storedProfile || 'tiktok_classic'
  const subscribeStyle = useCallback(listener => titleStyleStore.subscribe(domKey, listener), [domKey])
  const readStyle = useCallback(() => titleStyleStore.getSnapshot(domKey), [domKey])
  const titleStyle = useSyncExternalStore(subscribeStyle, readStyle, readStyle)
  const titleStyleMeta = useSyncExternalStore(titleStyleMetaStore.subscribe,
    titleStyleMetaStore.getSnapshot, titleStyleMetaStore.getSnapshot)
  const subscribeView = useCallback(listener => titleOverlayViewStore.subscribe(domKey, listener), [domKey])
  const readView = useCallback(() => titleOverlayViewStore.getSnapshot(domKey), [domKey])
  const view = useSyncExternalStore(subscribeView, readView, readView)
  // Кегль — от измеренной ширины плеера. Сброс вида (свежая карточка) теряет
  // ширину — тогда меряем заново.
  const [boxNode, setBoxNode] = useState(/** @type {HTMLDivElement | null} */ (null))
  const [playerNode, setPlayerNode] = useState(/** @type {HTMLVideoElement | null} */ (null))
  const widthLost = view.frameWidth === null
  useEffect(() => {
    if (!boxNode) return undefined
    return watchFrameWidth(boxNode, playerNode,
      width => titleOverlayViewStore.setFrameWidth(domKey, width))
  }, [domKey, widthLost, boxNode, playerNode])
  // Cards below the fold do not fetch their first frame until visible. The
  // stage can request it earlier; an observer must never interrupt playback.
  useEffect(() => {
    const player = playerNode
    if (!player || player.preload !== 'none') return undefined
    const load = () => {
      if (player.preload !== 'none') return
      player.preload = 'metadata'
      player.load()
    }
    if (!('IntersectionObserver' in window)) { load(); return undefined }
    const observer = new IntersectionObserver(entries => {
      if (entries.some(entry => entry.isIntersecting)) { load(); observer.disconnect() }
    }, { rootMargin: '200px' })
    observer.observe(player)
    return () => observer.disconnect()
  }, [domKey, playerNode])
  const subscribeColor = useCallback(listener => colorGradeStore.subscribe(domKey, listener), [domKey])
  const readColor = useCallback(() => colorGradeStore.getSnapshot(domKey), [domKey])
  const color = useSyncExternalStore(subscribeColor, readColor, readColor)
  const subscribePreview = useCallback(listener => colorPreviewStore.subscribe(domKey, listener), [domKey])
  const readPreview = useCallback(() => colorPreviewStore.getSnapshot(domKey), [domKey])
  const preview = useSyncExternalStore(subscribePreview, readPreview, readPreview)
  const subscribeCanvas = useCallback(listener => footageCanvasStore.subscribe(domKey, listener), [domKey])
  const readCanvas = useCallback(() => footageCanvasStore.getSnapshot(domKey), [domKey])
  const showCanvas = useSyncExternalStore(subscribeCanvas, readCanvas, readCanvas)
  const subscribeMedia = useCallback(listener => clipMediaStore.subscribe(domKey, listener), [domKey])
  const readMedia = useCallback(() => clipMediaStore.getSnapshot(domKey), [domKey])
  const currentMedia = useSyncExternalStore(subscribeMedia, readMedia, readMedia)
  const appliedToken = useRef(0)
  useLayoutEffect(() => {
    if (!playerNode || !currentMedia || appliedToken.current === currentMedia.token) return
    appliedToken.current = currentMedia.token
    playerNode.load()
    if (currentMedia.resume) playerNode.play().catch(() => {})
  }, [playerNode, currentMedia])
  const currentBaked = preview.bakedGrade === undefined ? bakedGrade : preview.bakedGrade
  const filter = previewColorFilter(color, preview, bakedGrade)
  const overlayStyle = titleStyle.values
    ? previewVars(titleStyle.values, baseSizeFor(titleStyleMeta, styleId), view.frameWidth,
      1080, emScaleOf(titleStyleMeta, styleId))
    : {}

  return <div className="clip__media">
    <div ref={setBoxNode} className={`clip__preview-box clip__preview-box--${orientation}${showCanvas ? ' has-footage' : ''}`} data-clip-id={domKey}>
      <video
        ref={setPlayerNode}
        className={`clip__player clip__player--${orientation}`}
        data-file-id={currentMedia?.fileId ?? fileId}
        data-baked-grade={currentBaked === null ? undefined : currentBaked}
        style={filter ? { filter } : undefined}
        controls={!showCanvas}
        playsInline
        tabIndex={showCanvas ? -1 : undefined}
        preload={preload}
        src={currentMedia?.src ?? src}
        onTimeUpdate={event => {
          const values = titleStyle.values
          const shownFor = values?.mode === 'static' ? Number.POSITIVE_INFINITY
            : (values ? Number(values.duration) : 2.5)
          titleOverlayViewStore.setHidden(domKey,
            event.currentTarget.currentTime > shownFor && !event.currentTarget.paused)
        }}
        onPause={() => titleOverlayViewStore.setHidden(domKey, false)}
      />
      <div className="clip__composite-mount">{showCanvas && boxNode && playerNode
        ? <FootageCanvas domKey={domKey} box={boxNode} player={playerNode}
          onVideoError={event => onFootageVideoError(event.currentTarget)} /> : null}</div>
      <div className={['clip__title-overlay', titleStyle.off && 'is-off', view.hidden && 'is-hidden']
        .filter(Boolean).join(' ')}
        data-style={styleId} data-position={titleStyle.values?.position}
        style={overlayStyle} aria-hidden="true">
        <span className="clip__title-overlay-text">{formatTitleForOverlay(title.trim())}</span>
      </div>
    </div>
    <ConnectedVersionStrip domKey={domKey} onSwitch={onVersionSwitch} />
  </div>
}
