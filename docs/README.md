# Документация Peakclip

Для первого запуска начните с [корневого README](../README.md). AI-агенту —
сначала [AI_HANDOFF.md](AI_HANDOFF.md). Документы ниже нужны при работе с
конкретной подсистемой.

## Обзор проекта (снимок 2026-10-25)

- [AI_HANDOFF.md](AI_HANDOFF.md) — точка входа: суть проекта, ловушки, правила.
- [BRANCHES.md](BRANCHES.md) — карта веток и рабочих деревьев.
- [DEVELOPMENT.md](DEVELOPMENT.md) — запуск, тесты, коммиты, приёмка.
- [architecture/backend-service.md](architecture/backend-service.md) — API, очередь, аккаунты, версии клипов.
- [architecture/pipeline.md](architecture/pipeline.md) — медиа-пайплайн.
- [architecture/frontend.md](architecture/frontend.md) — интерфейс и миграция `legacy.js`.
- [architecture/ml.md](architecture/ml.md) — ML, разметка, обучение.
- `audits/` — аудиты и ревью (2026-10-19…21), результаты прогонов.

## Актуальная разработка

- [Развёртывание как сервиса](DEPLOY.md) — прод-стек, выкат, бэкапы,
  репетиция на машине разработчика.
- [Перед выкатом](PRE_DEPLOY_CHECKLIST.md) — единый список отложенного:
  заглушки, временные решения, внешние сервисы.
- [Контекстный reranker](contextual-reranker.md) — архитектура ML, признаки,
  разметка и правила validation/test gate.
- [Следующий пакет обучения](next-training-batch.md) — рабочая очередь разметки.
- [ML и timing](../app/docs/ML_GUIDE.md) — входная точка в документы внутри
  приложения.
- [Инцидент: зависание и FFmpeg OOM](INCIDENT_2026-09-16_OOM_FREEZE.md) — разбор утечки памяти libass и исправление.
- [Объединение веток](../app/docs/INTEGRATION.md) — устройство локальных данных
  после переезда `phase0` → `app`.

## Планирование

`superpowers/specs/` и `superpowers/plans/` содержат принятые спецификации и
планы реализации. Они объясняют решения, но не являются инструкцией запуска:

- [План перехода к multi-user бэкенду (2026-09-14)](superpowers/plans/2026-09-14-backend-deploy-plan.md) — целевая архитектура с PostgreSQL, очередями воркеров на GPU и S3/R2 хранилищем.
- [Дизайн экранов аккаунта (2026-09-12)](superpowers/specs/2026-09-12-account-screens-design.md) и [план реализации](superpowers/plans/2026-09-12-account-screens-plan.md).
- [Дорожная карта развития (2026-09-06)](superpowers/plans/2026-09-06-roadmap.md).

## Архив

`archive/` содержит снимки старых планов, отчётов и интерфейса. Эти файлы нужны
только как история проекта; актуальное поведение определяется кодом, тестами и
документами из раздела выше.

