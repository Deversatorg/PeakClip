"""Explicit chat/active-ML lists, using the existing full-quality renderer."""
import progress
import speech
from candidate_media import CandidateMediaCache
from ml_features import platform_of
from ml_inference import LocalCandidateRanker


SUPPORTED_FEATURE_SETS = {'chat', 'media', 'replay', 'replay_text'}
NEEDS_MEDIA = {'media', 'replay', 'replay_text'}
PLATFORM_NAMES = {'twitch': 'Twitch', 'youtube': 'YouTube', 'kick': 'Kick'}
# Как назвать модель в отказе: «активная» про staged_v3 была бы неправдой.
TRACK_NAMES = {'active': 'Активная модель', 'staged_v3': 'Модель graded v3'}


def ready_model(platform='twitch', model_track='active'):
    """Модель умного отбора, годная для этой платформы.

    model_track — какую из моделей реестра брать: active (действующую) или
    staged_v3 (замороженную graded v3, только для проверки в режиме
    разработчика). Проверки у обеих одни и те же.

    Чатовые и replay-признаки не взаимозаменяемы: chat/media-модель училась на
    активности чата, которой у YouTube не существует, а replay-модель — на карте
    перемоток, которой нет у Twitch. Раньше платформу проверял пайплайн строкой
    «только Twitch»; теперь решает сам набор признаков модели, и YouTube-модель
    включится здесь же, как только будет обучена и зарегистрирована.
    """
    name = TRACK_NAMES.get(model_track, model_track)
    model = LocalCandidateRanker(signal_mode='early', model_track=model_track)
    status = model.status('early')
    if not status.get('available'):
        raise ValueError(status.get('reason') or f'{name} недоступна')
    feature_set = status.get('feature_set')
    if feature_set not in SUPPORTED_FEATURE_SETS:
        raise ValueError('Этот режим поддерживает chat/media/replay-модель '
                         'без Twitch Clips')
    trained_for = platform_of(feature_set)
    if trained_for != platform and not (platform == 'kick' and trained_for == 'twitch'
                                         and feature_set in {'chat', 'media'}):
        raise ValueError(
            f'{name} обучена на признаках {PLATFORM_NAMES.get(trained_for, trained_for)} '
            f'({feature_set}) и для {PLATFORM_NAMES.get(platform, platform)} не подходит'
        )
    if feature_set in NEEDS_MEDIA and not speech.is_available():
        raise ValueError('Для признаков МЛ нужен faster-whisper; включите WITH_ASR')
    if platform == 'kick':
        status = {**status, 'trained_for': 'twitch', 'applied_to': 'kick'}
    return model, status


def rank_pool(url, vod_id, candidates, model, status, output_count=1):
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
                if item.get('media_status') in {'audio_error', 'asr_error'}:
                    # Retry transient source/FFmpeg/ASR runtime failures once
                    # while the batch lease is held. Persistent errors are
                    # skipped below rather than presented as genuine silence.
                    print(f'ML media retry for {candidate["candidate_id"]}')
                    progress.check_cancelled()
                    item = media.enrich(candidate, max_duration=40)
                if item.get('media_status') not in {'ok', 'no_speech'}:
                    print(f'ML candidate skipped {candidate["candidate_id"]}: '
                          f'{item.get("media_status", "unknown")} '
                          f'({item.get("media_error_type", "unknown")})')
                    continue
                enriched.append(item)
        if len(enriched) < output_count:
            raise ValueError(f'Недостаточно кандидатов с проверенными признаками МЛ: '
                             f'{len(enriched)} из {output_count} требуемых')
        pool = enriched
    ranked = model.rerank(pool)
    if {item['candidate_id'] for item in ranked} != {item['candidate_id'] for item in pool} or len(ranked) != len(pool):
        raise ValueError('МЛ вернула другой набор кандидатов')
    return pool, ranked
