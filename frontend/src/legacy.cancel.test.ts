// @vitest-environment node
import { afterEach, expect, it, vi } from 'vitest'
import { cancelJob } from './shared/api/jobs'
import { serve } from './test/fakeApi'
import { sliceLegacy } from './test/legacySlice'

afterEach(() => vi.unstubAllGlobals())

function setup() {
  let epoch = 0
  const button = { disabled: false, textContent: '' }
  const banners: string[] = []
  const scope = sliceLegacy<{
    CURRENT_JOB: string | null
    cancelCurrentJob(): Promise<void>
  }>(['cancelCurrentJob'], {
    CURRENT_JOB: 'job-A',
    runStore: { getSnapshot: () => ({ epoch }) },
    cancelJob,
    $: () => button,
    tk: (key: string) => key,
    showBanner: (message: string) => banners.push(message),
  })
  return { scope, button, banners, changeAccount: () => { epoch++ } }
}

function delayed() {
  let resolve!: (response: Response) => void
  const promise = new Promise<Response>(r => { resolve = r })
  return { promise, resolve }
}

it('отказ отмены оставляет кнопку доступной для повторной попытки', async () => {
  const view = setup()
  serve(() => new Response('{}', { status: 500 }))
  await view.scope.cancelCurrentJob()
  expect(view.button).toEqual({ disabled: false, textContent: 'btn_cancel' })
  expect(view.banners).toEqual(['err_cancel_failed'])
})

it('ответ отмены прежнего задания не меняет кнопку после выбора другого', async () => {
  const view = setup()
  const gate = delayed()
  serve(() => gate.promise)
  const pending = view.scope.cancelCurrentJob()
  view.scope.CURRENT_JOB = 'job-B'
  gate.resolve(new Response('{}', { status: 500 }))
  await pending
  expect(view.button).toEqual({ disabled: true, textContent: 'status_cancelling' })
  expect(view.banners).toEqual([])
})

it('ответ отмены прежнего аккаунта не меняет новый экран', async () => {
  const view = setup()
  const gate = delayed()
  serve(() => gate.promise)
  const pending = view.scope.cancelCurrentJob()
  view.changeAccount()
  gate.resolve(new Response('{}', { status: 500 }))
  await pending
  expect(view.banners).toEqual([])
})
