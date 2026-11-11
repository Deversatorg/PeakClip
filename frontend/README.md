# Интерфейс Peakclip

React + Vite. Бэкенд (`../app/app.py`) отдаёт собранную версию из `dist/`, в
Docker её собирает сам образ.

```bash
npm install
npm run dev     # разработка: http://localhost:3000, /api и /files проксируются на :8420
npm run build   # сборка в dist/ — её раздаёт app.py на http://localhost:8420
npm run lint
npm run typecheck   # tsc --noEmit: строго для .ts/.tsx, старый JS типами не проверяется
npm test            # Vitest: src/**/*.test.ts и .tsx
npm run compare:legacy -- --slice all   # сверка старого legacy.js с новым (нужна история git), см. tools/legacy-compare/README.md
npx playwright install chromium
npm run test:browser  # настоящий Chromium, API из эталонов; без GPU и внешних площадок
npm run measure:home -- --label working-tree --out home-load.json  # после npm run build
```

## Устройство

| Путь | Что там |
|---|---|
| `src/App.jsx` | маршруты: `/` (главная), `/training`, `/compare` |
| `src/components/` | разметка главной: hero, «как работает», шортсы; окно клипа (`ClipStage.jsx`) |
| `src/features/run/` | форма запуска и сопровождение прогона (`RunForm.tsx`) |
| `src/legacy.js` | карточки клипов и окно редактора (переносится на React, этапы 5–6); вход — `features/clip-editor/editorHost.ts` |
| `src/training.js` | страница разметки датасета; `trainingPreview.js` и `trainingRating.js` — её части с тестами |
| `src/comparison.js` | слепое A/B-сравнение моделей |
| `public/i18n.js` | переводы интерфейса (7 языков), `window.setLanguage` |
| `public/demo/` | ролики первого экрана, см. README там |
| `tools/legacy-compare/` | стенд сверки: старые функции `legacy.js` из git против новых на случайных входах (этап 2 миграции) |
| `tsconfig.json`, `vitest.config.ts` | типы и тесты нового кода на TypeScript, см. `../docs/superpowers/plans/legacy-migration/50-tooling.md` |

Логика страниц пока не переписана на идиоматический React: компоненты рисуют
разметку, а `initLegacy()` / `initTraining()` / `initCompare()` после
монтирования вешают обработчики на элементы по `id`. Поэтому `id` в JSX —
контракт со скриптами: переименовывать их можно только вместе с ними.

В CI браузерный сценарий обязателен (`PEAKCLIP_BROWSER_SMOKE_REQUIRED=1`): отсутствие
Playwright считается ошибкой. Локально без установленного пакета тест пропускается;
если пакет есть, но Chromium не установлен, тест падает с инструкцией Playwright.
`PEAKCLIP_PLAYWRIGHT_PATH` позволяет явно указать папку пакета, как в production.

Замер загрузки использует production-сборку, три новых контекста Chromium, отключённый
кэш, API из эталонов и заблокированную внешнюю сеть. Это локальная точка сравнения,
не скорость сайта для пользователя. Методика и исходные результаты:
`../docs/superpowers/plans/legacy-migration/measurements/`. Для другой сборки передайте
`--frontend /путь/к/frontend`; зависимости и `dist` подготовьте заранее.

Тесты, которые читают эти исходники: `../app/tests/test_training_preview.cjs`
(`node --test`) и Python-тесты через `../app/tests/ui_sources.py`.
