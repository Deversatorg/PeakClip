// @vitest-environment node
import { expect, it, vi } from 'vitest'
import { readJson, tryFetch } from './http'

// Два помощника, на которых стоят запросы к клипам (clipOps.ts): сбой сети не
// роняет страницу, а ответ не в JSON не роняет разбор тела.

it('tryFetch: ответ приходит как есть, консоль молчит', async () => {
  const error = vi.spyOn(console, 'error').mockImplementation(() => undefined)
  const res = new Response('{}', { status: 200 })
  expect(await tryFetch('не должно быть', async () => res)).toBe(res)
  expect(error).not.toHaveBeenCalled()
})

it('tryFetch: обрыв сети — запись в консоли под своим заголовком и null', async () => {
  const error = vi.spyOn(console, 'error').mockImplementation(() => undefined)
  const cut = new TypeError('Failed to fetch')
  expect(await tryFetch('Заголовок', () => Promise.reject(cut))).toBeNull()
  expect(error).toHaveBeenCalledWith('Заголовок', cut)
})

it('tryFetch: то, что бросила сборка запроса, — тот же сбой, а не падение страницы', async () => {
  const error = vi.spyOn(console, 'error').mockImplementation(() => undefined)
  const broken = new Error('нет заголовков')
  expect(
    await tryFetch('Сборка', () => {
      throw broken
    }),
  ).toBeNull()
  expect(error).toHaveBeenCalledWith('Сборка', broken)
})

it('readJson: тело разбирается, а всё нечитаемое даёт null', async () => {
  expect(await readJson(new Response('{"detail":{"code":"busy"}}'))).toEqual({ detail: { code: 'busy' } })
  expect(await readJson(new Response('[1,2]'))).toEqual([1, 2])
  expect(await readJson(null), 'ответа нет').toBeNull()
  expect(await readJson(new Response('')), 'пустое тело').toBeNull()
  expect(await readJson(new Response('<html>502 Bad Gateway</html>')), 'прокси ответил страницей').toBeNull()
  expect(await readJson(new Response('{"detail":{"co')), 'обрыв на середине').toBeNull()
  expect(await readJson(new Response('null')), 'JSON null — тот же null').toBeNull()
})

it('readJson: тело читается один раз, второй вызов — null, а не исключение', async () => {
  const res = new Response('{"a":1}')
  expect(await readJson(res)).toEqual({ a: 1 })
  expect(await readJson(res)).toBeNull()
})
