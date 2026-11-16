import { act, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { expect, it, vi } from 'vitest'
import { fixture, respond, serve, type Call } from '../test/fakeApi'
import ProfilePage from './ProfilePage'

// «Остановить» на карточке идущего прогона в профиле (stopRun в ProfilePage.jsx):
// кнопка в два нажатия, затем POST /api/jobs/{id}/cancel через shared/api/jobs.
// Принятая отмена (2xx) переводит карточку в «Останавливаю…»; отказ сервера (404 —
// «задачи нет» здесь отказ, как и раньше) и обрыв сети оставляют кнопку на месте:
// карточка не должна навсегда застыть на «Останавливаю…», пока прогон идёт дальше.
// Страница настоящая — ProfilePage, ClipHistoryTab, HistoryRun; подменены fetch
// (test/fakeApi.ts, ответы отмены — эталоны frontend/test/fixtures/api/m/jobs/) и
// editorPage, который ClipHistoryTab зовёт ради окна правки (с остановкой он не связан
// и страницу целиком в тесте не поднять).

vi.mock('../features/clip-editor/editorPage', () => ({ startEditorPage: () => ({ openRunForEditing: () => undefined }) }))

// Первый случай файла ещё и поднимает страницу с ленивыми вкладками, а поиск
// кнопки сам ждёт до 5 с — столько же, сколько тест по умолчанию. Под нагрузкой
// полного прогона этого не хватало (2026-11-12: 4 отказа из 6 прогонов, отдельно
// случай идёт за 1,9 с). Запас — у всего файла.
vi.setConfig({ testTimeout: 15_000 })

const CANCEL = 'POST /api/jobs/{job_id}/cancel'
const JOB = 'job-1'
const STOPPING = 'Останавливаю...'

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status })

// Идущий прогон — ответ эталона GET /api/runs/active, с нашим номером и временем старта.
const RUN = {
  ...(fixture('GET /api/runs/active', 'running').response.body as { run: Record<string, unknown> }).run,
  runId: JOB,
  startedAt: '2026-10-21T08:00:00Z',
}

/** Профиль с идущим прогоном; отмена отвечает так, как решил тест. Возвращает журнал запросов. */
function openProfile(cancel: (call: Call) => Response): Call[] {
  return serve((call) => {
    switch (call.url) {
      case '/api/health':
        return json({ ok: true, auth: true, lab: false, google: false })
      case '/api/auth/me':
        return json({ id: 'u-1', name: 'Анна', email: 'anna@example.com' })
      case '/api/runs':
        return json({ runs: [], total: 0, active: RUN })
      case '/api/runs/active':
        return json({ run: RUN })
      case '/api/account/storage':
        return json({ outputBytes: 0, cacheBytes: 0, freeBytes: 0 })
      case '/api/account/quota':
        return json({ unlimited: true })
      case `/api/jobs/${JOB}/cancel`:
        return cancel(call)
      default:
        return json({ detail: 'нет такого маршрута' }, 404)
    }
  })
}

const cancels = (calls: Call[]) => calls.filter((c) => c.url.endsWith('/cancel'))

/** Нажать «Остановить» и подтвердить «Точно остановить?». */
async function stop() {
  const user = userEvent.setup()
  render(
    <MemoryRouter>
      <ProfilePage />
    </MemoryRouter>,
  )
  await user.click(await screen.findByRole('button', { name: 'Остановить: Стрим' }, { timeout: 5000 }))
  await user.click(await screen.findByRole('button', { name: 'Точно остановить?: Стрим' }))
}

/** Дать остановке договорить: после неё в карточке ничего не меняется, ждать нечего. */
const settle = () =>
  act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0))
  })

const answer = (scenario: string) => (_call: Call) => respond(fixture(CANCEL, scenario))

it('«Остановить»: отмена принята (2xx) — карточка пишет «Останавливаю…», кнопка выключена', async () => {
  const calls = openProfile(answer('ok_running'))
  await stop()
  const stopping = await screen.findByText(STOPPING)
  expect(stopping.closest('button')).toBeDisabled()
  expect(cancels(calls)).toHaveLength(1)
  expect(cancels(calls)[0]?.init).toEqual({ method: 'POST' })
  expect(screen.queryByRole('button', { name: /Остановить: Стрим/ })).toBeNull()
})

it('«Остановить»: другой 2xx (прогон уже закончился, {ok: false}) тоже принят — как и раньше', async () => {
  openProfile(answer('already_done'))
  await stop()
  expect(await screen.findByText(STOPPING)).toBeInTheDocument()
})

it('«Остановить»: 404 «задачи нет» — отказ, кнопка остаётся и снова доступна', async () => {
  const calls = openProfile(answer('not_found'))
  await stop()
  await waitFor(() => expect(cancels(calls)).toHaveLength(1))
  await settle()
  expect(screen.queryByText(STOPPING)).toBeNull()
  expect(screen.getByRole('button', { name: 'Остановить: Стрим' })).toBeEnabled()
})

it('«Остановить»: отказ сервера (500) — кнопка остаётся', async () => {
  const calls = openProfile(() => json({ detail: 'x' }, 500))
  await stop()
  await waitFor(() => expect(cancels(calls)).toHaveLength(1))
  await settle()
  expect(screen.queryByText(STOPPING)).toBeNull()
  expect(screen.getByRole('button', { name: 'Остановить: Стрим' })).toBeEnabled()
})

it('«Остановить»: обрыв сети — кнопка остаётся, сбой уходит в консоль', async () => {
  const log = vi.spyOn(console, 'error').mockImplementation(() => undefined)
  const failure = new TypeError('Failed to fetch')
  const calls = openProfile(() => {
    throw failure
  })
  await stop()
  await waitFor(() => expect(cancels(calls)).toHaveLength(1))
  await settle()
  expect(log).toHaveBeenCalledWith('Cancel request failed', failure)
  expect(screen.queryByText(STOPPING)).toBeNull()
  expect(screen.getByRole('button', { name: 'Остановить: Стрим' })).toBeEnabled()
})
