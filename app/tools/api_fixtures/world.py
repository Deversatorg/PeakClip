"""Мир для сценариев: люди, вход, прогоны с клипами.

Всё это — настоящая база и настоящее приложение (FastAPI TestClient). Подменены
только две вещи, как в app/tests/test_extend.py: постановка задач в очередь
(`queue.enqueue` — воркера нет, дорезка остаётся в очереди) и, по просьбе
сценария, отдельные проверки очереди перерисовок (`patched`). Каждая подмена
названа в `notes` эталона.

Между сценариями мир сбрасывается (`reset`): прогоны и всё, что на них
ссылается, стираются, папки прогонов удаляются, люди остаются.
"""
import csv
import os
import shutil
import uuid
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass

# Тестовое значение: пароль живёт только в одноразовой базе снятия.
PASSWORD = "dlinnyiparol"


@dataclass
class Account:
    name: str
    user_id: object
    client: object


@dataclass
class Run:
    id: object
    folder: str

    def uid(self, candidate):
        """Ключ клипа в адресе: uid клипа момента `candidate`."""
        return f"uid-{candidate}"


def candidate(cid, start, rank):
    return {"candidate_id": cid, "clip_start": start, "clip_end": start + 30,
            "event_seconds": start + 10, "rank_score": rank, "time": f"0:{start // 60:02d}:00"}


class World:
    def __init__(self, webapp):
        from jobs import queue

        self.app = webapp
        self.stack = ExitStack()
        self.enqueued = []     # (id задачи, функция) — что ушло бы в очередь
        self.queue_up = True   # False — очередь «недоступна»: enqueue отвечает отказом
        self.folders = []
        self._queue = queue
        self._real_enqueue = queue.enqueue
        queue.enqueue = self._enqueue
        self.accounts = {}
        self.limited = []      # ключи счётчика частоты, которые сценарии заполнили
        self.guest = self._client()
        self.owner = self.account("owner")
        self.other = self.account("other")
        self.unverified = self.account("unverified", verified=False)

    # --- люди -------------------------------------------------------------------

    def _client(self):
        from fastapi.testclient import TestClient
        # Редиректы не идём: 307 на скачивание — это и есть ответ.
        return self.stack.enter_context(TestClient(self.app, follow_redirects=False))

    def account(self, name, verified=True):
        """Человек с именем `name`: заводится при первом обращении и входит в систему."""
        if name not in self.accounts:
            self.accounts[name] = self._create_account(name, verified)
        return self.accounts[name]

    def _create_account(self, name, verified):
        from auth import passwords
        from auth.sessions import now
        from db import session_factory
        from models import User

        email = f"{name}@example.com"
        with session_factory()() as db:
            user = User(email=email, password_hash=passwords.hash_password(PASSWORD),
                        display_name=name, email_verified_at=now() if verified else None,
                        accepted_terms_at=now())
            db.add(user)
            db.commit()
            user_id = user.id
        client = self._client()
        answer = client.post("/api/auth/login", json={"email": email, "password": PASSWORD})
        if answer.status_code != 200:
            raise RuntimeError(f"вход {name} не удался: {answer.status_code} {answer.text}")
        return Account(name, user_id, client)

    # --- прогоны -----------------------------------------------------------------

    def run(self, clips=("c1", "c2", "c3"), *, status="done", account=None, pool=None,
            result=None, params=None):
        """Прогон человека с клипами `clips` (моменты) и пулом моментов.

        По умолчанию три клипа из восьми моментов: c4–c8 свободны для дорезки.
        `result` и `params` дописываются в итог и параметры прогона."""
        from config import OUTPUT_DIR
        from auth.sessions import now
        from db import session_factory
        from models import Job

        account = account or self.owner
        job_id = uuid.uuid4()
        folder = os.path.join(OUTPUT_DIR, str(job_id))
        os.makedirs(folder, exist_ok=True)
        self.folders.append(folder)
        records = []
        for n, cid in enumerate(clips, 1):
            name = f"clip_{n}_0-0{n}-00_Клип {cid}"
            for suffix in (".mp4", ".clean.mp4", ".ass"):
                with open(os.path.join(folder, name + suffix), "w") as handle:
                    handle.write("x")
            records.append({"uid": f"uid-{cid}", "clip": name + ".mp4", "candidate_id": cid,
                            "title": f"Клип {cid}", "language": "ru"})
        with open(os.path.join(folder, "clips.csv"), "w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=["clip", "title", "candidate_id"])
            writer.writeheader()
            for record in records:
                writer.writerow({k: record[k] for k in ("clip", "title", "candidate_id")})
        if pool is None:
            pool = [candidate(f"c{n}", n * 300, 100 - n) for n in range(1, 9)]
        finished = status in ("done", "error", "cancelled")
        with session_factory()() as db:
            db.add(Job(id=job_id, user_id=account.user_id, status=status, platform="twitch",
                       source_url="https://www.twitch.tv/videos/1", vod_id="1", title="Стрим",
                       params={"max_duration": 30, "vertical": "off", "top": len(clips),
                               **(params or {})},
                       result={"clips": records, "candidates": pool, "status": "ok",
                               **(result or {})},
                       started_at=now(), finished_at=now() if finished else None))
            db.commit()
        return Run(job_id, folder)

    # --- подмены и счётчики --------------------------------------------------------

    def _enqueue(self, job_id, func="jobs.runner.run_job"):
        self.enqueued.append((str(job_id), func))
        return self.queue_up

    @contextmanager
    def patched(self, owner, name, value):
        """Подменить атрибут на время одного запроса: `with w.patched(queue, 'f', ...)`."""
        saved = getattr(owner, name)
        setattr(owner, name, value)
        try:
            yield
        finally:
            setattr(owner, name, saved)

    def exhaust(self, account, action):
        """Исчерпать счётчик частоты `action` у человека: следующий запрос получит 429."""
        from auth import ratelimit
        from settings import settings
        limit = settings.renders_per_hour
        key = f"{action}:{account.user_id}"
        self.limited.append(key)
        for _ in range(limit):
            ratelimit.hit(key, limit, 3600)

    # --- уборка -----------------------------------------------------------------------

    def reset(self):
        from db import session_factory
        from sqlalchemy import text

        with session_factory()() as db:
            db.execute(text("TRUNCATE TABLE jobs CASCADE"))
            db.commit()
        for folder in self.folders:
            shutil.rmtree(folder, ignore_errors=True)
        self.folders.clear()
        self.enqueued.clear()
        self.queue_up = True
        # Настоящие запросы дорезки бьют счётчик clip-ops: без этого он копится
        # между сценариями и остаётся в Redis DB 15 после снятия.
        from auth import ratelimit
        client = ratelimit._client()   # noqa: SLF001
        for account in self.accounts.values():
            key = f"clip-ops:{account.user_id}"
            ratelimit._local_hits.pop(key, None)   # noqa: SLF001
            if client is not None:
                client.delete(key)
            key = f"clip-download-events:{account.user_id}"
            ratelimit._local_hits.pop(key, None)   # noqa: SLF001
            if client is not None:
                client.delete(key)

    def close(self):
        self._queue.enqueue = self._real_enqueue
        self.stack.close()
        self._forget_limits()

    def _forget_limits(self):
        """Убрать заполненные счётчики из Redis: ключи с одноразовыми id иначе
        лежали бы там до конца часа."""
        from auth import ratelimit
        client = ratelimit._client()   # noqa: SLF001 — чистим то, что сами заполнили
        for key in self.limited:
            ratelimit._local_hits.pop(key, None)   # noqa: SLF001
            if client is not None:
                client.delete(key)
