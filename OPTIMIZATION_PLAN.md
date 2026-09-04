# 🚀 План ускорения Peakclip: Полная оптимизация пайплайна

## 📊 Анализ текущих узких мест

### 1️⃣ Загрузка видео (yt-dlp → буфер)
- **Проблема**: Полная загрузка VOD перед анализом (10-200 GB)
- **Время**: 5-30 мин на стриме 2-10 часов

### 2️⃣ Анализ видео (поиск интересных моментов)
- **Сейчас**: Линейный анализ 4 fps для всего видео
- **Методы**: heatmap (chat reactions), silences, faces, ASR
- **Время**: 10-30 мин

### 3️⃣ Нарезка клипов (ffmpeg re-encode)
- **Проблема**: 1 процесс ffmpeg = медленно
- **Параметры**: re-encode, subtitles, vertical crop
- **Время**: 2-5 мин на клип (10 клипов = 20-50 мин)

### 4️⃣ ASR (speech recognition)
- **Текущее**: Whisper на CPU последовательно
- **Время**: 30-60 сек на клип

### 5️⃣ Вертикальный режим (vertical mode / autofocus)
- **Сейчас**: Анализ кадра для каждого клипа
- **Время**: +10-20% к нарезке

---

## 🎯 СТРАТЕГИЯ УСКОРЕНИЯ (По приоритетам)

### 🔴 КРИТИЧНЫЕ (50-70% ускорение)

#### **#1 Параллельная нарезка клипов** ✅ РЕАЛИЗОВАНО (изменённый подход)
- **Приоритет**: МАКСИМУМ
- **Коммит**: `perf(cutter): pipeline next clip's download with current clip's processing`
- **Тест**: `phase0/tests/test_prefetch.py`

> **Важно: реализовано НЕ так, как описано ниже.** После анализа кода
> выяснилось, что наивный `ThreadPoolExecutor` на весь список клипов рискован:
>
> - **Shared state без блокировок**: `session_titles` (дедупликация заголовков),
>   `effective_language` (детектится один раз и переиспользуется), модуль
>   `progress` (рассчитан на "один job за раз", глобальный active-процесс для
>   Cancel) — параллельный рендер сломал бы всё это без больших переделок.
> - **CPU contention**: в этом же файле уже есть измеренный прецедент —
>   `PARALLEL_ENCODE_PASSES` (параллельный рендер горизонтальной и вертикальной
>   версии ОДНОГО клипа) даёт всего **3%** (24.0s → 23.2s), потому что два
>   libx264-кодирования конкурируют за одни и те же ядра CPU. Параллельный
>   рендер РАЗНЫХ клипов упёрся бы в тот же потолок на этапе кодирования.
>
> **Вместо этого реализована конвейеризация загрузки**: пока текущий клип
> проходит ASR + кодирование (CPU-bound), буфер СЛЕДУЮЩЕГО клипа скачивается
> в фоне (yt-dlp, сеть, I/O-bound) — эти два этапа не конкурируют за один
> ресурс, поэтому overlap реальный и безопасный. Работает для `highlights`;
> для `sequential` граница следующего клипа не известна заранее, поэтому там
> загрузка остаётся последовательной (как и раньше).
>
> **Реалистичная оценка выигрыша**: не 3-4x, а экономия ≈ `min(время
> скачивания буфера, время ASR+кодирования)` на каждый клип кроме первого.
> На типичном наборе из 10 клипов, где скачивание буфера ~15-20с, а
> обработка — 30-60с, это даёт **20-30% ускорение этапа нарезки** — заметно
> меньше, чем сулил первоначальный план, но без риска для корректности
> заголовков, языка и отмены задачи.

<details>
<summary>Исходный (не реализованный) вариант плана — для истории</summary>

```python
from concurrent.futures import ThreadPoolExecutor

with ThreadPoolExecutor(max_workers=4) as executor:
    futures = [executor.submit(render_clip, clip) for clip in clips]
    results = [f.result() for f in futures]
```
</details>

