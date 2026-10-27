import { useCallback, useSyncExternalStore } from 'react'
import { formatTitleForOverlay } from '../../titleOverlay.js'
import { clipTitleStore } from './clipTitleStore'
import ConnectedVersionStrip from './ConnectedVersionStrip'

/** @param {{
 *   domKey: string,
 *   isVertical: boolean,
 *   fileId: string,
 *   bakedGrade: string,
 *   preload: 'metadata' | 'none',
 *   src: string,
 *   styleId: string,
 *   onVersionSwitch?: (versionId: string | number) => void,
 * }} props */
export default function ClipMedia({
  domKey,
  isVertical,
  fileId,
  bakedGrade,
  preload,
  src,
  styleId,
  onVersionSwitch = () => {},
}) {
  const orientation = isVertical ? 'v' : 'h'
  // The overlay shows the same title that goes into the file (clipTitleStore).
  const subscribeTitle = useCallback(listener => clipTitleStore.subscribe(domKey, listener), [domKey])
  const readTitle = useCallback(() => clipTitleStore.getSnapshot(domKey), [domKey])
  const title = useSyncExternalStore(subscribeTitle, readTitle, readTitle)

  return <div className="clip__media">
    <div className={`clip__preview-box clip__preview-box--${orientation}`} data-clip-id={domKey}>
      <video
        className={`clip__player clip__player--${orientation}`}
        data-file-id={fileId}
        data-baked-grade={bakedGrade}
        controls
        playsInline
        preload={preload}
        src={src}
      />
      <div className="clip__composite-mount" />
      <div className="clip__title-overlay" data-style={styleId} aria-hidden="true">
        <span className="clip__title-overlay-text">{formatTitleForOverlay(title.trim())}</span>
      </div>
    </div>
    <ConnectedVersionStrip domKey={domKey} onSwitch={onVersionSwitch} />
  </div>
}
