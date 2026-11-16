import { beforeEach, expect, it, vi } from 'vitest'
import { createTitleBurn, type TitleBurn, type TitleBurnDeps, type TitleBurnReply } from './titleBurn'

// Вшить название одной карточки: что уходит, куда ложится ответ, что видно в
// строке статуса. Запрос и очередь — renderRequest.test.ts; на странице —
// test_title_burn_browser.cjs и test_export_browser.cjs.

function makeCard(key: string, title = 'Название') {
  const card = document.createElement('article')
  card.className = 'clip'
  card.dataset.clipKey = key
  card.innerHTML = `<input class="clip__title-input" value="${title}"><p class="clip__title-status" aria-live="polite"></p>`
  return card
}

let job: string | null
let cards: Map<string, HTMLElement>
let calls: string[]
let reply: { resolve(value: TitleBurnReply): void, reject(err: unknown): void, accepted(): void, status(s: string): void }
let links: { wideUrl?: string | null } | null
let burn: TitleBurn

const status = (card: HTMLElement) => card.querySelector('.clip__title-status')!
const input = (card: HTMLElement) => card.querySelector<HTMLInputElement>('.clip__title-input')!

beforeEach(() => {
  job = 'job-1'
  cards = new Map([['k1', makeCard('k1')], ['k2', makeCard('k2')]])
  calls = []
  links = { wideUrl: '/files/a.mp4' }
  const deps: TitleBurnDeps = {
    job: () => job,
    card: key => cards.get(key) ?? null,
    // Как twinCards страницы: у пустой карточки двойников нет.
    twins: card => card?.dataset.clipKey === 'k1' && cards.has('twin') ? [cards.get('twin')!] : [],
    title: card => input(card).value,
    links: () => links,
    recover: card => { calls.push('recover ' + card.dataset.clipKey); return null },
    validUrl: url => typeof url === 'string' && url.startsWith('/files/'),
    payload: async (card, clip) => ({ clip_url: clip.clipUrl, new_title: clip.title, key: card.dataset.clipKey }),
    submit: (payload, opts) => {
      calls.push('submit ' + JSON.stringify(payload))
      return new Promise((resolve, reject) => {
        reply = { resolve, reject, accepted: opts.onAccepted, status: opts.onStatus }
      })
    },
    busy: (card, busy) => calls.push(`busy ${card.dataset.clipKey} ${busy}`),
    apply: (card, data, title) => calls.push(`apply ${card?.dataset.clipKey} ${title} ${JSON.stringify(data)}`),
    sessionExpired: () => calls.push('signin'),
    t: (_tr, _key, fallback) => fallback,
  }
  burn = createTitleBurn(deps)
})

const until = () => vi.waitFor(() => { if (!reply) throw new Error('not sent') })

it('an empty title and a lost source link stop before the server', async () => {
  const card = cards.get('k1')!
  input(card).value = '  '
  expect(await burn.burn(card, {})).toMatchObject({ ok: false })
  expect(status(card).textContent).toBe('Название не может быть пустым')
  expect(status(card).className).toBe('clip__title-status is-error')
  input(card).value = 'Есть'
  links = { wideUrl: 'undefined' }
  expect(await burn.burn(card, {})).toMatchObject({ ok: false })
  expect(calls).toEqual(['recover k1'])
  expect(status(card).textContent).toMatch(/Ссылка на исходный клип утеряна/)
})

it('while it burns: the clock, a locked field, one request per clip; then the outcome on the card and its twin', async () => {
  vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval', 'Date'] })
  try {
    cards.set('twin', makeCard('twin'))
    const card = cards.get('k1')!
    const first = burn.burn(card, {})
    await until()
    expect(status(card).textContent).toBe('Вшиваю… 0:00')
    expect(status(card).getAttribute('aria-live')).toBe('off')
    expect(input(card).disabled).toBe(true)
    expect(card.dataset.touched).toBe('1')
    expect(burn.pending('job-1', 'k1')).toBe(true)
    vi.advanceTimersByTime(2000)
    expect(status(card).textContent).toBe('Вшиваю… 0:02')
    expect(await burn.burn(card, {}), 'a second click is not a second render').toMatchObject({ ok: false })
    reply.resolve({ music: { id: 't' }, footage: null })
    expect(await first).toMatchObject({ ok: true })
    expect(calls).toEqual([
      'busy k1 true',
      'submit {"clip_url":"/files/a.mp4","new_title":"Название","key":"k1"}',
      'apply k1 Название {"music":{"id":"t"},"footage":null}',
      'apply twin Название {"music":{"id":"t"},"footage":null}',
      'busy k1 false',
    ])
    expect(status(card).textContent).toBe('✓ Вшито в видео вместе с треком')
    expect(status(card).className).toBe('clip__title-status is-success')
    expect(status(card).getAttribute('aria-live')).toBe('polite')
    expect(input(card).disabled).toBe(false)
    expect(burn.pending('job-1', 'k1')).toBe(false)
    vi.advanceTimersByTime(5000)
    expect(status(card).textContent, 'the clock stopped').toBe('✓ Вшито в видео вместе с треком')
  } finally {
    vi.useRealTimers()
  }
})