---

#### **#2 Двухпроходный анализ**
- **Приоритет**: ВЫСОКИЙ  
- **Текущее**: 10-30 мин | **Новое**: 2-5 мин (3-6x)
- **Что**: Быстрый первый проход (heatmap только), детальный второй (только вокруг найденных моментов)
- **Как**: 
  - Проход 1: `stride=10 fps` вместо `stride=4 fps` (быстро ищет тренды)
  - Проход 2: детальный ASR только в окнах ±60 сек вокруг моментов
- **Код место**: `phase0/src/analyzer.py` и `youtube_analyzer.py`

```python
# Первый проход - быстро
fast_moments = get_heatmap_moments(stride=10, top=top*2)

# Второй проход - детально только вокруг найденного
for moment in fast_moments:
    refine_moment(moment, window_size=120)  # детальный анализ
```

---

### 🟠 ОЧЕНЬ ВАЖНЫЕ (20-40% ускорение)

#### **#3 GPU Whisper (ASR)**
- **Приоритет**: ВЫСОКИЙ  
- **Текущее**: 30 сек × 10 = 300 сек | **Новое**: 30-50 сек (6-10x)
- **Что**: Переместить Whisper на CUDA GPU
- **Как**: `device="cuda"` вместо `device="cpu"` (если есть NVIDIA GPU)
- **Fallback**: Автоматически на CPU если GPU недоступна

```python
device = "cuda" if torch.cuda.is_available() else "cpu"
model = whisper.load_model("small", device=device)
```

---

#### **#4 GPU FFmpeg (NVENC кодирование)**
- **Приоритет**: ОЧЕНЬ ВЫСОКИЙ  
- **Текущее**: 2-5 мин на клип | **Новое**: 15-30 сек на клип (8-15x)
- **Что**: Использовать аппаратное кодирование NVIDIA вместо CPU libx264
- **Как**: 
  - NVIDIA GPU: `hevc_nvenc` кодер (15x быстрее x264)
  - AMD GPU: `hevc_amf` кодер (8x быстрее)
  - Fallback: `libx264` если GPU недоступна
- **Требует**: NVIDIA GPU (RTX 3060+) или AMD GPU

```bash
ffmpeg -i input.mp4 \
  -c:v hevc_nvenc \        # NVIDIA GPU кодер
  -preset fast \            # fast/slow для качества
  -rc vbr -cq 23 \         # VBR качество
  -c:a aac -b:a 160k \
  output.mp4
```

---

#### **#5 Потоковая загрузка (streaming)**
- **Приоритет**: СРЕДНИЙ (если VOD > 100 GB)
- **Текущее**: Загрузка 30 мин потом анализ 20 мин | **Новое**: Параллельно
- **Что**: Producer-consumer pattern для загрузки и анализа параллельно
- **Как**: Загружать куски в очередь, анализировать одновременно
- **Код место**: Новый модуль `phase0/src/streaming.py`

---

### 🟡 ВАЖНЫЕ (10-20% ускорение)

#### **#6 Кэширование анализа**
- **Приоритет**: СРЕДНИЙ  
- **Текущее**: каждый раз с нуля | **Новое**: повторные = -90%
- **Что**: Сохранять результаты анализа в SQLite кэш
- **Как**: `cache_key = f"{url}_{stride}_{model_version}"` → перепроверить параметры
- **Преимущество**: Если запустить на одно VOD второй раз с теми же параметрами = мгновенно

```python
cache_key = f"{url}_{stride}_{model}"
if cache.get(cache_key):
    return cache[cache_key]
moments = analyze(url)
cache[cache_key] = moments
```

---

#### **#7 Vertical mode оптимизация**
- **Приоритет**: СРЕДНИЙ  
- **Текущее**: анализ на каждый клип (+10-20%) | **Новое**: один раз на видео (+3-5%)
- **Что**: Анализ vertical один раз для всего видео, переиспользование для клипов
- **Как**: Кэш вертикального анализа для всего видео

