#!/bin/sh
# Проверка восстановления (этап 6.7): поднять последний дамп в пустую базу.
#
# Бэкап, который ни разу не восстанавливали, — это файл, а не бэкап. Проверка
# раз в месяц, руками:
#
#   docker compose -p peakclip-prod -f docker-compose.prod.yml --env-file .env.prod \
#       exec backup sh /scripts/restore-check.sh
#
# Рабочую базу не трогает: восстанавливает во временную рядом и удаляет её.
set -eu

latest=$(ls -1 /backups/peakclip-*.dump 2>/dev/null | sort -r | head -n 1 || true)
if [ -z "$latest" ]; then
	echo "Дампов нет: служба backup ещё не сделала ни одного"
	exit 1
fi

check_db="restore_check_$(date -u +%Y%m%d%H%M%S)"
cleanup() { dropdb -h postgres -U peakclip --if-exists "$check_db" >/dev/null 2>&1 || true; }
trap cleanup EXIT

echo "Восстанавливаю $(basename "$latest") в $check_db"
createdb -h postgres -U peakclip "$check_db"
pg_restore -h postgres -U peakclip -d "$check_db" --no-owner --exit-on-error "$latest"

query() { psql -h postgres -U peakclip -d "$check_db" -tAc "$1"; }
tables=$(query "SELECT count(*) FROM information_schema.tables WHERE table_schema = 'public'")
revision=$(query "SELECT version_num FROM alembic_version")
users=$(query "SELECT count(*) FROM users")
plans=$(query "SELECT count(*) FROM plans")

echo "Таблиц: $tables, ревизия схемы: $revision, пользователей: $users, тарифов: $plans"
# Схема без тарифов — это не рабочая база: каждая регистрация упрётся во
# внешний ключ.
if [ "$tables" -lt 11 ] || [ -z "$revision" ] || [ "$plans" -lt 1 ]; then
	echo "ПРОВАЛ: дамп восстановился не полностью"
	exit 1
fi
echo "Восстановление проходит"
