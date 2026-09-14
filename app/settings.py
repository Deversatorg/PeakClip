"""Одно место для всех переменных окружения приложения.

До этого файла настройки читались там, где понадобились: порт и перезагрузка в
конце app.py, адреса Ollama — в reranker.py и title_engine.py. Пока запуск был
один и локальный, это никому не мешало. Для сервиса важно другое: видеть весь
список переключателей сразу, потому что забытый в проде флаг — это не опечатка,
а открытая наружу лаборатория.

Умолчания подобраны так, чтобы забытая переменная давала безопасный результат:
lab выключен, адрес базы пуст. Локальная разработка включает лабораторию явно —
она прописана в app/docker-compose.yml.

Значения читаются один раз при импорте. Перечитывать их в обработчиках нечего:
переменные окружения по ходу работы процесса не меняются, а если поменялись —
это перезапуск.
"""
import os

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = os.path.dirname(os.path.abspath(__file__))


class Settings(BaseSettings):
    # Путь к .env — абсолютный, от этого файла. Относительный «.env» читался бы
    # от рабочей папки, а она разная: тесты запускаются из корня репозитория,
    # приложение — из app/, контейнер — из /app. Настройки, которые есть не при
    # каждом способе запуска, хуже, чем их отсутствие.
    model_config = SettingsConfigDict(
        env_prefix="PEAKCLIP_",
        env_file=os.path.join(BASE_DIR, ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Лабораторные маршруты: обучение, слепые сравнения, лор, состояние
    # датасета. Это инструменты разработки, и в публичной сборке их нет.
    lab: bool = False

    # Пока сервис локальный, звёздочка ничего не открывает: наружу он не
    # смотрит. На этапе 8 сюда встанет конкретный домен.
    cors_origins: list[str] = Field(default_factory=lambda: ["*"])

    port: int = 8420
    reload: bool = True

    # Адрес продуктовой базы, например:
    #   postgresql+psycopg://peakclip:...@postgres:5432/peakclip
    # Пусто — значит базы нет. Это рабочее состояние: до этапа 2 ни один
    # маршрут в неё не ходит, и приложение обязано подниматься без неё —
    # иначе нарезка клипов на машине без Postgres перестала бы работать
    # из-за подсистемы, которой она не пользуется.
    database_url: str = ""

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _split_origins(cls, value):
        """`a.com, b.com` — такой же допустимый список, как JSON-массив.

        Без этого pydantic-settings ждёт от списка строго JSON, и обычная
        строка в docker-compose.yml роняла бы приложение на старте с ошибкой
        разбора, а не поднимала бы его с нужными доменами.
        """
        if isinstance(value, str):
            parts = [item.strip() for item in value.split(",") if item.strip()]
            return parts or ["*"]
        return value


settings = Settings()
