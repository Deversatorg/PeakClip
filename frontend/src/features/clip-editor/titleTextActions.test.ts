import { afterEach, beforeEach, expect, it } from 'vitest'
import { createTitleTextActions, type TitleTextActions } from './titleTextActions'

let log: unknown[][]
let titles: Map<HTMLElement, string>
let actions: TitleTextActions

/** Карточка страницы: поле названия и строка состояния под ним. */
function card(key: string, candidate: string, status = ''): HTMLElement {
  const node = document.createElement('div')
  node.className = 'clip'
  node.dataset.clipKey = key
  node.dataset.candidate = candidate
  node.innerHTML = `<div class="clip__head"><input class="clip__title-input" value="Было"></div>
    <p class="clip__title-status ${status}">прежнее</p>`
  document.body.appendChild(node)
  return node
}
const field = (node: HTMLElement) => node.querySelector<HTMLInputElement>('.clip__title-input')!
const name = (node: HTMLElement) => node.dataset.clipKey
const key = (k: string, target: EventTarget | null, mods: { ctrlKey?: boolean, metaKey?: boolean } = {}) => {
  const event = { key: k, target, ctrlKey: !!mods.ctrlKey, metaKey: !!mods.metaKey, prevented: false,
    preventDefault() { this.prevented = true } }
  actions.keydown(event)
  return event.prevented
}

beforeEach(() => {
  log = []
  titles = new Map()
  actions = createTitleTextActions({
    twins: node => [...document.querySelectorAll<HTMLElement>('.clip')]
      .filter(other => other !== node && other.dataset.candidate === node.dataset.candidate),
    title: node => titles.get(node) ?? field(node).value,
    setTitle: (node, text) => { titles.set(node, text); log.push(['setTitle', name(node), text]) },
    syncCta: node => log.push(['cta', name(node)]),
    showOverlay: k => log.push(['overlay', k]),
    syncTile: node => log.push(['tile', name(node)]),
    reveal: node => log.push(['reveal', name(node)]),
    burn: node => log.push(['burn', name(node)]),
    appliedText: () => 'Название обновлено в превью',
  })
})
afterEach(() => { document.body.innerHTML = '' })

it('ввод: карточка и её пара помечены, пара получает тот же текст; чужие карточки не трогаются', () => {
  const chat = card('chat-1', 'm1')
  const ml = card('ml-1', 'm1')
  const other = card('chat-2', 'm2')
  field(chat).value = 'Новое'
  actions.input(field(chat))

  expect(log).toEqual([
    ['cta', 'chat-1'], ['overlay', 'chat-1'], ['tile', 'chat-1'],
    ['setTitle', 'ml-1', 'Новое'], ['cta', 'ml-1'], ['overlay', 'ml-1'], ['tile', 'ml-1'],
  ])
  expect(chat.dataset.touched).toBe('1')
  expect(ml.dataset.touched).toBe('1')
  expect(other.dataset.touched).toBeUndefined()
})

it('ввод не из поля названия или вне карточки ничего не делает', () => {
  const chat = card('chat-1', 'm1')
  actions.input(chat.querySelector('.clip__title-status'))
  actions.input(null)
  const loose = document.createElement('input')
  loose.className = 'clip__title-input'
  document.body.appendChild(loose)
  actions.input(loose)
  expect(log).toEqual([])
  expect(chat.dataset.touched).toBeUndefined()
})

it('Enter обновляет превью и говорит об этом; предупреждение остаётся на месте', () => {
  const chat = card('chat-1', 'm1')
  expect(key('Enter', field(chat))).toBe(true)
  expect(log).toEqual([['reveal', 'chat-1']])
  const status = chat.querySelector('.clip__title-status')!
  expect(status.textContent).toBe('Название обновлено в превью')
  expect(status.className).toBe('clip__title-status')

  const warned = card('chat-2', 'm2', 'is-warn')
  key('Enter', field(warned))
  expect(warned.querySelector('.clip__title-status')!.textContent).toBe('прежнее')
})

it('прожиг — только осознанный Ctrl/Cmd+Enter; другие клавиши и поля мимо', () => {
  const chat = card('chat-1', 'm1')
  expect(key('Enter', field(chat), { ctrlKey: true })).toBe(true)
  expect(key('Enter', field(chat), { metaKey: true })).toBe(true)
  expect(key('a', field(chat))).toBe(false)
  expect(key('Enter', chat.querySelector('.clip__title-status'))).toBe(false)
  expect(key('Enter', null)).toBe(false)
  expect(log).toEqual([['burn', 'chat-1'], ['burn', 'chat-1']])
  expect(chat.querySelector('.clip__title-status')!.textContent, 'прожиг превью не трогает').toBe('прежнее')
})
