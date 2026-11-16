import { afterEach, beforeEach, expect, it } from 'vitest'
import { FootageSelectionStore } from './footageSelectionStore'
import { createFootagePickActions, type FootagePickActions } from './footagePickActions'

let log: unknown[][]
let store: FootageSelectionStore
let open: Map<string, HTMLElement>
let catalogItems: Record<string, unknown>[]
let actions: FootagePickActions

/** Карточка страницы с панелью «Вставка»: вертикаль и место под библиотеку. */
function card(key: string, { vertical = true, mount = true } = {}): HTMLElement {
  const node = document.createElement('div')
  node.className = 'clip'
  node.dataset.clipKey = key
  node.innerHTML = `<div class="clip__footpanel" data-vertical="${vertical ? '1' : '0'}">` +
    (mount ? '<div class="clip__foot-catalog-mount"></div>' : '') + '</div>'
  document.body.appendChild(node)
  open.set(key, node)
  return node
}
const k = (node: HTMLElement) => node.dataset.clipKey

beforeEach(() => {
  log = []
  store = new FootageSelectionStore()
  open = new Map()
  catalogItems = [
    { id: 'v1', title: 'Пляж', kind: 'preset', duration: 30, ready: true },
    { id: 'img', title: 'Фото', kind: 'own', media_type: 'image' },
  ]
  actions = createFootagePickActions({
    store,
    catalog: {
      load: async key => { log.push(['grid', key]) },
      setUploadStatus: (key, status) => log.push(['upload', key, status]),
      setCategory: (key, category) => log.push(['category', key, category]),
    },
    state: key => store.ensure(key),
    loadCatalog: async fresh => { log.push(['catalog', !!fresh]); return { items: catalogItems as never } },
    openCard: key => (key ? open.get(key) ?? null : null),
    save: node => log.push(['save', k(node)]),
    syncCta: node => log.push(['cta', k(node)]),
    preview: node => log.push(['preview', k(node)]),
    prepare: node => log.push(['prepare', k(node)]),
  })
})
afterEach(() => { document.body.innerHTML = '' })

it('выбор ролика: новый наследует раскладку прошлого, начало с нуля; потом сохранить, пересчитать, кадр, подготовка', async () => {
  const a = card('a')
  await actions.pick(a, 'v1')
  expect(store.get('a').pick).toMatchObject({ id: 'v1', title: 'Пляж', media_type: 'video', duration: 30, ready: true, start: 0 })
  expect(log.slice(1)).toEqual([['save', 'a'], ['cta', 'a'], ['preview', 'a'], ['prepare', 'a']])

  actions.position(a, 'top')
  actions.value(a, 'share', 0.4)
  log = []
  await actions.pick(a, 'img')
  const pick = store.get('a').pick!
  expect(pick).toMatchObject({ id: 'img', position: 'top', share: 0.4, start: 0, duration: 60, hasAudio: false })
  await actions.pick(a, 'img')
  await actions.pick(a, 'нет такого')
  expect(log.filter(entry => entry[0] === 'prepare'), 'тот же ролик и неизвестный — без нового выбора').toHaveLength(1)
})

it('раскладка и значения — только при выбранном ролике; «Убрать» снимает выбор', () => {
  const a = card('a')
  actions.position(a, 'top')
  actions.value(a, 'volume', 0.5)
  expect(log, 'выбора нет — ничего').toEqual([])

  store.setPick('a', { id: 'v1', position: 'top' } as never)
  actions.position(a, 'сбоку')
  expect(store.get('a').pick?.position, 'всё, кроме top, — низ').toBe('bottom')
  actions.clear(a)
  expect(store.get('a').pick).toBeNull()
  expect(log).toEqual([['save', 'a'], ['cta', 'a'], ['preview', 'a'], ['save', 'a'], ['cta', 'a'], ['preview', 'a']])
})

it('свой ролик: раздел «Своё», сетка и выбор — у карточки, которую показывает окно', async () => {
  card('a')
  await actions.added('a', { id: 'v1' })
  // Выбор после «Своё» страница не ждёт — как и раньше.
  await new Promise(resolve => setTimeout(resolve))
  expect(log.slice(0, 3)).toEqual([['catalog', true], ['category', 'a', 'own'], ['grid', 'a']])
  expect(store.get('a').pick?.id).toBe('v1')

  log = []
  await actions.added('нет', { id: 'v1' })
  await actions.added(null, { id: 'v1' })
  expect(log).toEqual([['catalog', true]])
})

it('статус панели и загрузки: только у карточки на странице и с библиотекой', () => {
  const a = card('a')
  const plain = card('b', { mount: false })
  actions.setStatus(a, 'Готовлю ролик', 'busy')
  expect(store.get('a').status).toEqual({ text: 'Готовлю ролик', kind: 'busy' })
  actions.setStatus(a, '')
  expect(store.get('a').status).toBeNull()

  actions.setAddStatus('a', 'Не удалось', 'error')
  actions.setAddStatus(a, '')
  actions.setAddStatus(plain, 'Не удалось', 'error')
  expect(log).toEqual([['upload', 'a', { text: 'Не удалось', kind: 'error' }], ['upload', 'a', null]])

  a.remove()
  actions.setStatus(a, 'Позже')
  expect(store.get('a').status, 'карточка ушла со страницы').toBeNull()
})

it('сетка библиотеки — у вертикали с местом под неё; кадр — только у карточки с панелью', async () => {
  const a = card('a')
  const wide = card('b', { vertical: false })
  await actions.fillGrid(a)
  expect(actions.fillGrid(wide)).toBeUndefined()
  const bare = document.createElement('div')
  bare.dataset.clipKey = 'c'
  actions.sync(bare)
  actions.sync(a)
  expect(log).toEqual([['grid', 'a'], ['preview', 'a']])
})
