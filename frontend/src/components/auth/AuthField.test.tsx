import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { ComponentType } from 'react'
import { describe, expect, it, vi } from 'vitest'
import AuthFieldJs from './AuthField'

// AuthField.jsx не тронут и без типов: из деструктурирования пропсов TypeScript
// выводит все поля без значения по умолчанию обязательными (any). Новый код на
// границе со старым описывает те пропсы, которыми пользуется.
const AuthField = AuthFieldJs as ComponentType<{
  label: string
  value: string
  onChange: (value: string) => void
  type?: string
  error?: string
  peekLabels?: { show: string; hide: string }
}>

describe('AuthField', () => {
  it('ties the label and the error to the input', () => {
    render(
      <AuthField
        label="Почта"
        value=""
        onChange={vi.fn()}
        error="Похоже, в адресе опечатка"
      />,
    )

    const input = screen.getByLabelText('Почта')
    expect(input).toHaveAttribute('aria-invalid', 'true')
    expect(input).toHaveAccessibleDescription('Похоже, в адресе опечатка')
  })

  it('passes what is typed to onChange', async () => {
    const onChange = vi.fn()
    render(<AuthField label="Почта" value="" onChange={onChange} />)

    await userEvent.type(screen.getByLabelText('Почта'), 'a')

    expect(onChange).toHaveBeenLastCalledWith('a')
  })

  it('shows and hides the password on request', async () => {
    const user = userEvent.setup()
    render(
      <AuthField
        label="Пароль"
        type="password"
        value="secret"
        onChange={vi.fn()}
        peekLabels={{ show: 'Показать', hide: 'Скрыть' }}
      />,
    )
    const input = screen.getByLabelText('Пароль')
    expect(input).toHaveAttribute('type', 'password')

    await user.click(screen.getByRole('button', { name: 'Показать' }))

    expect(input).toHaveAttribute('type', 'text')
    expect(screen.getByRole('button', { name: 'Скрыть' })).toHaveAttribute(
      'aria-pressed',
      'true',
    )
  })
})
