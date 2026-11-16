"""Подключение к продуктовой базе: движок, сессии, общий Base.

Движок создаётся ЛЕНИВО, при первом обращении, и это не оптимизация. Модуль
попадает в цепочку импорта приложения, а `import app` выполняют восемь тестов,
каждый своим процессом, на машине без Postgres. Движок, созданный на импорте,
превратил бы «нет базы» в «не запускается ничего», включая нарезку клипов,
которой база не нужна вовсе.

По той же причине пустой PEAKCLIP_DATABASE_URL — рабочее состояние, а не
ошибка. Ругается не импорт, а первая же попытка открыть сессию, и ругается
по делу: с адресом, которого не хватает, а не с `NoneType`.
"""
from collections.abc import Iterator

from sqlalchemy import MetaData, create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from settings import settings

# Имена ограничений задаются здесь и до первой миграции. Иначе Postgres
# раздаёт их сам, autogenerate называет их по-своему, и однажды downgrade не
# сможет удалить то, что не умеет назвать.
NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


_engine = None
_session_factory = None


def engine():
    """Движок на весь процесс. Создаётся при первом обращении, не на импорте."""
    global _engine
    if _engine is None:
        if not settings.database_url:
            raise RuntimeError(
                "Не задан PEAKCLIP_DATABASE_URL — адрес продуктовой базы. "
                "Пример: postgresql+psycopg://peakclip:пароль@postgres:5432/peakclip"
            )
        _engine = create_engine(
            settings.database_url,
            # Psycopg автоматически именует подготовленные запросы _pg3_0,
            # _pg3_1 и т.д. Если такое имя уже есть в серверной сессии,
            # heartbeat и запись готового клипа получают
            # DuplicatePreparedStatement. Коротким ORM-запросам приложения
            # серверная подготовка не нужна.
            connect_args={"prepare_threshold": None},
            # Соединение, простоявшее ночь, к утру может быть закрыто с той
            # стороны. Без проверки это выглядит как случайная ошибка первого
            # утреннего запроса.
            pool_pre_ping=True,
            pool_size=5,
            max_overflow=5,
            pool_timeout=2,
            future=True,
        )
    return _engine


def session_factory():
    global _session_factory
    if _session_factory is None:
        _session_factory = sessionmaker(
            bind=engine(), autoflush=False, expire_on_commit=False, future=True)
    return _session_factory


def get_session() -> Iterator[Session]:
    """Зависимость FastAPI: сессия на запрос, закрывается в любом случае."""
    with session_factory()() as session:
        yield session


def reset():
    """Забыть движок и фабрику — для тестов, меняющих адрес базы на ходу."""
    global _engine, _session_factory
    if _engine is not None:
        _engine.dispose()
    _engine = None
    _session_factory = None
