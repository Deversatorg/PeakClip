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
# петля, адрес метаданных облака и все IP самого хоста. Внутри стека разрешены только нужные
# связи между конкретными контейнерами; прежнее разрешение всей /24 открывало
# шлюз хоста, а исключения по одному адресу назначения — внутренний HTTP.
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
HOST_CHAIN="INPUT"
DNS_CHAIN="PEAKCLIP-DNS"
BRIDGE_NETFILTER="/proc/sys/net/bridge/bridge-nf-call-iptables"

# Traffic between containers on one bridge may never enter the routing
# firewall unless br_netfilter sends bridged IPv4 packets to iptables.
# Without this prerequisite the rules below appear installed, but the
# source-specific exceptions and drops can be bypassed silently.
if [ "${1:-apply}" != "--remove" ] &&
	{ [ ! -r "$BRIDGE_NETFILTER" ] || [ "$(cat "$BRIDGE_NETFILTER")" != "1" ]; }; then
	echo "ОШИБКА: требуется br_netfilter и net.bridge.bridge-nf-call-iptables=1" >&2
	exit 1
fi

# Частные диапазоны, петля, link-local и адрес метаданных облачных машин —
# последний отдаёт ключи доступа тому, кто до него достучался.
BLOCKED="10.0.0.0/8 172.16.0.0/12 192.168.0.0/16 127.0.0.0/8 169.254.0.0/16 100.64.0.0/10"
# Источник:назначение:порт. Все адреса закреплены в docker-compose.prod.yml.
# Загрузчик работает из API или worker, поэтому они не должны иметь доступ к
# HTTP-портам API, Grafana и мониторинга через редирект площадки.
# MinIO разрешён только для локальной репетиции; на хосте это внешний S3.
PERMITS="
172.31.240.18:172.31.240.10:8420
172.31.240.18:172.31.240.13:3000
172.31.240.18:172.31.240.17:9000
172.31.240.14:172.31.240.10:8420
172.31.240.14:172.31.240.15:9100
172.31.240.14:172.31.240.16:9835
172.31.240.13:172.31.240.14:9090
172.31.240.10:172.31.240.11:5432
172.31.240.10:172.31.240.12:6379
172.31.240.10:172.31.240.17:9000
172.31.240.19:172.31.240.11:5432
172.31.240.19:172.31.240.12:6379
172.31.240.19:172.31.240.17:9000
172.31.240.20:172.31.240.11:5432
172.31.240.20:172.31.240.12:6379
172.31.240.20:172.31.240.17:9000
172.31.240.21:172.31.240.11:5432
172.31.240.21:172.31.240.12:6379
172.31.240.21:172.31.240.17:9000
172.31.240.22:172.31.240.11:5432
172.31.240.23:172.31.240.11:5432
172.31.240.24:172.31.240.11:5432
172.31.240.24:172.31.240.12:6379
172.31.240.24:172.31.240.17:9000
172.31.240.25:172.31.240.11:5432
172.31.240.25:172.31.240.12:6379
"
# Remove broad exceptions installed by previous releases before adding the
# source-specific rules. Otherwise they would still allow every container.
LEGACY_PERMITS="172.31.240.10:8420 172.31.240.11:5432 172.31.240.12:6379 172.31.240.13:3000 172.31.240.14:9090 172.31.240.15:9100 172.31.240.16:9835 172.31.240.17:9000"

