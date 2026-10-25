import { useCallback, useSyncExternalStore } from 'react'
import SubtitlePanel from './SubtitlePanel'

/** Reads the clip's subtitle selection directly from the editor store. */
export default function ConnectedSubtitlePanel({ store, domKey, note = '', onChange }) {
  const subscribe = useCallback(listener => store.subscribe(domKey, listener), [store, domKey])
  const snapshot = useCallback(() => store.getSnapshot(domKey), [store, domKey])
  const state = useSyncExternalStore(subscribe, snapshot, snapshot)
  return state && <SubtitlePanel state={state} note={note} onChange={onChange} />
}
