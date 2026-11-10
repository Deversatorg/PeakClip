// @vitest-environment node
import { expect, it } from 'vitest'
import { clipTileModel } from './clipTileModel'

it('keeps translated twin rank, warnings and actions in the tile model', () => {
  const tile = clipTileModel({
    uid: 'clip-1', title: 'Moment', url: '/files/one clip.mp4',
    event_time: 61, duration_s: 12, files: { horizontal: 'wide-1' },
    added_by: 'extend', weak: true,
  }, 1, { js_rank: 'Rank', js_rank_src_chat: 'Chat', js_clip_new: 'Added' },
  true, 'chat-clip-1', { hero: false, source: 'chat', twin: { source: 'ml', rank: 3 } })

  expect(tile).toMatchObject({
    domKey: 'chat-clip-1', serverKey: 'clip-1', hero: false, vertical: false,
    mainUrl: '/files/one%20clip.mp4#t=0.1', fileId: 'wide-1', rank: 2,
    title: 'Moment', eventTime: '1:01', duration: '12', sourceName: 'Chat',
    openLabel: 'Открыть: Chat, Rank 2. Moment',
    labels: { rank: 'Chat, Rank 2', replace: 'Заменить: {rank}' },
    marks: [
      { text: 'Также в топе ML' },
      { kind: 'warn', text: '9:16 не вышло' },
      { kind: 'new', text: 'Added' },
      { text: 'Момент слабее', title: 'Сильные моменты прогона закончились — этот нашёлся повторным поиском' },
    ],
  })
})

it('native vertical clips do not get a false warning', () => {
  const tile = clipTileModel({ clip: 'old-clip', vertical_mode: 'native', duration_s: 8 }, 0, {}, true)
  expect(tile.vertical).toBe(true)
  expect(tile.marks).toEqual([])
  expect(tile.hero).toBe(true)
  expect(tile.mainUrl).toBe('#t=0.1')
})
