import { useRunStore } from './useRunStore'

/** The form uses the same owner epoch as job discovery and polling. */
export function useRunOwner() {
  const { owner, epoch } = useRunStore()
  return { owner, epoch }
}
