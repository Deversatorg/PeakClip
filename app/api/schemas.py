"""Формы запросов API.

Проверяет их pydantic до того, как обработчик увидит данные: границы значений
здесь — часть контракта, а не украшение.
"""
import re
import uuid
from typing import Literal

from pydantic import BaseModel, Field

# Профили субтитров — ключи subtitles.STYLES. Список один на все запросы: он
# стоял копией в двух формах, и новый профиль легко было добавить в одну.
# Совпадение со STYLES проверяет tests/test_subtitles.py.
SubtitleStyleId = Literal["tiktok_classic", "minimal_pop", "neon_drop",
                          "marker_box", "hype_bounce", "editorial_serif",
                          "podcast_clean", "beast_mode", "impact_caps", "tiktok_box"]


class JobRequest(BaseModel):
    """User-tunable run parameters, mirroring the CLI flags."""
    url: str
    top: int = Field(5, ge=1, le=20, description="How many clips to produce")
    candidate_count: int = Field(20, ge=5, le=200, description="Candidates to rerank")
    reranker: Literal["off", "heuristic", "ollama", "local_ml", "local_ml_only"] = "off"
    # Чьим порядком «Умный отбор» (local_ml, local_ml_only) переставляет пул:
    # active — действующая модель реестра, staged_v3 — замороженная graded v3,
    # которая не прошла допуск. Вторая — для проверки на живых записях в
    # режиме разработчика: сервер пускает к ней тех же, кому DEV снимает
    # лимиты (jobs/quota.dev_options), и её не нужно делать действующей.
    model_track: Literal["active", "staged_v3"] = "active"
    comparison_mode: bool = False
    max_duration: int = Field(45, ge=5, le=180, description="Max clip length, seconds")
    ignore_start: int = Field(300, ge=0, le=7200, description="Skip N seconds at the start")
    ignore_end: int = Field(0, ge=0, le=7200, description="Skip N seconds at the end")
    delay_compensation: int = Field(15, ge=0, le=60, description="Chat reaction delay")
    burn_subs: bool = False
    use_asr: bool = True
    refine: bool = True
    # static — ступень 1b (умная неподвижная рамка), smart — 2a (едущая),
    # speakers и asd — монтаж по говорящему (по движению губ и по модели).
    # Все доступны по API и в CLI; в веб-форме их карточек нет намеренно, там
    # дверь одна — auto. Список обязан совпадать с vertical.REQUEST_MODES
    # (тест test_vertical это проверяет).
    vertical: Literal["off", "blur", "crop", "static", "smart", "speakers", "asd", "layout", "auto", "manual"] = "off"
    resolution: Literal["1080p", "720p", "480p"] = "1080p"
    subtitle_style: SubtitleStyleId = "tiktok_classic"
    audio_filter: Literal["raw", "clean", "clean+denoise"] = "clean"
    asr_model: Literal["large-v3-turbo", "medium", "small", "base"] = "large-v3-turbo"
    # Язык речи определяется сам (по нескольким кускам речи, см.
    # speech._vote_language). Умолчание "ru" делало из английского видео
    # русские субтитры — перевод посреди клипа и потерю кусков речи. Явное
    # значение осталось только для отладки: в форме выбора языка нет.
    language: str | None = Field(None, description="ASR language override (default: auto-detect)")
    # Дорожка озвучки YouTube для готовых клипов (код языка из
    # /api/youtube/info). Пусто — оригинал. Моменты ищутся по оригиналу
    # всегда: дубляж ровнее по эмоциям, и смех в нём слышно хуже.
    audio_language: str | None = Field(
        None, max_length=20, pattern=r"^[A-Za-z]{2,3}(-[A-Za-z0-9]{1,8})*$",
        description="YouTube audio track language for clips (default: original)")
    platform: Literal["twitch", "youtube", "kick"] = Field("twitch", description="Source platform")
    # clip — готовый Twitch Clip по ссылке на него: один ролик, целиком.
    mode: Literal["highlights", "sequential", "clip", "stream"] = Field("highlights", description="Slicing mode")
    density: int = Field(10, description="Live clips per hour")
    source_stream_job_id: uuid.UUID | None = None
    seq_start: int = Field(0, ge=0, description="Start time in seconds for sequential mode")
    dynamic_duration: bool = Field(
        False, description="Sequential mode only: let a clip run past max_duration "
                            "to finish the sentence instead of cutting it off mid-phrase")
    signal_mode: Literal["auto", "early", "mature"] = "auto"
    # Подпись автора записи в описании клипа: «twitch: ninja», «youtube: MrBeast».
    # Выключено по умолчанию: старые клиенты API получают ровно прежний результат.
    source_credit: bool = False

    def launch_params(self):
        # Keep old VOD parameters and idempotency fingerprints stable.
        exclude = {"density"} if self.mode != "stream" else set()
        if self.source_stream_job_id is None:
            exclude.add("source_stream_job_id")
        return self.model_dump(mode="json", exclude=exclude)


