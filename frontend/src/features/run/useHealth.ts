import { useContext, useSyncExternalStore } from 'react'
import { HealthContext } from './healthContext'

export function useHealth() {
  const store = useContext(HealthContext)
  return useSyncExternalStore(store.subscribe, store.getSnapshot, store.getSnapshot)
}
