import type { ClipVersion } from './VersionStrip'

export interface VersionSnapshot {
  readonly versions: readonly ClipVersion[]
  readonly activeVersion: string | number | null
  readonly busy: boolean
  readonly status: string | null
  readonly error: string | null
}

export type VersionUiPatch = Partial<Pick<VersionSnapshot, 'busy' | 'status' | 'error'>>

const snapshots = new Map<string, VersionSnapshot>()
const listeners = new Map<string, Set<() => void>>()
let epoch = 0
const keyEpochs = new Map<string, number>()

function activeFrom(versions: readonly ClipVersion[]): string | number | null {
  const active = versions.find(version => version.active)
  return active?.version_id ?? active?.id ?? null
}

function createSnapshot(
  versions: readonly ClipVersion[],
  activeVersion: string | number | null,
  busy = false,
  status: string | null = null,
  error: string | null = null,
): VersionSnapshot {
  return Object.freeze({
    versions: Object.freeze([...versions]), activeVersion, busy, status, error,
  })
}

function sameVersions(left: readonly ClipVersion[], right: readonly ClipVersion[]): boolean {
  return left.length === right.length && left.every((version, index) => version === right[index])
}

function replace(key: string, next: VersionSnapshot): VersionSnapshot {
  const previous = snapshots.get(key)
  if (previous
    && previous.activeVersion === next.activeVersion
    && previous.busy === next.busy
    && previous.status === next.status
    && previous.error === next.error
    && sameVersions(previous.versions, next.versions)) return previous

  snapshots.set(key, next)
  listeners.get(key)?.forEach(listener => listener())
  return next
}

/** Initialize a clip once; later server seeds do not overwrite local state. */
export function ensure(
  key: string,
  versions: readonly ClipVersion[] = [],
  activeVersion?: string | number | null,
): VersionSnapshot {
  const existing = snapshots.get(key)
  if (existing) return existing
  return replace(key, createSnapshot(versions,
    activeVersion === undefined ? activeFrom(versions) : activeVersion))
}

/** A new card uses the server's version history and starts without request feedback. */
export function reset(
  key: string,
  versions: readonly ClipVersion[] = [],
  activeVersion?: string | number | null,
): VersionSnapshot {
  if (snapshots.has(key)) keyEpochs.set(key, (keyEpochs.get(key) ?? 0) + 1)
  return replace(key, createSnapshot(versions,
    activeVersion === undefined ? activeFrom(versions) : activeVersion))
}

/** Share a twin's local selection only when the server says its new file uses that version. */
export function freshVersionSeed(
  versions: readonly ClipVersion[],
  activeVersion: string | number | null,
  twin?: VersionSnapshot | null,
): Pick<VersionSnapshot, 'versions' | 'activeVersion'> {
  return twin && twin.activeVersion === activeVersion
    ? { versions: twin.versions, activeVersion: twin.activeVersion }
    : { versions, activeVersion }
}

/** Stable external-store snapshot; an unknown key remains uninitialized. */
export function getSnapshot(key: string): VersionSnapshot | undefined {
  return snapshots.get(key)
}

export function subscribe(key: string, listener: () => void): () => void {
  let group = listeners.get(key)
  if (!group) listeners.set(key, group = new Set())
  group.add(listener)
  return () => {
    group?.delete(listener)
    if (!group?.size) listeners.delete(key)
  }
}

/** Replace server version data and active selection for a clip. */
export function setVersions(
  key: string,
  versions: readonly ClipVersion[],
  activeVersion?: string | number | null,
): VersionSnapshot {
  const current = getSnapshot(key) ?? createSnapshot([], null)
  const active = activeVersion ?? activeFrom(versions)
  return replace(key, createSnapshot(versions, active, current.busy, current.status, current.error))
}

/** Update request feedback without disturbing version data. */
export function setUi(key: string, patch: VersionUiPatch): VersionSnapshot {
  const current = getSnapshot(key) ?? createSnapshot([], null)
  return replace(key, createSnapshot(
    current.versions, current.activeVersion,
    patch.busy ?? current.busy,
    patch.status === undefined ? current.status : patch.status,
    patch.error === undefined ? current.error : patch.error,
  ))
}

/** Forget disappeared cards and invalidate their in-flight switch responses. */
export function retain(keys: ReadonlySet<string>): void {
  for (const key of snapshots.keys()) {
    if (keys.has(key)) continue
    snapshots.delete(key)
    keyEpochs.set(key, (keyEpochs.get(key) ?? 0) + 1)
    listeners.get(key)?.forEach(listener => listener())
  }
}

/** Drop all clip snapshots and notify mounted subscribers so they can refresh. */
export function clearAll(): void {
  epoch += 1
  const keys = new Set([...snapshots.keys(), ...listeners.keys()])
  snapshots.clear()
  keyEpochs.clear()
  keys.forEach(key => listeners.get(key)?.forEach(listener => listener()))
}

/** Invalidates responses started before a run change. */
export function generation(): number { return epoch }
export function keyGeneration(key: string): number { return keyEpochs.get(key) ?? 0 }
