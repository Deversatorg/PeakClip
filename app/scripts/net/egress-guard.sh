#!/bin/sh
# Куда контейнерам Peakclip нельзя ходить (8.1 плана развёртывания).
#
# Зачем это нужно, если ссылки уже проверяются (app/sources.py). Проверка
# смотрит на адрес, который ввёл человек. `yt-dlp` после этого идёт по нему —
# и по каждому перенаправлению, которое ему ответят. Площадка перенаправляет
# честно, но отвечает на запрос не всегда она: адрес может увести на
# внутренний адрес этой же машины, и тогда сервис сходит туда сам, от своего
# имени, изнутри. Список хостов от этого не защищает в принципе — он проверяет
# первый адрес, а не последний.
#
# Поэтому запрет ставится там, где его нельзя обойти перенаправлением: в
# правилах сетевого фильтра хоста. Из подсети стека закрыты частные сети,
# петля и адрес метаданных облака. Внутри стека разрешены только нужные
# сервисы и порты; прежнее разрешение всей /24 открывало и шлюз хоста.
#
# Запускать на сервере от root:
#
#     sudo sh scripts/net/egress-guard.sh
#     sudo sh scripts/net/egress-guard.sh --check     # показать правила
#     sudo sh scripts/net/egress-guard.sh --remove    # снять
#
# Правила живут в цепочке DOCKER-USER: её Docker не перетирает при
# перезапуске контейнеров, в отличие от своих собственных цепочек. Чтобы
# они пережили перезагрузку хоста, сохраните их обычным способом системы
# (iptables-persistent или netfilter-persistent) — об этом же напоминает
# docs/DEPLOY.md.
#
# На машине разработчика (Docker Desktop, WSL) скрипт не применяется и не
# проверялся: сеть там своя. Это пункт приёмки на сервере.
set -eu

# Совпадает с подсетью из docker-compose.prod.yml. Разъехаться они не должны:
# правило по чужой подсети не защищает ничего и молчит об этом.
SUBNET="172.31.240.0/24"
CHAIN="DOCKER-USER"

# Частные диапазоны, петля, link-local и адрес метаданных облачных машин —
# последний отдаёт ключи доступа тому, кто до него достучался.
BLOCKED="10.0.0.0/8 172.16.0.0/12 192.168.0.0/16 127.0.0.0/8 169.254.0.0/16 100.64.0.0/10"
# Адреса закреплены в docker-compose.prod.yml. MinIO — профиль rehearsal.
PERMITS="172.31.240.10:8420 172.31.240.11:5432 172.31.240.12:6379 172.31.240.13:3000 172.31.240.14:9090 172.31.240.15:9100 172.31.240.16:9835 172.31.240.17:9000"

rule_args() {
	# $1 — куда нельзя
	echo "-s $SUBNET -d $1 -j DROP"
}

case "${1:-apply}" in
--check)
	if iptables -C "$CHAIN" -s "$SUBNET" -d "$SUBNET" -j RETURN 2>/dev/null; then
		echo "ОШИБКА: осталось широкое разрешение подсети $SUBNET" >&2
		exit 1
	fi
	iptables -C "$CHAIN" -s "$SUBNET" -m conntrack --ctstate ESTABLISHED,RELATED -j RETURN
	for net in $BLOCKED; do
		# shellcheck disable=SC2046
		iptables -C "$CHAIN" $(rule_args "$net")
	done
	for entry in $PERMITS; do
		target=${entry%:*}
		port=${entry#*:}
		iptables -C "$CHAIN" -s "$SUBNET" -d "$target" -p tcp --dport "$port" -j RETURN
	done
	iptables -L "$CHAIN" -n --line-numbers | grep -E "$SUBNET|Chain" || true
	exit 0
	;;
--remove)
	iptables -D "$CHAIN" -s "$SUBNET" -m conntrack --ctstate ESTABLISHED,RELATED -j RETURN 2>/dev/null || true
	for entry in $PERMITS; do
		target=${entry%:*}
		port=${entry#*:}
		iptables -D "$CHAIN" -s "$SUBNET" -d "$target" -p tcp --dport "$port" -j RETURN 2>/dev/null || true
	done
	for net in $BLOCKED; do
		# shellcheck disable=SC2046
		iptables -D "$CHAIN" $(rule_args "$net") 2>/dev/null || true
	done
	# Убрать и опасное широкое правило из прежней версии скрипта.
	while iptables -D "$CHAIN" -s "$SUBNET" -d "$SUBNET" -j RETURN 2>/dev/null; do :; done
	echo "Правила сняты."
	exit 0
	;;
esac

# Убрать старое широкое разрешение до добавления узких исключений.
while iptables -D "$CHAIN" -s "$SUBNET" -d "$SUBNET" -j RETURN 2>/dev/null; do :; done

# Сначала запреты, затем точные исключения и ответы открытых соединений:
# -I вставляет каждое правило в начало DOCKER-USER.
for net in $BLOCKED; do
	# shellcheck disable=SC2046
	iptables -C "$CHAIN" $(rule_args "$net") 2>/dev/null ||
		iptables -I "$CHAIN" 1 $(rule_args "$net")
done
for entry in $PERMITS; do
	target=${entry%:*}
	port=${entry#*:}
	iptables -C "$CHAIN" -s "$SUBNET" -d "$target" -p tcp --dport "$port" -j RETURN 2>/dev/null ||
		iptables -I "$CHAIN" 1 -s "$SUBNET" -d "$target" -p tcp --dport "$port" -j RETURN
done
iptables -C "$CHAIN" -s "$SUBNET" -m conntrack --ctstate ESTABLISHED,RELATED -j RETURN 2>/dev/null ||
	iptables -I "$CHAIN" 1 -s "$SUBNET" -m conntrack --ctstate ESTABLISHED,RELATED -j RETURN

echo "Готово. Проверить: sh $0 --check"
echo "Проверить делом — из контейнера воркера:"
echo "  docker compose -f docker-compose.prod.yml exec worker sh -c \\"
echo "    'wget -T 5 -qO- http://169.254.169.254/ || echo ЗАКРЫТО'"
