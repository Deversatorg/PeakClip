import { render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { expect, it } from 'vitest'
import HistoryRun from './HistoryRun'

// У законченной лайв-сессии (kind='stream') сервер не принимает правку, удаление
// отдельного клипа и оценку (rerender, clip_manage, clip_feedback — только VOD).
// Карточка эти действия не показывает; скачивание и звезда остаются. У обычной
// нарезки всё на месте.

const t = (_key: string, fallback: string) => fallback
const noop = () => undefined

const run = (kind: string) => ({
  runId: 'run-' + kind,
  kind,
  endReason: 'stopped',
  title: 'Стрим',
  sourceUrl: 'https://www.twitch.tv/somebody',
  platform: 'twitch',
  status: 'done',
  startedAt: '2026-11-23T10:00:00Z',
  clips: [{
    key: 'c1',
    title: 'Момент',
    url: '/files/c1.mp4',
    mainUrl: '/files/c1.mp4',
    bare: true,
    vertical: 'off',
    resolution: '1080p',
  }],
})

function card(kind: string) {
  render(
    <MemoryRouter>
      <HistoryRun run={run(kind)} open goneClips={new Set()} t={t} lang="ru"
                  onToggle={noop} onPin={noop} onDelete={noop} onEdit={noop}
                  onFavorite={noop} onDeleteClip={noop} onRated={noop} onStop={noop} />
    </MemoryRouter>,
  )
  return within(screen.getByRole('list'))
}

it('клип лайва: нет «Редактировать», удаления клипа и оценки; скачивание и звезда есть', () => {
  const clip = card('stream')
  expect(clip.queryByRole('button', { name: /Редактировать/ })).toBeNull()
  expect(clip.queryByRole('button', { name: /Удалить клип/ })).toBeNull()
  expect(clip.queryByRole('group', { name: 'Насколько хорош клип?' })).toBeNull()
  // Скачивание идёт сразу, без вопроса «вшить или править».
  expect(clip.getByRole('button', { name: /Скачать/ })).not.toHaveAttribute('aria-expanded')
  expect(clip.getByRole('button', { name: /В избранное/ })).toBeInTheDocument()
})

it('клип обычной нарезки: правка, удаление и оценка на месте', () => {
  const clip = card('run')
  expect(clip.getByRole('button', { name: /Редактировать/ })).toBeInTheDocument()
  expect(clip.getByRole('button', { name: /Удалить клип/ })).toBeInTheDocument()
  expect(clip.getByRole('group', { name: 'Насколько хорош клип?' })).toBeInTheDocument()
  expect(clip.getByRole('button', { name: /Скачать/ })).toHaveAttribute('aria-expanded', 'false')
})
