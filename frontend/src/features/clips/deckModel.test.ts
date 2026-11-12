// @vitest-environment node
import { expect, it } from 'vitest'
import { clipDomKey } from './clipRules'
import { clipSignature, deckEntries, deckOrientation, fileIdOf, type DeckClip } from './deckModel'

// deckEntries и deckOrientation были частью renderClips (legacy.js); сравнить
// их со старым кодом по отдельности нечем — замысел держат эти тесты и
// браузерный сценарий «verdict, group headings and the empty deck line».

const t = (_key: string, fallback: string) => fallback
const clips = (entries: ReturnType<typeof deckEntries>) => entries.filter((e): e is DeckClip => 'key' in e)

it('one top: clips in server order, keys from the clip, first is the hero by rank', () => {
  const list = [{ candidate_id: 'c1' }, { candidate_id: 'c2' }, { uid: 'u3' }]
  const entries = deckEntries(list, t)
  expect(entries.map(e => 'key' in e ? [e.key, e.rank] : ['group'])).toEqual(
    list.map((c, i) => [clipDomKey(c, i), i]))
  expect(clips(entries).every(e => Object.keys(e.opts).length === 0)).toBe(true)
})

it('two tops: groups with counts, ranks from the server, twins and the link of the ML copy', () => {
  const list = [
    { candidate_id: 'c1', ranking_mode: 'chat_ml_union', chat_rank: 1, ml_rank: 2 },
    { candidate_id: 'c2', ranking_mode: 'chat_ml_union', chat_rank: 2, ml_rank: null },
    { candidate_id: 'c3', ranking_mode: 'chat_ml_union', chat_rank: null, ml_rank: 1 },
  ]
  const entries = deckEntries(list, (key, fallback) => key === 'js_group_ml' ? 'ML {n}' : fallback)
  expect(entries.map(e => 'group' in e ? e.group.title : e.key)).toEqual([
    'Топ-2 чата', 'chat-' + clipDomKey(list[0]!, 0), 'chat-' + clipDomKey(list[1]!, 1),
    'ML 2', 'ml-' + clipDomKey(list[2]!, 0), 'ml-' + clipDomKey(list[0]!, 1),
  ])
  const [chat1, chat2, ml3, ml1] = clips(entries)
  expect(chat1!.opts).toEqual({ hero: true, source: 'chat', twin: { source: 'ml', rank: 2 } })
  expect(chat2!.opts).toEqual({ hero: false, source: 'chat', twin: null })
  expect(ml3!).toMatchObject({ rank: 0, opts: { hero: false, source: 'ml', twin: null } })
  expect(ml3!.link).toBeUndefined()
  expect(ml1!).toMatchObject({ rank: 1, link: 'chat-' + clipDomKey(list[0]!, 1), opts: { twin: { source: 'chat', rank: 1 } } })
})

it('the deck column follows the majority of frame shapes', () => {
  const native = (c: Record<string, unknown>) => c.native === true
  expect(deckOrientation([{ vertical_url: 'v' }, { vertical_url: 'v' }, {}], native)).toBe('v')
  expect(deckOrientation([{ vertical_url: 'v' }, {}], native)).toBe('h')
  expect(deckOrientation([{ native: true }, { native: true }, {}], native)).toBe('v')
  expect(deckOrientation([], native)).toBe('h')
})

// Подпись карточки и файл плеера. До 6.6г-г2 их держал только срез 13 стенда
// compare:legacy (ловушки deck-signature-*, deck-file-prefers-horizontal).
it('подпись не меняется от новой подписи ссылки, но меняется, когда клип можно вернуть', () => {
  const base = { url: '/files/a.mp4?sig=1', vertical_url: '/files/a_v.mp4?sig=1', title: 'A' }
  expect(clipSignature({ ...base, url: '/files/a.mp4?sig=2', vertical_url: '/files/a_v.mp4?sig=2' }))
    .toBe(clipSignature(base))
  expect(clipSignature({ ...base, url: '/files/b.mp4?sig=1' })).not.toBe(clipSignature(base))
  expect(clipSignature({ ...base, restorable: true })).not.toBe(clipSignature(base))
})

it('плеер карточки показывает вертикаль, если она есть', () => {
  expect(fileIdOf({ files: { horizontal: 'h1', vertical: 'v1' } })).toBe('v1')
  expect(fileIdOf({ files: { horizontal: 'h1' } })).toBe('h1')
  expect(fileIdOf({})).toBe('')
})