```python
# Один раз на весь стрим
vertical_analysis = analyze_vertical_once(full_video)

# Переиспользование для каждого клипа
for clip in clips:
    clip_vertical = vertical_analysis[clip.start:clip.end]
    apply_vertical_crop(clip, clip_vertical)
```

---

#### **#8 Одно-проходный FFmpeg рендер**
- **Приоритет**: СРЕДНИЙ  
- **Текущее**: подготовка → кодирование (2 прохода) | **Новое**: один проход
- **Что**: Объединить все фильтры (crop, scale, subtitles, effects) в один ffmpeg вызов
- **Как**: Все операции в одной строке ffmpeg (меньше IO дисковых операций)

---

### 🟢 ОПЦИОНАЛЬНЫЕ (5-10% ускорение)

#### **#9 Качество vs скорость компромиссы**

| Параметр | Быстро | Качество | Рекомендуемо |
|----------|--------|----------|------------|
| Кодер | NVENC | libx264 | NVENC |
| Preset | veryfast | slow | fast |
| CRF | 20 | 16 | 18 |
| Анализ fps | 10 | 4 | 6-8 |
| ASR модель | tiny | base | small |
| Vertical fps | 2 | 4 | 3 |

#### **#10 Параметры фильтрации**
- Уменьшить `audio_filter` сложность (denoise в realtime дорого)
- Использовать pre-encoded assets для субтитров
- Оптимизировать разрешение vertical mode анализа

---

## 📋 ПЛАН РЕАЛИЗАЦИИ (3 недели)

### Неделя 1: МАКСИМУМ ОТДАЧИ

**#1 Параллельная нарезка** (дает 3-4x)
- Файл: `phase0/src/cutter.py:create_clips()` 
- Что: Заменить `for` на `ThreadPoolExecutor`
- Тест: убедиться ffmpeg процессы не конфликтуют
- Время: 2-3 часа

**#2 Быстрый анализ первого прохода** (дает 3-6x)
- Файл: `phase0/src/analyzer.py`
- Что: `stride=10` вместо `stride=4` на первом проходе
- Тест: проверить что моменты не теряются
- Время: 1-2 часа

### Неделя 2: СЕРЬЁЗНОЕ УСКОРЕНИЕ

**#3 GPU Whisper** (дает 6-10x на ASR)
- Добавить автоматический выбор device cuda/cpu
- Fallback на CPU если NVIDIA недоступна
- Время: 1 час

**#4 GPU FFmpeg (NVENC)** (дает 8-15x)
- Условная проверка наличия GPU
- Автоматический выбор кодера (hevc_nvenc → libx264 fallback)
- Требует NVIDIA GPU для полного ускорения
- Время: 2 часа

### Неделя 3: ПОЛИРОВКА

**#5 Кэширование анализа** (дает 90% на повторы)
- SQLite кэш результатов
- Инвалидация при смене параметров
- Время: 2 часа

**#6 Тестирование и бенчмарки**
- Профилирование каждой ступени
- Сравнение до/после
- Документирование

---

## 📈 ОЖИДАЕМЫЕ РЕЗУЛЬТАТЫ

### По оптимизациям:
| Оптимизация | Ускорение | Кумулятивное |
|------------|-----------|--------------|
| Параллельная нарезка | 3-4x | **3-4x** |
| Быстрый анализ | 3-6x | **10-24x** |
| GPU Whisper | 6-10x | **60-240x** |
| GPU FFmpeg | 8-15x | **480-3600x** |
| Кэширование | 2x (повторы) | - |

### Итоговое ускорение:
- **Минимум (только CPU)**: 10-20x
- **Реально (с GPU)**: 20-50x  
- **Максимум (полная оптимизация)**: 50-100x

### Практические цифры:
- **Сейчас**: 60-90 мин на VOD 10 часов
- **После оптимизации**: **2-5 мин на VOD 10 часов**
- **Улучшение**: от 10x до 50x ускорение

