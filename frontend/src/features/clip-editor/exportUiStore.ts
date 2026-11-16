export type ExportFormat = string
export type ExportDetails = Readonly<{ title: string; hasUnbaked: boolean; decorNote: string }>

export type ExportUiSnapshot = Readonly<{
  href: string
  fmt: ExportFormat
  open: boolean
  busy: boolean
  batchBusy: boolean
}>

type Listener = () => void

function snapshot(href: string, fmt: ExportFormat, open: boolean, busy: boolean, batchBusy: boolean): ExportUiSnapshot {
  return Object.freeze({ href, fmt, open, busy, batchBusy })
}

/** Owns export link and menu state for each clip card. */
export class ExportUiStore {
  private readonly values = new Map<string, ExportUiSnapshot>()
  private readonly listeners = new Map<string, Set<Listener>>()
  private readonly details = new Map<string, ExportDetails>()
  private batchBusyValue = false
  private batchOwner: object | null = null

  get batchBusy(): boolean {
    return this.batchBusyValue
  }

  ensure(key: string, href: string, fmt: ExportFormat): ExportUiSnapshot {
    const current = this.values.get(key)
    if (current && current.href === href && current.fmt === fmt) return current
    const next = snapshot(href, fmt, current?.open ?? false, current?.busy ?? false, this.batchBusyValue)
    this.values.set(key, next)
    this.notify(key)
    return next
  }

  getSnapshot(key: string): ExportUiSnapshot | null {
    return this.values.get(key) ?? null
  }

  getDetails(key: string): ExportDetails | null {
    return this.details.get(key) ?? null
  }

  setDetails(key: string, title: string, hasUnbaked: boolean, decorNote: string): void {
    const current = this.details.get(key)
    if (current?.title === title && current.hasUnbaked === hasUnbaked && current.decorNote === decorNote) return
    this.details.set(key, Object.freeze({ title, hasUnbaked, decorNote }))
    this.notify(key)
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

  setLink(key: string, href: string, fmt?: ExportFormat): void {
    const current = this.values.get(key)
    if (!current) return
    const nextFmt = fmt ?? current.fmt
    if (current.href === href && current.fmt === nextFmt) return
    this.replace(key, snapshot(href, nextFmt, current.open, current.busy, this.batchBusyValue))
  }

  setOpen(key: string, open: boolean): void {
    if (open && this.batchBusyValue) return
    const current = this.values.get(key)
    if (!current || (open && current.busy)) return
    if (open) {
      for (const [otherKey, current] of this.values) {
        if (otherKey !== key && current.open) {
          this.replace(otherKey, snapshot(current.href, current.fmt, false, current.busy, this.batchBusyValue))
        }
      }
    }
    if (current.open === open) return
    this.replace(key, snapshot(current.href, current.fmt, open, current.busy, this.batchBusyValue))
  }

  setBusy(key: string, busy: boolean): void {
    const current = this.values.get(key)
    if (!current || current.busy === busy) return
    this.replace(key, snapshot(current.href, current.fmt, busy ? false : current.open, busy, this.batchBusyValue))
  }

  setBatchBusy(busy: boolean, owner?: object): void {
    if (!busy && owner && this.batchOwner !== owner) return
    if (busy && owner) this.batchOwner = owner
    if (!busy) this.batchOwner = null
    if (this.batchBusyValue === busy) return
    this.batchBusyValue = busy
    for (const [key, current] of this.values) {
      this.replace(key, snapshot(current.href, current.fmt, busy ? false : current.open, current.busy, busy))
    }
  }

  delete(key: string): boolean {
    const deleted = this.values.delete(key)
    this.details.delete(key)
    if (deleted) this.notify(key)
    return deleted
  }

  clearAll(): void {
    const wasBatchBusy = this.batchBusyValue
    const keys = [...this.values.keys()]
    this.values.clear()
    this.details.clear()
    this.batchBusyValue = false
    if (!wasBatchBusy) this.batchOwner = null
    for (const key of keys) this.notify(key)
  }

  private replace(key: string, next: ExportUiSnapshot): void {
    this.values.set(key, next)
    this.notify(key)
  }

  private notify(key: string): void {
    this.listeners.get(key)?.forEach(listener => listener())
  }
}

export const exportUiStore = new ExportUiStore()
