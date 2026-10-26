import { expect, it } from 'vitest'
import { momentRows } from './moments'

// Перевод: ключ виден в результате — видно, что текст пришёл через say.
const say = (key: string, fallback: string) => `${key}|${fallback}`
const clock = (value: unknown) => `t(${String(value)})`

it('сила — доля самого сильного момента, время — по секундам события', () => {
  const rows = momentRows([
    { candidate_id: 'c4', event_seconds: 1210, time: '0:20:00', strength: 96 },
    { candidate_id: 'c5', time: '0:30:00', strength: 48 },
    { candidate_id: 'c6', strength: null },
  ], { say, clock })
  expect(rows.map((row) => [row.candidateId, row.when, row.share])).toEqual([
    ['c4', 't(1210)', 100], ['c5', 't(0:30:00)', 50], ['c6', 't(undefined)', 0],
  ])
  expect(rows[1]?.strength).toBe('js_moment_strength|Сила: 50%')
})

it('факты: часть, глава, длина клипа и «слабее»; чат — первые три строки', () => {
  const [row] = momentRows([{
    candidate_id: 'c7', strength: 10, part_number: 2, chapter_title: 'Финал',
    clip_start: 100, clip_end: 129.6, widened: true, chat: ['a', 'b', 'c', 'd'],
  }], { say, clock })
  expect(row?.facts).toEqual(['js_moment_part|Часть 2', 'Финал', '30 js_sec|с', 'js_clip_weak|Момент слабее'])
  expect(row?.chat).toEqual(['a', 'b', 'c'])
})

it('без силы у всех моментов доля нулевая, а не NaN', () => {
  const rows = momentRows([{ candidate_id: 'c1' }, { candidate_id: 'c2', strength: 0 }], { say, clock })
  expect(rows.map((row) => row.share)).toEqual([0, 0])
})
