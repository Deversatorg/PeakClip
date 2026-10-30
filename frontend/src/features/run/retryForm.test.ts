// @vitest-environment node
import { expect, it } from 'vitest'
import { DEFAULT_FORM } from './formModel'
import { retryForm } from './retryForm'

const twitch = {
  url: 'https://www.twitch.tv/videos/1', platform: 'twitch', mode: 'highlights', top: 4,
  candidate_count: 32, reranker: 'local_ml', max_duration: 60, ignore_start: 120, ignore_end: 30,
  delay_compensation: 10, refine: false, vertical: 'off', resolution: '1080p',
  dynamic_duration: true, source_credit: true,
}

it('P f52b3c1: заполняет форму сохранёнными настройками законченного прогона', () => {
  const form = retryForm('error', twitch, DEFAULT_FORM, false)!
  expect(form).toMatchObject({
    url: twitch.url, platform: 'twitch', mode: 'highlights', top: 4, candidateCount: 32,
    method: 'local_ml_only', dualCut: false, maxDuration: 60, ignoreStart: 120, ignoreEnd: 30,
    delay: 10, cutQuality: 'standard', vertical: 'off', resolution: '1080p',
    dynamicDuration: true, sourceCredit: true, seqStart: 0, seqStartText: '00:00:00',
  })
  expect(retryForm('cancelled', twitch, DEFAULT_FORM, true)).toMatchObject({ method: 'local_ml_only', dualCut: true })
  expect(retryForm('done', { ...twitch, reranker: 'off', refine: true }, DEFAULT_FORM, false))
    .toMatchObject({ method: 'off', cutQuality: 'deep' })
})

it('YouTube: последовательный режим, старт и озвучка', () => {
  const form = retryForm('error', { url: 'https://youtu.be/x', platform: 'youtube', mode: 'sequential',
    seq_start: 3723, audio_language: 'en', top: 3 }, DEFAULT_FORM, false)!
  expect(form).toMatchObject({ platform: 'youtube', mode: 'sequential', seqStart: 3723,
    seqStartText: '01:02:03', audioLanguage: 'en' })
  expect(retryForm('error', { url: 'https://www.twitch.tv/videos/1', platform: 'twitch', mode: 'sequential' },
    DEFAULT_FORM, false)?.mode).toBe('highlights')
})

it('P 26a8e73: Kick восстанавливается, его режим — нарезка лучших моментов', () => {
  expect(retryForm('error', { ...twitch, url: 'https://kick.com/video/1', platform: 'kick', mode: 'sequential' },
    DEFAULT_FORM, false)).toMatchObject({ url: 'https://kick.com/video/1', platform: 'kick', mode: 'highlights' })
})

it('staging 2026-10-30: готовый клип Twitch восстанавливается в своём режиме', () => {
  expect(retryForm('error', { url: 'https://clips.twitch.tv/Some-Clip', platform: 'twitch', mode: 'clip',
    resolution: '720p', vertical: 'auto' }, DEFAULT_FORM, false)).toMatchObject({ platform: 'twitch', mode: 'clip' })
  expect(retryForm('error', { url: 'https://kick.com/v/1', platform: 'kick', mode: 'clip' }, DEFAULT_FORM, false)?.mode)
    .toBe('highlights')
})

it('пул вне пределов метода заменяется автоматическим', () => {
  const form = retryForm('error', { ...twitch, candidate_count: 500 }, DEFAULT_FORM, false)!
  expect(form.candidateCount).toBe(24)
  expect(retryForm('error', { ...twitch, candidate_count: 7.5 }, DEFAULT_FORM, false)!.candidateCount).toBe(24)
})

it.each([
  ['идущий прогон', 'running', twitch],
  ['нет настроек', 'error', null],
  ['нет адреса', 'error', { ...twitch, url: '' }],
  ['площадка, которую запуск не принимает', 'error', { ...twitch, platform: 'vimeo' }],
] as const)('ничего не восстанавливает: %s', (_name, status, params) => {
  expect(retryForm(status, params, DEFAULT_FORM, false)).toBeNull()
})

it('пустые и нечисловые значения не затирают поля формы', () => {
  const form = retryForm('error', { url: twitch.url, platform: 'twitch', top: null, max_duration: 'x',
    ignore_start: '', reranker: 'bogus' }, DEFAULT_FORM, false)!
  expect(form).toMatchObject({ top: DEFAULT_FORM.top, maxDuration: DEFAULT_FORM.maxDuration,
    ignoreStart: DEFAULT_FORM.ignoreStart, method: DEFAULT_FORM.method })
})
