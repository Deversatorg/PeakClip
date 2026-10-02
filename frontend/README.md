# Интерфейс Peakclip

React + Vite. Бэкенд (`../app/app.py`) отдаёт собранную версию из `dist/`, в
Docker её собирает сам образ.

```bash
npm install
npm run dev     # разработка: http://localhost:3000, /api и /files проксируются на :8420
npm run build   # сборка в dist/ — её раздаёт app.py на http://localhost:8420
npm run lint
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

Логика страниц пока не переписана на идиоматический React: компоненты рисуют
разметку, а `initLegacy()` / `initTraining()` / `initCompare()` после
монтирования вешают обработчики на элементы по `id`. Поэтому `id` в JSX —
контракт со скриптами: переименовывать их можно только вместе с ними.

Тесты, которые читают эти исходники: `../app/tests/test_training_preview.cjs`
(`node --test`) и Python-тесты через `../app/tests/ui_sources.py`.
