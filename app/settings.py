"""Одно место для всех переменных окружения приложения.

До этого файла настройки читались там, где понадобились: порт и перезагрузка в
конце app.py, адреса Ollama — в reranker.py и title_engine.py. Пока запуск был
один и локальный, это никому не мешало. Для сервиса важно другое: видеть весь
список переключателей сразу, потому что забытый в проде флаг — это не опечатка,
а открытая наружу лаборатория.

Умолчания подобраны так, чтобы забытая переменная давала безопасный результат:
lab выключен, адрес базы пуст. Локальная разработка включает лабораторию явно —
она прописана в app/docker-compose.yml.

Значения читаются один раз при импорте. Перечитывать их в обработчиках нечего:
переменные окружения по ходу работы процесса не меняются, а если поменялись —
это перезапуск.
"""
import os
from ipaddress import ip_address
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

BASE_DIR = os.path.dirname(os.path.abspath(__file__))


class Settings(BaseSettings):
    # Путь к .env — абсолютный, от этого файла. Относительный «.env» читался бы
    # от рабочей папки, а она разная: тесты запускаются из корня репозитория,
    # приложение — из app/, контейнер — из /app. Настройки, которые есть не при
    # каждом способе запуска, хуже, чем их отсутствие.
    model_config = SettingsConfigDict(
        env_prefix="PEAKCLIP_",
        env_file=os.path.join(BASE_DIR, ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Лабораторные маршруты: обучение, слепые сравнения, лор, состояние
    # датасета. Это инструменты разработки, и в публичной сборке их нет.
    lab: bool = False

    # Кому браузер разрешает обращаться к API. Для сервиса с аккаунтами
    # звёздочка запрещена — см. service_problems.
    #
    # NoDecode обязателен. Без него pydantic-settings разбирает значение
    # переменной окружения как JSON ДО валидаторов, и обычное
    # `PEAKCLIP_CORS_ORIGINS=http://localhost:8420` роняет приложение на старте
    # ошибкой разбора. Комментарий про «список через запятую» ниже без этого
    # был бы неправдой.
    cors_origins: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["*"])

    port: int = 8420
    reload: bool = True
    # The no-account tool binds loopback unless explicitly opened to a network.
    # A public bind also needs PEAKCLIP_LOCAL_ALLOWED_HOSTS for its public name.
    listen_host: str = ""
    local_allowed_hosts: str = ""

    # Адрес продуктовой базы, например:
    #   postgresql+psycopg://peakclip:...@postgres:5432/peakclip
    # Пусто — значит базы нет, а с ней нет и аккаунтов: приложение работает как
    # локальный инструмент на одного человека, ровно как раньше. Это рабочее
    # состояние, а не поломка: нарезка клипов не должна зависеть от подсистемы,
    # которой не пользуется.
    database_url: str = ""

    # Public legal documents are configured explicitly for a pilot. Drafts are
    # never bundled or synthesized here: empty values mean unpublished.
    legal_terms_version: str = ""
    legal_terms_url: str = ""
    legal_privacy_url: str = ""

    # --- аккаунты ---------------------------------------------------------

    # Сколько живёт сессия без входа заново.
    session_days: int = 30
    # Куки с признаком Secure браузер не отдаёт по http.
    #
    # Пусто — значит «решай по адресу сервиса»: https в base_url включает
    # Secure, http (машина разработчика) выключает. Так забытая переменная
    # ошибается в безопасную сторону: раньше умолчанием было False, и сервис
    # под TLS отдавал бы куку сессии без Secure, ничего об этом не сказав.
    cookie_secure: bool | None = None
    # Адрес сервиса: из него собираются ссылки в письмах и берётся решение
    # про Secure выше.
    base_url: str = "http://localhost:8420"
    # Публичный адрес Caddy из .env.prod. Если он отличается от base_url,
    # письма и проверки безопасности могут считать публичный сервис локальным.
    site_address: str = ""

    # Куда уходят письма. `log` печатает письмо в журнал целиком — этого
    # достаточно, чтобы пройти весь путь подтверждения и сброса пароля без
    # внешнего сервиса. `resend` шлёт настоящее письмо через Resend и требует
    # ключ. `smtp` — через любой почтовый сервис, который принимает письма по
    # обычному протоколу SMTP: Gmail, Яндекс, Mail.ru, сервисы рассылок или
    # свой почтовый сервер. Настройки у всех одинаковые — адрес сервера, порт,
    # логин и пароль, — поэтому сменить сервис значит поменять строчки в .env,
    # а не код.
    #
    # Значение обязано быть одним из списка: неизвестное раньше молча считалось
    # логом, то есть опечатка в проде отправляла токены сброса пароля в журнал
    # вместо почты.
    mail_backend: Literal["log", "resend", "smtp"] = "log"
    mail_from: str = "Peakclip <no-reply@localhost>"
    resend_api_key: str = ""

    # --- SMTP (при mail_backend=smtp) ---------------------------------------
    #
    # Пример для Gmail: smtp.gmail.com, 587, starttls, логин — адрес Gmail,
    # пароль — «пароль приложения» из настроек Google-аккаунта, а не пароль
    # от почты. Отправитель (mail_from) у Gmail обязан быть тем же адресом:
    # чужой Gmail молча заменит на свой.
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""
    # Как шифруется разговор с сервером. starttls — порт 587, обычный выбор;
    # ssl — порт 465, шифрование с первой секунды; none — без шифрования, только
    # для почтового сервера внутри своей машины (например, для проверки).
    smtp_security: Literal["starttls", "ssl", "none"] = "starttls"

    # --- вход через Google ---------------------------------------------------
    #
    # Клиент OAuth из Google Cloud Console (APIs & Services → Credentials →
    # OAuth client ID, тип «Web application»). В нём же указывается адрес
    # возврата — ровно `<base_url>/api/auth/google/callback`, иначе Google
    # откажет. Пусто хотя бы одно — кнопки «Продолжить с Google» нет вовсе:
    # кнопка, которая ведёт в отказ, хуже, чем её отсутствие.
    google_client_id: str = ""
    google_client_secret: str = ""

    # Счётчики попыток входа. Пусто — считаем в памяти процесса: для одного
    # процесса на машине разработчика этого достаточно, а для нескольких в
    # проде — нет, там нужен общий Redis.
    redis_url: str = ""
    # Попыток входа в минуту — на адрес и на IP по отдельности.
    login_attempts_per_minute: int = 5
    # Сколько раз в час один человек может запустить прогон и заказать
    # перерисовку заголовка (8.5 плана). Это не тариф: месячный объём считает
    # квота, а здесь — защита от зациклившегося скрипта и от того, кто решил
    # занять очередь целиком. Числа с запасом: активный прогон всё равно один,
    # а перерисовок за один разбор клипов бывает много.
    job_starts_per_hour: int = 20
    renders_per_hour: int = 60
    # Оценки клипов в бете (поставить, поменять, снять). Не стоят ничего, но
    # каждая — запись в базу: потолок от скрипта, а не от человека.
    clip_ratings_per_hour: int = 600
    # Защита от клик-спама (минутный лимит) и общий потолок ожидающих задач.
    job_starts_per_minute: int = 5
    queue_max_waiting: int = 10
    render_queue_max_waiting: int = Field(default=3, ge=1)
    render_queue_max_per_user: int = Field(default=1, ge=1)

    # Закрытая бета: требовать ли действующий инвайт-код при регистрации.
    invites_required: bool = True
    invite_default_hours: int = 72
    # Keep closed-pilot invitation records briefly for support, then remove
    # invitee email addresses once the invite is no longer usable.
    invite_record_grace_days: int = Field(default=30, ge=0)
    # Emergency operator switch for a closed pilot. Recreate the API container
    # after changing .env.prod; existing worker jobs continue to completion.
    pilot_paused: bool = False
    # Zero keeps the shared research cache untouched. The pilot template sets
    # a byte budget for cache/candidates; the cleaner evicts idle VODs above it.
    candidate_cache_max_gib: float = Field(default=0, ge=0)
    # Per-account budget for completed output and versions. Zero keeps local
    # research unrestricted; public pilots must set a nonzero limit.
    stream: bool = False
    stream_host_id: str = Field(default="", max_length=64)
    twitch_irc_login: str = Field(default="", repr=False)
    twitch_irc_token: SecretStr = SecretStr("")
    stream_finalize_seconds: int = Field(default=180, gt=0)
    stream_cut_reserve_mib: int = Field(default=1190, gt=0)
    stream_drain_timeout_seconds: int = Field(default=960, gt=0)
    gpu_starvation_seconds: int = Field(default=600, gt=0)
    stream_moment_max_age_seconds: int = Field(default=300, gt=0)
    stream_max_hours: float = Field(default=12, gt=0)
    output_max_gib: float = Field(default=0, ge=0)
    # Absolute lifetime of stored audio/transcript files, even when a VOD is
    # reused. Zero is for local research; public pilots must choose a period.
    candidate_cache_max_age_days: int = Field(default=0, ge=0)
    # Terminal job metadata is retained for support, then removed after media
    # cleanup. Zero disables the policy for local research databases.
    history_retention_days: int = Field(default=0, ge=0)
    # Security audit rows contain IPs and sometimes email in metadata.
    # Public pilots must bound their lifetime; zero serves local research.
    audit_retention_days: int = Field(default=0, ge=0)
    # Keep closed usage ledger rows for support, but never expire a live reserve.
    usage_retention_days: int = Field(default=0, ge=0)
    # Deleted users remain as scrubbed retry markers until file cleanup succeeds.
    deleted_account_retention_days: int = Field(default=0, ge=0)
    # Reserve on each volume that accepts new media work. Zero disables the
    # guard for local development; the pilot template sets a host-sized value.
    min_free_disk_gib: float = Field(default=0, ge=0)

    # --- хранилище результатов ----------------------------------------------

    # S3-совместимое хранилище: R2 в проде, MinIO на машине разработчика.
    # Пустой бакет — хранилища нет, файлы остаются на диске и отдаются
    # маршрутом /files, как и раньше.
    storage_bucket: str = ""
    # Адрес, по которому к хранилищу ходит СЕРВЕР (заливка, удаление).
    storage_endpoint: str = ""
    # Адрес, которым подписываются ссылки для БРАУЗЕРА. В compose это разные
    # вещи: сервер ходит к minio:9000 внутри сети контейнеров, а браузеру это
    # имя ничего не говорит. Пусто — совпадает с storage_endpoint.
    storage_public_endpoint: str = ""
    storage_access_key: str = ""
    storage_secret_key: str = ""
    # R2 принимает `auto`, MinIO и S3 — обычный регион.
    storage_region: str = "us-east-1"
    # Сколько живёт подписанная ссылка. Коротко намеренно: ссылка — это доступ
    # к файлу без входа, и утёкшая не должна работать долго. Вкладку держат
    # открытой часами, поэтому интерфейс умеет получить новую сам.
    storage_url_seconds: int = 15 * 60

    # Сколько дней хранятся готовые клипы. Дальше их убирает уборка
    # (cli.py cleanup-expired), а правило жизненного цикла бакета стоит
    # страховкой на случай, если уборка сломается и никто не заметит.
    retention_days: int = 7

    # --- наблюдаемость ------------------------------------------------------

    # Как выглядит журнал процесса.
    #
    # `text` — строка как строка: машина разработчика, где журнал читают
    # глазами. `json` — одна строка на запись, с `job_id` и `user_id`: только
    # так историю прогона собрать из журналов двух процессов (API и воркера),
    # и только так многострочный стек не рассыпается на двадцать записей.
    # В прод-стеке стоит `json`.
    log_format: Literal["text", "json"] = "text"

    # Ключ, которым Prometheus забирает `/metrics`.
    #
    # Пусто — метрики отдаются только там, где нет аккаунтов (машина
    # разработчика). У сервиса без ключа маршрут отвечает 404: метрики
    # рассказывают состав установки и обороты, а это ровно то, что раздел 8.4
    # плана прячет от постороннего в `/api/health`.
    metrics_token: str = ""

    # Куда Grafana шлёт оповещения: очередь встала, прогоны падают, карта
    # пропала, место кончается, дампа нет (7.6 плана).
    #
    # Пусто — оповещения считаются и видны в Grafana, но никуда не уходят.
    # Это нынешнее состояние: отправка включится вместе с почтой (Resend ещё
    # не заведён), и тогда здесь появится адрес. Умолчание безопасное:
    # забытая переменная не роняет стек, а молчит.
    alert_email: str = ""

    # --- режим разработчика ------------------------------------------------

    # Снимает ли переключатель DEV в шапке лимиты тарифа у ЛЮБОГО вошедшего.
    #
    # Переключатель виден каждому посетителю и живёт в его браузере, поэтому
    # сам по себе он ничего не решает: сервер снимает лимиты только тому, кому
    # это разрешено. Администратору — всегда. Остальным — только при этой
    # настройке, и включать её место на машине разработчика (docker-compose.yml),
    # а не в проде: там она значила бы «тарифы можно не платить».
    dev_unlimited: bool = False

    # Каталог и превью Deezer оставляем только для локального режима. Условия
    # Deezer for Developers ограничивают использование личной некоммерческой
    # средой; публичный пилот не должен обращаться к этим данным (из
    # production-v1.0, f4d7a76). Интерфейс прячет вкладку по
    # VITE_MUSIC_TRENDS_ENABLED=false, маршруты /api/music/* отвечают 404.
    music_trends: bool = True

    # Вшивать ли выбранный во вкладке «Музыка» трек в MP4 (jobs/rerender.py).
    #
    # Трек — 30-секундное превью чарта Deezer, лицензии на вшивание у него нет:
    # клип с ним годится только для личного просмотра, а опубликованный
    # площадки заглушат. Поэтому включается это только на машине, где режут
    # клипы для себя (docker-compose.yml), и не в проде: там сервис раздавал
    # бы чужую музыку. План: docs/superpowers/plans/2026-09-29-music-trends.md.
    music_burn: bool = False

    # Искать и скачивать полный трек для вкладки «Музыка» (src/music_full.py).
    #
    # Превью Deezer — 30 секунд, и нужный кусок трека часто вне них. С этой
    # настройкой трек ищется на YouTube и SoundCloud через yt-dlp, лежит в
    # cache/music и отдаётся странице: фрагмент выбирается из всего трека.
    # Лицензии на такой звук нет — как и music_burn, это только для машины,
    # где клипы режут для себя. В публичном пилоте вся вкладка выключена.
    music_full: bool = False

    # Вкладка «Вставка»: залипательное видео под клипом или над ним
    # (src/footage.py, спека docs/superpowers/specs/2026-09-30-footage-insert-design.md).
    #
    # footage_presets — показывать библиотеку assets/retention_footage (нарезка
    # мыла, GTA, Subway Surfers…). Ролики скачаны с чужих каналов, лицензии на
    # них нет. footage_links — принимать своё видео по ссылке YouTube: сервер
    # скачивает чужой ролик через yt-dlp. Оба, как и музыка выше, только для
    # машины, где клипы режут для себя; в проде выключены, и вкладка работает
    # на том, что человек загрузил файлом сам.
    footage_presets: bool = False
    footage_links: bool = False
    # Потолок загружаемого файла, мегабайты. Из него делается рабочая копия
    # 1080p не длиннее трёх минут, сам файл не хранится.
    footage_upload_mb: int = 500

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _split_origins(cls, value):
        """`a.com, b.com` — такой же допустимый список, как JSON-массив.

        Без этого pydantic-settings ждёт от списка строго JSON, и обычная
        строка в docker-compose.yml роняла бы приложение на старте с ошибкой
        разбора, а не поднимала бы его с нужными доменами.
        """
        if isinstance(value, str):
            parts = [item.strip() for item in value.split(",") if item.strip()]
            return parts or ["*"]
        return value

    @property
    def google_enabled(self) -> bool:
        """Вход через Google возможен: есть аккаунты и оба ключа клиента."""
        return bool(self.database_url and self.google_client_id and self.google_client_secret)

    @property
    def secure_cookies(self) -> bool:
        """Ставить ли Secure на куку сессии. Явная настройка сильнее адреса."""
        if self.cookie_secure is not None:
            return self.cookie_secure
        return self.base_url.strip().lower().startswith("https://")

    @property
    def legal_published(self) -> bool:
        """Whether the exact legal version and both public documents exist."""
        if not self.legal_terms_version.strip():
            return False
        for value in (self.legal_terms_url, self.legal_privacy_url):
            parsed = urlsplit(value.strip())
            if parsed.scheme != "https" or not parsed.hostname:
                return False
        return True

    @property
    def bind_host(self) -> str:
        return self.listen_host.strip() or ("0.0.0.0" if self.database_url else "127.0.0.1")

    def service_problems(self) -> list[str]:
        """Настройки, с которыми сервис с аккаунтами поднимать нельзя.

        Локальный инструмент без базы живёт как жил лишь на локальном адресе:
        при публичном адресе отсутствие базы открыло бы API без авторизации.

        Это единственное место, где приложение отказывается стартовать.
        Причина одна: небезопасное умолчание здесь может открыть доступ к API.
        """
        if not self.database_url:
            local_hosts = {"localhost", "127.0.0.1", "::1"}
            base_host = urlsplit(self.base_url).hostname
            site_host = (urlsplit("//" + self.site_address).hostname
                         if self.site_address else None)
            if base_host not in local_hosts or (self.site_address and site_host not in local_hosts):
                return ["Публичный адрес требует PEAKCLIP_DATABASE_URL: без базы API открыт без входа."]
            return []
        problems = []
        if "*" in self.cors_origins:
            problems.append(
                "PEAKCLIP_CORS_ORIGINS=* нельзя вместе с аккаунтами: звёздочка "
                "вместе с куками разрешает запросы с любого сайта. Укажите "
                "адреса через запятую, например "
                "PEAKCLIP_CORS_ORIGINS=https://ваш-домен")
        if "mail_backend" not in self.model_fields_set:
            problems.append(
                "PEAKCLIP_MAIL_BACKEND не задан. Выберите явно: `resend` — "
                "настоящая почта (нужен PEAKCLIP_RESEND_API_KEY), `log` — "
                "письма печатаются в журнал. Умолчания здесь нет намеренно: "
                "письмо со ссылкой сброса пароля не должно уезжать в журнал "
                "по недосмотру.")
        base = urlsplit(self.base_url)
        hostname = base.hostname
        site = urlsplit("//" + self.site_address) if self.site_address else None
        site_host = site.hostname if site else None
        if not hostname or base.scheme not in {"http", "https"}:
            problems.append("PEAKCLIP_BASE_URL должен быть полным http(s)-адресом сервиса.")
        if site and not site_host:
            problems.append("PEAKCLIP_SITE_ADDRESS должен содержать адрес Caddy.")
        local_hosts = {"localhost", "127.0.0.1", "::1"}
        public_address = hostname not in local_hosts or bool(
            site and site_host not in local_hosts)
        if public_address and os.environ.get("PEAKCLIP_PROD_STACK") == "true":
            # The migration gate checks these first; repeat on API startup so
            # replacing an old container cannot bypass a failed migration.
            from prod_secrets import secret_problems
            problems.extend(secret_problems(os.environ))
        if public_address:
            if not self.legal_terms_version.strip():
                problems.append("PEAKCLIP_LEGAL_TERMS_VERSION обязателен на публичном сервисе.")
            for option, value in (("PEAKCLIP_LEGAL_TERMS_URL", self.legal_terms_url),
                                  ("PEAKCLIP_LEGAL_PRIVACY_URL", self.legal_privacy_url)):
                parsed = urlsplit(value.strip())
                if parsed.scheme != "https" or not parsed.hostname:
                    problems.append(f"{option} должен быть полным HTTPS-адресом на публичном сервисе.")
        if public_address and (base.path not in {"", "/"} or base.query or base.fragment
                               or base.username or base.password):
            problems.append(
                "PEAKCLIP_BASE_URL должен быть адресом сайта без пути, параметров "
                "или учётных данных: из него строятся ссылки в письмах.")
        site_matches_base = not site_host
        if site_host:
            try:
                base_port = base.port or (443 if base.scheme == "https" else 80)
                site_port = site.port or 443
            except ValueError:
                base_port, site_port = None, None
            site_matches_base = (
                site_host.lower().rstrip(".") == (hostname or "").lower().rstrip(".")
                and base_port is not None and base_port == site_port)
            if not site_matches_base:
                problems.append(
                    "PEAKCLIP_BASE_URL и PEAKCLIP_SITE_ADDRESS должны указывать "
                    "на один и тот же домен и порт.")
        if public_address:
            # A default port may be explicit in Caddy but omitted by the
            # browser. When both addresses agree, CORS must match the actual
            # BASE_URL origin; when they disagree, report the missing Caddy
            # origin as well as the address mismatch.
            origin_host = base.netloc if site_matches_base else site.netloc
            origin = f"{base.scheme}://{origin_host}"
            if origin not in self.cors_origins:
                problems.append(
                    "PEAKCLIP_CORS_ORIGINS должен включать публичный адрес "
                    "PEAKCLIP_BASE_URL.")
        if public_address and self.mail_backend == "log":
            problems.append(
                "PEAKCLIP_MAIL_BACKEND=log нельзя на публичном адресе: "
                "ссылки подтверждения и сброса пароля попадают в журнал. "
                "Настройте smtp или resend.")
        if public_address and not self.storage_bucket.strip():
            problems.append(
                "Публичный пилот требует PEAKCLIP_STORAGE_BUCKET: "
                "локальные файлы не подходят для хранения клипов приглашённых.")
        if public_address:
            try:
                storage_public = urlsplit(self.storage_public_endpoint.strip())
                storage_host = (storage_public.hostname or "").lower().rstrip(".")
            except ValueError:
                storage_public, storage_host = None, ""
            try:
                storage_host_public = ip_address(storage_host).is_global
            except ValueError:
                storage_host_public = ("." in storage_host and not storage_host.endswith(
                    (".localhost", ".local", ".internal", ".lan")))
            if (storage_public is None or storage_public.scheme != "https"
                    or not storage_host_public):
                problems.append(
                    "PEAKCLIP_STORAGE_PUBLIC_ENDPOINT должен быть публичным "
                    "HTTPS-адресом бакета для ссылок на клипы.")
        if public_address and self.mail_backend == "smtp":
            if not self.smtp_host:
                problems.append("Для публичной SMTP-почты нужен PEAKCLIP_SMTP_HOST.")
            if bool(self.smtp_username) != bool(self.smtp_password):
                problems.append(
                    "Для SMTP задайте PEAKCLIP_SMTP_USERNAME и "
                    "PEAKCLIP_SMTP_PASSWORD вместе либо не задавайте оба.")
        if public_address and (self.mail_backend == "smtp" or self.smtp_host):
            if self.smtp_security == "none":
                problems.append(
                    "Публичная SMTP-почта требует PEAKCLIP_SMTP_SECURITY=starttls "
                    "или ssl: письма приложения и Grafana нельзя отправлять без TLS.")
        if public_address and self.mail_backend == "resend" and not self.resend_api_key:
            problems.append("Для публичной почты Resend нужен PEAKCLIP_RESEND_API_KEY.")
        if public_address and not self.secure_cookies:
            problems.append("Публичный сервис требует HTTPS и Secure-куки.")
        if public_address and self.dev_unlimited:
            problems.append("PEAKCLIP_DEV_UNLIMITED нельзя включать в публичном сервисе.")
        if public_address and self.candidate_cache_max_gib <= 0:
            problems.append(
                "Публичный пилот требует PEAKCLIP_CANDIDATE_CACHE_MAX_GIB > 0: "
                "кэш аудио кандидатов иначе растёт без ограничений.")
        if public_address and self.output_max_gib <= 0:
            problems.append(
                "Публичный пилот требует PEAKCLIP_OUTPUT_MAX_GIB > 0: "
                "готовые клипы и версии иначе не ограничены по объёму.")
        if public_address and self.candidate_cache_max_age_days <= 0:
            problems.append(
                "Публичный пилот требует PEAKCLIP_CANDIDATE_CACHE_MAX_AGE_DAYS > 0: "
                "аудио и транскрипты иначе хранятся без предельного срока.")
        if public_address and self.history_retention_days <= 0:
            problems.append(
                "Публичный пилот требует PEAKCLIP_HISTORY_RETENTION_DAYS > 0: "
                "история заданий иначе хранится без предельного срока.")
        if public_address and self.audit_retention_days <= 0:
            problems.append(
                "Публичный пилот требует PEAKCLIP_AUDIT_RETENTION_DAYS > 0: "
                "журнал безопасности иначе хранится без предельного срока.")
        if public_address and self.usage_retention_days <= 0:
            problems.append(
                "Публичный пилот требует PEAKCLIP_USAGE_RETENTION_DAYS > 0: "
                "учёт минут иначе хранится без предельного срока.")
        if public_address and self.deleted_account_retention_days <= 0:
            problems.append(
                "Публичный пилот требует PEAKCLIP_DELETED_ACCOUNT_RETENTION_DAYS > 0: "
                "маркеры удалённых аккаунтов иначе хранятся бессрочно.")
        if public_address and self.min_free_disk_gib <= 0:
            problems.append(
                "Публичный пилот требует PEAKCLIP_MIN_FREE_DISK_GIB > 0: "
                "новые задачи иначе принимаются и при заполненном диске.")
        if public_address and not self.invites_required:
            problems.append("Публичный пилот требует PEAKCLIP_INVITES_REQUIRED=true.")
        if public_address and self.lab:
            problems.append("PEAKCLIP_LAB нельзя включать в публичном пилоте.")
        for name, enabled in (
            ("PEAKCLIP_MUSIC_TRENDS", self.music_trends),
            ("PEAKCLIP_MUSIC_BURN", self.music_burn),
            ("PEAKCLIP_MUSIC_FULL", self.music_full),
            ("PEAKCLIP_FOOTAGE_PRESETS", self.footage_presets),
            ("PEAKCLIP_FOOTAGE_LINKS", self.footage_links),
        ):
            if public_address and enabled:
                problems.append(f"{name} нельзя включать в публичном пилоте.")
        return problems

    def service_warnings(self) -> list[str]:
        """О чём предупредить, но не мешать работать."""
        if not self.database_url:
            return []
        warnings = []
        if self.mail_backend == "log":
            warnings.append(
                "Почта в режиме `log`: письма печатаются в журнал вместе со "
                "ссылками. Ссылка сброса пароля — это ключ от аккаунта, а "
                "выписать её на любой адрес может кто угодно. Для рабочего "
                "сервиса нужен PEAKCLIP_MAIL_BACKEND=resend.")
        if self.mail_backend == "smtp":
            missing = [name for name, value in (
                ("PEAKCLIP_SMTP_HOST", self.smtp_host),
                ("PEAKCLIP_SMTP_USERNAME", self.smtp_username),
                ("PEAKCLIP_SMTP_PASSWORD", self.smtp_password)) if not value]
            # Без сервера письмо не уйдёт никуда, а без логина большинство
            # серверов его не примет. Сказать об этом при старте честнее, чем
            # ждать, пока человек нажмёт «отправить ещё раз» и получит отказ.
            if missing:
                warnings.append(
                    "Почта в режиме smtp, но не задано: " + ", ".join(missing)
                    + ". Письма не будут уходить.")
        if not self.secure_cookies:
            warnings.append(
                "Кука сессии уходит без признака Secure (адрес сервиса не "
                "https). По http её видно на любом участке пути.")
        if bool(self.google_client_id) != bool(self.google_client_secret):
            warnings.append(
                "Задан только один из PEAKCLIP_GOOGLE_CLIENT_ID и "
                "PEAKCLIP_GOOGLE_CLIENT_SECRET — вход через Google выключен, "
                "пока не заданы оба.")
        if self.dev_unlimited:
            warnings.append(
                "PEAKCLIP_DEV_UNLIMITED включён: любой вошедший снимает лимиты "
                "тарифа переключателем DEV. Это настройка машины разработчика; "
                "в рабочем сервисе она отменяет тарифы.")
        if self.music_burn:
            warnings.append(
                "PEAKCLIP_MUSIC_BURN включён: в клипы вшиваются превью треков Deezer "
                "без лицензии. Это для личного просмотра на машине разработчика; "
                "в рабочем сервисе он означает раздачу чужой музыки.")
        if self.music_full:
            warnings.append(
                "PEAKCLIP_MUSIC_FULL включён: полные треки скачиваются с YouTube и "
                "SoundCloud без лицензии и отдаются странице. Это для личного "
                "просмотра на машине разработчика; в рабочем сервисе он означает "
                "раздачу чужой музыки.")
        if self.footage_presets or self.footage_links:
            on = " и ".join(name for name, value in (
                ("PEAKCLIP_FOOTAGE_PRESETS", self.footage_presets),
                ("PEAKCLIP_FOOTAGE_LINKS", self.footage_links)) if value)
            warnings.append(
                f"{on}: во вкладке «Вставка» доступны чужие ролики (библиотека "
                "пресетов, скачивание по ссылке) без лицензии. Это для личного "
                "просмотра на машине разработчика; в рабочем сервисе это раздача "
                "чужого видео.")
        return warnings


settings = Settings()
