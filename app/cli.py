"""Служебные команды, которым не место в интерфейсе.

    py cli.py grant-admin alex@example.com
    py cli.py revoke-admin alex@example.com
    py cli.py verify-email alex@example.com
    py cli.py list-users
    py cli.py cleanup-expired       # уборка по сроку хранения
    py cli.py init-storage          # бакет и правило жизненного цикла

Права администратора выдаются отсюда, а не галочкой в форме регистрации, по
очевидной причине: галочку в форме регистрации поставит кто угодно.
"""
import os
import sys

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
for _path in (BASE_DIR, os.path.join(BASE_DIR, "src")):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from sqlalchemy import select  # noqa: E402

from db import session_factory  # noqa: E402
from models import User  # noqa: E402
from settings import settings  # noqa: E402


def _find(db, email):
    user = db.execute(
        select(User).where(User.email == email.strip().lower())
    ).scalar_one_or_none()
    if user is None:
        print(f"Нет пользователя с адресом {email}")
        sys.exit(1)
    return user


def grant_admin(email):
    with session_factory()() as db:
        user = _find(db, email)
        user.role = "admin"
        db.commit()
        print(f"{user.email}: права администратора выданы")


def revoke_admin(email):
    with session_factory()() as db:
        user = _find(db, email)
        user.role = "user"
        db.commit()
        print(f"{user.email}: права администратора сняты")


def verify_email(email):
    """Подтвердить адрес руками — когда почта ещё не настроена."""
    from auth.sessions import now
    with session_factory()() as db:
        user = _find(db, email)
        user.email_verified_at = user.email_verified_at or now()
        db.commit()
        print(f"{user.email}: адрес отмечен подтверждённым")


def list_users():
    with session_factory()() as db:
        rows = db.execute(select(User).order_by(User.created_at)).scalars().all()
        if not rows:
            print("Пользователей нет")
            return
        for user in rows:
            marks = []
            if user.role == "admin":
                marks.append("админ")
            marks.append("подтверждён" if user.email_verified_at else "не подтверждён")
            if user.deleted_at:
                marks.append("удалён")
            print(f"{user.email:40} {user.plan:8} {', '.join(marks)}")


def cleanup_expired():
    """Убрать прогоны с истёкшим сроком: объекты, строки, локальные папки."""
    from jobs.cleanup import cleanup_expired as run
    summary = run()
    print(f"Прогонов убрано: {summary['jobs']}, объектов: {summary['objects']}, "
          f"папок: {summary['folders']}")


def init_storage():
    """Создать бакет и поставить правило жизненного цикла."""
    import blobs
    if not blobs.enabled():
        print("Хранилище не настроено: PEAKCLIP_STORAGE_BUCKET пуст")
        sys.exit(1)
    blobs.ensure_bucket()
    print(f"Бакет {settings.storage_bucket} готов")


COMMANDS = {
    "grant-admin": (grant_admin, 1),
    "revoke-admin": (revoke_admin, 1),
    "verify-email": (verify_email, 1),
    "list-users": (list_users, 0),
    "cleanup-expired": (cleanup_expired, 0),
    "init-storage": (init_storage, 0),
}


def main(argv):
    if not settings.database_url:
        print("Не задан PEAKCLIP_DATABASE_URL — аккаунтов в этой установке нет")
        return 1
    if not argv or argv[0] not in COMMANDS:
        print(__doc__.strip())
        return 1
    handler, arity = COMMANDS[argv[0]]
    args = argv[1:]
    if len(args) != arity:
        print(f"Команде {argv[0]} нужно аргументов: {arity}")
        return 1
    handler(*args)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
