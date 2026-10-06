import { Link } from 'react-router-dom';
import { StarIcon } from './HistoryIcons';

/* Пустая история — три разных ответа (historyView.emptyKind):

   fresh     — клипов ещё не было: зовём нарезать первую запись;
   emptied   — историю очистили или удалили всё: подтверждаем, что удалённое
               удалено вместе с файлами, и место освободилось — иначе пустой
               экран после очистки читался бы как «что-то сломалось»;
   favorites — включён фильтр «Избранное», а звёзд нет: объясняем звезду.

   Картинка — та же линия записи, что у каждого клипа в истории, только
   отрезки на ней пунктирные: «здесь будут моменты». Для избранного — звезда. */

function TimelineArt() {
  return (
    <svg className="prof__emptyart" width="176" height="40" viewBox="0 0 176 40" aria-hidden="true">
      <rect x="0" y="22" width="176" height="8" className="prof__emptyart-track" />
      <rect x="22" y="12" width="20" height="28" className="prof__emptyart-slot" />
      <rect x="78" y="12" width="34" height="28" className="prof__emptyart-slot" />
      <rect x="140" y="12" width="14" height="28" className="prof__emptyart-slot" />
      <rect x="0" y="22" width="4" height="8" className="prof__emptyart-head" />
    </svg>
  );
}

export default function HistoryEmpty({ kind, t, onShowAll }) {
  if (kind === 'favorites') {
    return (
      <div className="prof__empty prof__empty--anim gcard sketchy">
        <span className="prof__emptystar" aria-hidden="true"><StarIcon size={30} /></span>
        <h3>{t('prof_fav_empty_title', 'В избранном пока пусто')}</h3>
        <p>
          {t('prof_fav_empty_text',
            'Отмечайте лучшие клипы звездой — здесь останутся только они. Отметки хранятся в аккаунте и видны на любом устройстве.')}
        </p>
        <button type="button" className="btn btn--sm btn--ghost" onClick={onShowAll}>
          {t('prof_fav_empty_cta', 'Показать всю историю')}
        </button>
      </div>
    );
  }
  if (kind === 'emptied') {
    return (
      <div className="prof__empty prof__empty--anim gcard sketchy">
        <TimelineArt />
        <h3>{t('prof_hist_cleared_title', 'История пуста')}</h3>
        <p>
          {t('prof_hist_cleared_text',
            'Удалённые нарезки стёрты вместе с видео, субтитрами и версиями — место освободилось. Новые прогоны появятся здесь сами.')}
        </p>
        <Link className="btn" to="/#run">{t('prof_hist_cleared_cta', 'Нарезать запись')}</Link>
      </div>
    );
  }
  return (
    <div className="prof__empty gcard sketchy">
      <TimelineArt />
      <h3>{t('prof_hist_empty_title', 'Здесь появятся ваши клипы')}</h3>
      <p>
        {t('prof_hist_empty_text',
          'Каждый прогон остаётся в истории: откуда взят момент, каким методом выбран и что получилось на выходе.')}
      </p>
      <Link className="btn" to="/#run">{t('prof_hist_empty_cta', 'Нарезать первую запись')}</Link>
    </div>
  );
}
