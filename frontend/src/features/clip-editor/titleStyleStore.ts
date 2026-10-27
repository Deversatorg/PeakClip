export type TitleValues = Record<string, unknown>
export type TitleChange = { kind: 'knob'; name: string; value: unknown }
  | { kind: 'position' | 'mode'; value: unknown }

export interface TitleStyleSnapshot {
  readonly values: Readonly<TitleValues> | null
  readonly off: boolean
}

const EMPTY: TitleStyleSnapshot = Object.freeze({ values: null, off: false })

/** Editor-owned title controls. Each clip has a stable snapshot for React. */
export class TitleStyleStore {
  private readonly states = new Map<string, TitleStyleSnapshot>()
  private readonly listeners = new Map<string, Set<() => void>>()

  getSnapshot = (key: string): TitleStyleSnapshot => this.states.get(key) ?? EMPTY
  get(key: string): Readonly<TitleValues> | undefined { return this.states.get(key)?.values ?? undefined }
  has(key: string): boolean { return this.get(key) !== undefined }
  isOff(key: string): boolean { return this.getSnapshot(key).off }

  subscribe = (key: string, listener: () => void): (() => void) => {
    let group = this.listeners.get(key)
    if (!group) this.listeners.set(key, group = new Set())
    group.add(listener)
    return () => {
      group?.delete(listener)
      if (group?.size === 0) this.listeners.delete(key)
    }
  }

  /** Server style wins over the remembered style; a baked off-mode remains local. */
  ensure(key: string, base: TitleValues | null, remembered: TitleValues | null,
    initial: unknown = null): Readonly<TitleValues> | null {
    if (this.has(key)) return this.get(key) ?? null
    if (!base) return null
    let source = initial
    if (typeof source === 'string') {
      try { source = JSON.parse(source) }
      catch { source = null }
    }
    const own = source && typeof source === 'object' ? { ...source as TitleValues } : {}
    const off = own.mode === 'off'
    if (off) delete own.mode
    const values = Object.freeze({ ...base, ...(remembered || {}), ...own })
    this.publish(key, { values, off })
    return values
  }

  set(key: string, values: TitleValues): Readonly<TitleValues> {
    const next = Object.freeze({ ...values })
    this.publish(key, { values: next, off: this.isOff(key) })
    return next
  }

  /** A chat/ML pair describes the same file, including the title-off flag. */
  copy(targetKey: string, sourceKey: string): Readonly<TitleValues> | null {
    const source = this.get(sourceKey)
    if (!source) return null
    const values = Object.freeze({ ...source })
    this.publish(targetKey, { values, off: this.isOff(sourceKey) })
    return values
  }

  merge(key: string, patch: TitleValues): Readonly<TitleValues> | null {
    const current = this.get(key)
    return current ? this.set(key, { ...current, ...patch }) : null
  }

  change(key: string, change: TitleChange): Readonly<TitleValues> | null {
    if (change.kind === 'knob') return this.merge(key, { [change.name]: change.value })
    if (change.kind === 'position' || change.kind === 'mode') return this.merge(key, { [change.kind]: change.value })
    return null
  }

  setOff(key: string, off: boolean): void {
    const current = this.getSnapshot(key)
    if (current.off !== off) this.publish(key, { values: current.values, off })
  }

  clear(): void {
    const keys = new Set([...this.states.keys(), ...this.listeners.keys()])
    this.states.clear()
    for (const key of keys) this.notify(key)
  }

  private publish(key: string, next: TitleStyleSnapshot): void {
    const previous = this.states.get(key)
    if (previous?.off === next.off && previous.values && next.values &&
      JSON.stringify(previous.values) === JSON.stringify(next.values)) return
    this.states.set(key, Object.freeze(next))
    this.notify(key)
  }

  private notify(key: string): void {
    for (const listener of this.listeners.get(key) || []) listener()
  }
}

export const titleStyleStore = new TitleStyleStore()