it('leaving the page stops its burn clock while the accepted server work finishes', async () => {
  vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval', 'Date'] })
  try {
    const card = cards.get('k1')!
    const done = burn.burn(card, {})
    await until()
    expect(status(card).textContent).toBe('Вшиваю… 0:00')
    burn.dispose()
    vi.advanceTimersByTime(4000)
    expect(status(card).textContent).toBe('Вшиваю… 0:00')
    reply.resolve({})
    expect(await done).toMatchObject({ ok: false })
    expect(calls.some(call => call.startsWith('apply'))).toBe(false)
  } finally {
    vi.useRealTimers()
  }
})

it.each([
  [{ music: 1, footage: 1 }, '✓ Вшито в видео с треком и вставкой'],
  [{ footage: 1 }, '✓ Вшито в видео вместе со вставкой'],
  [{}, '✓ Вшито в видео'],
])('the outcome names what went into the file: %j', async (data, text) => {
  const card = cards.get('k2')!
  const done = burn.burn(card, {})
  await until()
  reply.resolve(data)
  await done
  expect(status(card).textContent).toBe(text)
})

it('the service queue: waiting for a GPU, running, the queue is down', async () => {
  vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval', 'Date'] })
  const card = cards.get('k1')!
  const done = burn.burn(card, {})
  await until()
  reply.accepted()
  vi.advanceTimersByTime(3000)
  vi.useRealTimers()
  expect(status(card).textContent, 'the clock stops once the queue took it').toBe('Ожидает свободного GPU…')
  reply.status('running')
  expect(status(card).textContent).toBe('Вшиваю…')
  reply.status('unavailable')
  expect(status(card).textContent).toMatch(/временно недоступна/)
  reply.resolve({})
  await done
})

it('a refusal is said in words with the raw reason as a hint; 401 asks to sign in', async () => {
  const card = cards.get('k1')!
  let done = burn.burn(card, {})
  await until()
  reply.reject(Object.assign(new Error('ffmpeg failed'), { status: 500 }))
  expect(await done).toMatchObject({ ok: false })
  expect(status(card).textContent).toBe('Ошибка вшивания: сервер не смог перекодировать видео. Подробности — в журнале сервера.')
  expect(status(card).className).toBe('clip__title-status is-error')
  expect(status(card).getAttribute('title')).toBe('ffmpeg failed')
  expect(input(card).disabled).toBe(false)
  done = burn.burn(card, {})
  await vi.waitFor(() => { if (calls.filter(c => c.startsWith('submit')).length < 2) throw new Error('not sent') })
  reply.reject(Object.assign(new Error('expired'), { status: 401 }))
  await done
  expect(calls).toContain('signin')
  expect(status(card).textContent).toBe('Ошибка вшивания: Сессия закончилась — войдите заново')
})

it('a rebuilt card gets the outcome; a new run gets nothing', async () => {
  const card = cards.get('k1')!
  card.dataset.burning = '1'
  let done = burn.burn(cards.get('k2')!, {})
  await until()
  const rebuilt = makeCard('k2')
  cards.set('k2', rebuilt)
  reply.resolve({})
  await done
  expect(status(rebuilt).textContent).toBe('✓ Вшито в видео')
  expect(calls.at(-1)).toBe('busy k2 false')

  delete card.dataset.burning
  done = burn.burn(card, {})
  await vi.waitFor(() => { if (calls.filter(c => c.startsWith('submit')).length < 2) throw new Error('not sent') })
  job = 'job-2'
  reply.resolve({})
  expect(await done).toMatchObject({ ok: false })
  expect(calls.filter(c => c.startsWith('apply'))).toHaveLength(1)
  expect(input(card).disabled, 'the old card is unlocked').toBe(false)
  expect(burn.pending('job-1', 'k1')).toBe(false)
})

it('a run that changed while the payload was being prepared sends nothing', async () => {
  const card = cards.get('k1')!
  const done = burn.burn(card, {})
  job = 'job-2'
  expect(await done).toMatchObject({ ok: false })
  expect(calls).toEqual([])
  expect(input(card).disabled).toBe(false)
})

it('a card marked burning elsewhere is busy; the mark is cleared when a rebuilt card took the result', async () => {
  const card = cards.get('k1')!
  card.dataset.burning = '1'
  expect(await burn.burn(card, {})).toMatchObject({ ok: false })
  delete card.dataset.burning
  const done = burn.burn(card, {})
  await until()
  card.dataset.burning = '1'
  cards.set('k1', makeCard('k1'))
  reply.resolve({})
  await done
  expect(card.dataset.burning).toBeUndefined()
})
