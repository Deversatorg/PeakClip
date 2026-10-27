import { normalizeSubState } from './subtitleModel'

/** The editor's current, normalized contribution from each decoration panel. */
export interface DecorParts {
  title: unknown | null
  subs: { style: string; position: string } | null
  color: unknown | null
  music: unknown | null
  footage: unknown | null
}

/** Decoration metadata stored on the active rendered version. */
export interface ActiveDecorVersion {
  id?: string
  version_id?: string
  active?: boolean
  subtitles?: unknown
  title_off?: boolean
  music?: unknown
  footage?: unknown
}

export interface DecorVersionHistory {
  active?: string | null
  versions?: readonly ActiveDecorVersion[] | null
}

/** The explicit active id wins over stale flags in the version list. */
export function activeDecorVersion(entry: DecorVersionHistory | null | undefined): ActiveDecorVersion | null {
  const versions = entry?.versions || []
  return versions.find(version => entry?.active && (version.version_id || version.id) === entry.active)
    || versions.find(version => version.active) || null
}

export interface BakedDecorInput {
  current: DecorParts
  activeVersion?: ActiveDecorVersion | null
  words: boolean
}

export const NO_DECOR: DecorParts = {
  title: null,
  subs: null,
  color: null,
  music: null,
  footage: null,
}

const DECOR_ORDER = ['subs', 'title', 'color', 'music', 'footage'] as const
export type DecorPart = typeof DECOR_ORDER[number]

/**
 * Reconstructs what is in the selected file. A words clip with no subtitle
 * metadata is the clean source; older clips without words retain their
 * original subtitles and only expose decorations represented by their version.
 */
export function bakedDecorParts({ current, activeVersion, words }: BakedDecorInput): DecorParts {
  const burned = activeVersion ? activeVersion.subtitles || null : null
  if (words && !burned) return { ...NO_DECOR }

  const normalizedSubs = words && burned && burned !== 'off'
    ? normalizeSubState({ enabled: true, ...(burned as object) })
    : null

  return {
    title: activeVersion?.title_off ? null : current.title,
    subs: normalizedSubs
      ? { style: normalizedSubs.style, position: normalizedSubs.position }
      : null,
    color: current.color,
    music: activeVersion?.music ? current.music : null,
    footage: activeVersion?.footage ? current.footage : null,
  }
}

/** Uses the legacy JSON serialization equality, including property ordering. */
export function sameDecor(left: DecorParts, right: DecorParts): boolean {
  return JSON.stringify(left) === JSON.stringify(right)
}

/** Returns the current decorations when they differ from the file baseline. */
export function unbakedDecorParts(current: DecorParts, baked: DecorParts | null | undefined): DecorParts | null {
  return baked && sameDecor(current, baked) ? null : baked ? current : null
}

/** First edited panel in the editor's established navigation order. */
export function firstUnbakedDecorPart(
  current: DecorParts,
  baked: DecorParts,
  availableTabs: ReadonlySet<string>,
): DecorPart | 'title' {
  return DECOR_ORDER.find(part => availableTabs.has(part) &&
    JSON.stringify(current[part]) !== JSON.stringify(baked[part]))
    || (availableTabs.has('subs') ? 'subs' : 'title')
}

/** Stores per-clip file baselines without tying ownership to card DOM. */
export class DecorBaselineStore {
  private readonly baselines = new Map<string, string>()

  set(domKey: string, baseline: DecorParts): void {
    this.baselines.set(domKey, JSON.stringify(baseline))
  }

  get(domKey: string): DecorParts | undefined {
    const serialized = this.baselines.get(domKey)
    if (serialized === undefined) return undefined
    try { return JSON.parse(serialized) as DecorParts }
    catch { return undefined }
  }

  has(domKey: string): boolean { return this.baselines.has(domKey) }

  clear(domKey?: string): void {
    if (domKey === undefined) this.baselines.clear()
    else this.baselines.delete(domKey)
  }

  getUnbaked(domKey: string, current: DecorParts): DecorParts | null {
    return unbakedDecorParts(current, this.get(domKey))
  }
}