---

## ⚠️ РИСКИ И РЕШЕНИЯ

| Риск | Проблема | Решение |
|------|----------|---------|
| Конфликты ffmpeg на GPU | Несколько процессов конфликтуют | Mutex очередь (max 4 параллельно) |
| Out of Memory | Много в памяти при параллели | Ограничить max_workers=4 |
| NVIDIA зависимость | Может не быть GPU | Условная проверка `torch.cuda.is_available()` + fallback |
| Потеря качества | CRF 20 vs 18 | Сделать параметром, дефолт=18 (качество) |
| Совместимость | Старые NVIDIA GPU | Проверка compute capability, fallback если нужно |

---

## 🔧 ПРИМЕР КОДА: Параллельная нарезка

```python
# phase0/src/cutter.py

from concurrent.futures import ThreadPoolExecutor, as_completed
import threading

# Максимум параллельных процессов
MAX_PARALLEL_JOBS = 4

# Очередь для GPU доступа (если CUDA ограничена)
GPU_SEMAPHORE = threading.Semaphore(MAX_PARALLEL_JOBS)

def render_single_clip(clip_config):
    """Render one clip (может работать параллельно)"""
    
    with GPU_SEMAPHORE:  # Ограничить доступ к GPU
        buffer_file = clip_config['buffer_file']
        output_file = clip_config['output_file']
        
        cmd = build_ffmpeg_command(clip_config)
        result = subprocess.run(cmd, check=True)
        
        return {
            'clip_name': output_file,
            'duration': clip_config['duration'],
            'status': 'success'
        }

def create_clips_parallel(url, timestamps, **kwargs):
    """Create clips with parallel rendering"""
    
    # Подготовка всех клипов (как сейчас)
    clips_to_render = []
    for i, moment in enumerate(timestamps):
        # ... текущий код анализа и подготовки ...
        clips_to_render.append({
            'buffer_file': buffer_file,
            'output_file': output_file,
            'clip_start': target_start,
            'clip_end': target_end,
            # ... параметры ...
        })
    
    print(f"Rendering {len(clips_to_render)} clips in parallel...")
    
    # Параллельный рендер
    results = []
    with ThreadPoolExecutor(max_workers=MAX_PARALLEL_JOBS) as executor:
        futures = {
            executor.submit(render_single_clip, clip): clip 
            for clip in clips_to_render
        }
        
        # Отслеживать прогресс
        for i, future in enumerate(as_completed(futures), 1):
            try:
                result = future.result()
                results.append(result)
                print(f"  [{i}/{len(clips_to_render)}] ✓ {result['clip_name']}")
            except Exception as e:
                print(f"  [{i}/{len(clips_to_render)}] ✗ Error: {e}")
                raise
    
    return results
```

---

## 🚀 БЫСТРЫЙ СТАРТ

### Для немедленного 3x ускорения:
```bash
# Просто примени параллельную нарезку:
# Отредактируй phase0/src/cutter.py, используя пример выше
# Перезапусти программу - должно быть в 3-4x быстрее
```

### Для 20x ускорения:
```bash
# 1. Параллельная нарезка (выше)
# 2. Быстрый анализ: измени stride=4 на stride=10 в analyzer.py
# 3. Перезапусти - должно быть в 20x быстрее
```

### Для 50x+ ускорения (требует GPU):
```bash
# 1-2 из выше
# 3. Установи поддержку GPU:
pip install torch torchvision torchaudio --index-url https://download.pytorch.org/whl/cu118
pip install faster-whisper[gpu]

# 4. Используй GPU кодер (ffmpeg со встроенной поддержкой NVENC)
# 5. Перезапусти - должно быть в 50-100x быстрее
```

---

## 📚 ДОКУМЕНТАЦИЯ

Каждое изменение должно быть задокументировано:
1. Комментарии в коде
2. Обновленный CLAUDE.md (параметры и опции)
3. Бенчмарк результаты в README

