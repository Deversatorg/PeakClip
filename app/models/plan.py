"""Тарифы: сколько можно нарезать и как долго хранится результат."""
from sqlalchemy import Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from db import Base


class Plan(Base):
    """Потолки одного тарифа.

    Живут в таблице, а не в коде: цифры — продуктовое решение, и узнавать, что
    одна из них не та, правкой исходников и выкатом — плохой способ. Менять —
    `py cli.py plan-set <тариф> <поле> <значение>`.

    Одновременных прогонов здесь нет намеренно: их ограничивает уникальный
    индекс «один активный прогон на человека» (этап 3), и он один для всех,
    пока видеокарта одна. Столбец, который ничего не ограничивает, обещал бы
    платному тарифу то, чего сервис дать не может.
    """
    __tablename__ = "plans"

    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    title: Mapped[str] = mapped_column(String(64), nullable=False, default="")

    # Минут исходного видео в календарный месяц UTC.
    monthly_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    # Самая длинная запись, которую тариф берёт в работу целиком.
    max_vod_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    max_clips: Mapped[int] = mapped_column(Integer, nullable=False)
    # Высота кадра: 720 или 1080. Числом, а не строкой «720p»: сравнивать
    # «не выше» строкой значило бы полагаться на порядок букв.
    max_height: Mapped[int] = mapped_column(Integer, nullable=False)
    retention_days: Mapped[int] = mapped_column(Integer, nullable=False)
