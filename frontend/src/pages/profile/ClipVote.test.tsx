import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import ClipVote from './ClipVote'
import { ClipVoteController, type ClipRating, type ClipVoteResult } from '../../features/clip-editor/ClipVoteController'

const t = (_key: string, fallback: string) => fallback
const rating = (grade: number, reasons: string[] = [], note = ''): ClipRating => ({ grade, reasons, note })

function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>((done) => { resolve = done })
  return { promise, resolve: (value: T) => resolve(value) }
}

afterEach(() => vi.useRealTimers())

describe('ClipVote shared views', () => {
  it('shares a real zero rating and reasons across both views, then filters reasons on grade change', async () => {
    const send = vi.fn(async (_run: string, _clip: string, value: ClipRating | null) => {
      // Mirror sendRating's server-facing reason whitelist for each grade.
      const reasons = value?.grade === 0 ? ['no_audio', 'bad_video', 'desync']
        : value?.grade === 1 ? ['wrong_moment', 'cut_start', 'cut_end', 'bad_frame', 'subtitles', 'title'] : []
      const saved = value && { ...value, reasons: (value.reasons || []).filter((reason) => reasons.includes(reason)) }
      return { ok: true, rating: saved || null, problem: '' }
    })
    const controller = new ClipVoteController(null, send)
    render(<>
      <ClipVote runId="run-a" clipKey="clip-a" t={t} controller={controller} />
      <ClipVote runId="run-a" clipKey="clip-a" t={t} controller={controller} />
    </>)
    const groups = screen.getAllByRole('group', { name: 'Насколько хорош клип?' })
    const first = within(groups[0]!)
    const second = within(groups[1]!)

    fireEvent.click(first.getByRole('button', { name: '0 · Сломан' }))
    await act(async () => {})
    expect(send).toHaveBeenLastCalledWith('run-a', 'clip-a', rating(0))
    expect(first.getByRole('button', { name: '0 · Сломан' })).toHaveAttribute('aria-pressed', 'true')
    expect(second.getByRole('button', { name: '0 · Сломан' })).toHaveAttribute('aria-pressed', 'true')

    fireEvent.click(screen.getAllByRole('button', { name: 'Нет звука' })[0]!)
    await act(async () => {})
    expect(send).toHaveBeenLastCalledWith('run-a', 'clip-a', rating(0, ['no_audio']))
    expect(screen.getAllByRole('button', { name: 'Нет звука' })[1]).toHaveAttribute('aria-pressed', 'true')

    fireEvent.click(second.getByRole('button', { name: '1 · Слабый' }))
    await act(async () => {})
    expect(send).toHaveBeenLastCalledWith('run-a', 'clip-a', rating(1))
    expect(screen.getAllByRole('button', { name: 'Обрезано начало' })[0]).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Нет звука' })).not.toBeInTheDocument()
    expect(second.getByRole('button', { name: '1 · Слабый' })).toHaveAttribute('aria-pressed', 'true')
    controller.dispose()
  })

  it('serializes rapid clicks from either view and builds the second request from confirmed state', async () => {
    const firstReply = deferred<ClipVoteResult>()
    const send = vi.fn()
      .mockImplementationOnce(() => firstReply.promise)
      .mockImplementation(async (_run: string, _clip: string, value: ClipRating | null) => ({ ok: true, rating: value, problem: '' }))
    const controller = new ClipVoteController(null, send)
    render(<>
      <ClipVote runId="r" clipKey="c" t={t} controller={controller} />
      <ClipVote runId="r" clipKey="c" t={t} controller={controller} />
    </>)
    const groups = screen.getAllByRole('group', { name: 'Насколько хорош клип?' })
    fireEvent.click(within(groups[0]!).getByRole('button', { name: '0 · Сломан' }))
    fireEvent.click(within(groups[1]!).getByRole('button', { name: '1 · Слабый' }))
    await act(async () => {})

    expect(send).toHaveBeenCalledTimes(1)
    expect(send.mock.calls[0]).toEqual(['r', 'c', rating(0)])
    expect(screen.getAllByRole('region')[0]).toHaveAttribute('aria-busy', 'true')
    await act(async () => firstReply.resolve({ ok: true, rating: rating(0), problem: '' }))
    await act(async () => {})
    expect(send).toHaveBeenCalledTimes(2)
    expect(send.mock.calls[1]).toEqual(['r', 'c', rating(1)])
    controller.dispose()
  })

  it('rolls failed saves back in both views and shows the translated failure status', async () => {
    const send = vi.fn(async () => ({ ok: false, rating: null, problem: 'failed' }))
    const controller = new ClipVoteController(rating(0), send)
    render(<>
      <ClipVote runId="r" clipKey="c" rating={rating(0)} t={t} controller={controller} />
      <ClipVote runId="r" clipKey="c" rating={rating(0)} t={t} controller={controller} />
    </>)
    const groups = screen.getAllByRole('group', { name: 'Насколько хорош клип?' })
    fireEvent.click(within(groups[0]!).getByRole('button', { name: '1 · Слабый' }))
    await act(async () => {})

    expect(send).toHaveBeenCalledWith('r', 'c', rating(1))
    for (const group of groups) {
      expect(within(group).getByRole('button', { name: '0 · Сломан' })).toHaveAttribute('aria-pressed', 'true')
      expect(within(group).getByRole('button', { name: '1 · Слабый' })).toHaveAttribute('aria-pressed', 'false')
    }
    expect(screen.getAllByText('Оценка не сохранилась. Попробуйте ещё раз.')).toHaveLength(2)
    controller.dispose()
  })

  it('uses the history line variant by default', () => {
    const controller = new ClipVoteController(null)
    const { container, unmount } = render(<ClipVote runId="r" clipKey="c" t={t} controller={controller} />)
    expect(container.querySelector('.cvote')).toHaveClass('cvote--line')
    unmount()
    controller.dispose()
  })
})
