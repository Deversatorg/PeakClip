import { useContext, useEffect, useSyncExternalStore } from 'react'
import { PlatformContext } from './platformContext'
import type { Platform } from './platformStore'

export function usePlatform(): { platform: Platform; setPlatform: (platform: Platform, syncForm?: boolean) => void } {
  const store = useContext(PlatformContext)
  const platform = useSyncExternalStore(store.subscribe, store.getSnapshot, store.getServerSnapshot)
  return { platform, setPlatform: store.setPlatform }
}

export function useRegisterHeroStageReset(reset: (() => void) | null): void {
  const store = useContext(PlatformContext)
  useEffect(() => store.registerStageReset(reset), [store, reset])
}
