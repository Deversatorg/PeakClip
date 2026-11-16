// @vitest-environment node
import { expect, it } from 'vitest'
import { quotaErrorText } from './quota.js'

// Остальные отказы тарифа проверяет app/tests/test_account_ui.cjs; здесь —
// отказ, в котором сервер не прислал числа.

it('отказ по тарифу без числа — текст без числа, а не «до undefined клипов»', () => {
  const generic = quotaErrorText({ code: 'brand_new' })
  expect(quotaErrorText({ code: 'plan_clips' })).toBe(generic)
  expect(quotaErrorText({ code: 'plan_clips', allowed: 5 })).toBe('По тарифу в прогоне может быть до 5 клипов.')
  expect(quotaErrorText({ code: 'plan_clips', allowed: 5, requested: 6 })).toMatch(/до 5 клипов за прогон, а выбрано 6/)
  expect(quotaErrorText({ code: 'plan_clip_ops' })).toBe('Замены и добавления по тарифу в этом прогоне закончились.')
  expect(quotaErrorText({ code: 'plan_clip_ops', allowed: 3 })).toMatch(/до 3 замен/)
  expect(quotaErrorText({ code: 'plan_resolution', allowed: '720p' })).toBe(generic)
  expect(quotaErrorText({ code: 'plan_resolution', requested: '1080p' })).toBe(generic)
  expect(quotaErrorText({ code: 'plan_resolution', allowed: '720p', requested: '1080p' })).toMatch(/1080p .* до 720p/)
  // Не число в лимите клипов — как без числа; качество — строка, она годится.
  expect(quotaErrorText({ code: 'plan_clips', allowed: 'много', requested: 6 })).toBe(generic)
  expect(quotaErrorText({ code: 'plan_clips', allowed: 5, requested: 'undefined' }))
    .toBe('По тарифу в прогоне может быть до 5 клипов.')
  expect(quotaErrorText({ code: 'plan_clip_ops', allowed: 'undefined' }))
    .toBe('Замены и добавления по тарифу в этом прогоне закончились.')
  expect(quotaErrorText({ code: 'plan_clips', allowed: '4', requested: 6 })).toMatch(/до 4 клипов/)
  for (const code of ['plan_clips', 'plan_clip_ops', 'plan_resolution']) {
    expect(quotaErrorText({ code, allowed: null, requested: null })).not.toMatch(/undefined|null|\{n\}|\{req\}/)
  }
})
