import { createContext } from 'react'
import { healthStore } from './healthStore'

export const HealthContext = createContext(healthStore)
