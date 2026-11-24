// @vitest-environment node
import { beforeEach, expect, it } from 'vitest'
import { createEditorRunSnapshot, type EditorRunSnapshotStore } from './editorRunSnapshot'
import { createRunResults, type RunReply, type RunResults } from './runResults'

let snapshot: EditorRunSnapshotStore
let results: RunResults
let log: unknown[][]

beforeEach(() => {
  snapshot = createEditorRunSnapshot()
  log = []
  results = createRunResults({
    snapshot,
    resetView: platform => log.push(['resetView', platform, snapshot.jobId]),
    clearJob: () => log.push(['clearJob', snapshot.jobId]),
    peaks: {
      setVodDuration: d => log.push(['vod', d]),
      setSignal: s => log.push(['signal', s]),
      setMoments: m => log.push(['moments', m]),
    },
    renderClips: (clips, partial) => {
      snapshot.setClips(clips, partial)
      log.push(['render', clips.map(c => c.uid), partial, snapshot.jobId])
    },
    settleRun: data => log.push(['settleRun', data.status]),
    plot: url => log.push(['plot', url]),
    banner: kind => log.push(['banner', kind]),
    noMoments: () => log.push(['noMoments']),
  })
})

const reply = (status: string, uids: string[], extra: Partial<RunReply> = {}): RunReply =>
  ({ status, clips: uids.map(uid => ({ uid })), ...extra })

it('a running reply renders a partial list only when the clip count changes', () => {
  results.snapshot('job-1', reply('running', ['a'], { run_id: 'run-1', progress: { vod: { duration: 600 }, signal: [1] } }))
  results.snapshot('job-1', reply('running', ['a']))
  results.snapshot('job-1', reply('running', ['a', 'b']))
  results.snapshot('job-1', reply('done', ['a', 'b', 'c']))
  expect(log).toEqual([
    ['vod', 600], ['signal', [1]],
    ['render', ['a'], true, 'job-1'],
    ['render', ['a', 'b'], true, 'job-1'],
  ])
  expect(results.runId).toBe('run-1')
})

it('another job clears the old cards before the new job becomes current', () => {
  results.snapshot('job-1', reply('running', ['a']))
  results.snapshot('job-2', reply('running', ['x']))
  expect(log).toEqual([
    ['render', ['a'], true, 'job-1'],
    ['clearJob', 'job-1'],
    ['render', ['x'], true, 'job-2'],
  ])
})

it('the last reply settles the rules, then renders the whole list and its banners', () => {
  results.reset({ platform: 'twitch', burnSubs: true, vertical: '9:16' })
  results.settle('job-1', reply('done', ['a'], { plot_url: '/plot.png' }))
  expect(log).toEqual([
    ['resetView', 'twitch', null],
    ['settleRun', 'done'],
    ['plot', '/plot.png'],
    ['banner', 'no_subs'],
    ['render', ['a'], false, 'job-1'],
  ])
  expect(results.wantVertical).toBe(true)
})

it('a partial run says so; a finished run without clips says there were no moments', () => {
  results.settle('job-1', reply('done', ['a'], { run_status: 'partial' }))
  results.settle('job-1', reply('done', []))
  results.settle('job-1', reply('failed', []))
  expect(log.filter(entry => entry[0] !== 'settleRun' && entry[0] !== 'plot')).toEqual([
    ['banner', 'partial'],
    ['render', ['a'], false, 'job-1'],
    ['render', [], false, 'job-1'],
    ['noMoments'],
    ['render', [], false, 'job-1'],
  ])
})

it('a partial Twitch scan explains the unavailable chat', () => {
  results.settle('job-1', reply('done', ['a'], {
    run_status: 'partial', degradation_reason: 'twitch_chat_incomplete',
  }))
  expect(log).toContainEqual(['banner', 'partial_chat'])
})

it('reset forgets the job and the clip list but keeps the partial flag for the next reply', () => {
  results.snapshot('job-1', reply('running', ['a'], { run_id: 'run-1' }))
  results.reset()
  expect(snapshot.getSnapshot()).toEqual({ jobId: null, clips: [], partial: true })
  expect([results.runId, results.vertical]).toEqual([null, 'off'])
  // After a reset the same count is a change again.
  results.snapshot('job-1', reply('running', ['a']))
  expect(log.filter(entry => entry[0] === 'render')).toHaveLength(2)
})

it('a run opened from history replaces another job and derives its format from the clips', () => {
  results.snapshot('job-1', reply('running', ['a']))
  const clips = results.openFinished('job-2', { status: 'done', run_id: 'run-2',
    clips: [{ uid: 'x' }, { uid: 'y', vertical_url: '/v.mp4' }] })
  expect(clips.map(c => c.uid)).toEqual(['x', 'y'])
  expect(log.slice(1)).toEqual([['clearJob', 'job-1'], ['settleRun', 'done']])
  expect([snapshot.jobId, results.runId, results.vertical]).toEqual(['job-2', 'run-2', 'auto'])
  results.openFinished('job-2', { status: 'done', clips: [{ uid: 'x', vertical_mode: 'native' }] })
  expect(log.filter(entry => entry[0] === 'clearJob'), 'same job keeps its cards').toHaveLength(1)
  expect([results.runId, results.vertical]).toEqual([null, 'auto'])
})

it('adds live clips to the same run without clearing the deck or drawing a VOD chart', () => {
  const data = { job: { kind: 'stream' }, progress: { moments: { found: 2 } } }
  results.snapshot('live', reply('running', ['a'], data))
  results.snapshot('live', reply('running', ['a', 'b'], data))
  results.settle('live', reply('done', ['a', 'b'], data))
  expect(results.runId).toBe('live')
  expect(log).toEqual([
    ['render', ['a'], true, 'live'],
    ['render', ['a', 'b'], true, 'live'],
    ['settleRun', 'done'], ['plot', undefined], ['render', ['a', 'b'], false, 'live'],
  ])
})
