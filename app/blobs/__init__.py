"""Хранилище готовых файлов: клипы, вертикали, субтитры, превью, графики.

Пакет называется blobs, а не storage: `storage.py` уже есть в src/ — это база
разметки (PeakclipStore), и тень на неё дала бы очень странные ошибки импорта.

Два режима, как и у всего остального:

    бакет задан  — файлы уезжают в S3-совместимое хранилище (R2, S3, MinIO) и
                   отдаются подписанными ссылками на 15 минут, только владельцу;
    бакета нет   — файлы остаются на диске и отдаются маршрутом /files.
                   Это локальный инструмент, и так он работал всегда.

Ключ объекта: users/<user_id>/runs/<job_id>/<имя файла>. Пользователь стоит в
начале ключа намеренно: удаление аккаунта — это удаление одного префикса, а не
обход таблицы с надеждой ничего не забыть.
"""
import hashlib
import threading
import time
from urllib.parse import quote, urlsplit

from settings import settings

_client = None
_signer = None

# A stable, reserved key keeps a failed delete from creating a new orphan on
# every readiness request. The users/ lifecycle covers the current object;
# versioned buckets still require the separate deployment gate.
_READINESS_PROBE_KEY = "users/__peakclip_readiness__/probe"
_READINESS_PROBE_TTL_SECONDS = 300
_READINESS_PROBE_FAILURE_TTL_SECONDS = 30
_readiness_probe_lock = threading.Lock()
_readiness_probe_checked_at = None
_readiness_probe_result = False
_readiness_probe_diagnostic = None


class StorageReadinessError(RuntimeError):
    """A safe, stable reason why public storage cannot serve the pilot."""

    def __init__(self, code):
        self.code = code
        super().__init__(code)


def enabled() -> bool:
    return bool(settings.storage_bucket)


def target_id() -> str:
    """Stable, non-secret identity of the configured object-storage target.

    A bucket name alone is insufficient: different S3 providers may use the
    same name. Keep the internal endpoint and region out of database rows and
    logs while allowing recovery to reject a changed destination.
    """
    if not enabled():
        return ""
    target = (settings.storage_endpoint.strip(), settings.storage_region.strip())
    return hashlib.sha256("\0".join(target).encode("utf-8")).hexdigest()


def key_for(user_id, job_id, filename) -> str:
    return f"users/{user_id}/runs/{job_id}/{filename}"


def user_prefix(user_id) -> str:
    return f"users/{user_id}/"


def _public_service() -> bool:
    """Match the public-address boundary used by Settings.service_problems."""
    local_hosts = {"localhost", "127.0.0.1", "::1"}
    base_host = urlsplit(settings.base_url).hostname
    site_host = (urlsplit("//" + settings.site_address).hostname
                 if settings.site_address else None)
    return base_host not in local_hosts or bool(
        settings.site_address and site_host not in local_hosts)


def _require_unversioned_public_bucket(s3):
    """Reject bucket versioning where application deletes must erase bytes.

    Local development can use S3-compatible emulators that omit this API, so
    the deployment gate applies only when the service itself has a public URL.
    """
    if not _public_service():
        return
    try:
        status = s3.get_bucket_versioning(Bucket=settings.storage_bucket).get("Status")
    except Exception as exc:  # noqa: BLE001 — fail closed without exposing provider details
        raise StorageReadinessError("versioning_check_unavailable") from exc
    if status in {"Enabled", "Suspended"}:
        raise StorageReadinessError("bucket_versioning_" + status.lower())
    if status not in {None, ""}:
        raise StorageReadinessError("bucket_versioning_unknown")


def _make_client(endpoint):
    import boto3
    from botocore.config import Config
    return boto3.client(
        "s3",
        endpoint_url=endpoint or None,
        aws_access_key_id=settings.storage_access_key or None,
        aws_secret_access_key=settings.storage_secret_key or None,
        region_name=settings.storage_region or None,
        # Адресация путём, а не поддоменом: MinIO и локальные адреса
        # поддоменов не знают, а R2 и S3 понимают оба способа.
        # A stalled provider must release the publisher's owner lock within a
        # bounded attempt so cancellation and account deletion can proceed.
        # The durable publication queue performs the longer-lived retries.
        config=Config(signature_version="s3v4", s3={"addressing_style": "path"},
                      connect_timeout=5, read_timeout=30,
                      retries={"total_max_attempts": 2, "mode": "standard"}),
    )


def client():
    """Клиент для заливки и удаления — ходит по внутреннему адресу."""
    global _client
    if _client is None:
        _client = _make_client(settings.storage_endpoint)
    return _client


