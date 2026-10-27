/* Этап 4, первый срез: чистые правила субтитров до переноса панели в React. */

const styles = ['tiktok_classic', 'marker_box', 'impact_caps', 'unknown', '', null, 0]
const positions = ['auto', 'bottom', 'middle', 'top', 'left', '', null, 0]
const raw = r => r.pick([
  null, undefined, false, true, 0, '', 'text', [],
  { enabled: false, style: r.pick(styles), position: r.pick(positions) },
  { enabled: r.pick([true, false, 0, null]), style: r.pick(styles), position: r.pick(positions) },
  { style: 'neon_drop', position: 'top' },
])

const version = r => r.pick([
  null, undefined, {}, { active: false, subtitles: 'off' },
  { active: true, subtitles: 'off' },
  { active: true, subtitles: { style: r.pick(styles), position: r.pick(positions) } },
  { active: true, subtitles: null },
])

export default {
  id: 9, title: 'модель субтитров', base: '5823048',
  modules: ['features/clip-editor/subtitleModel.ts'],
  functions: ['normalizeSubState', 'burnedSubtitles'],
  oldConsts: ['SUB_STYLE_IDS', 'SUB_POSITIONS', 'SUB_FONT', 'SUB_LAST_KEY'],
  sameConsts: ['SUB_STYLE_IDS', 'SUB_POSITIONS', 'SUB_FONT', 'SUB_LAST_KEY'],
  cases: {
    normalizeSubState(r) { const value = raw(r); return { args: [value] } },
    burnedSubtitles(r) {
      const versions = r.pick([
        null, undefined, [], [version(r)], [version(r), version(r)],
        [{ active: false, subtitles: 'off' }, { active: true, subtitles: { style: 'marker_box' } }],
      ])
      return { args: [versions] }
    },
  },
  mutations: [
    { id: 'subtitle-off', file: 'features/clip-editor/subtitleModel.ts',
      from: 'enabled: state.enabled !== false', to: 'enabled: true' },
    { id: 'subtitle-active-version', file: 'features/clip-editor/subtitleModel.ts',
      from: '.find(version => version.active)', to: '.find(version => !version.active)' },
  ],
}
