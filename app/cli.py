"""Служебные команды, которым не место в интерфейсе.

    py cli.py grant-admin alex@example.com
    py cli.py revoke-admin alex@example.com
    py cli.py verify-email alex@example.com
    py cli.py list-users
    py cli.py set-plan alex@example.com pro      # выдать тариф
    py cli.py list-plans
    py cli.py plan-set free monthly_minutes 400  # поменять потолок тарифа
    py cli.py cleanup-expired       # уборка по сроку хранения
    py cli.py sweep-stale           # закрыть потерянные прогоны и вернуть минуты
    py cli.py prune-candidate-cache # ограничить кэш кандидатов без активных VOD
    py cli.py compact-redis-aof     # убрать истёкшие ключи из файла Redis AOF
    py cli.py sync-backups          # дампы базы — в хранилище, 14 последних
    py cli.py verify-backup-copy    # последний удалённый дамп совпадает с локальным
    py cli.py init-storage          # бакет и правило жизненного цикла
    py cli.py storage-audit         # сверить объекты бакета с учётом в БД
    py cli.py invite-create alex@example.com   # создать инвайт в закрытую бету
    py cli.py invite-list           # список инвайтов
    py cli.py invite-revoke alex@example.com   # отозвать инвайты

Права администратора выдаются отсюда, а не галочкой в форме регистрации, по
очевидной причине: галочку в форме регистрации поставит кто угодно.
"""
import os
import re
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
          f"папок: {summary['folders']}, потерянных воркеров: {summary['stale_jobs']}")
    print(f"Историй старше срока удалено: {summary['history_pruned']}, "
          f"старых отзывов: {summary['pilot_feedback']}, "
          f"записей аудита: {summary['audit_log']}")
    print(f"Старых записей учёта: {summary['usage_events']}, "
          f"маркеров удалённых аккаунтов: {summary['tombstones_pruned']}")
    print(f"Просроченных сессий: {summary['sessions']}, почтовых токенов: "
          f"{summary['email_tokens']}, старых приглашений: {summary['invitations']}")


def sweep_stale():
    """Закрыть прогоны без heartbeat, не дожидаясь следующего запуска."""
    from jobs.sweeper import sweep_stale as run
    with session_factory()() as db:
        count = run(db)
    if count:
        print(f"Потерянных прогонов закрыто: {count}")


def prune_candidate_cache():
    """Ограничить кэш аудио/транскриптов, сохранив активные VOD."""
    from candidate_cache_store import candidates_root, prune_candidate_cache as prune
    from models import Job

    limit = int(settings.candidate_cache_max_gib * 1024 ** 3)
    max_age_seconds = settings.candidate_cache_max_age_days * 86400
    if not limit and not max_age_seconds:
        print("Кэш кандидатов: очистка выключена")
        return
    with session_factory()() as db:
        active = set(db.scalars(select(Job.vod_id).where(
            Job.status.in_(("queued", "running")))))
    summary = prune(candidates_root(), limit, active,
                    max_age_seconds=max_age_seconds)
    print("Кэш кандидатов: удалено VOD {removed_vods}, освобождено {removed_bytes} Б, "
          "по возрасту {expired_vods}, осталось {after_bytes} Б; "
          "активных пропущено {skipped_active}, "
          "занятых {skipped_locked}, небезопасных {skipped_unsafe}".format(**summary))


def compact_redis_aof():
    """Rewrite AOF; return whether the daily attempt can be considered done."""
    from jobs import bus

    connection = bus.raw_client()
    if connection is None:
        print("Redis AOF: очередь недоступна, повторить через 10 минут")
        return False
    persistence = connection.info("persistence")
    if not persistence.get("aof_enabled"):
        print("Redis AOF: выключен, компактация не требуется")
        return True
    if persistence.get("aof_rewrite_in_progress"):
        print("Redis AOF: компактация уже идёт")
        return True
    if connection.bgrewriteaof() is False:
        print("Redis AOF: компактация не запущена, повторить через 10 минут")
        return False
    print("Redis AOF: запущена компактация")
    return True


