// @vitest-environment node
import { expect, it } from 'vitest'
import {
  candidateKey,
  cardKey,
  fileKey,
  storeClipData,
  storedClipUrl,
  type ClipSource,
  type ClipStore,
  type StoredClip,
} from './clipStore'
import { clipDomKey } from './clipRules'

// Хранилище клипов страницы. Ход через карточку (recoverClipUrl и storeClipData
// в editorPageCardResults) проверен в editorPageCardResults.test.ts; здесь — функции модуля.
// Изоляцию по прогону раньше проверял app/tests/test_framing_burn_regression.cjs.

const plain = (url: string): string => url
const tagged = (url: string): string => 'M:' + url

function entry(url: string): StoredClip {
  return { url, vertical_url: '', subtitle_url: '', candidate_id: '', clip: '', run_id: '' }
}

// Какие ключи по кандидату легли в хранилище при такой раскладке прогонов.
function candidateKeys(
  c: ClipSource,
  runId: string | null | undefined,
  currentRun: string | null | undefined,
): string[] {
  const store = new Map<string, StoredClip>()
  storeClipData(store, c, 0, runId, currentRun, plain)
  return [...store.keys()].filter((key) => key.includes('cand:'))
}

it('ключи записей: по прогону и кандидату, а без прогона — общие', () => {
  expect(candidateKey('run_A', 'cand_1')).toBe('run:run_A:cand:cand_1')
  expect(cardKey('run_A', 'k1')).toBe('run:run_A:key:k1')
  expect(fileKey('run_A', 'clip.mp4')).toBe('run:run_A:clip:clip.mp4')
  expect(candidateKey('', 'cand_1')).toBe('cand:cand_1')
  expect(cardKey('', 'k1')).toBe('key:k1')
})

it('storeClipData кладёт одну запись под ключи кандидата, клипа и имени файла', () => {
  const store = new Map<string, StoredClip>()
  const clip = {
    run_id: 'run_A',
    candidate_id: 'cand_1',
    clip: 'a b.mp4',
    url: '/files/a b.mp4',
    vertical_url: '/files/a b_vertical.mp4',
    subtitle_url: '/files/a b.ass',
  }
  storeClipData(store, clip, 3, '', '', tagged)

  const domKey = clipDomKey(clip, 3)
  expect([...store.keys()]).toEqual([
    'run:run_A:cand:cand_1',
    `run:run_A:key:${domKey}`,
    'run:run_A:clip:a b.mp4',
  ])
  const saved = store.get('run:run_A:cand:cand_1')
  expect(saved).toEqual({
    url: 'M:/files/a b.mp4',
    vertical_url: 'M:/files/a b_vertical.mp4',
    subtitle_url: 'M:/files/a b.ass',
    candidate_id: 'cand_1',
    clip: 'a b.mp4',
    run_id: 'run_A',
  })
  expect(store.get(`run:run_A:key:${domKey}`)).toBe(saved)
  expect(store.get('run:run_A:clip:a b.mp4')).toBe(saved)
})

it('прогон записи: свой у клипа, затем переданный, затем страницы; иначе запись общая', () => {
  expect(candidateKeys({ run_id: 'own', candidate_id: 'c' }, 'passed', 'page')).toEqual(['run:own:cand:c'])
  expect(candidateKeys({ candidate_id: 'c' }, 'passed', 'page')).toEqual(['run:passed:cand:c'])
  expect(candidateKeys({ candidate_id: 'c' }, '', 'page')).toEqual(['run:page:cand:c'])
  expect(candidateKeys({ candidate_id: 'c' }, undefined, null)).toEqual(['cand:c'])

  // Без прогона записи по имени файла нет: по одному имени чужую версию не найти.
  const store = new Map<string, StoredClip>()
  const clip = { candidate_id: 'c', clip: 'x.mp4' }
  storeClipData(store, clip, 0, '', null, plain)
  expect([...store.keys()]).toEqual(['cand:c', `key:${clipDomKey(clip, 0)}`])
  expect(store.get('cand:c')?.run_id).toBe('')
})

