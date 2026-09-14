"""Веб-слой Peakclip: схемы запросов, общее состояние и маршруты.

Разделён на продуктовую часть (routers/public.py) и лабораторную
(routers/lab.py). Вторая подключается только при PEAKCLIP_LAB=true — в
публичной сборке её маршрутов в приложении физически нет, см. app.py.

Путь к src/ настраивается здесь же, а не только в app.py: тогда любой модуль
пакета можно импортировать отдельно, например из теста.
"""
import os
import sys

_BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _path in (_BASE_DIR, os.path.join(_BASE_DIR, "src")):
    if _path not in sys.path:
        sys.path.insert(0, _path)
