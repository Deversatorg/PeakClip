import { afterEach, beforeEach, expect, it } from 'vitest'
import { DecorBaselineStore } from './decorModel'
import { createDecorActions, type DecorActions } from './decorActions'

let log: unknown[][]
let baselines: DecorBaselineStore
let grades: Map<string, Record<string, unknown>>
let titles: Map<string, string>
let off: Set<string>
let music: Map<string, Record<string, unknown>>
let burns: boolean | null
let openKey: string | null
let frames: (() => void)[]
let actions: DecorActions

/** Карточка страницы: поле названия, вкладки и ссылка на файл. */
function card(key: string, { candidate = key, words = false, tabs = ['title', 'color'], url = `/f/${key}.mp4` } = {}) {
  const node = document.createElement('div')
  node.className = 'clip'
  node.dataset.clipKey = key
  node.dataset.candidate = candidate
  node.dataset.url = url
  if (words) node.dataset.words = '1'
  node.innerHTML = `<input class="clip__title-input" data-clip-id="${key}">` +
    tabs.map(tab => `<button class="clip__tab" data-tab="${tab}"></button>`).join('')
  let list = document.getElementById('clipsList')
  if (!list) {
    list = document.createElement('div')
    list.id = 'clipsList'
    document.body.appendChild(list)
  }
  list.appendChild(node)
  return node
}
const name = (node: HTMLElement) => node.dataset.clipKey

beforeEach(() => {
  // jsdom не прокручивает: openTab зовёт scrollIntoView у кнопки вкладки.
  Element.prototype.scrollIntoView ??= () => undefined
  log = []
  baselines = new DecorBaselineStore()
  grades = new Map()
  titles = new Map()
  off = new Set()
  music = new Map()
  burns = null
  openKey = null
  frames = []
  actions = createDecorActions({
    baselines,
    exportUi: {
      setOpen: (key, open) => log.push(['menu', key, open]),
      setDetails: (key, title, unbaked, note) => log.push(['details', key, title, unbaked, note]),
      setBusy: (key, busy) => log.push(['busy', key, busy]),
    },
    colorGrade: key => grades.get(key),
    subtitles: () => ({ enabled: true, style: 'tiktok_classic', position: 'bottom' }),
    musicPick: key => music.get(key) as never,
    musicBurns: () => burns,
    title: node => titles.get(name(node)!) ?? '',
    titleOff: key => off.has(key),
    titleStyle: () => ({ size: 1 }),
    profile: () => 'tiktok_classic',
    footage: () => null,
    versions: () => null,
    fileLinks: node => ({ wideUrl: node.dataset.url }),
    isOpen: key => key === openKey,
    previewSubtitles: node => log.push(['preview', name(node)]),
    cards: () => document.querySelectorAll<HTMLElement>('#clipsList .clip'),
    twins: node => [...document.querySelectorAll<HTMLElement>('#clipsList .clip')]
      .filter(other => other !== node && other.dataset.candidate === node.dataset.candidate),
    selectTab: tab => log.push(['select', tab]),
    tabOpened: (node, tab) => log.push(['opened', name(node), tab]),
    reducedMotion: () => true,
    frame: fn => { frames.push(fn); return frames.length },
    language: () => 'ru',
    t: (_tr, _key, fallback) => fallback,
    subStyleName: (_tr, style) => `«${style}»`,
    subPositionName: (_tr, position) => position === 'bottom' ? 'Внизу' : position,
  })
})
afterEach(() => { document.body.innerHTML = '' })

it('что ушло бы в файл: заголовок, если не убран; цвет, если сдвинут; музыка, если сервер её вшивает', () => {
  const a = card('a', { words: true })
  expect(actions.parts(a)).toEqual({ title: null, subs: { style: 'tiktok_classic', position: 'bottom' },
    color: null, music: null, footage: null })

  titles.set('a', '  Гол  ')
  grades.set('a', { brightness: 0.0005, contrast: 1, saturation: 1, gamma: 1 })
  music.set('a', { id: 't1', source: 's', start: 0, length: 10, offset: 0, volume: 1, clipVolume: 1 })
  expect(actions.parts(a)).toMatchObject({ title: { text: 'Гол', style: { size: 1 }, profile: 'tiktok_classic' },
    color: null, music: ['t1', 's', 0, 10, 0, 1, 1] })

  grades.set('a', { brightness: 0.2 })
  off.add('a')
  burns = false
  expect(actions.parts(a)).toMatchObject({ title: null, color: { brightness: 0.2 }, music: null })
})

