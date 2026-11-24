import { fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, expect, it, vi } from 'vitest'
import ResetPasswordPage from './ResetPasswordPage'
import SecretPrompt from '../components/auth/SecretPrompt'

// Страница ссылки сброса стояла без оформления: поле с классами field__*,
// которых нет в стилях, и без карточки .auth-page__card — сетка .auth-page
// растягивала заголовок, текст и форму на весь экран. Теперь это карточка
// с полем и кнопкой окна входа (auth.css).

afterEach(() => { vi.unstubAllGlobals() })

function page(path = '/reset-password?token=abc') {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <ResetPasswordPage />
    </MemoryRouter>,
  )
}

it('draws the reset form inside the auth card with styled field and button', () => {
  const { container } = page()
  const card = container.querySelector('.auth-page > .auth-page__card')
  expect(card).not.toBeNull()
  expect(card!.querySelector('h1')?.textContent).toBe('Новый пароль')
  const input = screen.getByLabelText('Пароль')
  expect(input.className).toContain('afield__input')
  expect(card!.contains(input)).toBe(true)
  expect(screen.getByRole('button', { name: 'Сохранить пароль' }).className).toContain('auth__submit')
  expect(container.querySelector('[class*="field__"]:not([class*="afield"])')).toBeNull()
})

it('shows a short password under the field, not as a banner', () => {
  const fetchMock = vi.fn()
  vi.stubGlobal('fetch', fetchMock)
  page()
  const input = screen.getByLabelText('Пароль')
  fireEvent.change(input, { target: { value: 'abc' } })
  fireEvent.click(screen.getByRole('button', { name: 'Сохранить пароль' }))
  expect(fetchMock).not.toHaveBeenCalled()
  expect(input.getAttribute('aria-invalid')).toBe('true')
  expect(screen.getByText('Не меньше 8 символов').className).toContain('afield__err')
  expect(screen.queryByRole('alert')).toBeNull()
  fireEvent.change(input, { target: { value: 'long-enough-1' } })
  expect(input.getAttribute('aria-invalid')).toBeNull()
})

it('shows a server refusal as a banner inside the card', async () => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(
    new Response(JSON.stringify({ detail: 'token_expired' }), { status: 400 }),
  ))
  const { container } = page()
  fireEvent.change(screen.getByLabelText('Пароль'), { target: { value: 'long-enough-1' } })
  fireEvent.click(screen.getByRole('button', { name: 'Сохранить пароль' }))
  const banner = await screen.findByRole('alert')
  expect(banner.className).toContain('auth__banner')
  expect(container.querySelector('.auth-page__card')!.contains(banner)).toBe(true)
})

it('uses auth field styles in the profile password prompt', () => {
  const t = (_key: string, fallback: string) => fallback
  const noop = () => undefined
  render(<SecretPrompt title="Смена пароля" submitLabel="Сменить" withNewPassword
                       pending={false} error={null} onSubmit={noop} onCancel={noop} t={t} />)
  expect(screen.getByLabelText('Пароль').className).toContain('afield__input')
  expect(screen.getByLabelText('Новый пароль').className).toContain('afield__input')
})
