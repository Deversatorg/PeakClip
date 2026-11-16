import { expect, it, vi } from 'vitest'
import { momentListViewPage, replaceChoicesPage } from './momentsPage'

it('numbers only visible clips and leaves a replacing clip out of the choices', () => {
  const clips = [
    { uid: 'hidden', title: 'Первый' },
    { uid: 'busy', title: 'Второй' },
    { uid: 'ready', title: 'Третий' },
  ]
  expect(replaceChoicesPage(clips, {
    hidden: clip => clip.uid === 'hidden',
    replacingTargets: () => new Set(['busy']),
  })).toEqual([{ key: 'ready', label: '2. Третий' }])
})

it('does not read replacement choices when replacement is unavailable', () => {
  const replaceChoices = vi.fn(() => [{ key: 'ready', label: '1. Клип' }])
  const ports = {
    say: (_key: string, fallback: string) => fallback,
    clock: (value: unknown) => String(value),
    replaceAllowed: () => false,
    replaceChoices,
  }
  const view = momentListViewPage([], ports)
  expect(view.kind).toBe('list')
  expect(view.choices).toBeNull()
  expect(view.labels.title).toBe('Свободные моменты')
  expect(replaceChoices).not.toHaveBeenCalled()
  expect(momentListViewPage([], { ...ports, replaceAllowed: () => true }).choices)
    .toEqual([{ key: 'ready', label: '1. Клип' }])
})
