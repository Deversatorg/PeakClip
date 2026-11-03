import { useCallback, useEffect, useRef, useSyncExternalStore } from 'react'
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

/** @param {{
 *   domKey: string,
 *   isVertical: boolean,
 *   fileId: string,
 *   bakedGrade: string,
 *   preload: 'metadata' | 'none',
 *   src: string,
 *   onVersionSwitch?: (versionId: string | number) => void,
 * }} props */
export default function ClipMedia({
  domKey,
  isVertical,
  fileId,
  bakedGrade,
  preload,
  src,
  onVersionSwitch = () => {},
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
  const boxRef = useRef(/** @type {HTMLDivElement | null} */ (null))
  const playerRef = useRef(/** @type {HTMLVideoElement | null} */ (null))
  const widthLost = view.frameWidth === null
  useEffect(() => {
    if (!boxRef.current) return undefined
    return watchFrameWidth(boxRef.current, playerRef.current,
      width => titleOverlayViewStore.setFrameWidth(domKey, width))
  }, [domKey, widthLost])
  const subscribeColor = useCallback(listener => colorGradeStore.subscribe(domKey, listener), [domKey])
  const readColor = useCallback(() => colorGradeStore.getSnapshot(domKey), [domKey])
  const color = useSyncExternalStore(subscribeColor, readColor, readColor)
  const subscribePreview = useCallback(listener => colorPreviewStore.subscribe(domKey, listener), [domKey])
  const readPreview = useCallback(() => colorPreviewStore.getSnapshot(domKey), [domKey])
  const preview = useSyncExternalStore(subscribePreview, readPreview, readPreview)
  const currentBaked = preview.bakedGrade === undefined ? bakedGrade : preview.bakedGrade
  const filter = previewColorFilter(color, preview, bakedGrade)
  const overlayStyle = titleStyle.values
    ? previewVars(titleStyle.values, baseSizeFor(titleStyleMeta, styleId), view.frameWidth,
      1080, emScaleOf(titleStyleMeta, styleId))
    : {}

  return <div className="clip__media">
    <div ref={boxRef} className={`clip__preview-box clip__preview-box--${orientation}`} data-clip-id={domKey}>
      <video
        ref={playerRef}
        className={`clip__player clip__player--${orientation}`}
        data-file-id={fileId}
        data-baked-grade={currentBaked === null ? undefined : currentBaked}
        style={filter ? { filter } : undefined}
        controls
        playsInline
        preload={preload}
        src={src}
      />
      <div className="clip__composite-mount" />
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
