import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { createToastStore } from './toastStore'

beforeEach(() => { vi.useFakeTimers() })
afterEach(() => { vi.useRealTimers() })

it('сообщение без «Отменить» уходит само, с «Отменить» — только по remove', () => {
  const store = createToastStore(6000)
  const seen: number[] = []
  store.subscribe(() => seen.push(store.getSnapshot().length))
  store.show('Готово')
  const undo = store.show('Клип удалён', { undoKey: 'job:u1', undoLabel: 'Отменить', undoMs: 5000 })
  expect(store.getSnapshot().map((toast) => [toast.text, toast.undoKey, toast.undoMs])).toEqual([
    ['Готово', '', 0], ['Клип удалён', 'job:u1', 5000],
  ])
  vi.advanceTimersByTime(5999)
  expect(store.getSnapshot()).toHaveLength(2)
  vi.advanceTimersByTime(1)
  expect(store.getSnapshot().map((toast) => toast.text)).toEqual(['Клип удалён'])
  vi.advanceTimersByTime(60_000)
  expect(store.getSnapshot()).toHaveLength(1)
  undo.remove()
  undo.remove()
  expect(store.getSnapshot()).toEqual([])
  expect(seen).toEqual([1, 2, 1, 0])
})

it('снятое раньше срока сообщение не трогает список, когда срок выходит', () => {
  const store = createToastStore(6000)
  const first = store.show('Первое', { error: true })
  store.show('Второе')
  first.remove()
  const snapshot = store.getSnapshot()
  vi.advanceTimersByTime(6000)
  expect(snapshot.map((toast) => [toast.text, toast.error])).toEqual([['Второе', false]])
  expect(store.getSnapshot()).toEqual([])
})
