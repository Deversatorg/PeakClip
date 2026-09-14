"""Состояние прогонов, общее для маршрутов.

Один прогон на весь сервер: это остаток Phase 0, когда приложение было
локальным инструментом на одну машину. Очередь и состояние в базе приходят на
этапе 3 плана (docs/superpowers/plans/2026-09-14-backend-deploy-plan.md), и
тогда весь этот модуль исчезает.

Хранилище отдаётся функцией store(), а не именем: тест подменяет _store в этом
модуле, и обработчик обязан увидеть подмену в момент вызова, а не в момент
импорта. С обычным `from api.state import _store` подмена до маршрута бы не
доехала, и тест молча проверял бы не то хранилище.
"""
import threading

from storage import PeakclipStore

_lock = threading.Lock()
_job = {"id": None, "status": None, "log": "", "clips": [], "error": None,
        "plot_url": None, "result": None, "feedback_submitted": False}
_training_job = {"id": None, "status": None, "log": "", "error": None,
                 "current_index": 0, "total": 0, "vods": []}
_model_comparison_job = {
    "id": None, "status": None, "log": "", "error": None, "result": None,
    "run_id": None,
}
_store = PeakclipStore()


def store():
    """Хранилище прогонов и разметки. Читается в момент вызова — см. docstring."""
    return _store
