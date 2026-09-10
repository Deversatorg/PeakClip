"""Explicit chat/active-ML lists, using the existing full-quality renderer."""
import progress
import speech
from candidate_media import CandidateMediaCache
from ml_inference import LocalCandidateRanker


def ready_model():
    model = LocalCandidateRanker(signal_mode='early', model_track='active')
    status = model.status('early')
    if not status.get('available'):
        raise ValueError(status.get('reason') or 'Активная МЛ недоступна')
    if status.get('feature_set') not in {'chat', 'media'}:
        raise ValueError('Этот режим поддерживает активную chat/media-модель без Twitch Clips')
    if status['feature_set'] == 'media' and not speech.is_available():
        raise ValueError('Для признаков МЛ нужен faster-whisper; включите WITH_ASR')
    return model, status


def rank_pool(url, vod_id, candidates, model, status):
    pool = [dict(item, signal_mode='early') for item in candidates]
    if status['feature_set'] == 'media':
        # Same feature recipe as the existing comparison path; render settings
        # (small ASR, denoise, captions, resolution) are intentionally separate.
        media = CandidateMediaCache(url, vod_id, model_size='base', language=None)
        enriched = []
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
