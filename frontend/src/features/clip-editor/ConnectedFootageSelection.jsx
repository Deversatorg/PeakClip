import { useCallback, useSyncExternalStore } from 'react'
import FootageSelection from './FootageSelection'
import { FootageGrid } from './FootageCatalog'

function useFootageSelection(store, domKey) {
  const subscribe = useCallback(listener => store.subscribe(domKey, listener), [store, domKey])
  const getSnapshot = useCallback(() => store.getSnapshot(domKey), [store, domKey])
  return useSyncExternalStore(subscribe, getSnapshot, getSnapshot)
}

export function ConnectedFootageSelection({ store, domKey, ...props }) {
  const { pick, status } = useFootageSelection(store, domKey)
  return <FootageSelection pick={pick} status={status} {...props} />
}

export function ConnectedFootageGrid({ store, domKey, ...props }) {
  const { pick } = useFootageSelection(store, domKey)
  return <FootageGrid pickedId={pick?.id || null} {...props} />
}
