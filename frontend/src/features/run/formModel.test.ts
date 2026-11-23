// @vitest-environment node
import { describe, expect, it } from 'vitest'
import { fixture } from '../../test/fakeApi'
import { autoPool, buildJobBody, canStart, DEFAULT_FORM, jobMode, methodAvailable,
  modelTrackValue, poolBounds, reduceForm, rerankerValue, syncMethod,
  usesChatScan, validateForm, visibleParts, type RunFormState } from './formModel'

const ready = (patch: Partial<RunFormState> = {}): RunFormState => ({
  ...DEFAULT_FORM, url: 'https://twitch.tv/videos/123', platform: 'twitch',
  resolution: '720p', cutQuality: 'deep', vertical: 'off', method: 'off', candidateCount: 20, ...patch,
})

describe('площадка и режим', () => {
  it('новая форма начинает с умного отбора и автоматического кадра', () => {
    expect(DEFAULT_FORM).toMatchObject({ method: 'local_ml_only', vertical: 'auto', candidateCount: 30 })
  })
  it.each([
    ['twitch', 'highlights', true, 'highlights'],
    ['twitch', 'clip', false, 'clip'],
    ['kick', 'highlights', true, 'highlights'],
    ['kick', 'clip', true, 'highlights'],
    ['youtube', 'highlights', false, 'highlights'],
    ['youtube', 'sequential', false, 'sequential'],
    ['youtube', 'clip', false, 'highlights'],
  ] as const)('%s/%s', (platform, mode, scan, wireMode) => {
    const state = ready({ platform, mode })
    expect(usesChatScan(state)).toBe(scan)
    expect(jobMode(state)).toBe(wireMode)
    expect(visibleParts(state)).toMatchObject({
      mode: platform !== 'kick', sequential: platform === 'youtube',
      clip: platform === 'twitch', where: scan, method: scan, quality: scan,
    })
  })

  it('сбрасывает только режим, которого нет у новой площадки', () => {
    expect(reduceForm(ready({ mode: 'clip' }), { platform: 'youtube' }).mode).toBe('highlights')
    expect(reduceForm(ready({ platform: 'youtube', mode: 'sequential' }), { platform: 'kick' }).mode).toBe('highlights')
    expect(reduceForm(ready({ mode: 'highlights' }), { platform: 'kick' }).mode).toBe('highlights')
  })
})

describe('метод и допуск модели', () => {
  it.each(['local_ml', 'local_ml_only'])('%s исчезает только при явном отказе health', method => {
    expect(methodAvailable(method, false, null)).toBe(true)
    expect(methodAvailable(method, false, false)).toBe(false)
    expect(syncMethod(ready({ method: method as RunFormState['method'] }), false, false).method).toBe('off')
  })
  it('служебный метод пропадает при выключении DEV', () => {
    expect(methodAvailable('ollama', false, true)).toBe(false)
    expect(methodAvailable('heuristic', true, false)).toBe(true)
  })
  it('две группы и staged_v3 разрешены только при DEV, ML и допуске сервера', () => {
    const state = ready({ method: 'local_ml_only', dualCut: true, mlModel: 'staged_v3' })
    expect(rerankerValue(state, true)).toBe('local_ml')
    expect(rerankerValue(state, false)).toBe('local_ml_only')
    expect(modelTrackValue(state, true, { available: true, allowed: true })).toBe('staged_v3')
    expect(modelTrackValue(state, false, { available: true, allowed: true })).toBe('active')
    expect(modelTrackValue(state, true, { available: true, allowed: false })).toBe('active')
    expect(modelTrackValue({ ...state, platform: 'youtube' }, true, { available: true, allowed: true })).toBe('active')
    expect(poolBounds('local_ml', 5)).toEqual([10, 50])
  })
  it('ступень умного отбора рассчитывает пул, а чат сохраняет обычный минимум', () => {
    expect(autoPool(ready({ method: 'local_ml_only', mlDepth: 'fast' }), false)).toBe(20)
    expect(autoPool(ready({ method: 'local_ml_only', mlDepth: 'standard' }), false)).toBe(30)
    expect(autoPool(ready({ method: 'local_ml_only', mlDepth: 'max' }), false)).toBe(40)
    expect(autoPool(ready({ method: 'off', mlDepth: 'max' }), false)).toBe(20)
  })
})