# Где лежат дампы базы: в томе, куда их пишет служба backup (scripts/db), и
# под каким префиксом они живут в хранилище. Префикс не users/: правило
# жизненного цикла бакета стирает users/ по сроку хранения клипов, а дампы
# должны жить своим сроком.
BACKUP_DIR = os.environ.get("PEAKCLIP_BACKUP_DIR", "/backups")
BACKUP_PREFIX = "backups/db/"
BACKUP_KEEP = 14
_DB_DUMP_NAME = re.compile(r"peakclip-\d{8}T\d{6}Z\.dump\Z")


def sync_backups():
    """Увезти дампы базы в хранилище и держать там 14 последних.

    Том с дампами лежит на том же диске, что и база: умер диск — умерли обе.
    Копия в хранилище — единственная, которая переживает машину.
    """
    import blobs
    if not blobs.enabled():
        print("Хранилище не настроено: дампы остаются только в томе")
        return
    if not os.path.isdir(BACKUP_DIR):
        print(f"Нет папки дампов {BACKUP_DIR}")
        return

    s3 = blobs.client()
    bucket = settings.storage_bucket
    remote = []
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=BACKUP_PREFIX):
        remote.extend(key for item in page.get("Contents", [])
                      if (key := item.get("Key", "")).startswith(BACKUP_PREFIX)
                      and _DB_DUMP_NAME.fullmatch(key[len(BACKUP_PREFIX):]))

    local = sorted(name for name in os.listdir(BACKUP_DIR)
                   if _DB_DUMP_NAME.fullmatch(name)
                   and os.path.isfile(os.path.join(BACKUP_DIR, name)))
    uploaded = 0
    for name in local:
        key = BACKUP_PREFIX + name
        if key not in remote:
            blobs.put_file(key, os.path.join(BACKUP_DIR, name), "application/octet-stream")
            remote.append(key)
            uploaded += 1

    # Имена сортируются по времени сами: в них дата.
    stale = sorted(remote, reverse=True)[BACKUP_KEEP:]
    for key in stale:
        s3.delete_object(Bucket=bucket, Key=key)
    print(f"Дампы: увезено {uploaded}, в хранилище {len(remote) - len(stale)}, "
          f"удалено старых {len(stale)}")