class ClipAddRequest(BaseModel):
    """Дорезать клипы к готовому прогону (план управления клипами, этап 5).
    Момент — следующий по силе или выбранный в панели (candidate_id; тогда
    клип один)."""
    model_config = {"extra": "forbid"}
    count: int = Field(1, ge=1, le=20)
    candidate_id: str | None = Field(None, max_length=128)


class ClipReplaceRequest(BaseModel):
    """Заменить клип: момент — следующий по силе или выбранный."""
    model_config = {"extra": "forbid"}
    candidate_id: str | None = Field(None, max_length=128)


class RunPinRequest(BaseModel):
    """Закрепить нарезку наверху истории или открепить (план 2026-10-05)."""
    model_config = {"extra": "forbid"}
    pinned: bool


class ClipFavoriteRequest(BaseModel):
    """Отметить клип звездой или снять отметку (план 2026-10-05)."""
    model_config = {"extra": "forbid"}
    favorite: bool


class ClipDownloadRequest(BaseModel):
    """Имя файла для подписанной ссылки скачивания; отсутствие сохраняет старый API."""
    model_config = {"extra": "forbid"}
    filename: str | None = Field(None, max_length=180)


class ClipRatingRequest(BaseModel):
    """Оценка клипа в бете: 0–3 (0 — клип сломан), причины и заметка.

    Значения — те же, что проверяет база (models/clip_feedback.py): кривая
    цифра отсюда не пройдёт и мимо CHECK тоже не проскочит. strict — чтобы
    «2» строкой и true не становились оценкой молча.
    """
    model_config = {"extra": "forbid"}
    grade: int = Field(ge=0, le=3, strict=True)
    reasons: list[Literal["no_audio", "bad_video", "desync",
                          "wrong_moment", "cut_start", "cut_end", "bad_frame",
                          "subtitles", "title"]] = Field(default_factory=list, max_length=9)
    note: str = Field("", max_length=1000)


class CandidateFeedback(BaseModel):
    candidate_id: str
    verdict: Literal["approve", "reject", "skip"] = "skip"
    start_delta: float = Field(0, ge=-30, le=30)
    end_delta: float = Field(0, ge=-30, le=30)
    note: str = Field("", max_length=2000)


class FeedbackRequest(BaseModel):
    overall_choice: Literal["A", "B", "tie"]
    ratings: list[CandidateFeedback]


class TitleStyle(BaseModel):
    """Оформление заголовка: то, что правится ручками на карточке клипа.

    Границы стоят здесь, а не в интерфейсе: браузер можно обойти, а кривое
    значение доедет до ASS, и libass молча отрисует мусор. Значения — в
    единицах холста 1080x1920, тех же, что в subtitles.TITLE_LOOKS.
    """
    model_config = {"extra": "forbid"}
    colour: str = Field("#FFFF00", pattern=r"^#[0-9A-Fa-f]{6}$")
    size: float = Field(1.0, ge=0.6, le=1.8, description="множитель к кеглю профиля")
    outline: float = Field(8, ge=0, le=16, description="толщина обводки текста")
    shadow: float = Field(3, ge=0, le=16)
    plate: bool = False
    plate_colour: str = Field("#000000", pattern=r"^#[0-9A-Fa-f]{6}$")
    plate_alpha: float = Field(0.55, ge=0, le=1)
    plate_radius: float = Field(16, ge=0, le=48, description="скругление углов подложки")
    position: Literal["top", "center", "bottom"] = "center"
    duration: float = Field(2.5, ge=0.5, le=600)
    mode: Literal["intro", "static", "off"] = "intro"