def signer():
    """Клиент только для подписи ссылок — с адресом, который видит браузер.

    Подпись S3 включает имя хоста. Ссылка, подписанная для `minio:9000`
    (так контейнеры видят хранилище друг из друга), в браузере не откроется,
    а переписать хост после подписи нельзя — подпись станет недействительной.
    """
    global _signer
    if _signer is None:
        _signer = _make_client(settings.storage_public_endpoint or settings.storage_endpoint)
    return _signer


def reset():
    """Забыть клиентов — для тестов, меняющих настройки на ходу."""
    global _client, _signer, _readiness_probe_checked_at
    global _readiness_probe_result, _readiness_probe_diagnostic
    _client, _signer = None, None
    _readiness_probe_checked_at, _readiness_probe_result = None, False
    _readiness_probe_diagnostic = None


def readiness_diagnostic():
    """Return a fixed, non-sensitive reason for the cached failed probe."""
    return _readiness_probe_diagnostic


def probe_write_delete() -> bool:
    """Check the bucket operations required for uploading and deleting files.

    The probe overwrites and removes one reserved key. Results are cached per
    process briefly so frequent readiness polls do not create storage traffic
    or object versions on every request. Public deployments also require
    bucket versioning to be off, because deletes must remove user bytes.
    """
    global _readiness_probe_checked_at, _readiness_probe_result
    global _readiness_probe_diagnostic
    with _readiness_probe_lock:
        now = time.monotonic()
        ttl = (_READINESS_PROBE_TTL_SECONDS if _readiness_probe_result
               else _READINESS_PROBE_FAILURE_TTL_SECONDS)
        if (_readiness_probe_checked_at is not None
                and now - _readiness_probe_checked_at < ttl):
            return _readiness_probe_result

        try:
            s3 = client()
            _require_unversioned_public_bucket(s3)
            s3.head_bucket(Bucket=settings.storage_bucket)
            s3.put_object(
                Bucket=settings.storage_bucket,
                Key=_READINESS_PROBE_KEY,
                Body=b"peakclip storage readiness probe",
                ContentType="text/plain",
            )
            s3.delete_object(Bucket=settings.storage_bucket, Key=_READINESS_PROBE_KEY)
        except StorageReadinessError as exc:
            _readiness_probe_checked_at = now
            _readiness_probe_result = False
            _readiness_probe_diagnostic = exc.code
            raise
        except Exception:
            _readiness_probe_checked_at = now
            _readiness_probe_result = False
            _readiness_probe_diagnostic = "storage_probe_failed"
            raise

        _readiness_probe_checked_at = now
        _readiness_probe_result = True
        _readiness_probe_diagnostic = None
        return True


def put_file(key, path, content_type=None):
    _require_unversioned_public_bucket(client())
    extra = {}
    if content_type:
        extra["ContentType"] = content_type
    client().upload_file(path, settings.storage_bucket, key, ExtraArgs=extra or None)


def signed_url(key, download_name=None, seconds=None, disposition="inline") -> str:
    """Ссылка на объект, живущая `storage_url_seconds`.

    `download_name` — имя при скачивании. В нём фраза из клипа по-русски,
    поэтому оно кодируется по RFC 5987: голый UTF-8 в заголовке ломается в
    части браузеров.
    """
    params = {"Bucket": settings.storage_bucket, "Key": key}
    if download_name:
        params["ResponseContentDisposition"] = (
            f"{disposition}; filename*=UTF-8''{quote(download_name)}")
    return signer().generate_presigned_url(
        "get_object", Params=params,
        ExpiresIn=int(seconds or settings.storage_url_seconds))


def delete_prefix(prefix) -> int:
    """Удалить всё под префиксом. Возвращает число удалённых объектов."""
    bucket = settings.storage_bucket
    _require_unversioned_public_bucket(client())
    removed = 0
    paginator = client().get_paginator("list_objects_v2")
    for page in paginator.paginate(Bucket=bucket, Prefix=prefix):
        keys = [{"Key": item["Key"]} for item in page.get("Contents", [])]
        # Удаление пачками по тысяче — это предел одного запроса S3.
        for start in range(0, len(keys), 1000):
            batch = keys[start:start + 1000]
            response = client().delete_objects(
                Bucket=bucket, Delete={"Objects": batch, "Quiet": True})
            _check_delete_response(response)
            removed += len(batch)
    return removed


