// @vitest-environment jsdom
import { expect, it, vi } from 'vitest'
import { createPageClipRatings } from './clipRatingsPage'

it('marks both cards of the rated moment and version, leaving other versions untouched', async () => {
  document.body.innerHTML = `
    <article class="clip" id="chat"><div class="clip__rating" data-candidate="c1" data-version="v2"></div></article>
    <article class="clip" id="ml"><div class="clip__rating" data-candidate="c1" data-version="v2"></div></article>
    <article class="clip" id="old"><div class="clip__rating" data-candidate="c1" data-version="v1"></div></article>
    <article class="clip" id="other"><div class="clip__rating" data-candidate="c2" data-version="v2"></div></article>
  `
  const save = vi.fn().mockResolvedValue({ kind: 'saved' })
  const ratings = createPageClipRatings({ runId: () => 'run-1', save, root: document })
  await ratings.rate('c1', 'v2', '3')
  expect(save).toHaveBeenCalledWith('run-1', 'c1', 'v2', '3')
  expect([...document.querySelectorAll<HTMLElement>('.clip')].map(card => card.dataset.touched || null))
    .toEqual(['1', '1', null, null])
})
