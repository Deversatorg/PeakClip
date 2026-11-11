import { createContext, useContext } from 'react'

export type ClipKey = string

export interface EditorSessionSnapshot {
  readonly clipKeys: readonly ClipKey[]
  readonly selectedKey: ClipKey | null
  readonly count: number
  /** Открытая вкладка инспектора; null — все свёрнуты. Одна на окно: следующий
   *  клип и повторное открытие показывают ту, на которой человек остановился. */
  readonly tab: string | null
}

function freezeKeys(keys: readonly ClipKey[]): readonly ClipKey[] {
  return Object.freeze([...keys])
}

function makeSnapshot(
  clipKeys: readonly ClipKey[],
  selectedKey: ClipKey | null,
  tab: string | null = null,
): EditorSessionSnapshot {
  return Object.freeze({ clipKeys, selectedKey, count: clipKeys.length, tab })
}

export class EditorSession {
  private listeners = new Set<() => void>()
  private snapshot: EditorSessionSnapshot

  constructor(clipKeys: readonly ClipKey[] = []) {
    this.assertUnique(clipKeys)
    this.snapshot = makeSnapshot(freezeKeys(clipKeys), null)
  }

  getSnapshot = (): EditorSessionSnapshot => this.snapshot

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener)
    return () => this.listeners.delete(listener)
  }

  open(key: ClipKey): boolean {
    if (!this.snapshot.clipKeys.includes(key)) return false
    if (this.snapshot.selectedKey !== key) this.update(this.snapshot.clipKeys, key)
    return true
  }

  /** Открыть вкладку (null — свернуть все). */
  selectTab(tab: string | null): void {
    if (this.snapshot.tab === tab) return
    this.snapshot = makeSnapshot(this.snapshot.clipKeys, this.snapshot.selectedKey, tab)
    for (const listener of this.listeners) listener()
  }

  /** Щелчок по кнопке вкладки: открыть, а повторный — свернуть. */
  toggleTab(tab: string): void {
    this.selectTab(this.snapshot.tab === tab ? null : tab)
  }

  close(): void {
    if (this.snapshot.selectedKey !== null) this.update(this.snapshot.clipKeys, null)
  }

  step(delta: number): void {
    const { clipKeys, selectedKey } = this.snapshot
    const currentIndex = selectedKey === null ? -1 : clipKeys.indexOf(selectedKey)
    if (currentIndex < 0 || clipKeys.length === 0 || !Number.isInteger(delta)) return
    const nextIndex = ((currentIndex + delta) % clipKeys.length + clipKeys.length) % clipKeys.length
    const nextKey = clipKeys[nextIndex]
    if (nextKey !== undefined && nextKey !== selectedKey) this.update(clipKeys, nextKey)
  }

  replaceClips(clipKeys: readonly ClipKey[]): void {
    this.assertUnique(clipKeys)
    const previous = this.snapshot
    if (previous.clipKeys.length === clipKeys.length &&
      previous.clipKeys.every((key, index) => key === clipKeys[index])) return

    const selectedKey = previous.selectedKey !== null && clipKeys.includes(previous.selectedKey)
      ? previous.selectedKey
      : null
    this.update(freezeKeys(clipKeys), selectedKey)
  }

  private update(clipKeys: readonly ClipKey[], selectedKey: ClipKey | null): void {
    this.snapshot = makeSnapshot(clipKeys, selectedKey, this.snapshot.tab)
    for (const listener of this.listeners) listener()
  }

  private assertUnique(clipKeys: readonly ClipKey[]): void {
    if (new Set(clipKeys).size !== clipKeys.length) {
      throw new Error('Clip keys must be unique')
    }
  }
}

export const EditorSessionContext = createContext<EditorSession | null>(null)

export function useEditorSession(): EditorSession {
  const session = useContext(EditorSessionContext)
  if (!session) throw new Error('Clip card is outside its editor session')
  return session
}
