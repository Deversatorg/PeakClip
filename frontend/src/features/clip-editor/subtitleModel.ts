/** Shared subtitle choices for the legacy panel and the React editor. */
export const SUB_STYLE_IDS = ['tiktok_classic', 'minimal_pop', 'neon_drop', 'marker_box',
  'editorial_serif', 'podcast_clean', 'beast_mode', 'impact_caps', 'tiktok_box'] as const

export const SUB_STYLE_LABEL_KEYS = {
  tiktok_classic: 'opt_sub1_n', minimal_pop: 'opt_sub2_n', neon_drop: 'opt_sub3_n',
  marker_box: 'opt_sub4_n', editorial_serif: 'opt_sub5_n', podcast_clean: 'opt_sub6_n',
  beast_mode: 'opt_sub7_n', impact_caps: 'opt_sub8_n', tiktok_box: 'opt_sub9_n',
} as const

export const SUB_POSITIONS = [
  ['auto', 'js_subs_pos_auto', 'Авто'],
  ['bottom', 'js_subs_pos_bottom', 'Внизу'],
  ['middle', 'js_subs_pos_middle', 'По центру'],
  ['top', 'js_subs_pos_top', 'Вверху'],
] as const

export const SUB_FONT = {
  tiktok_classic: '"Peakclip Title"', minimal_pop: '"Peakclip Title"',
  neon_drop: '"Peakclip Title"', marker_box: '"Peakclip Sub Marker"',
  editorial_serif: '"Peakclip Sub Editorial"',
  podcast_clean: '"Peakclip Sub Podcast"', beast_mode: '"Peakclip Sub Beast"',
  impact_caps: '"Peakclip Sub Impact"', tiktok_box: '"Peakclip Sub TikTok"',
} satisfies Record<SubtitleStyle, string>

export const SUB_LAST_KEY = 'peakclip:subs:last'

export type SubtitleStyle = typeof SUB_STYLE_IDS[number]
export type SubtitlePosition = typeof SUB_POSITIONS[number][0]
export interface SubtitleState {
  enabled: boolean
  style: SubtitleStyle
  position: SubtitlePosition
}

type SubtitleVersion = { active?: boolean; subtitles?: unknown }
type SubtitleChange = { kind: 'toggle' } | { kind: 'style'; value: string } |
  { kind: 'position'; value: string }

export function normalizeSubState(raw: unknown): SubtitleState {
  const state = raw && typeof raw === 'object' ? raw as Record<string, unknown> : {}
  return {
    enabled: state.enabled !== false,
    style: SUB_STYLE_IDS.includes(state.style as SubtitleStyle) ? state.style as SubtitleStyle : 'tiktok_classic',
    position: SUB_POSITIONS.some(([id]) => id === state.position)
      ? state.position as SubtitlePosition : 'auto',
  }
}

/** Only the active version describes what is already baked into the MP4. */
export function burnedSubtitles(versions: readonly SubtitleVersion[] | null | undefined): unknown | null {
  const active = (versions || []).find(version => version.active)
  return active ? active.subtitles || null : null
}

export function subtitlePreferenceKey(runId: string | null | undefined,
  candidateId: string | null | undefined): string {
  return runId && candidateId ? `peakclip:subs:${runId}:${candidateId}` : ''
}

export function parseSavedSubtitleState(saved: string | null): SubtitleState | null {
  if (!saved) return null
  try { return normalizeSubState(JSON.parse(saved)) }
  catch { return null }
}

export function subtitleStateFromVersion(burned: unknown, lastStyle: string): SubtitleState {
  if (burned === 'off') return normalizeSubState({ enabled: false, style: lastStyle })
  if (burned) return normalizeSubState({ enabled: true, ...(burned as object) })
  return normalizeSubState({ enabled: true, style: lastStyle, position: 'auto' })
}

export function changeSubtitleState(previous: SubtitleState, change: SubtitleChange): SubtitleState {
  if (change.kind === 'toggle') return normalizeSubState({ ...previous, enabled: !previous.enabled })
  if (change.kind === 'style') return normalizeSubState({ ...previous, enabled: true, style: change.value })
  return normalizeSubState({ ...previous, enabled: true, position: change.value })
}
