import { describe, expect, it, vi } from 'vitest'
import { sliceLegacy } from '../../test/legacySlice'

type Card = { dataset: { clipKey: string } }
type Scope = {
  footageAdded: (cardOrKey: Card | string, item: { id: string }) => Promise<void>
  setFootageAddStatus: (cardOrKey: Card | string, text: string, kind: string) => void
}

describe('footage upload handoff', () => {
  it('refreshes and selects on the replacement card when the old card disappears during loading', async () => {
    const oldCard: Card = { dataset: { clipKey: 'same-clip' } }
    const newCard: Card = { dataset: { clipKey: 'same-clip' } }
    let current = oldCard
    const mounted = new Set<Card>()
    const render = vi.fn((card: Card) => { mounted.add(card) })
    const islands = { island: (card: Card, name: string) => name === 'footageCatalog' && mounted.has(card) ? {} : null }
    const controller = { setCategory: vi.fn(), setUploadStatus: vi.fn() }
    const fill = vi.fn(async (card: Card) => { if (card === oldCard) current = newCard })
    const pick = vi.fn()
    const scope = sliceLegacy<Scope>(['footageAdded', 'setFootageAddStatus'], {
      stageCard: () => current,
      islands,
      footageCatalogController: controller,
      renderFootageCatalog: render,
      loadFootageCatalog: vi.fn(),
      fillFootageGrid: fill,
      pickFootage: pick,
    })

    await scope.footageAdded('same-clip', { id: 'new-footage' })
    expect(fill.mock.calls.map(([card]) => card)).toEqual([oldCard, newCard])
    expect(pick).toHaveBeenCalledWith(newCard, 'new-footage')
    expect(controller.setCategory).toHaveBeenCalledWith('same-clip', 'own')

    scope.setFootageAddStatus('same-clip', 'Добавлено', 'success')
    expect(controller.setUploadStatus).toHaveBeenCalledWith('same-clip', { text: 'Добавлено', kind: 'success' })
    expect(render).toHaveBeenLastCalledWith(newCard)
  })
})