permit_parts() {
	source=${1%%:*}
	rest=${1#*:}
	target=${rest%%:*}
	port=${rest#*:}
}

remove_legacy_permits() {
	for entry in $LEGACY_PERMITS; do
		legacy_target=${entry%:*}
		legacy_port=${entry#*:}
		while iptables -D "$CHAIN" -s "$SUBNET" -d "$legacy_target" -p tcp --dport "$legacy_port" -j RETURN 2>/dev/null; do :; done
	done
}

rule_args() {
	# $1 — куда нельзя
	echo "-s $SUBNET -d $1 -j DROP"
}

# Docker may give containers a different resolver from the host's. Read both
# resolver files at application time, and keep the exceptions in a separate
# chain so a changed resolver cannot leave an old private-network permit.
dns_resolvers() {
	awk '$1 == "nameserver" { print $2 }' /etc/resolv.conf
	for container in $(docker ps --filter label=com.docker.compose.project=peakclip-prod --format '{{.ID}}'); do
		resolver_file=$(docker inspect --format '{{.ResolvConfPath}}' "$container")
		if [ -r "$resolver_file" ]; then
			awk '$1 == "nameserver" { print $2 }' "$resolver_file"
		fi
	done
}

# This guard uses iptables for IPv4; reject malformed addresses rather than
# interpolating arbitrary resolver-file text into a firewall command.
dns_ipv4_resolvers() {
	dns_resolvers | awk '
		NF == 1 && split($1, octet, /\./) == 4 {
			for (i = 1; i <= 4; i++)
				if (octet[i] !~ /^[0-9]+$/ || octet[i] > 255) next
			print $1
		}' | sort -u
}

case "${1:-apply}" in
--check)
	RESOLVERS=$(dns_ipv4_resolvers)
	if [ -z "$RESOLVERS" ]; then
		echo "ОШИБКА: не найден IPv4-резолвер для проверки DNS" >&2
		exit 1
	fi
	iptables -C "$CHAIN" -s "$SUBNET" -j "$DNS_CHAIN"
	iptables -C "$CHAIN" -d "$SUBNET" -j "$DNS_CHAIN"
	iptables -C "$HOST_CHAIN" -s "$SUBNET" -j "$DNS_CHAIN"
	for resolver in $RESOLVERS; do
		for protocol in udp tcp; do
			iptables -C "$DNS_CHAIN" -s "$SUBNET" -d "$resolver" -p "$protocol" --dport 53 -j ACCEPT
			iptables -C "$DNS_CHAIN" -s "$resolver" -d "$SUBNET" -p "$protocol" --sport 53 -m conntrack --ctstate ESTABLISHED -j ACCEPT
		done
	done
	iptables -C "$DNS_CHAIN" -j RETURN
	if iptables -C "$CHAIN" -s "$SUBNET" -d "$SUBNET" -j RETURN 2>/dev/null; then
		echo "ОШИБКА: осталось широкое разрешение подсети $SUBNET" >&2
		exit 1
	fi
	if iptables -C "$CHAIN" -s "$SUBNET" -m conntrack --ctstate ESTABLISHED,RELATED -j RETURN 2>/dev/null; then
		echo "ОШИБКА: осталось широкое разрешение старых соединений" >&2
		exit 1
	fi
	for entry in $LEGACY_PERMITS; do
		legacy_target=${entry%:*}
		legacy_port=${entry#*:}
		if iptables -C "$CHAIN" -s "$SUBNET" -d "$legacy_target" -p tcp --dport "$legacy_port" -j RETURN 2>/dev/null; then
			echo "ОШИБКА: осталось широкое исключение $entry" >&2
			exit 1
		fi
	done
	for net in $BLOCKED; do
		# shellcheck disable=SC2046
		iptables -C "$CHAIN" $(rule_args "$net")
		iptables -C "$HOST_CHAIN" $(rule_args "$net")
	done
	iptables -C "$HOST_CHAIN" -s "$SUBNET" -m addrtype --dst-type LOCAL -j DROP
	for entry in $PERMITS; do
		permit_parts "$entry"
		iptables -C "$CHAIN" -s "$source" -d "$target" -p tcp --dport "$port" -j RETURN
		iptables -C "$CHAIN" -s "$target" -d "$source" -p tcp --sport "$port" -m conntrack --ctstate ESTABLISHED -j RETURN
	done
	iptables -L "$CHAIN" -n --line-numbers
	iptables -L "$HOST_CHAIN" -n --line-numbers
	iptables -L "$DNS_CHAIN" -n --line-numbers
	exit 0
	;;
--remove)
	while iptables -D "$CHAIN" -s "$SUBNET" -j "$DNS_CHAIN" 2>/dev/null; do :; done
	while iptables -D "$CHAIN" -d "$SUBNET" -j "$DNS_CHAIN" 2>/dev/null; do :; done
	while iptables -D "$HOST_CHAIN" -s "$SUBNET" -j "$DNS_CHAIN" 2>/dev/null; do :; done
	iptables -F "$DNS_CHAIN" 2>/dev/null || true
	iptables -X "$DNS_CHAIN" 2>/dev/null || true
	while iptables -D "$CHAIN" -s "$SUBNET" -m conntrack --ctstate ESTABLISHED,RELATED -j RETURN 2>/dev/null; do :; done
	for entry in $PERMITS; do
		permit_parts "$entry"
		iptables -D "$CHAIN" -s "$source" -d "$target" -p tcp --dport "$port" -j RETURN 2>/dev/null || true
		iptables -D "$CHAIN" -s "$target" -d "$source" -p tcp --sport "$port" -m conntrack --ctstate ESTABLISHED -j RETURN 2>/dev/null || true
	done
	remove_legacy_permits
	for net in $BLOCKED; do
		# shellcheck disable=SC2046
		iptables -D "$CHAIN" $(rule_args "$net") 2>/dev/null || true
		# shellcheck disable=SC2046
		iptables -D "$HOST_CHAIN" $(rule_args "$net") 2>/dev/null || true
	done
	iptables -D "$HOST_CHAIN" -s "$SUBNET" -m addrtype --dst-type LOCAL -j DROP 2>/dev/null || true
	# Убрать и опасное широкое правило из прежней версии скрипта.
	while iptables -D "$CHAIN" -s "$SUBNET" -d "$SUBNET" -j RETURN 2>/dev/null; do :; done
	echo "Правила сняты."
	exit 0
	;;
esac

# Убрать старое широкое разрешение до добавления узких исключений.
while iptables -D "$CHAIN" -s "$SUBNET" -d "$SUBNET" -j RETURN 2>/dev/null; do :; done
remove_legacy_permits

RESOLVERS=$(dns_ipv4_resolvers)
if [ -z "$RESOLVERS" ]; then
	echo "ОШИБКА: не найден IPv4-резолвер в /etc/resolv.conf хоста или контейнеров" >&2
	exit 1
fi

# FORWARD ведёт через DOCKER-USER, а пакет к шлюзу Docker идёт через INPUT.
# Запреты на обоих путях; исключения нужны только между контейнерами.
for net in $BLOCKED; do
	# shellcheck disable=SC2046
	iptables -C "$CHAIN" $(rule_args "$net") 2>/dev/null ||
		iptables -I "$CHAIN" 1 $(rule_args "$net")
	# shellcheck disable=SC2046
	iptables -C "$HOST_CHAIN" $(rule_args "$net") 2>/dev/null ||
		iptables -I "$HOST_CHAIN" 1 $(rule_args "$net")
done
iptables -C "$HOST_CHAIN" -s "$SUBNET" -m addrtype --dst-type LOCAL -j DROP 2>/dev/null ||
	iptables -I "$HOST_CHAIN" 1 -s "$SUBNET" -m addrtype --dst-type LOCAL -j DROP
for entry in $PERMITS; do
	permit_parts "$entry"
	iptables -C "$CHAIN" -s "$source" -d "$target" -p tcp --dport "$port" -j RETURN 2>/dev/null ||
		iptables -I "$CHAIN" 1 -s "$source" -d "$target" -p tcp --dport "$port" -j RETURN
	# Ответ разрешён только для этого соединения, а не для любого старого
	# ESTABLISHED-соединения, созданного до обновления сетевой политики.
	iptables -C "$CHAIN" -s "$target" -d "$source" -p tcp --sport "$port" -m conntrack --ctstate ESTABLISHED -j RETURN 2>/dev/null ||
		iptables -I "$CHAIN" 1 -s "$target" -d "$source" -p tcp --sport "$port" -m conntrack --ctstate ESTABLISHED -j RETURN
done
# Старое широкое разрешение ответов убирается после установки точных правил,
# чтобы миграция не прервала разрешённые соединения.
while iptables -D "$CHAIN" -s "$SUBNET" -m conntrack --ctstate ESTABLISHED,RELATED -j RETURN 2>/dev/null; do :; done

# The jump precedes private-network drops in both FORWARD and INPUT. Only
# queries to the configured resolvers on port 53 are accepted; every other
# private destination still reaches the existing drop rules.
iptables -N "$DNS_CHAIN" 2>/dev/null || true
iptables -F "$DNS_CHAIN"
for resolver in $RESOLVERS; do
	for protocol in udp tcp; do
		iptables -A "$DNS_CHAIN" -s "$SUBNET" -d "$resolver" -p "$protocol" --dport 53 -j ACCEPT
		iptables -A "$DNS_CHAIN" -s "$resolver" -d "$SUBNET" -p "$protocol" --sport 53 -m conntrack --ctstate ESTABLISHED -j ACCEPT
	done
done
iptables -A "$DNS_CHAIN" -j RETURN
iptables -C "$CHAIN" -s "$SUBNET" -j "$DNS_CHAIN" 2>/dev/null ||
	iptables -I "$CHAIN" 1 -s "$SUBNET" -j "$DNS_CHAIN"
iptables -C "$CHAIN" -d "$SUBNET" -j "$DNS_CHAIN" 2>/dev/null ||
	iptables -I "$CHAIN" 1 -d "$SUBNET" -j "$DNS_CHAIN"
iptables -C "$HOST_CHAIN" -s "$SUBNET" -j "$DNS_CHAIN" 2>/dev/null ||
	iptables -I "$HOST_CHAIN" 1 -s "$SUBNET" -j "$DNS_CHAIN"

echo "Готово. Проверить: sh $0 --check"
echo 'Проверить DNS: pc exec worker python -c "import socket; print(socket.getaddrinfo('\''twitch.tv'\'', 443)[0][4])"'
echo "Проверить делом — из контейнера воркера:"
echo "  docker compose -p peakclip-prod -f docker-compose.prod.yml exec worker sh -c \\"
echo "    'wget -T 5 -qO- http://169.254.169.254/ || echo ЗАКРЫТО'"
