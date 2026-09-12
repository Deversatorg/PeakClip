import { useState } from 'react';
import DevModeToggle from '../../components/DevModeToggle';
import { gigabytes } from './format';

/* Настройки: аккаунт, интерфейс, хранилище.

   Хранилище здесь не для полноты раздела. На машине разработки результаты
   занимают 3.6 ГБ, кэш чата и распознавания — ещё 917 МБ, и «что из этого можно
   удалить» — настоящий вопрос этого продукта, а не абстрактная вкладка
   настроек.

   Кнопки очистки сейчас только объясняют, что будет удалено: эндпоинтов для
   этого нет, и тихо ничего не делать было бы хуже, чем сказать прямо. */

export default function SettingsTab({ account, storage, onSignOut, t }) {
  const [notice, setNotice] = useState('');

  /* Полоса показывает, как делится ЗАНЯТОЕ, а не долю диска.

     Сначала она считалась от всего объёма диска, и обе части выходили по
     несколько пикселей на весь брусок: формально честно, а ответа не даёт.
     Вкладка отвечает на вопрос «что удалить», и делить надо то, что удаляют:
     клипы против кэша. Свободное место остаётся числом в легенде — как
     контекст, а не как две трети пустой полосы. */
  const used = storage.outputBytes + storage.cacheBytes;
  const outputShare = used ? (storage.outputBytes / used) * 100 : 0;
  const cacheShare = used ? (storage.cacheBytes / used) * 100 : 0;

  function setLanguage(lang) {
    if (typeof window !== 'undefined' && window.setLanguage) window.setLanguage(lang);
  }

  return (
    <div className="setgroups">
      <section className="setgroup gcard sketchy">
        <h3 className="setgroup__title">{t('set_account', 'Аккаунт')}</h3>
        <div className="setgroup__row">
          <span className="setgroup__label">{t('auth_email', 'Почта')}</span>
          <span className="setgroup__value">{account.email}</span>
        </div>
        <div className="setgroup__row">
          <span className="setgroup__label">{t('auth_password', 'Пароль')}</span>
          <button
            type="button"
            className="prof__chip"
            onClick={() => setNotice(t('set_password_note',
              'Смена пароля появится вместе с сервером аккаунтов: сейчас пароль нигде не хранится.'))}
          >
            {t('set_password_change', 'Сменить')}
          </button>
        </div>
        <div className="setgroup__row">
          <span className="setgroup__label">{t('set_session', 'Этот сеанс')}</span>
          <button type="button" className="prof__chip prof__chip--danger" onClick={onSignOut}>
            {t('acct_signout', 'Выйти')}
          </button>
        </div>
      </section>

      <section className="setgroup gcard sketchy">
        <h3 className="setgroup__title">{t('set_ui', 'Интерфейс')}</h3>
        <div className="setgroup__row">
          <span className="setgroup__label">{t('set_lang', 'Язык')}</span>
          <span className="setgroup__pair">
            <button type="button" className="prof__chip" onClick={() => setLanguage('ru')}>
              Русский
            </button>
            <button type="button" className="prof__chip" onClick={() => setLanguage('en')}>
              English
            </button>
          </span>
        </div>
        <div className="setgroup__row">
          <span className="setgroup__label">
            {t('set_dev', 'Режим разработчика')}
            <small>
              {t('set_dev_hint',
                'Открывает служебные настройки метода отбора в форме запуска')}
            </small>
          </span>
          <DevModeToggle />
        </div>
      </section>

      <section className="setgroup gcard sketchy">
        <h3 className="setgroup__title">{t('set_storage', 'Хранилище')}</h3>
        <p className="setgroup__lede">
          {t('set_storage_lede',
            'Клипы и кэш лежат на этой машине. Кэш чата и распознавания — причина, по которой повторный прогон занимает секунды вместо минут.')}
        </p>

        <div className="storagebar" role="img"
             aria-label={`${t('set_storage_used', 'Занято')} ${gigabytes(used)} ГБ: `
               + `${t('set_storage_output', 'готовые клипы')} ${gigabytes(storage.outputBytes)}, `
               + `${t('set_storage_cache', 'кэш чата и речи')} ${gigabytes(storage.cacheBytes)}`}>
          <span className="storagebar__part storagebar__part--out"
                style={{ width: `${outputShare}%` }} />
          <span className="storagebar__part storagebar__part--cache"
                style={{ width: `${cacheShare}%` }} />
        </div>

        <ul className="storage__legend">
          <li><i className="storage__dot storage__dot--out" />
            {t('set_storage_output', 'готовые клипы')}: {gigabytes(storage.outputBytes)} ГБ</li>
          <li><i className="storage__dot storage__dot--cache" />
            {t('set_storage_cache', 'кэш чата и речи')}: {gigabytes(storage.cacheBytes)} ГБ</li>
          <li><i className="storage__dot storage__dot--free" />
            {t('set_storage_free', 'свободно на диске')}: {gigabytes(storage.freeBytes)} ГБ</li>
        </ul>

        <div className="setgroup__acts">
          <button
            type="button"
            className="prof__chip"
            onClick={() => setNotice(t('set_clear_cache_note',
              'Очистка кэша освободит место, но следующий прогон по той же записи снова будет скачивать чат и распознавать речь. Кнопка заработает вместе с сервером.'))}
          >
            {t('set_clear_cache', 'Очистить кэш')}
          </button>
          <button
            type="button"
            className="prof__chip prof__chip--danger"
            onClick={() => setNotice(t('set_clear_output_note',
              'Удаление старых результатов не тронет кэш: история останется, а файлы клипов исчезнут. Кнопка заработает вместе с сервером.'))}
          >
            {t('set_clear_output', 'Удалить старые результаты')}
          </button>
        </div>
      </section>

      {notice ? <p className="prof__note" role="status">{notice}</p> : null}
    </div>
  );
}
