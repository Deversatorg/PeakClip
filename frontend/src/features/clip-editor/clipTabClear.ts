import { normalizeSubState, type SubtitleState } from './subtitleModel'

type Card = HTMLElement
type ColorGrade = Record<string, unknown>

export interface ClipTabClearDeps {
  twinCards(card: Card): Card[]
  titleStyles: { setOff(key: string, off: boolean): void }
  subtitleStates: { get(key: string): SubtitleState | undefined }
  storeSubtitleState(card: Card, state: SubtitleState): void
  applySubtitlePreview(card: Card): void
  colorGrades: {
    get(key: string): Readonly<ColorGrade> | undefined
    set(key: string, values: ColorGrade): unknown
  }
  colorDefaults(): ColorGrade | null | undefined
  syncTwinColor(card: Card, values: Readonly<ColorGrade> | undefined): void
  applyColorPreview(card: Card): void
  isMusicPlaying(card: Card): boolean
  stopMusic(): void
  saveMusicPick(card: Card, pick: null): void
  syncMusicPick(card: Card): void
  footageSelectionStore: { setPick(key: string, pick: null): unknown }
  commitFootage(card: Card): void
  syncFootagePick(card: Card): void
  syncDownloadCta(card: Card): void
}

/** The clear button on a card tab removes that decoration from the preview.
 * Page effects are passed in so this action can later live in the editor
 * provider without another set of DOM listeners. */
export function createClipTabClear(deps: ClipTabClearDeps) {
  return (card: Card | null, id: string, button: HTMLElement | null): void => {
    const input = card?.querySelector('.clip__title-input')
    if (!card || !input) return
    const pair = [card, ...deps.twinCards(card)]
    if (id === 'title') {
      pair.forEach(one => {
        if (!one.querySelector('.clip__title-input')) return
        deps.titleStyles.setOff(one.dataset.clipKey!, true)
        one.dataset.touched = '1'
        deps.syncDownloadCta(one)
      })
    } else if (id === 'subs') {
      const previous = deps.subtitleStates.get(card.dataset.clipKey!) || normalizeSubState({})
      const next = normalizeSubState({ ...previous, enabled: false })
      pair.forEach(one => {
        deps.storeSubtitleState(one, next)
        one.dataset.touched = '1'
        deps.syncDownloadCta(one)
      })
      deps.applySubtitlePreview(card)
    } else if (id === 'color') {
      const key = card.dataset.clipKey!
      const values = deps.colorGrades.get(key)
      const fresh = deps.colorDefaults()
      if (!values || !fresh) return
      deps.colorGrades.set(key, fresh)
      card.dataset.touched = '1'
      deps.syncDownloadCta(card)
      deps.applyColorPreview(card)
      deps.syncTwinColor(card, deps.colorGrades.get(key))
    } else if (id === 'music') {
      if (deps.isMusicPlaying(card)) deps.stopMusic()
      deps.saveMusicPick(card, null)
      deps.syncMusicPick(card)
    } else if (id === 'footage') {
      deps.footageSelectionStore.setPick(card.dataset.clipKey!, null)
      deps.commitFootage(card)
      deps.syncFootagePick(card)
    }
    // The clear button disappears with its decoration; focus stays on the tab.
    const tab = card.querySelector<HTMLElement>(`.clip__tab[data-tab="${id}"]`)
    if (tab && document.activeElement === button) tab.focus()
  }
}
