"""Исходники интерфейса для тестов, которые проверяют, что контрол или подпись на месте.

Интерфейс — React-приложение в ../frontend/src (в контейнере смонтировано в
/frontend/src, см. docker-compose.yml). Одна страница разложена по нескольким
файлам — разметка в JSX, поведение в скрипте, стили отдельно, — поэтому
проверяется их общий текст.
"""
import os

FRONTEND_SRC = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    "frontend", "src")

PAGES = {
    # clipGrades.js — общая шкала оценки: один и тот же вопрос задают обе
    # страницы, и словарь ступеней у них один файл на двоих.
    # ClipStage.jsx — окно правки клипа: общее для главной и истории в
    # профиле, но разметкой оно часть главной.
    # ClipCardShell.jsx, ClipMedia.jsx и verdict.ts — разметка и тексты
    # карточки клипа (оценка, слой заголовка, вердикт), которые React взял
    # у legacy.js. Старая форма запуска (RunTool.jsx, formVersion.ts) удалена в
    # 5.3: умолчания формы — formModel.ts. Модель карточки, ключи колоды,
    # оценка и прогон страницы ушли из legacy.js в модули (этапы 5–6), сам
    # legacy.js удалён в 6.6г-г2: раскладка ответа прогона — renderResults.ts.
    "main": ["components/ClipStage.jsx", "features/clip-editor/renderResults.ts",
             "features/run/RunForm.tsx", "features/run/SourceCard.tsx",
             "features/run/YoutubePreview.tsx", "features/run/ParamsCard.tsx",
             "features/run/MethodCard.tsx", "features/run/SeqTimeline.tsx",
             "features/run/formModel.ts", "features/run/runResults.ts",
             "clipGrades.js",
             "features/clips/deckModel.ts",
             "features/clip-editor/clipCardModel.ts",
             "features/clip-editor/ClipRating.jsx",
             "features/clip-editor/ClipCardShell.jsx",
             "features/clip-editor/ClipMedia.jsx",
             "features/clips/verdict.ts"],
    "training": ["pages/TrainingPage.jsx", "pages/TrainingPage.css", "training.js",
                 "trainingRating.js", "trainingPreview.js", "clipGrades.js"],
    "comparison": ["pages/ComparePage.jsx", "comparison.js"],
    # Экраны аккаунта. Правила форм и форматирование проверяются отдельно
    # (app/tests/test_account_ui.cjs, чистые функции); здесь — разметка и
    # подписи, как у остальных страниц.
    "auth": ["components/auth/AuthModal.jsx", "components/auth/LoginPane.jsx",
             "components/auth/SignupPane.jsx", "components/auth/AuthField.jsx",
             "components/auth/PasswordMeter.jsx", "components/auth/FrameTrace.jsx",
             "components/auth/AccountChip.jsx", "components/auth/auth.css",
             "components/auth/account-chip.css"],
    "profile": ["pages/ProfilePage.jsx", "pages/ProfilePage.css", "components/ClipStage.jsx",
                "pages/profile/ClipHistoryTab.jsx", "pages/profile/HistoryRun.jsx",
                "pages/profile/HistoryEmpty.jsx", "pages/profile/ClearHistoryDialog.jsx",
                "pages/profile/PresetsTab.jsx", "pages/profile/SettingsTab.jsx",
                "pages/profile/format.js"],
}


def page_source(name):
    parts = []
    for relative in PAGES[name]:
        with open(os.path.join(FRONTEND_SRC, relative), encoding="utf-8") as handle:
            parts.append(handle.read())
    return "\n".join(parts)
