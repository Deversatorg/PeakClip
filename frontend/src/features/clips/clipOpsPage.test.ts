// @vitest-environment node
import { expect, it } from 'vitest'
import { announceClipOps, requestPageClipAdd, requestPageClipReplace, syncClipOpsMarks } from './clipOpsPage'

it('announces a refusal before completion and adds the server reason only in Russian', () => {
  const shown: unknown[] = []
  const news = {
    failed: [{ id: 'a', op: 'replace', state: 'failed', error: 'Свободных моментов нет' }],
    done: [{ id: 'b', op: 'add', state: 'done' }],
  }
  announceClipOps(news, {
    say: (_key, fallback) => fallback,
    language: () => 'ru',
    toast: (text, options) => { shown.push([text, options || null]) },
  })
  expect(shown).toEqual([
    ['Клип не заменён. Свободных моментов нет', { error: true }],
    ['Новый клип готов', null],
  ])
  shown.length = 0
  announceClipOps(news, {
    say: (_key, fallback) => fallback,
    language: () => 'en',
    toast: text => { shown.push(text) },
  })
  expect(shown[0]).toBe('Клип не заменён.')
})

it('marks a replaced open card busy, and clears the buttons when management is forbidden', () => {
  let allowed = true
  const labels: unknown[] = []
  const disabled: boolean[] = []
  const ports = {
    allowed: () => allowed,
    replacingTargets: () => new Set(['']),
    say: (_key: string, fallback: string) => fallback,
    setReplacing: (keys: Set<string>, label: string) => { labels.push([[...keys], label]) },
    currentServerKey: () => '',
    disableStageActions: (busy: boolean) => { disabled.push(busy) },
  }
  syncClipOpsMarks(ports)
  allowed = false
  syncClipOpsMarks(ports)
  expect(labels).toEqual([
    [[''], 'Заменяю…'],
    [[], 'Заменяю…'],
  ])
  expect(disabled).toEqual([true, false])
})

it('keeps the add button disabled through the request and skips a replace toast after a lost response', async () => {
  let release!: (value: { extension_id: string; ops: [] }) => void
  const pending = new Promise<{ extension_id: string; ops: [] }>(resolve => { release = resolve })
  const button = { disabled: false }
  const sent: unknown[] = []
  let added = 0
  const adding = requestPageClipAdd(button, {
    count: () => '25',
    send: async (path, body) => { sent.push([path, body]); return pending },
    added: () => { added++ },
  })
  expect(button.disabled).toBe(true)
  release({ extension_id: 'e1', ops: [] })
  await adding
  expect(button.disabled).toBe(false)
  expect(sent).toEqual([['/clips', { count: 20 }]])
  expect(added).toBe(1)

  const replaced: unknown[] = []
  const answer = await requestPageClipReplace('a/b', null, {
    allowed: () => true,
    replacingTargets: () => new Set(),
    hidden: () => false,
    replaceOnce: async (_key, run) => { await run(); return null },
    send: async (path, body) => { replaced.push([path, body]); return { extension_id: 'e2', ops: [] } },
    replacing: () => { replaced.push('toast') },
  })
  expect(answer).toBeNull()
  expect(replaced).toEqual([['/clips/a%2Fb/replace', {}]])
})