it('вшито = снимок при markBaked; расхождение видно, пока его не вшили; подпись под кнопкой', () => {
  const a = card('a')
  expect(actions.unbaked(a), 'снимка ещё нет').toBeNull()
  actions.markBaked(a)
  expect(log).toEqual([['details', 'a', '', false, '']])

  titles.set('a', 'Гол')
  grades.set('a', { brightness: 0.3 })
  log = []
  actions.syncCta(a)
  expect(log).toEqual([['details', 'a', 'Гол', true, 'В файл ляжет: заголовок · цвет']])
})

it('подпись перечисляет субтитры словами; пустое оформление — чистый клип', () => {
  const a = card('a', { words: true })
  baselines.set('a', { title: { text: 'x' }, subs: null, color: null, music: null, footage: null })
  actions.syncDetails(a)
  expect(log.at(-1)).toEqual(['details', 'a', '', true, 'В файл ляжет: субтитры: «tiktok_classic», внизу'])
})

it('кнопка «Скачать»: открытой карточке — превью субтитров; во время прожига и приёма ответа — по-разному', () => {
  const a = card('a')
  openKey = 'a'
  actions.syncCta(a)
  expect(log[0]).toEqual(['preview', 'a'])

  log = []
  a.dataset.settling = '1'
  actions.syncCta(a)
  expect(log.map(entry => entry[0]), 'ответ прожига ещё раскладывается — превью не трогаем').toEqual(['details'])

  log = []
  delete a.dataset.settling
  actions.setBusy(a, true)
  expect(a.dataset.burning).toBe('1')
  actions.syncCta(a)
  expect(log, 'занятая кнопка не пересчитывается').toEqual([['menu', 'a', false], ['busy', 'a', true]])

  log = []
  actions.setBusy(a, false)
  expect(a.dataset.burning).toBeUndefined()
  expect(log.map(entry => entry[0])).toEqual(['busy', 'preview', 'details'])
})

it('карточка вне страницы или без поля названия подпись не трогает', () => {
  const a = card('a')
  a.remove()
  actions.syncDetails(a)
  const bare = document.createElement('div')
  bare.dataset.clipKey = 'b'
  actions.syncDetails(bare)
  actions.markBaked(bare)
  expect(actions.unbaked(bare)).toBeNull()
  actions.syncDetails(null)
  expect(log).toEqual([])
})

it('невшитые клипы — по одному на файл: пара чата и модели — один файл', () => {
  const chat = card('chat-a', { candidate: 'm1', url: '/f/a.mp4' })
  const ml = card('ml-a', { candidate: 'm1', url: '/f/a.mp4' })
  const other = card('chat-b', { candidate: 'm2' })
  const clean = card('chat-c', { candidate: 'm3' })
  for (const node of [chat, ml, other, clean]) actions.markBaked(node)
  titles.set('chat-a', 'Гол')
  titles.set('ml-a', 'Гол')
  titles.set('chat-b', 'Сейв')
  expect(actions.unbakedCards().map(name)).toEqual(['chat-a', 'chat-b'])
})

it('первая вкладка правки — первая расходящаяся из тех, что есть у карточки; открытие ставит её и фокус', () => {
  const a = card('a', { tabs: ['title', 'color'] })
  actions.markBaked(a)
  grades.set('a', { brightness: 0.4 })
  expect(actions.firstUnbakedTab(a)).toBe('color')
  titles.set('a', 'Гол')
  expect(actions.firstUnbakedTab(a)).toBe('title')

  log = []
  actions.openTab(a, 'color')
  expect(log).toEqual([['select', 'color'], ['opened', 'a', 'color']])
  expect(document.activeElement).toBe(a.querySelector('.clip__tab[data-tab="color"]'))
})

it('пересчёт кнопки по кликам и вводу — раз за кадр, вместе с парой', () => {
  const chat = card('chat-a', { candidate: 'm1' })
  const ml = card('ml-a', { candidate: 'm1' })
  card('chat-b', { candidate: 'm2' })
  actions.syncSoon(chat.querySelector('.clip__title-input'))
  actions.syncSoon(chat)
  actions.syncSoon(document.body)
  actions.syncSoon(null)
  expect(frames, 'один кадр на несколько событий').toHaveLength(1)
  expect(log).toEqual([])
  frames[0]!()
  expect(log.map(entry => entry[1])).toEqual(['chat-a', 'ml-a'])
  actions.syncSoon(ml)
  expect(frames, 'после кадра — новый кадр').toHaveLength(2)
})
