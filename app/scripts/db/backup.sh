#!/bin/sh
# Ежедневный дамп продуктовой базы (этап 6.7).
#
# Выполняется в службе backup прод-стека — на образе postgres:16, той же
# версии, что и сервер. Версия важна: pg_dump 17 пишет в дамп настройки,
# которых у Postgres 16 нет, и такой дамп при восстановлении падает.
#
# Дампы копятся в томе /backups, 14 последних. В хранилище их увозит уборщик
# (py cli.py sync-backups): том лежит на том же диске, что и база, и копия
# только в нём умерла бы вместе с диском.
set -eu

KEEP=${BACKUP_KEEP:-14}
INTERVAL=${BACKUP_INTERVAL_SECONDS:-86400}

dump() {
	stamp=$(date -u +%Y%m%dT%H%M%SZ)
	tmp="/backups/.peakclip-$stamp.dump.part"
	# Сначала во временный файл, потом переименование: оборванный дамп не
	# должен выглядеть как готовый и уехать в хранилище.
	# `dump` вызывается внутри `if` в цикле ниже. В таком контексте `set -e`
	# не останавливает функцию при ошибке pg_dump или mv: без явной проверки
	# цикл объявляет несозданный дамп готовым и ждёт следующие сутки.
	if ! pg_dump -h postgres -U peakclip -d peakclip --format=custom --file="$tmp"; then
		rm -f "$tmp"
		echo "Дамп не создан: pg_dump завершился с ошибкой" >&2
		return 1
	fi
	if ! mv "$tmp" "/backups/peakclip-$stamp.dump"; then
		rm -f "$tmp"
		echo "Дамп не сохранён: не удалось переименовать временный файл" >&2
		return 1
	fi
	echo "Дамп готов: peakclip-$stamp.dump ($(du -h "/backups/peakclip-$stamp.dump" | cut -f1))"
	# Старше 14-го — удалить. Имена сортируются по времени сами: в них дата.
	ls -1 /backups/peakclip-*.dump 2>/dev/null | sort -r | tail -n +$((KEEP + 1)) | xargs -r rm -f
}

if [ "${1:-loop}" = "once" ]; then
	dump
	exit 0
fi

while true; do
	if dump; then
		sleep "$INTERVAL"
	else
		# База могла моргнуть; ждать сутки до следующей попытки — значит
		# остаться на сутки без свежей копии.
		echo "Дамп не удался — следующая попытка через час"
		sleep 3600
	fi
done
