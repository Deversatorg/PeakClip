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
```

## Устройство

| Путь | Что там |
|---|---|
| `src/App.jsx` | маршруты: `/` (главная), `/training`, `/compare` |
| `src/components/` | разметка главной: hero, «как работает», шортсы, форма запуска (`RunTool.jsx`) |
| `src/legacy.js` | поведение главной: форма, опрос задачи, карточки клипов, оценки версий |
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

Тесты, которые читают эти исходники: `../app/tests/test_training_preview.cjs`
(`node --test`) и Python-тесты через `../app/tests/ui_sources.py`.