describe('запуск', () => {
  it('создаёт тело как у эталона POST /api/jobs и сохраняет отсутствие дорожки', () => {
    const expected = fixture('POST /api/jobs', 'ok').request.body as Record<string, unknown>
    const state = ready({
      url: expected.url as string,
      top: expected.top as number, candidateCount: expected.candidate_count as number,
      maxDuration: expected.max_duration as number, ignoreStart: expected.ignore_start as number,
      ignoreEnd: expected.ignore_end as number, delay: expected.delay_compensation as number,
      sourceCredit: expected.source_credit as boolean, dynamicDuration: expected.dynamic_duration as boolean,
      audioLanguage: expected.audio_language as string | null,
    })
    expect(buildJobBody(state, false, null)).toEqual(expected)
    expect(JSON.parse(JSON.stringify(buildJobBody({ ...state, audioLanguage: undefined }, false, null))))
      .not.toHaveProperty('audio_language')
  })
  it('готовый Twitch-клип всегда один и не отправляет скрытый ML; YouTube не получает скрытые пропуски', () => {
    expect(buildJobBody(ready({ mode: 'clip', method: 'local_ml_only', top: 9 }), false, null))
      .toMatchObject({ top: 1, mode: 'clip', reranker: 'off' })
    expect(buildJobBody(ready({ platform: 'youtube', mode: 'sequential' }), false, null))
      .toMatchObject({ mode: 'sequential', reranker: 'off', ignore_start: 0, ignore_end: 0 })
  })
  it('проверяет ссылку, обязательные решения, пул и введённый старт по порядку', () => {
    expect(validateForm(DEFAULT_FORM, false)?.field).toBe('url')
    expect(validateForm(ready({ resolution: '' }), false)).toMatchObject({ field: 'looks', missing: ['resolution'] })
    expect(validateForm(ready({ method: 'local_ml_only', candidateCount: 5 }), false))
      .toMatchObject({ field: 'candidateCount', min: 10, max: 50 })
    expect(validateForm(ready({ platform: 'youtube', mode: 'sequential', seqStartText: '01:70:00' }), false)?.field)
      .toBe('seqStartText')
    expect(validateForm(ready({ platform: 'youtube', mode: 'sequential', seqStartText: '01:20:00' }), false))
      .toBeNull()
  })
  it('готовность требует health и отсутствия параллельного запуска/опроса и блока квоты', () => {
    const input = { healthReady: true, sending: false, watching: false, quotaBlocked: false }
    expect(canStart(input)).toBe(true)
    for (const key of ['healthReady', 'sending', 'watching', 'quotaBlocked'] as const)
      expect(canStart({ ...input, [key]: key !== 'healthReady' })).toBe(false)
  })
})

it('normalizes pilot options and builds a channel request or a standalone recording request', () => {
  const live = reduceForm({ ...DEFAULT_FORM, platform: 'kick', maxDuration: 90, vertical: 'smart' },
    { mode: 'stream', url: 'https://kick.com/demo' })
  expect(live).toMatchObject({ mode: 'stream', maxDuration: 60, resolution: '1080p', vertical: 'off' })
  expect(validateForm(live, true)).toBeNull()
  expect(buildJobBody(live, false, null)).toMatchObject({ mode: 'stream', platform: 'kick',
    density: 10, reranker: 'off', max_duration: 60, vertical: 'off' })
  expect(reduceForm(live, { platform: 'youtube' }).mode).toBe('highlights')
  const archive = { ...live, mode: 'highlights' as const, url: 'https://kick.com/demo/videos/id',
    sourceStreamJobId: 'live-id', burnSubs: true, subtitleStyle: 'tiktok_classic' }
  const body = buildJobBody(archive, false, null)
  expect(body).toMatchObject({ source_stream_job_id: 'live-id', burn_subs: true,
    subtitle_style: 'tiktok_classic', mode: 'highlights' })
  expect(body).not.toHaveProperty('density')
  expect(reduceForm(archive, { url: 'https://kick.com/demo/videos/other' }).sourceStreamJobId).toBeUndefined()
})
