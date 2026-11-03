import { act, fireEvent, render, screen } from '@testing-library/react'
import { expect, it } from 'vitest'
import type { RatingReply } from '../../shared/api/clipRatings'
import { createClipRatings } from '../clips/clipRatings'
import ClipRating from './ClipRating.jsx'

const texts = { saving: 'Saving…', saved: 'Saved', failed: 'Not saved', retry: 'try again.', noRun: 'No run.' }
const grades = [{ value: '2', label: '2 · Good' }, { value: 'invalid', label: 'Invalid' }]

function setup(run = 'run-1') {
  const replies: ((reply: RatingReply) => void)[] = []
  const ratings = createClipRatings({
    runId: () => run,
    save: () => new Promise(resolve => { replies.push(resolve) }),
    touched: () => {},
  })
  const rating = { ratings, candidate: 'c1', version: 'v1', question: 'Rate it', hint: 'Hint', optional: 'Opt', grades, texts }
  // Две карточки одного момента — как два топа.
  render(<>
    <div data-testid="chat"><ClipRating domKey="chat-a" rating={rating} /></div>
    <div data-testid="ml"><ClipRating domKey="ml-a" rating={rating} /></div>
  </>)
  const answer = (reply: RatingReply) => act(async () => { replies.shift()!(reply) })
  return { answer }
}

const radios = (card: string) => [...screen.getByTestId(card).querySelectorAll('input')] as HTMLInputElement[]
const status = (card: string) => screen.getByTestId(card).querySelector('.clip__rating-status')!

it('saving disables both cards of the moment; the saved grade shows in both', async () => {
  const { answer } = setup()
  expect(radios('chat').map(r => r.name)).toEqual(['grade-chat-a', 'grade-chat-a'])
  fireEvent.click(radios('chat')[0]!)
  expect(radios('ml').every(r => r.disabled)).toBe(true)
  expect(status('chat')).toHaveTextContent('Saving…')
  await answer({ kind: 'saved' })
  for (const card of ['chat', 'ml']) {
    expect(radios(card).map(r => r.checked)).toEqual([true, false])
    expect(radios(card).some(r => r.disabled)).toBe(false)
    expect(status(card)).toHaveTextContent('Saved: 2 · Good')
    expect(status(card)).not.toHaveAttribute('title')
  }
})

it('a refusal says so and keeps the server reason as the hint', async () => {
  const { answer } = setup()
  fireEvent.click(radios('chat')[1]!)
  await answer({ kind: 'failed', reason: 'HTTP 500' })
  expect(radios('chat').map(r => r.checked)).toEqual([false, false])
  expect(status('chat')).toHaveTextContent('Not saved: try again.')
  expect(status('chat')).toHaveAttribute('title', 'HTTP 500')
  // Новая попытка: старая причина к ней не относится.
  fireEvent.click(radios('chat')[0]!)
  expect(status('chat')).toHaveTextContent('Saving…')
  expect(status('chat')).not.toHaveAttribute('title')
})

it('without a run nothing is sent and nothing stays chosen', () => {
  setup('')
  fireEvent.click(radios('chat')[0]!)
  expect(radios('chat').map(r => r.checked)).toEqual([false, false])
  expect(status('ml')).toHaveTextContent('No run.')
})
