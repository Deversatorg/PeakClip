import type { RatingReply } from '../../shared/api/clipRatings'
import { createClipRatings } from './clipRatings'

/* A saved rating belongs to one moment and version. Both cards in a two-top
   run show it, so both must survive reconciliation with the next run reply. */
export function markRatedCards(root: Pick<Document, 'querySelectorAll'>, candidate: string, version: string): void {
  root.querySelectorAll<HTMLElement>('.clip__rating').forEach(box => {
    if (box.dataset.candidate !== candidate || box.dataset.version !== version) return
    const card = box.closest<HTMLElement>('.clip')
    if (card) card.dataset.touched = '1'
  })
}

export function createPageClipRatings(ports: {
  runId(): string
  save(runId: string, candidate: string, version: string, value: string): Promise<RatingReply>
  root: Pick<Document, 'querySelectorAll'>
}) {
  return createClipRatings({
    runId: ports.runId,
    save: ports.save,
    touched: (candidate, version) => markRatedCards(ports.root, candidate, version),
  })
}
