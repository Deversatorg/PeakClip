import { act, render } from '@testing-library/react'
import { expect, it } from 'vitest'
import ClipsVerdict from './ClipsVerdict'
import { createVerdictStore } from './verdictStore'

it('итог над колодой: факты из хранилища, пустой список — пустой узел, с уходом формы итог снят', () => {
  const store = createVerdictStore()
  const view = render(<ClipsVerdict store={store} />)
  const box = () => view.container.querySelector<HTMLElement>('#clipsVerdict')!
  expect(box().className).toBe('verdict')
  expect(box().childElementCount).toBe(0)

  act(() => store.set([
    { label: 'Формат', value: '9:16' },
    { label: 'Субтитры', value: 'нет', warn: true },
  ] as never))
  const facts = [...box().querySelectorAll('.vfact')]
  expect(facts.map(node => node.className)).toEqual(['vfact', 'vfact vfact--warn'])
  expect(facts[0]!.textContent).toBe('Формат9:16')

  act(() => store.set([]))
  expect(box().childElementCount).toBe(0)

  act(() => store.set([{ label: 'Формат', value: '16:9' }] as never))
  view.unmount()
  expect(store.getSnapshot()).toEqual([])
})
