import { useCallback, useSyncExternalStore } from 'react'
import { MusicPickActions, MusicPickHeader } from './MusicSelection'

function useMusicPick(store, domKey) {
  const subscribe = useCallback(listener => store.subscribe(domKey, listener), [store, domKey])
  const snapshot = useCallback(() => store.getSnapshot(domKey), [store, domKey])
  return useSyncExternalStore(subscribe, snapshot, snapshot)
}

export function ConnectedMusicPickHeader({ store, domKey, onVolumeChange }) {
  const pick = useMusicPick(store, domKey)
  return <MusicPickHeader pick={pick} onVolumeChange={onVolumeChange} />
}

export function ConnectedMusicPickActions({ store, domKey, ...props }) {
  const pick = useMusicPick(store, domKey)
  return <MusicPickActions pick={pick} {...props} />
}