it('нет клипа — в хранилище ничего; пустой клип — пустые ссылки, mediaUrl не зовётся', () => {
  const store = new Map<string, StoredClip>()
  const asked: string[] = []
  const spy = (url: string): string => {
    asked.push(url)
    return url
  }
  storeClipData(store, null, 0, 'run_A', null, spy)
  storeClipData(store, undefined, 0, 'run_A', null, spy)
  expect(store.size).toBe(0)

  storeClipData(store, {}, 5, 'run_A', null, spy)
  expect(asked).toEqual([])
  expect([...store.keys()]).toEqual(['run:run_A:key:i5'])
  expect(store.get('run:run_A:key:i5')).toEqual({
    url: '',
    vertical_url: '',
    subtitle_url: '',
    candidate_id: '',
    clip: '',
    run_id: 'run_A',
  })
})

it('строгая изоляция по run_id и candidate_id: одинаковые имена в разных прогонах не смешиваются', () => {
  const store = new Map<string, StoredClip>()
  storeClipData(store, {
    run_id: 'run_A',
    candidate_id: 'cand_1',
    clip: 'clip_common_name.mp4',
    url: '/files/run_A/clip_common_name.mp4',
    vertical_url: '/files/run_A/clip_common_name_vertical.mp4',
  }, 0, 'run_A', null, plain)
  storeClipData(store, {
    run_id: 'run_B',
    candidate_id: 'cand_1',
    clip: 'clip_common_name.mp4',
    url: '/files/run_B/clip_common_name.mp4',
    vertical_url: '/files/run_B/clip_common_name_vertical.mp4',
  }, 0, 'run_B', null, plain)

  // Карточка из прогона B должна получить URL из run_B, а не из run_A
  expect(storedClipUrl(store, 'run_B', 'cand_1', 'cand_1'), 'восстанавливает URL именно из своего run_id')
    .toBe('/files/run_B/clip_common_name.mp4')
  // Карточка из неизвестного прогона C не должна подтянуть чужие данные
  expect(storedClipUrl(store, 'run_C', 'cand_1', 'cand_1'), 'не возвращает чужой URL при несовпадении run_id')
    .toBeNull()
})

it('storedClipUrl: сначала кандидат, потом ключ клипа; запись с негодной ссылкой пропускается', () => {
  const store = new Map<string, StoredClip>([
    [candidateKey('r', 'c1'), entry('undefined')],
    [cardKey('r', 'k1'), entry('/files/r/by_key.mp4')],
  ])
  expect(storedClipUrl(store, 'r', 'c1', 'k1')).toBe('/files/r/by_key.mp4')

  store.set(candidateKey('r', 'c1'), entry('/files/r/by_cand.mp4'))
  expect(storedClipUrl(store, 'r', 'c1', 'k1')).toBe('/files/r/by_cand.mp4')
  expect(storedClipUrl(store, 'r', null, 'k1')).toBe('/files/r/by_key.mp4')
  expect(storedClipUrl(store, 'r', 'c1', null)).toBe('/files/r/by_cand.mp4')

  store.set(candidateKey('r', 'c1'), entry(''))
  store.set(cardKey('r', 'k1'), entry('null'))
  expect(storedClipUrl(store, 'r', 'c1', 'k1')).toBeNull()
})

it('storedClipUrl: без прогона ищет среди общих записей, с прогоном — только в нём', () => {
  const store = new Map<string, StoredClip>([
    [candidateKey('', 'c1'), entry('/files/shared.mp4')],
    [candidateKey('r', 'c1'), entry('/files/r.mp4')],
  ])
  expect(storedClipUrl(store, '', 'c1', null)).toBe('/files/shared.mp4')
  expect(storedClipUrl(store, 'r', 'c1', null)).toBe('/files/r.mp4')
  expect(storedClipUrl(store, 'other', 'c1', null)).toBeNull()
})

it('storedClipUrl: нет ни кандидата, ни ключа — хранилище не спрашивается', () => {
  const asked: string[] = []
  const store: ClipStore = {
    has: (key) => {
      asked.push(key)
      return false
    },
    get: () => undefined,
    set: () => undefined,
  }
  expect(storedClipUrl(store, 'r', null, null)).toBeNull()
  expect(storedClipUrl(store, 'r', '', '')).toBeNull()
  expect(asked).toEqual([])

  expect(storedClipUrl(store, 'r', 'c1', 'k1')).toBeNull()
  expect(asked).toEqual(['run:r:cand:c1', 'run:r:key:k1'])
})