def verify_backup_copy(backup_dir=None, s3=None, bucket=None):
    """Read the full off-host dump and compare it with the locally restored copy."""
    import hashlib
    import blobs

    backup_dir = BACKUP_DIR if backup_dir is None else backup_dir
    bucket = settings.storage_bucket if bucket is None else bucket
    if not bucket:
        raise RuntimeError("Бакет для проверки дампа не настроен")
    local = sorted(name for name in os.listdir(backup_dir)
                   if _DB_DUMP_NAME.fullmatch(name)
                   and os.path.isfile(os.path.join(backup_dir, name)))
    if not local:
        raise RuntimeError("Нет локального дампа базы для сравнения")
    name = local[-1]

    local_hash = hashlib.sha256()
    with open(os.path.join(backup_dir, name), "rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            local_hash.update(chunk)

    s3 = blobs.client() if s3 is None else s3
    body = s3.get_object(Bucket=bucket, Key=BACKUP_PREFIX + name)["Body"]
    remote_hash = hashlib.sha256()
    try:
        for chunk in iter(lambda: body.read(1024 * 1024), b""):
            remote_hash.update(chunk)
    finally:
        body.close()
    if remote_hash.digest() != local_hash.digest():
        raise RuntimeError(f"Удалённый дамп {name} не совпадает с локальным")
    print(f"Копия в бакете совпадает с локальным дампом {name}")
    return name


def init_storage():
    """Создать бакет и поставить правило жизненного цикла."""
    import blobs
    if not blobs.enabled():
        print("Хранилище не настроено: PEAKCLIP_STORAGE_BUCKET пуст")
        sys.exit(1)
    blobs.ensure_bucket()
    print(f"Бакет {settings.storage_bucket} готов")


def storage_audit():
    """Read-only bucket inventory for the pilot storage budget."""
    import json
    from jobs.storage_audit import snapshot

    print(json.dumps(snapshot(), ensure_ascii=False, sort_keys=True))


def invite_create(email, hours=None):
    """Создать приглашение в закрытую бету."""
    import secrets
    from datetime import timedelta
    from auth.sessions import now
    from auth.tokens import hash_token
    from models import Invitation

    duration_hours = int(hours) if hours else settings.invite_default_hours
    token = secrets.token_urlsafe(32)
    with session_factory()() as db:
        # Отзываем старые неиспользованные инвайты для этого email
        for old in db.scalars(select(Invitation).where(
            Invitation.email == email.strip().lower(),
            Invitation.used_at.is_(None),
            Invitation.revoked_at.is_(None)
        )):
            old.revoked_at = now()

        invite = Invitation(
            email=email.strip().lower(),
            token_hash=hash_token(token),
            expires_at=now() + timedelta(hours=duration_hours),
        )
        db.add(invite)
        db.commit()

    from urllib.parse import urlencode
    # Fragment не попадает в запрос к серверу и Referer; форма считывает его
    # один раз и тут же убирает из адресной строки.
    link = f"{settings.base_url.rstrip('/')}/signup#{urlencode({'invite': token, 'email': email.strip().lower()})}"
    print(f"Инвайт для {email} создан (действует {duration_hours} ч.):")
    print(f"Код:    {token}")
    print(f"Ссылка: {link}")


def invite_list():
    """Список инвайтов."""
    from auth.sessions import now
    from models import Invitation

    with session_factory()() as db:
        rows = db.execute(select(Invitation).order_by(Invitation.created_at.desc())).scalars().all()
        if not rows:
            print("Инвайтов нет")
            return
        curr = now()
        for inv in rows:
            if inv.used_at:
                status = f"использован ({inv.used_at.strftime('%Y-%m-%d %H:%M')})"
            elif inv.revoked_at:
                status = f"отозван ({inv.revoked_at.strftime('%Y-%m-%d %H:%M')})"
            elif inv.expires_at <= curr:
                status = f"просрочен ({inv.expires_at.strftime('%Y-%m-%d %H:%M')})"
            else:
                status = f"активен до {inv.expires_at.strftime('%Y-%m-%d %H:%M')}"
            print(f"{inv.email:35} {status}")


def invite_revoke(email):
    """Отозвать активные инвайты по адресу."""
    from auth.sessions import now
    from models import Invitation

    with session_factory()() as db:
        count = 0
        for inv in db.scalars(select(Invitation).where(
            Invitation.email == email.strip().lower(),
            Invitation.used_at.is_(None),
            Invitation.revoked_at.is_(None)
        )):
            inv.revoked_at = now()
            count += 1
        db.commit()
    print(f"Отозвано инвайтов для {email}: {count}")


COMMANDS = {
    "grant-admin": (grant_admin, 1),
    "revoke-admin": (revoke_admin, 1),
    "verify-email": (verify_email, 1),
    "list-users": (list_users, 0),
    "set-plan": (set_plan, 2),
    "list-plans": (list_plans, 0),
    "plan-set": (plan_set, 3),
    "cleanup-expired": (cleanup_expired, 0),
    "sweep-stale": (sweep_stale, 0),
    "prune-candidate-cache": (prune_candidate_cache, 0),
    "compact-redis-aof": (compact_redis_aof, 0),
    "sync-backups": (sync_backups, 0),
    "verify-backup-copy": (verify_backup_copy, 0),
    "init-storage": (init_storage, 0),
    "storage-audit": (storage_audit, 0),
    "invite-create": (invite_create, 1),
    "invite-list": (invite_list, 0),
    "invite-revoke": (invite_revoke, 1),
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
    result = handler(*args)
    if argv[0] == "compact-redis-aof" and result is False:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
