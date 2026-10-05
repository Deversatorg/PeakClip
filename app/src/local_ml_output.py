"""Explicit chat/active-ML lists, using the existing full-quality renderer."""
import progress
import speech
from candidate_media import CandidateMediaCache
from ml_features import platform_of
from ml_inference import LocalCandidateRanker


SUPPORTED_FEATURE_SETS = {'chat', 'media', 'replay', 'replay_text'}
NEEDS_MEDIA = {'media', 'replay', 'replay_text'}
PLATFORM_NAMES = {'twitch': 'Twitch', 'youtube': 'YouTube'}


def ready_model(platform='twitch'):
    """Активная модель, годная для этой платформы.

    Чатовые и replay-признаки не взаимозаменяемы: chat/media-модель училась на
    активности чата, которой у YouTube не существует, а replay-модель — на карте
    перемоток, которой нет у Twitch. Раньше платформу проверял пайплайн строкой
    «только Twitch»; теперь решает сам набор признаков модели, и YouTube-модель
    включится здесь же, как только будет обучена и зарегистрирована.
    """
    model = LocalCandidateRanker(signal_mode='early', model_track='active')
    status = model.status('early')
    if not status.get('available'):
        raise ValueError(status.get('reason') or 'Активная МЛ недоступна')
    feature_set = status.get('feature_set')
    if feature_set not in SUPPORTED_FEATURE_SETS:
        raise ValueError('Этот режим поддерживает активную chat/media/replay-модель '
                         'без Twitch Clips')
    trained_for = platform_of(feature_set)
    if trained_for != platform:
        raise ValueError(
            f'Активная модель обучена на признаках {PLATFORM_NAMES.get(trained_for, trained_for)} '
            f'({feature_set}) и для {PLATFORM_NAMES.get(platform, platform)} не подходит'
        )
    if feature_set in NEEDS_MEDIA and not speech.is_available():
        raise ValueError('Для признаков МЛ нужен faster-whisper; включите WITH_ASR')
    return model, status


def rank_pool(url, vod_id, candidates, model, status):
    pool = [dict(item, signal_mode='early') for item in candidates]
    if status['feature_set'] in NEEDS_MEDIA:
        # Same feature recipe as the existing comparison path; render settings
        # (small ASR, denoise, captions, resolution) are intentionally separate.
        media = CandidateMediaCache(url, vod_id, model_size='base', language=None)
        enriched = []
        with media.lease():
            for index, candidate in enumerate(pool, 1):
                progress.check_cancelled()
                print(f'ML features {index}/{len(pool)}: {candidate["time"]}')
                item = media.enrich(candidate, max_duration=40)
                if item.get('media_status') not in {'ok', 'no_speech'}:
                    raise ValueError(f'Не удалось подготовить признаки МЛ для {candidate["time"]}: '
                                     f'{item.get("media_status", "unknown")}')
                enriched.append(item)
        pool = enriched
    ranked = model.rerank(pool)
    if {item['candidate_id'] for item in ranked} != {item['candidate_id'] for item in pool} or len(ranked) != len(pool):
        raise ValueError('МЛ вернула другой набор кандидатов')
    return pool, ranked
