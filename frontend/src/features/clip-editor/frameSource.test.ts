import { expect, it } from 'vitest'
import { frameSourceUrl } from './frameSource'

it('локальный клип — сосед *.clean.mp4 с той же меткой обновления', () => {
  expect(frameSourceUrl('/files/run/clip_1.mp4?t=17')).toBe('/files/run/clip_1.clean.mp4?t=17')
  expect(frameSourceUrl('/files/run/%D0%9A%D0%BB%D0%B8%D0%BF.mp4', 'v2'),
    'закодированное имя не перекодируется').toBe('/files/run/%D0%9A%D0%BB%D0%B8%D0%BF.clean.mp4')
})

it('подписанная ссылка хранилища — мастер с сервера, ссылка без порчи подписи', () => {
  const signed = 'https://storage.example/b/runs/7/v2/clip%20a.mp4?X-Amz-Signature=abc'
  const source = new URL(frameSourceUrl(signed, 'v2'), 'http://site')
  expect(source.pathname).toBe('/api/clips/source')
  expect(source.searchParams.get('clip')).toBe('https://storage.example/b/runs/7/v2/clip a.mp4?X-Amz-Signature=abc')
  expect(source.searchParams.get('target')).toBe('horizontal')
  expect(source.searchParams.get('v')).toBe('v2')
})

it('без ссылки — без источника', () => {
  expect(frameSourceUrl('')).toBe('')
  expect(frameSourceUrl(null)).toBe('')
})
