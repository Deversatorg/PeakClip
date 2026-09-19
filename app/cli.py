"""Служебные команды, которым не место в интерфейсе.

    py cli.py grant-admin alex@example.com
    py cli.py revoke-admin alex@example.com
    py cli.py verify-email alex@example.com
    py cli.py list-users
    py cli.py set-plan alex@example.com pro      # выдать тариф
    py cli.py list-plans
    py cli.py plan-set free monthly_minutes 400  # поменять потолок тарифа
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


def set_plan(email, plan_id):
    """Перевести человека на тариф. Оплаты пока нет — тариф выдаётся отсюда."""
    from models import Plan
    with session_factory()() as db:
        if db.get(Plan, plan_id) is None:
            known = ", ".join(row.id for row in db.execute(select(Plan)).scalars())
            print(f"Нет тарифа {plan_id}. Есть: {known}")
            sys.exit(1)
        user = _find(db, email)
        user.plan = plan_id
        db.commit()
        print(f"{user.email}: тариф {plan_id}")


# Поля тарифа, которые можно менять командой. Все — целые числа.
PLAN_FIELDS = ("monthly_minutes", "max_vod_minutes", "max_clips", "max_height",
               "retention_days")


def list_plans():
    from models import Plan
    with session_factory()() as db:
        for plan in db.execute(select(Plan).order_by(Plan.monthly_minutes)).scalars():
            print(f"{plan.id:8} {plan.title:12} минут в месяц {plan.monthly_minutes:5}, "
                  f"запись до {plan.max_vod_minutes} мин, клипов {plan.max_clips}, "
                  f"{plan.max_height}p, хранение {plan.retention_days} дн.")


def plan_set(plan_id, field, value):
    """Поменять потолок тарифа: цифры живут в базе, а не в коде (5.4 плана)."""
    from models import Plan
    if field not in PLAN_FIELDS:
        print(f"Поле {field} не меняется. Можно: {', '.join(PLAN_FIELDS)}")
        sys.exit(1)
    try:
        number = int(value)
    except ValueError:
        print(f"{value} — не целое число")
        sys.exit(1)
    if number <= 0:
        print("Потолок должен быть больше нуля")
        sys.exit(1)
    with session_factory()() as db:
        plan = db.get(Plan, plan_id)
        if plan is None:
            print(f"Нет тарифа {plan_id}")
            sys.exit(1)
        setattr(plan, field, number)
        db.commit()
        print(f"{plan_id}.{field} = {number}")
    if field == "retention_days":
        # Правило бакета берёт самый долгий срок среди тарифов: без
        # переустановки оно стёрло бы файлы раньше обещанного.
        print("Срок хранения поменялся — обновите правило бакета: py cli.py init-storage")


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
    "set-plan": (set_plan, 2),
    "list-plans": (list_plans, 0),
    "plan-set": (plan_set, 3),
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
