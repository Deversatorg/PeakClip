import { beforeEach, expect, it, vi } from 'vitest'
import { reconcileClips } from './reconcileClips'

function card(key: string, sig: string, touched = false): HTMLElement {
  const node = document.createElement('article')
  node.dataset.clipKey = key
  node.dataset.clipSig = sig
  if (touched) node.dataset.touched = '1'
  return node
}

function entry(key: string, sig: string): { key: string; sig: string; html: string } {
  return { key, sig, html: `<article data-clip-key="${key}" data-clip-sig="${sig}"></article>` }
}

beforeEach(() => { document.body.innerHTML = '' })

it('preserves identity when key and signature are unchanged', () => {
  const list = document.createElement('div')
  const original = card('a', 'one')
  list.append(original)
  reconcileClips(list, [entry('a', 'one')])
  expect(list.firstElementChild).toBe(original)
})

it('keeps a touched node when its signature changes', () => {
  const list = document.createElement('div')
  const original = card('a', 'one', true)
  list.append(original)
  reconcileClips(list, [entry('a', 'two')])
  expect(list.firstElementChild).toBe(original)
})

it('replaces changed untouched nodes and disposes each exactly once', () => {
  const list = document.createElement('div')
  const original = card('a', 'one')
  list.append(original)
  const dispose = vi.fn()
  const fresh = reconcileClips(list, [entry('a', 'two')], { dispose })
  expect(list.firstElementChild).toBe(fresh[0])
  expect(fresh[0]).not.toBe(original)
  expect(dispose).toHaveBeenCalledTimes(1)
  expect(dispose).toHaveBeenCalledWith(original)
})

it('disposes removed nodes exactly once', () => {
  const list = document.createElement('div')
  const removed = card('old', 'one')
  list.append(removed)
  const dispose = vi.fn()
  reconcileClips(list, [], { dispose })
  expect(removed.isConnected).toBe(false)
  expect(dispose).toHaveBeenCalledTimes(1)
})

it('orders nodes and does not move a node already positioned', () => {
  const list = document.createElement('div')
  const a = card('a', 'one')
  const b = card('b', 'one')
  list.append(a, b)
  const insertBefore = vi.spyOn(list, 'insertBefore')
  reconcileClips(list, [entry('a', 'one'), entry('b', 'one')])
  expect([...list.children]).toEqual([a, b])
  expect(insertBefore).not.toHaveBeenCalled()

  reconcileClips(list, [entry('b', 'one'), entry('a', 'one')])
  expect([...list.children]).toEqual([b, a])
})
