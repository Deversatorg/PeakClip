export type ColorGrade = Record<string, unknown>

type Listener = () => void

function cloneValue<T>(value: T): T {
  if (Array.isArray(value)) return value.map(cloneValue) as T
  if (value && typeof value === 'object') {
    const copy: Record<string, unknown> = {}
    for (const [key, child] of Object.entries(value as Record<string, unknown>)) {
      copy[key] = cloneValue(child)
    }
    return copy as T
  }
  return value
}

function freezeValue<T>(value: T): T {
  if (value && typeof value === 'object' && !Object.isFrozen(value)) {
    for (const child of Object.values(value as Record<string, unknown>)) freezeValue(child)
    Object.freeze(value)
  }
  return value
}

/** Owns one immutable color grade snapshot per clip key. */
export class ColorGradeStore {
  private readonly values = new Map<string, Readonly<ColorGrade>>()
  private readonly listeners = new Map<string, Set<Listener>>()

  get(key: string): Readonly<ColorGrade> | undefined {
    return this.values.get(key)
  }

  has(key: string): boolean {
    return this.values.has(key)
  }

  /** React external-store snapshot: the same object is returned until changed. */
  getSnapshot(key: string): Readonly<ColorGrade> | null {
    return this.values.get(key) ?? null
  }

  set(key: string, values: ColorGrade): Readonly<ColorGrade> {
    const snapshot = freezeValue(cloneValue(values))
    this.values.set(key, snapshot)
    this.notify(key)
    return snapshot
  }

  change(key: string, name: string, value: unknown): Readonly<ColorGrade> {
    return this.set(key, { ...(this.values.get(key) ?? {}), [name]: value })
  }

  reset(key: string, defaults: ColorGrade): Readonly<ColorGrade> {
    return this.set(key, defaults)
  }

  delete(key: string): boolean {
    const deleted = this.values.delete(key)
    if (deleted) this.notify(key)
    return deleted
  }

  retain(keys: ReadonlySet<string>): void {
    for (const key of this.values.keys()) {
      if (!keys.has(key)) this.delete(key)
    }
  }

  clear(): void {
    const keys = new Set([...this.values.keys(), ...this.listeners.keys()])
    this.values.clear()
    for (const key of keys) this.notify(key)
  }

  subscribe(key: string, listener: Listener): () => void {
    let listeners = this.listeners.get(key)
    if (!listeners) this.listeners.set(key, listeners = new Set())
    listeners.add(listener)
    return () => {
      listeners!.delete(listener)
      if (listeners!.size === 0) this.listeners.delete(key)
    }
  }

  private notify(key: string): void {
    this.listeners.get(key)?.forEach(listener => listener())
  }
}

export const colorGradeStore = new ColorGradeStore()
