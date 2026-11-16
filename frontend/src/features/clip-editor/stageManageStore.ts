/** Доступность управления открытым клипом принадлежит странице редактора.
 * Она нужна и окну на главной, и окну истории; разные страницы не делят её. */
export interface StageManageState {
  removeVisible: boolean
  replaceVisible: boolean
  busy: boolean
}

const EMPTY: StageManageState = Object.freeze({
  removeVisible: false, replaceVisible: false, busy: false,
})

export function createStageManageStore() {
  let state = EMPTY
  const listeners = new Set<() => void>()
  const set = (next: StageManageState) => {
    if (next.removeVisible === state.removeVisible && next.replaceVisible === state.replaceVisible &&
        next.busy === state.busy) return
    state = next
    listeners.forEach(listener => listener())
  }
  return {
    getSnapshot: () => state,
    subscribe(listener: () => void) {
      listeners.add(listener)
      return () => { listeners.delete(listener) }
    },
    setVisibility(removeVisible: boolean, replaceVisible: boolean) {
      set({ ...state, removeVisible, replaceVisible })
    },
    setBusy(busy: boolean) { set({ ...state, busy }) },
    clear() { set(EMPTY) },
  }
}

export type StageManageStore = ReturnType<typeof createStageManageStore>
export const EMPTY_STAGE_MANAGE: Pick<StageManageStore, 'getSnapshot' | 'subscribe'> = {
  getSnapshot: () => EMPTY,
  subscribe: () => () => {},
}
