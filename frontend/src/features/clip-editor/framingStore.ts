/** Shared framing state for one editor card at a time. Snapshots are immutable
 * so React subscribers can use their identity to detect changes reliably. */

export interface ManualCrop {
  x: number
  y: number
  width: number
  height: number
}

export interface FramingStatus {
  kind: string
  text: string
}

export interface FramingClip {
  vertical_used?: string | null
  vertical_template?: string | null
  versions?: readonly unknown[] | null
}

export interface FramingSnapshot {
  mode: string
  manual_crop: Readonly<ManualCrop>
  aspect_locked: boolean
  versions: readonly unknown[]
  active_version: string
  status: Readonly<FramingStatus> | null
  busy: boolean
  badge?: string
}

export type FramingPatch = Partial<Omit<FramingSnapshot, 'manual_crop' | 'versions' | 'status'>> & {
  manual_crop?: ManualCrop
  versions?: readonly unknown[]
  status?: FramingStatus | null
}

export const DEFAULT_MANUAL_CROP: Readonly<ManualCrop> = Object.freeze({
  x: 0.3418,
  y: 0,
  width: 0.3164,
  height: 1,
})

const snapshots = new Map<string, FramingSnapshot>()
const listeners = new Map<string, Set<() => void>>()
let generation = 0

/** A request started before clear() must not commit into a later job. */
export function getGeneration(): number {
  return generation
}

function immutableSnapshot(state: FramingSnapshot): FramingSnapshot {
  return Object.freeze({
    ...state,
    manual_crop: Object.freeze({ ...state.manual_crop }),
    versions: Object.freeze([...state.versions]),
    status: state.status ? Object.freeze({ ...state.status }) : null,
  })
}

function notify(key: string): void {
  listeners.get(key)?.forEach(listener => listener())
}

/** Create a card's initial state once; later card renders preserve edits. */
export function ensure(key: string, clip?: FramingClip | null): FramingSnapshot {
  const existing = snapshots.get(key)
  if (existing) return existing

  const snapshot = immutableSnapshot({
    mode: (clip && (clip.vertical_used || clip.vertical_template)) || 'auto',
    manual_crop: { ...DEFAULT_MANUAL_CROP },
    aspect_locked: true,
    versions: (clip?.versions || []) as readonly unknown[],
    active_version: 'v1',
    status: null,
    busy: false,
  })
  snapshots.set(key, snapshot)
  return snapshot
}

/** Stable React external-store snapshot; absent keys return undefined. */
export function getSnapshot(key: string): FramingSnapshot | undefined {
  return snapshots.get(key)
}

/** Legacy-friendly name for code that reads the current framing state. */
export function get(key: string): FramingSnapshot | undefined {
  return getSnapshot(key)
}

export function has(key: string): boolean {
  return snapshots.has(key)
}

/** Replace state immutably and notify subscribers only when values change. */
export function update(key: string, patch: FramingPatch): FramingSnapshot {
  const current = ensure(key)
  const next = immutableSnapshot({ ...current, ...patch })
  const sameCrop = next.manual_crop.x === current.manual_crop.x
    && next.manual_crop.y === current.manual_crop.y
    && next.manual_crop.width === current.manual_crop.width
    && next.manual_crop.height === current.manual_crop.height
  const sameStatus = next.status?.kind === current.status?.kind
    && next.status?.text === current.status?.text
  const sameVersions = next.versions.length === current.versions.length
    && next.versions.every((version, index) => version === current.versions[index])
  const same = next.mode === current.mode
    && sameCrop
    && next.aspect_locked === current.aspect_locked
    && sameVersions
    && next.active_version === current.active_version
    && sameStatus
    && next.busy === current.busy
    && next.badge === current.badge
  if (same) return current

  snapshots.set(key, next)
  notify(key)
  return next
}

export function setMode(key: string, mode: string): FramingSnapshot {
  return update(key, { mode })
}

export function setCrop(key: string, crop: ManualCrop): FramingSnapshot {
  return update(key, { manual_crop: crop })
}

export function setLocked(key: string, locked: boolean): FramingSnapshot {
  return update(key, { aspect_locked: locked })
}

export function center(key: string): FramingSnapshot {
  return update(key, { manual_crop: { ...DEFAULT_MANUAL_CROP } })
}

export function setUi(key: string, status: FramingStatus | null, busy: boolean): FramingSnapshot {
  return update(key, { status, busy })
}

export function clearUi(key: string): FramingSnapshot {
  return update(key, { status: null, busy: false })
}

export function subscribe(key: string, listener: () => void): () => void {
  let keyListeners = listeners.get(key)
  if (!keyListeners) {
    keyListeners = new Set()
    listeners.set(key, keyListeners)
  }
  keyListeners.add(listener)
  return () => {
    keyListeners?.delete(listener)
    if (!keyListeners?.size) listeners.delete(key)
  }
}

/** Clear card state and notify mounted subscribers; subscriptions remain live. */
export function clear(): void {
  generation++
  const keys = new Set([...snapshots.keys(), ...listeners.keys()])
  snapshots.clear()
  keys.forEach(notify)
}
