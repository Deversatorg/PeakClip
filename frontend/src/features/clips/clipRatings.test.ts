// @vitest-environment node
import { beforeEach, expect, it } from 'vitest'
import type { RatingReply } from '../../shared/api/clipRatings'
import { createClipRatings, NO_RATING, type ClipRatings } from './clipRatings'

// Оценка момента, какой её видит карточка: выбор, сохранённое, исход.
// Проводка к странице и две карточки одного момента — test_clip_rating_browser.cjs.

let run: string
let calls: string[]
let replies: ((reply: RatingReply) => void)[]
let ratings: ClipRatings
let published: number

beforeEach(() => {
  run = 'run-1'
  calls = []
  replies = []
  published = 0
  ratings = createClipRatings({
    runId: () => run,
    save: (runId, candidate, version, value) => {
      calls.push(`save ${runId} ${candidate} ${version} ${value}`)
      return new Promise(resolve => { replies.push(resolve) })
    },
    touched: (candidate, version) => calls.push(`touched ${candidate} ${version}`),
  })
  ratings.subscribe(() => { published += 1 })
})

const answer = async (reply: RatingReply, rated: Promise<void>) => {
  replies.shift()!(reply)
  await rated
}

it('a grade is chosen while saving and stays once the server took it', async () => {
  expect(ratings.get('c1', 'v1')).toBe(NO_RATING)
  const rated = ratings.rate('c1', 'v1', '2')
  expect(ratings.get('c1', 'v1')).toMatchObject({ chosen: '2', saved: null, phase: 'saving' })
  await answer({ kind: 'saved' }, rated)
  expect(ratings.get('c1', 'v1')).toEqual({ chosen: '2', saved: '2', phase: 'saved', reason: '' })
  expect(calls).toEqual(['save run-1 c1 v1 2', 'touched c1 v1'])
  expect(ratings.get('c1', 'v2'), 'another version is another grade').toBe(NO_RATING)
})

it('a refused grade goes back to what the server has, with the reason kept for the hint', async () => {
  const first = ratings.rate('c1', 'v1', '2')
  await answer({ kind: 'saved' }, first)
  const second = ratings.rate('c1', 'v1', '3')
  await answer({ kind: 'failed', reason: 'Версия устарела' }, second)
  expect(ratings.get('c1', 'v1')).toEqual({ chosen: '2', saved: '2', phase: 'failed', reason: 'Версия устарела' })
  expect(calls.filter(c => c.startsWith('touched')), 'nothing new to keep').toHaveLength(1)
  const third = ratings.rate('c1', 'v1', 'invalid')
  await answer({ kind: 'saved' }, third)
  expect(ratings.get('c1', 'v1'), 'success forgets the old reason').toEqual(
    { chosen: 'invalid', saved: 'invalid', phase: 'saved', reason: '' })
})

it('a first grade refused leaves nothing chosen', async () => {
  const rated = ratings.rate('c1', 'v1', '1')
  await answer({ kind: 'failed', reason: 'HTTP 500' }, rated)
  expect(ratings.get('c1', 'v1')).toMatchObject({ chosen: null, phase: 'failed' })
})

it('one request at a time per moment; other moments are not held up', async () => {
  const rated = ratings.rate('c1', 'v1', '2')
  await ratings.rate('c1', 'v1', '3')
  expect(calls).toEqual(['save run-1 c1 v1 2'])
  const other = ratings.rate('c2', 'v1', '0')
  expect(calls).toHaveLength(2)
  await answer({ kind: 'saved' }, rated)
  await answer({ kind: 'saved' }, other)
  expect(ratings.get('c2', 'v1').saved).toBe('0')
})

it('without a run there is nothing to attach the grade to', async () => {
  run = ''
  await ratings.rate('c1', 'v1', '2')
  expect(calls).toEqual([])
  expect(ratings.get('c1', 'v1')).toEqual({ ...NO_RATING, phase: 'norun' })
})

it('a new run forgets the grades, and a late answer from the old one changes nothing', async () => {
  const rated = ratings.rate('c1', 'v1', '2')
  const before = published
  ratings.reset()
  expect(published).toBe(before + 1)
  expect(ratings.get('c1', 'v1')).toBe(NO_RATING)
  await answer({ kind: 'saved' }, rated)
  expect(ratings.get('c1', 'v1')).toBe(NO_RATING)
  expect(calls).toEqual(['save run-1 c1 v1 2'])
  ratings.reset()
  expect(published, 'nothing to forget, nothing to publish').toBe(before + 1)
})

it('keys keep candidate and version apart', async () => {
  const rated = ratings.rate('a', 'bc', '1')
  await answer({ kind: 'saved' }, rated)
  expect(ratings.get('ab', 'c')).toBe(NO_RATING)
})
