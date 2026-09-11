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
    "main": ["components/RunTool.jsx", "legacy.js"],
    "training": ["pages/TrainingPage.jsx", "pages/TrainingPage.css", "training.js",
                 "trainingRating.js", "trainingPreview.js"],
    "comparison": ["pages/ComparePage.jsx", "comparison.js"],
}


def page_source(name):
    parts = []
    for relative in PAGES[name]:
        with open(os.path.join(FRONTEND_SRC, relative), encoding="utf-8") as handle:
            parts.append(handle.read())
    return "\n".join(parts)
