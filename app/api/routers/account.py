"""История прогонов, ссылки на файлы и занятое место — всё, что про «моё».

Отдельно от public.py, потому что всё здесь существует только у сервиса:
без базы нет ни истории, ни владельцев, ни хранилища с подписанными ссылками.
Роутер подключается вместе с аккаунтами (см. app.py).
"""
from fastapi import APIRouter, Depends, HTTPException, Request

from api.deps import current_user
from jobs import history, links

router = APIRouter(prefix="/api", dependencies=[Depends(current_user)])


@router.get("/runs")
def list_runs(user=Depends(current_user)):
    """История прогонов для вкладки профиля. Форма — см. jobs/history.py."""
    return {"runs": history.runs_for(user)}


@router.get("/runs/{run_id}")
def get_run(run_id: str, user=Depends(current_user)):
    run = history.run_for(run_id, user)
    if run is None:
        raise HTTPException(404, "Прогон не найден")
    return run


@router.get("/clips/{clip_id}/url")
def refresh_clip_url(clip_id: str, user=Depends(current_user)):
    """Свежая подписанная ссылка на файл.

    Ссылка живёт 15 минут, а вкладку держат открытой часами. Плеер, получивший
    отказ от хранилища, приходит сюда за новой и повторяет запрос один раз —
    иначе человек возвращался бы к сломанному видео.
    """
    url = links.clip_url(clip_id, user.id)
    if url is None:
        raise HTTPException(404, "Файл не найден")
    return {"url": url}


@router.get("/renders/{render_id}")
def render_status(render_id: str, user=Depends(current_user)):
    """Как идёт перерисовка заголовка, поставленная в очередь.

    Интерфейс опрашивает раз в секунду. Готовая отдаёт итог по каждому клипу
    со свежими подписанными ссылками на новую версию.
    """
    from jobs import queue
    state = queue.render_status(render_id, user.id)
    if state is None:
        raise HTTPException(404, "Перерисовка не найдена")
    return state


@router.get("/account/storage")
def storage_usage(user=Depends(current_user)):
    return history.usage_for(user)


@router.get("/account/quota")
def quota_summary(request: Request, user=Depends(current_user)):
    """Тариф и остаток минут за месяц — для профиля и формы запуска.

    Узнавать о лимите в момент отказа поздно (5.5 плана): остаток должен быть
    виден до нажатия «Запустить». `unlimited` в ответе — сняты ли лимиты
    режимом разработчика; по нему форма перестаёт что-либо запрещать.
    """
    from jobs import quota
    return quota.summary(user, unlimited=quota.unlimited(user, request))
