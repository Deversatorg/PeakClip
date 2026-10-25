import { useCallback, useSyncExternalStore } from 'react'
import MusicCatalog from './MusicCatalog'

export default function ConnectedMusicCatalog({ controller, domKey, pickedId, playingId,
  onQueryChange, onShowMore, onPick, onListen, firstCount = 10 }) {
  const subscribe = useCallback(listener => controller.subscribe(domKey, listener), [controller, domKey])
  const getSnapshot = useCallback(() => controller.getSnapshot(domKey), [controller, domKey])
  const state = useSyncExternalStore(subscribe, getSnapshot, getSnapshot)
  if (!state) return null
  const searching = state.query.trim().length >= 2
  const visible = state.showAll || searching ? state.tracks : state.tracks.slice(0, firstCount)
  return <MusicCatalog
    query={state.query} onQueryChange={onQueryChange} tracks={visible}
    pickedId={pickedId} playingId={playingId} loading={state.loading}
    error={state.error} heading={state.heading}
    sourceInfo={{ show: state.filled, updatedAt: searching ? null : state.source?.updatedAt,
      stale: searching ? false : state.source?.stale }}
    showMoreCount={state.loading || state.error ? 0 : Math.max(0, state.tracks.length - visible.length)}
    onShowMore={onShowMore} onPick={onPick} onListen={onListen}
  />
}
