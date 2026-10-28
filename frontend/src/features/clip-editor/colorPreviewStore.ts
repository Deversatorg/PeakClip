export interface ColorPreviewSnapshot {
  bakedGrade: string | null | undefined
  cleanBase: boolean
}

const EMPTY: Readonly<ColorPreviewSnapshot> = Object.freeze({ bakedGrade: undefined, cleanBase: false })

/** The selected MP4's baked color and the clean-master preview mode. */
export class ColorPreviewStore {
  private readonly values = new Map<string, Readonly<ColorPreviewSnapshot>>()
  private readonly listeners = new Map<string, Set<() => void>>()

  getSnapshot = (key: string): Readonly<ColorPreviewSnapshot> => this.values.get(key) ?? EMPTY

  subscribe = (key: string, listener: () => void): (() => void) => {
    let group = this.listeners.get(key)
    if (!group) this.listeners.set(key, group = new Set())
    group.add(listener)
    return () => {
      group?.delete(listener)
      if (group?.size === 0) this.listeners.delete(key)
    }
  }

  /** A new media island always starts with its server file, even if its key was reused. */
  set(key: string, value: ColorPreviewSnapshot): void {
    const previous = this.values.get(key)
    if (previous && previous.bakedGrade === value.bakedGrade && previous.cleanBase === value.cleanBase) return
    this.values.set(key, Object.freeze({ ...value }))
    this.listeners.get(key)?.forEach(listener => listener())
  }

  setBaked(key: string, bakedGrade: string | null): void {
    this.set(key, { ...this.getSnapshot(key), bakedGrade })
  }

  setCleanBase(key: string, cleanBase: boolean): void {
    this.set(key, { ...this.getSnapshot(key), cleanBase })
  }

  retain(keys: ReadonlySet<string>): void {
    for (const key of this.values.keys()) {
      if (!keys.has(key)) this.delete(key)
    }
  }

  clearAll(): void {
    for (const key of this.values.keys()) this.delete(key)
  }

  private delete(key: string): void {
    this.values.delete(key)
    this.listeners.get(key)?.forEach(listener => listener())
  }
}

export const colorPreviewStore = new ColorPreviewStore()
