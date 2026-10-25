import { useCallback, useSyncExternalStore } from 'react'
import TitlePanel from './TitlePanel'

/** Reads styling and the clip's off flag from one editor-owned snapshot. */
export default function ConnectedTitlePanel({ store, domKey, ...props }) {
  const subscribe = useCallback(listener => store.subscribe(domKey, listener), [store, domKey])
  const snapshot = useCallback(() => store.getSnapshot(domKey), [store, domKey])
  const state = useSyncExternalStore(subscribe, snapshot, snapshot)
  return state.values && <TitlePanel domKey={domKey} values={state.values} off={state.off} {...props} />
}