class ColorGrade(BaseModel):
    """Неразрушающий цветокор конкретного клипа (FFmpeg `eq`)."""
    model_config = {"extra": "forbid"}
    brightness: float = Field(0.0, ge=-0.5, le=0.5)
    contrast: float = Field(1.0, ge=0.5, le=2.0)
    saturation: float = Field(1.0, ge=0.0, le=3.0)
    gamma: float = Field(1.0, ge=0.5, le=2.0)


class MusicPick(BaseModel):
    """Трек из вкладки «Музыка» и как его свести (jobs/rerender.py)."""
    # Номер трека Deezer: только цифры — адрес превью сервер берёт сам.
    track_id: str = Field(pattern=r"^\d{1,20}$")
    # От какого звука считана секунда start: превью Deezer или полный трек
    # (src/music_full.py, только при PEAKCLIP_MUSIC_FULL).
    source: Literal["preview", "full"] = "preview"
    start: float = Field(0.0, ge=0, le=600)          # с какой секунды этого звука
    # Сколько секунд трека звучит; пусто — до конца клипа или превью.
    length: float | None = Field(None, ge=0.5, le=600)
    offset: float = Field(0.0, ge=0, le=3600)        # с какой секунды клипа вступает
    volume: float = Field(0.6, ge=0, le=1.5)         # громкость музыки
    clip_volume: float = Field(1.0, ge=0, le=1.5)    # громкость звука клипа


class FootagePick(BaseModel):
    """Ролик или фото из вкладки «Вставка» и раскладка кадра (src/footage.py, jobs/rerender.py)."""
    model_config = {"extra": "forbid"}
    # p_<имя файла> — пресет, u_<…> — свой ролик. Путь сервер находит по каталогу сам.
    id: str = Field(pattern=r"^(p|u)_[a-z0-9_]{1,80}$")
    position: Literal["bottom", "top"] = "bottom"    # вставка под клипом или над ним
    share: float = Field(0.45, ge=0.3, le=0.6)       # доля высоты кадра под вставку
    focus: float = Field(0.5, ge=0, le=1)            # какая полоса клипа остаётся: 0 — верх, 1 — низ
    start: float = Field(0.0, ge=0, le=600)          # с какой секунды ролика начать
    volume: float = Field(0.0, ge=0, le=1)           # громкость звука вставки; 0 — без звука
    # Масштаб ролика в его полосе, по центру: 1 — заполнить полосу, больше —
    # крупнее с обрезкой краёв, меньше — ролик целиком на размытой копии себя.
    scale: float = Field(1.0, ge=0.5, le=2.0)


class SubtitlesPick(BaseModel):
    """Вкладка «Субтитры» окна клипа (план 2026-10-07): включены ли, каким
    стилем и где. Нет блока — субтитров в кадре нет: клип после нарезки
    чистый, пока их не включили."""
    model_config = {"extra": "forbid"}

    enabled: bool = False
    style: SubtitleStyleId = "tiktok_classic"
    position: Literal["auto", "bottom", "middle", "top"] = "auto"


class RerenderTitleRequest(BaseModel):
    clip_url: str
    vertical_url: str | None = None
    subtitle_url: str | None = None
    new_title: str = Field(max_length=200)
    subtitle_style: SubtitleStyleId = "tiktok_classic"
    # Пусто — значит «как в профиле»: старый клиент и старые ссылки продолжают
    # работать ровно как раньше.
    title_style: TitleStyle | None = None
    color_grade: ColorGrade | None = None
    # Пусто — звук клипа как есть. Трек вшивается только при PEAKCLIP_MUSIC_BURN.
    music: MusicPick | None = None
    # Пусто — кадр как есть. Вставка ложится только на вертикальную версию.
    footage: FootagePick | None = None
    # Субтитры после рендера (план 2026-10-07). У клипов, нарезанных раньше,
    # не действует: их субтитры вшиты при нарезке.
    subtitles: SubtitlesPick | None = None
    # Профиль заголовка — отдельно от стиля субтитров: заголовок от них не
    # зависит. Пусто — subtitle_style, как у старых клиентов.
    title_profile: SubtitleStyleId | None = None


class FootageLinkRequest(BaseModel):
    url: str = Field(max_length=500)


class RerenderTitleBatchRequest(BaseModel):
    # One RQ job encodes every item in sequence. Keep even a misconfigured
    # plan from accepting an arbitrarily large GPU task.
    items: list[RerenderTitleRequest] = Field(max_length=20)


