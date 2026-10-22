import { useEffect, type ReactNode } from 'react'
import { PlatformStore, platformStore, type Platform } from './platformStore'
import { PlatformContext } from './platformContext'

declare global {
  interface Window {
    setPageSource?: (platform: Platform, syncForm?: boolean) => void
    heroStageReset?: () => void
  }
}

export function PlatformProvider({ children, store = platformStore }: { children: ReactNode; store?: PlatformStore }) {
  useEffect(() => {
    const previousSetPageSource = window.setPageSource
    const previousHeroStageReset = window.heroStageReset
    window.setPageSource = store.setPlatform
    window.heroStageReset = store.resetStage
    document.body.dataset.src = store.getSnapshot()

    return () => {
      if (window.setPageSource === store.setPlatform) {
        if (previousSetPageSource) window.setPageSource = previousSetPageSource
        else delete window.setPageSource
      }
      if (window.heroStageReset === store.resetStage) {
        if (previousHeroStageReset) window.heroStageReset = previousHeroStageReset
        else delete window.heroStageReset
      }
    }
  }, [store])

  return <PlatformContext.Provider value={store}>{children}</PlatformContext.Provider>
}
