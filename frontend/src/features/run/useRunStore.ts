import { useSyncExternalStore } from 'react'
import { emptyRunState, runStore } from './runStore'

const noSubscribe = (): (() => void) => () => undefined
const noSnapshot = () => emptyRunState

/** Подписка React на то же состояние, которое читает старый интерфейс. */
export function useRunStore(enabled = true) {
  return useSyncExternalStore(
    enabled ? runStore.subscribe : noSubscribe,
    enabled ? runStore.getSnapshot : noSnapshot,
    enabled ? runStore.getSnapshot : noSnapshot,
  )
}