class RestoreTitleRequest(BaseModel):
    # Вертикаль в запросе нужна только ради ссылки в ответе: какие файлы
    # возвращать, сервер берёт из собственной точки возврата, а не из запроса.
    clip_url: str
    vertical_url: str | None = None


class ManualCropRect(BaseModel):
    x: float = Field(0.0, ge=0.0, le=1.0)
    y: float = Field(0.0, ge=0.0, le=1.0)
    width: float = Field(..., ge=0.05, le=1.0)
    height: float = Field(..., ge=0.05, le=1.0)


class RerenderFramingRequest(BaseModel):
    clip_url: str
    vertical_url: str | None = None
    subtitle_url: str | None = None
    version_id: str | None = None
    mode: Literal["auto", "smart", "asd", "blur", "layout", "manual", "crop", "static", "speakers"]
    manual_crop: ManualCropRect | None = None
    color_grade: ColorGrade | None = None


# Те же формы ссылок, что понимает extract_vod_id (watch, youtu.be, shorts, live).
YOUTUBE_URL_RE = re.compile(r"(youtube\.com/(watch\?|embed/|shorts/|live/)|youtu\.be/)")


class TrainingJobRequest(BaseModel):
    urls: list[str]
    preview_count: int = Field(10, ge=8, le=15)
    candidate_count: int = Field(20, ge=10, le=60)
    max_duration: int = Field(40, ge=20, le=60)
    ignore_start: int = Field(300, ge=0, le=7200)
    ignore_end: int = Field(0, ge=0, le=7200)
    refine: bool = True
    signal_mode: Literal["auto", "early", "mature"] = "auto"
    selection_mode: Literal["active12", "informative", "baseline"] = "informative"
    platform: Literal["twitch", "youtube"] = "twitch"


class TrainingLabelsRequest(BaseModel):
    ratings: list[CandidateFeedback]


class ModelComparisonRequest(BaseModel):
    url: str
    output_count: int = Field(10, ge=1, le=10)
    candidate_count: int = Field(40, ge=10, le=60)
    max_duration: int = Field(40, ge=20, le=60)
    ignore_start: int = Field(300, ge=0, le=7200)
    ignore_end: int = Field(0, ge=0, le=7200)
    refine: bool = True
    signal_mode: Literal["auto", "early", "mature"] = "early"
    review_all: bool = True
    streamer_id: str = Field("buster", min_length=1, max_length=100)
    label_source: Literal["training", "validation", "test"] = "validation"


class GradedCandidateRating(BaseModel):
    candidate_id: str
    relevance: int | None = Field(None, ge=0, le=3)
    review_status: Literal["graded", "invalid"] = "graded"
    moment_types: list[str] = Field(default_factory=list)
    issue_tags: list[str] = Field(default_factory=list)
    known_viral: bool = False
    external_url: str = Field("", max_length=2000)
    start_delta: float = Field(0, ge=-30, le=30)
    end_delta: float = Field(0, ge=-30, le=30)
    note: str = Field("", max_length=2000)


class GradedTrainingRating(GradedCandidateRating):
    relevance: int | None = Field(None, ge=0, le=3, strict=True)
    model_config = {"extra": "forbid"}


class TrainingAnnotationsRequest(BaseModel):
    ratings: list[GradedTrainingRating]


class VersionRatingRequest(BaseModel):
    model_config = {"extra": "forbid"}
    relevance: int | None = Field(None, ge=0, le=3, strict=True)
    review_status: Literal["graded", "invalid", "cleared"] = "graded"
    issue_tags: list[str] = Field(default_factory=list, max_length=20)
    note: str = Field("", max_length=2000)


class ReviewDraftRequest(BaseModel):
    ratings: list[GradedCandidateRating]


class ReviewSubmitRequest(BaseModel):
    overall_choice: Literal["A", "B", "tie"]
    ratings: list[GradedCandidateRating]


class V3ValidationFeedbackRequest(BaseModel):
    overall_choice: Literal["A", "B", "tie"]


class ManualMomentRequest(BaseModel):
    event_seconds: float = Field(ge=0)
    start_seconds: float | None = Field(None, ge=0)
    end_seconds: float | None = Field(None, ge=0)
    relevance: int = Field(2, ge=2, le=3)
    moment_types: list[str] = Field(default_factory=list)
    known_viral: bool = False
    external_url: str = Field("", max_length=2000)
    note: str = Field("", max_length=2000)
