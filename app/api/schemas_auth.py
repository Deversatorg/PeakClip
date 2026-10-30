"""Формы запросов входа и регистрации.

Правила повторяют frontend/src/components/auth/validation.js. Повторяют
намеренно: проверка на клиенте — это удобство (подсказать до отправки), а
проверка здесь — единственная, на которую можно полагаться.

Ответы об ошибках — коды, а не фразы: тексты и язык живут в интерфейсе
(frontend/src/components/auth/messages.js). Сервер, возвращающий готовую
русскую строку, ломает переключатель языка и заодно решает за интерфейс, как
её показать.
"""
from pydantic import BaseModel, EmailStr, Field, field_validator

from auth.passwords import MAX_LENGTH, MIN_LENGTH


class SignupRequest(BaseModel):
    name: str = Field("", max_length=40)
    email: EmailStr
    password: str = Field(min_length=MIN_LENGTH, max_length=MAX_LENGTH)
    # Галочка согласия в форме уже есть; без отметки аккаунт не создаётся, а
    # отметка сохраняется временем (users.accepted_terms_at).
    terms: bool = False
    terms_version: str | None = Field(None, max_length=64)
    invite_token: str | None = Field(None, max_length=128)

    @field_validator("name")
    @classmethod
    def _trim(cls, value: str) -> str:
        return value.strip()


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=MAX_LENGTH)
    # «Запомнить меня на этой машине». Снятая галочка — кука до закрытия
    # браузера (sessions.set_cookie). По умолчанию — как было: запомнить.
    remember: bool = True


class TokenRequest(BaseModel):
    token: str = Field(min_length=1, max_length=256)


class ForgotRequest(BaseModel):
    email: EmailStr


class ResetRequest(BaseModel):
    token: str = Field(min_length=1, max_length=256)
    password: str = Field(min_length=MIN_LENGTH, max_length=MAX_LENGTH)


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(min_length=1, max_length=MAX_LENGTH)
    new_password: str = Field(min_length=MIN_LENGTH, max_length=MAX_LENGTH)


class DeleteAccountRequest(BaseModel):
    # Пароль спрашивается ещё раз намеренно: удаление необратимо, а открытая
    # вкладка на чужом компьютере — обычное дело.
    password: str = Field(min_length=1, max_length=MAX_LENGTH)
