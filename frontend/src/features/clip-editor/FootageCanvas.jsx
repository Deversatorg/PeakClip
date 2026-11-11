import { useCallback, useLayoutEffect, useRef, useSyncExternalStore } from 'react'
import FootageComposite from './FootageComposite.jsx'
import { footageSelectionStore } from './footageSelectionStore'
import { colorGradeStore } from './colorGradeStore'
import { colorPreviewStore } from './colorPreviewStore'
import { previewColorFilter } from './previewColorFilter'
import { FootagePreviewAdapter } from '../../shared/media/footagePreview'
import { clock } from '../../shared/format/clock'

/** The composite belongs to the player tree. The adapter still owns canvas
 * drawing and media synchronization until the page bridge is removed. */
export default function FootageCanvas({ domKey, box, player, onVideoError }) {
  const adapter = useRef(null)
  const subscribePick = useCallback(listener => footageSelectionStore.subscribe(domKey, listener), [domKey])
  const readPick = useCallback(() => footageSelectionStore.getSnapshot(domKey), [domKey])
  const selection = useSyncExternalStore(subscribePick, readPick, readPick)
  const draw = useCallback(() => adapter.current?.draw(), [])

  useLayoutEffect(() => {
    if (!box || !player) return undefined
    const canvas = box.querySelector('.clip__composite')
    const video = box.querySelector('.clip__footage')
    if (!canvas || !video) return undefined
    const current = new FootagePreviewAdapter({
      box, player, canvas, video,
      getPick: () => footageSelectionStore.getSnapshot(domKey).pick,
      getGradeFilter: () => previewColorFilter(colorGradeStore.getSnapshot(domKey),
        colorPreviewStore.getSnapshot(domKey)) || 'none',
      thumbUrl: id => `/api/footage/${encodeURIComponent(id)}/thumb`,
    })
    adapter.current = current
    current.update()
    return () => { adapter.current = null; current.dispose() }
  }, [box, player, domKey])

  useLayoutEffect(() => { adapter.current?.update() }, [selection])

  return <FootageComposite domKey={domKey} player={player} formatTime={clock}
    canHearFootage={active => !active.muted && !!(footageSelectionStore.getSnapshot(domKey).pick?.volume > 0)}
    onFrame={draw} onVideoError={onVideoError} />
}