def delete_keys(keys) -> int:
    """Удалить объекты по точным ключам. Возвращает, сколько ключей отправлено.

    Для удаления одного клипа из набора: его файлы — несколько ключей внутри
    папки прогона, а не целый префикс (delete_prefix стёр бы весь прогон).
    Отсутствующий ключ ошибкой не считается — так ведёт себя и само S3.
    """
    keys = [key for key in dict.fromkeys(keys or []) if key]
    if not keys:
        return 0
    bucket = settings.storage_bucket
    _require_unversioned_public_bucket(client())
    for start in range(0, len(keys), 1000):
        batch = [{"Key": key} for key in keys[start:start + 1000]]
        response = client().delete_objects(
            Bucket=bucket, Delete={"Objects": batch, "Quiet": True})
        _check_delete_response(response)
    return len(keys)


def _check_delete_response(response):
    # Multi-Object Delete can return HTTP 200 while individual keys fail.
    # With Quiet=True, successful keys are omitted and Errors is authoritative.
    errors = (response or {}).get("Errors") or []
    if errors:
        codes = ", ".join(sorted({str(item.get("Code") or "unknown") for item in errors}))
        raise RuntimeError(f"S3 deletion failed for {len(errors)} object(s): {codes}")


def _longest_retention():
    """Самый долгий срок хранения, какой бывает у файла.

    Правило бакета одно на всех, а сроки у тарифов разные (этап 5: 7 и 30
    дней). Правило по сроку из настроек стирало бы файлы платного тарифа на
    восьмой день — страховка удаляла бы то, за что человек заплатил. Поэтому
    берётся наибольший срок среди тарифов; без базы — срок из настроек.
    """
    days = settings.retention_days
    if not settings.database_url:
        return days
    try:
        from db import session_factory
        from jobs import quota
        with session_factory()() as db:
            return max(days, quota.longest_retention(db) or 0)
    except Exception as exc:  # noqa: BLE001 — без базы страховка всё равно нужна
        print(f"Хранилище: сроки тарифов не прочитаны ({exc}); правило по настройкам",
              flush=True)
        return days


def ensure_bucket():
    """Создать бакет при необходимости и добавить наше правило lifecycle.

    Правило — страховка, а не основной механизм уборки. Основной — задача
    cleanup-expired, которая знает про базу: удаляет и файлы, и строки, и
    пересчитывает занятое место. Но если она сломается и никто не заметит,
    правило не даст счёту за хранение расти месяцами.

    Срок у правила на сутки длиннее срока хранения: уборка обязана успевать
    первой, иначе в базе останутся строки про файлы, которых уже нет.
    """
    from botocore.exceptions import ClientError

    bucket = settings.storage_bucket
    s3 = client()
    try:
        s3.head_bucket(Bucket=bucket)
    except ClientError:
        try:
            s3.create_bucket(Bucket=bucket)
        except ClientError as exc:
            # Воркер и воркер перерисовки стартуют разом, оба видят, что
            # бакета нет, и оба его создают. Опоздавший получает отказ «он уже
            # ваш» — это не сбой: бакет есть, чего и добивались. Без этой
            # ветки служба падала на старте и поднималась только перезапуском.
            already = ("BucketAlreadyOwnedByYou", "BucketAlreadyExists")
            if exc.response.get("Error", {}).get("Code") not in already:
                raise

    try:
        response = s3.get_bucket_lifecycle_configuration(Bucket=bucket)
    except ClientError as exc:
        code = exc.response.get("Error", {}).get("Code")
        if code == "NoSuchLifecycleConfiguration":
            rules = []
        else:
            # Lifecycle PUT replaces the whole policy. If we cannot read the
            # current policy, do not risk erasing provider-owned rules.
            raise RuntimeError(
                "Не удалось прочитать lifecycle бакета; правило не обновлено"
            ) from exc
    else:
        rules = response.get("Rules") if isinstance(response, dict) else None
        if not isinstance(rules, list) or any(not isinstance(rule, dict) for rule in rules):
            raise RuntimeError(
                "Ответ lifecycle бакета не распознан; правило не обновлено"
            )

    managed_rule = {
        "ID": "peakclip-retention-safety-net",
        "Status": "Enabled",
        "Filter": {"Prefix": "users/"},
        "Expiration": {"Days": _longest_retention() + 1},
    }
    merged = []
    inserted_managed = False
    for rule in rules:
        if rule.get("ID") == managed_rule["ID"]:
            if not inserted_managed:
                merged.append(managed_rule)
                inserted_managed = True
            continue
        merged.append(rule)
    if not inserted_managed:
        merged.append(managed_rule)

    if merged == rules:
        return

    # Propagate failures: an ambiguous lifecycle write must not be treated as
    # successful startup. The caller can then keep this worker out of service.
    s3.put_bucket_lifecycle_configuration(
        Bucket=bucket,
        LifecycleConfiguration={"Rules": merged},
    )
