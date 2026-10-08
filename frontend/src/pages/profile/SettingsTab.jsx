import { useState } from 'react';
import SecretPrompt from '../../components/auth/SecretPrompt';
import DevModeToggle from '../../components/DevModeToggle';
import { gigabytes } from './format';

/* Настройки: аккаунт, интерфейс, хранилище.

   Хранилище здесь не для полноты раздела. На машине разработки результаты
   занимают 3.6 ГБ, кэш чата и распознавания — ещё 917 МБ, и «что из этого можно
   удалить» — настоящий вопрос этого продукта, а не абстрактная вкладка
   настроек.

   Кнопки очистки сейчас только объясняют, что будет удалено: эндпоинтов для
   этого нет, и тихо ничего не делать было бы хуже, чем сказать прямо.

   Смена пароля и удаление аккаунта — уже настоящие: за ними стоят
   POST /api/auth/password/change и /account/delete. Оба спрашивают пароль
   ещё раз: открытая вкладка на чужом компьютере — обычное дело, а удаление
   необратимо. */

export default function SettingsTab({ account, storage, onSignOut, t, lang = 'ru',
                                      pending, error, onChangePassword,
                                      onDeleteAccount, onClearError }) {
  const [notice, setNotice] = useState('');
  // Какая форма подтверждения открыта: 'password', 'delete' или ничего.
  const [prompt, setPrompt] = useState(null);

  function openPrompt(kind) {
    setNotice('');
    onClearError();
    setPrompt(kind);
  }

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

  async function downloadAccountData() {
    try {
      const response = await fetch('/api/account/export');
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const data = await response.json();
      const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' });
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = `peakclip-data-${new Date().toISOString().slice(0, 10)}.json`;
      document.body.append(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
      setNotice(t('set_export_done', 'Выгрузка подготовлена. Проверьте загрузки браузера.'));
    } catch {
      setNotice(t('set_export_failed', 'Не удалось получить данные. Попробуйте ещё раз.'));
    }
  }

  return (
    <div className="setgroups">
      <section className="setgroup gcard sketchy">
        <h3 className="setgroup__title">{t('set_account', 'Аккаунт')}</h3>
        <div className="setgroup__row">
          <span className="setgroup__label">{t('auth_email', 'Почта')}</span>
          <span className="setgroup__value">{account.email}</span>
        </div>
        {/* У аккаунта из входа через Google пароля нет: менять нечего, и
            кнопка «Сменить» вела бы в «текущий пароль не подошёл». */}
        {account.hasPassword === false ? (
          <div className="setgroup__row">
            <span className="setgroup__label">{t('set_signin', 'Вход')}</span>
            <span className="setgroup__value">{t('set_signin_google', 'Через Google')}</span>
          </div>
        ) : (
          <div className="setgroup__row">
            <span className="setgroup__label">{t('auth_password', 'Пароль')}</span>
            <button type="button" className="prof__chip" onClick={() => openPrompt('password')}>
              {t('set_password_change', 'Сменить')}
            </button>
          </div>
        )}
        {prompt === 'password' ? (
          <SecretPrompt
            title={t('set_password_title', 'Введите текущий пароль и новый')}
            submitLabel={t('set_password_save', 'Сохранить')}
            withNewPassword
            pending={pending}
            error={error}
            t={t}
            onCancel={() => { setPrompt(null); onClearError(); }}
            onSubmit={(current, next) => {
              onChangePassword(current, next).then((outcome) => {
                if (!outcome.ok) return;
                setPrompt(null);
                setNotice(t('set_password_done',
                  'Пароль изменён. На других устройствах придётся войти заново.'));
              });
            }}
          />
        ) : null}
        <div className="setgroup__row">
          <span className="setgroup__label">{t('set_session', 'Этот сеанс')}</span>
          <button type="button" className="prof__chip prof__chip--danger" onClick={onSignOut}>
            {t('acct_signout', 'Выйти')}
          </button>
        </div>
        <div className="setgroup__row">
          <span className="setgroup__label">{t('set_export_label', 'Ваши данные')}</span>
          <button type="button" className="prof__chip" onClick={downloadAccountData}>
            {t('set_export', 'Скачать JSON')}
          </button>
        </div>
      </section>

      <section className="setgroup gcard sketchy">
        <h3 className="setgroup__title">{t('set_ui', 'Интерфейс')}</h3>
        <div className="setgroup__row">
          <span className="setgroup__label">{t('set_lang', 'Язык')}</span>
          <span className="setgroup__pair">
            <button type="button" className={'prof__chip' + (lang === 'pl' ? ' is-on' : '')} onClick={() => setLanguage('pl')}>
              Polski
            </button>
            <button type="button" className={'prof__chip' + (lang === 'en' ? ' is-on' : '')} onClick={() => setLanguage('en')}>
              English
            </button>
            <button type="button" className={'prof__chip' + (lang === 'ru' ? ' is-on' : '')} onClick={() => setLanguage('ru')}>
              Русский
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
        <h3 className="setgroup__title">{t('set_danger', 'Удаление аккаунта')}</h3>
        <p className="setgroup__lede">
          {t('set_delete_lede',
            'Вход прекратится сразу. Удаление клипов начнётся сразу и повторится при сбое хранилища; восстановить аккаунт будет нельзя.')}
        </p>
        {storage.outputLimitBytes > 0 && (
          <p className="setgroup__lede">
            {t('set_output_limit', 'Лимит готовых файлов пилота: {used} из {limit} ГБ.')
              .replace('{used}', gigabytes(storage.outputChargedBytes ?? storage.outputBytes))
              .replace('{limit}', gigabytes(storage.outputLimitBytes))}
            {(storage.outputChargedBytes ?? 0) > storage.outputBytes && ' '
              + t('set_output_pending', 'Удалённые файлы учитываются до завершения очистки.')}
          </p>
        )}
        <div className="setgroup__acts">
          <button type="button" className="prof__chip prof__chip--danger"
                  onClick={() => openPrompt('delete')}>
            {t('set_delete', 'Удалить аккаунт')}
          </button>
        </div>
        {prompt === 'delete' ? (
          <SecretPrompt
            title={account.hasPassword === false
              ? t('set_delete_title_email', 'Введите адрес почты аккаунта: он будет удалён')
              : t('set_delete_title', 'Подтвердите паролем: аккаунт будет удалён')}
            submitLabel={t('set_delete_confirm', 'Удалить навсегда')}
            confirmByEmail={account.hasPassword === false}
            danger
            pending={pending}
            error={error}
            t={t}
            onCancel={() => { setPrompt(null); onClearError(); }}
            onSubmit={(current) => { onDeleteAccount(current); }}
          />
        ) : null}
      </section>
      <section className="setgroup gcard sketchy">
        <h3 className="setgroup__title">{t('set_storage', 'Хранилище')}</h3>
        <p className="setgroup__lede">
          {t('set_storage_lede',
            'Клипы хранятся в сервисе PeakClip до окончания срока по тарифу. Для вашего аккаунта: {days} суток; кэш в этом объёме не учитывается.')
            .replace('{days}', String(storage.retentionDays || 7))}
        </p>

        {(() => {
          const gbUnit = lang === 'ru' ? 'ГБ' : 'GB';
          return (
            <>
              <div className="storagebar" role="img"
                   aria-label={`${t('set_storage_used', 'Занято')} ${gigabytes(used, lang)} ${gbUnit}: `
                     + `${t('set_storage_output', 'готовые клипы')} ${gigabytes(storage.outputBytes, lang)}, `
                     + `${t('set_storage_cache', 'кэш чата и речи')} ${gigabytes(storage.cacheBytes, lang)}`}>
                <span className="storagebar__part storagebar__part--out"
                      style={{ width: `${outputShare}%` }} />
                <span className="storagebar__part storagebar__part--cache"
                      style={{ width: `${cacheShare}%` }} />
              </div>

              <ul className="storage__legend">
                <li><i className="storage__dot storage__dot--out" />
                  {t('set_storage_output', 'готовые клипы')}: {gigabytes(storage.outputBytes, lang)} {gbUnit}</li>
                <li><i className="storage__dot storage__dot--cache" />
                  {t('set_storage_cache', 'кэш чата и речи')}: {gigabytes(storage.cacheBytes, lang)} {gbUnit}</li>
                <li><i className="storage__dot storage__dot--free" />
                  {t('set_storage_free', 'свободно на диске')}: {gigabytes(storage.freeBytes, lang)} {gbUnit}</li>
              </ul>
            </>
          );
        })()}

        <div className="setgroup__acts">
          <button
            type="button"
            className="prof__chip"
            onClick={() => setNotice(t('set_clear_cache_note',
              'Ручная очистка кэша пока недоступна. Объём готовых клипов показан выше; кэш в эту цифру не входит.'))}
          >
            {t('set_clear_cache', 'Очистить кэш')}
          </button>
          <button
            type="button"
            className="prof__chip prof__chip--danger"
            onClick={() => setNotice(t('set_clear_output_note',
              'Удаление результатов этой кнопкой пока недоступно. Клипы удаляются вместе с аккаунтом.'))}
          >
            {t('set_clear_output', 'Удалить старые результаты')}
          </button>
        </div>
      </section>

      {notice ? <p className="prof__note" role="status">{notice}</p> : null}
    </div>
  );
}
