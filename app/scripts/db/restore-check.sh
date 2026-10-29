#!/bin/sh
# Проверка восстановления (этап 6.7): поднять последний дамп в пустую базу.
#
# Бэкап, который ни разу не восстанавливали, — это файл, а не бэкап. Проверка
# раз в месяц, руками:
#
#   docker compose -p peakclip-prod -f docker-compose.prod.yml --env-file .env.prod \
#       exec backup sh /scripts/restore-check.sh [minimum-users]
#   For a pilot-data check, pass the expected minimum account count as the
#   first argument (read it from the live database immediately beforehand).
#
# Рабочую базу не трогает: восстанавливает во временную рядом и удаляет её.
set -eu

BACKUP_DIR=${PEAKCLIP_BACKUP_DIR:-/backups}
MIN_USERS=
if [ "$#" -gt 1 ]; then
	echo "Использование: restore-check.sh [минимум-пользователей]" >&2
	exit 2
fi
if [ "$#" -eq 1 ]; then
	MIN_USERS=$1
	if [ -z "$MIN_USERS" ]; then
		echo "Минимум пользователей не может быть пустым" >&2
		exit 2
	fi
	case "$MIN_USERS" in
		*[!0-9]*) echo "Минимум пользователей должен быть целым числом от 0 до 999999999" >&2; exit 2 ;;
	esac
	# Strip leading zeroes before integer comparison, avoiding octal parsing
	# differences between /bin/sh implementations.
	MIN_USERS=$(printf '%s' "$MIN_USERS" | sed 's/^0*//')
	[ -n "$MIN_USERS" ] || MIN_USERS=0
	if [ "${#MIN_USERS}" -gt 9 ]; then
		echo "Минимум пользователей должен быть целым числом от 0 до 999999999" >&2
		exit 2
	fi
fi

latest=$(ls -1 "$BACKUP_DIR"/peakclip-*.dump 2>/dev/null | sort -r | head -n 1 || true)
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
if [ "$tables" -lt 11 ] || [ -z "$revision" ] || [ "$plans" -lt 1 ] \
	|| { [ -n "$MIN_USERS" ] && [ "$users" -lt "$MIN_USERS" ]; }; then
	echo "ПРОВАЛ: дамп восстановился не полностью"
	exit 1
fi
echo "Восстановление проходит"
