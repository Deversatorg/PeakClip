import type { ReactNode } from 'react'
import { HealthStore, healthStore } from './healthStore'
import { HealthContext } from './healthContext'

export function HealthProvider({ children, store = healthStore }: { children: ReactNode; store?: HealthStore }) {
  return <HealthContext.Provider value={store}>{children}</HealthContext.Provider>
}
