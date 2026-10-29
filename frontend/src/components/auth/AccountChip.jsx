import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { useI18n } from '../../useI18n';
import { useAccount } from '../../useAccount';
import { errorText } from './messages';
import { useAuthEnabled } from '../../useLab';
import { initialOf } from '../../pages/profile/format';
import { humanMinutes, resetLabel } from '../../quota';
import { devHeaders } from '../../quotaForm';
import { usePopover } from '../header/usePopover';
import { useRunActive } from '../../useRunActive';
import './account-chip.css';

/* Аккаунт в шапке: гостю — «Войти», вошедшему — инициал с меню.

   Имени в самой шапке больше нет. Оно не помещалось («Oleksandr Harkav…»),
   отнимало ширину у навигации и не отвечало ни на один вопрос, который
   человек задаёт шапке: кто вошёл — видно по инициалу, а полностью имя и
   адрес — первой строкой меню.

   Вместо имени вокруг инициала — кольцо остатка минут. Peakclip меряет
   работу минутами записи, и раньше остаток было видно только под кнопкой
   запуска в самом низу длинной формы. Теперь он на каждой странице: кольцо
   тает по мере расхода, желтеет, когда остаётся меньше пятой части, и
   краснеет, когда минут не осталось. Точные цифры и дата обновления — в меню.

   Неподтверждённый адрес отмечен лазурной точкой на инициале — тем же
   цветом, что и плашка «подтвердите почту» под шапкой. */

async function loadQuota() {
  try {
    const response = await fetch('/api/account/quota', { headers: devHeaders() });
    return response.ok ? await response.json() : null;
  } catch {
    return null;
  }
}

// Остаток → доля кольца и его уровень. Без ответа сервера кольца нет вовсе:
// пустое кольцо читалось бы как «минуты кончились».
function quotaState(quota) {
  if (!quota) return null;
  if (quota.unlimited) return { share: 1, level: 'free' };
  const monthly = Number(quota.plan && quota.plan.monthlyMinutes) || 0;
  const remaining = Number(quota.remainingMinutes) || 0;
  if (!monthly) return null;
  const share = Math.max(0, Math.min(1, remaining / monthly));
  let level = 'ok';
  if (remaining <= 0) level = 'empty';
  else if (share < 0.2) level = 'low';
  return { share, level };
}

export default function AccountChip({ onOpenAuth }) {
  const { t, lang } = useI18n();
  const { account, ready, signOut, pending: signingOut, error: signOutError } = useAccount();
  const authEnabled = useAuthEnabled();
  const { open, close, boxRef, buttonProps, menuProps } = usePopover();
  const [quota, setQuota] = useState(null);

  const refresh = useCallback(() => {
    loadQuota().then(setQuota);
  }, []);

  // Остаток читается при входе, при каждом открытии меню (там цифры) и при
  // смене режима разработчика — он снимает лимиты.
  const signedIn = Boolean(account);
  useEffect(() => {
    if (!signedIn) return undefined;
    refresh();
    window.addEventListener('peakclip:devmode', refresh);
    return () => window.removeEventListener('peakclip:devmode', refresh);
  }, [signedIn, refresh]);
  useEffect(() => { if (open && signedIn) refresh(); }, [open, signedIn, refresh]);
  // Идёт ли нарезка (план 2026-10-07) — тот же источник, что у навигации.
  const run = useRunActive(!!authEnabled && signedIn);

  /* Аккаунтов нет вовсе — значит, и кнопки входа быть не должно: она вела бы в
     отказ. Так бывает при локальном запуске без базы, и это рабочее состояние,
     а не поломка (см. useLab.js и app/api/deps.py). */
  if (!authEnabled) return null;

  /* Пока сервер не ответил, кто мы, в шапке пусто. Иначе у вошедшего
     человека на каждой загрузке страницы мелькает кнопка «Войти» — она
     появляется раньше ответа и тут же сменяется его инициалом. */
  if (!ready) return null;

  if (!account) {
    return (
      <button type="button" className="rail__cell acct__enter" onClick={() => onOpenAuth('login')}>
        {t('acct_enter', 'Войти')}
      </button>
    );
  }

  const ring = quotaState(quota);
  const unverified = account.emailVerified === false;
  const quotaText = quota && !quota.unlimited
    ? t('acct_quota', '{left} из {total}')
      .replace('{left}', humanMinutes(quota.remainingMinutes, t))
      .replace('{total}', humanMinutes(quota.plan && quota.plan.monthlyMinutes, t))
    : null;

  return (
    <div className="acct" ref={boxRef}>
      <button
        type="button"
        className={'rail__cell acct__btn' + (open ? ' is-on' : '')}
        aria-label={`${t('acct_menu', 'Аккаунт')}: ${account.name}`
          + (quotaText ? `, ${t('acct_quota_title', 'осталось в этом месяце')} ${quotaText}` : '')
          + (unverified ? `, ${t('acct_unverified', 'почта не подтверждена')}` : '')
          + (run.active ? `, ${t('nav_run_live', 'Идёт нарезка')}` : '')}
        {...buttonProps}
      >
        <span className="acct__badge" data-level={ring ? ring.level : undefined}>
          {ring && (
            <svg className="acct__ring" viewBox="0 0 40 40" aria-hidden="true">
              <circle className="acct__track" cx="20" cy="20" r="18.5" />
              <circle className="acct__fill" cx="20" cy="20" r="18.5" pathLength="1"
                      style={{ strokeDashoffset: 1 - ring.share }} />
            </svg>
          )}
          <span className="acct__ava" aria-hidden="true">{initialOf(account.name)}</span>
          {unverified && <span className="acct__dot" aria-hidden="true" />}
          {/* Идёт нарезка: на телефоне навигации с «Историей» нет, и точка
              встаёт на значок аккаунта (на широком экране её прячет CSS —
              там она у ссылки «История»). */}
          {run.active && <span className="acct__live" aria-hidden="true" />}
        </span>
      </button>

      {open && (
        <div className="pop acct__menu" aria-label={t('acct_menu', 'Аккаунт')} {...menuProps}>
          <div className="acct__who">
            <b>{account.name}</b>
            <span className="acct__mail">{account.email}</span>
            {unverified && (
              <span className="acct__warn">{t('acct_unverified_full', 'Почта не подтверждена')}</span>
            )}
          </div>

          {quota && (
            <div className="acct__quota" data-level={ring ? ring.level : undefined}>
              <span className="acct__qlabel">
                {quota.unlimited
                  ? t('prof_stat_unlimited', 'без лимитов — режим разработчика')
                  : t('acct_quota_title_full', 'Осталось в этом месяце')}
              </span>
              {quotaText && (
                <>
                  <span className="acct__meter" aria-hidden="true">
                    <i style={{ transform: `scaleX(${ring ? ring.share : 0})` }} />
                  </span>
                  <span className="acct__qline">
                    <b>{quotaText}</b>
                    <small>
                      {t('acct_quota_reset', 'обновится {date}').replace('{date}', resetLabel(quota.resetsAt, lang))}
                    </small>
                  </span>
                </>
              )}
            </div>
          )}

          <div className="pop__sep" role="separator" />

          <Link className="pop__item" role="menuitem" to="/profile" onClick={() => close()}>
            {t('acct_profile', 'Профиль')}
          </Link>
          <Link className={'pop__item' + (run.active ? ' is-live' : '')} role="menuitem" to="/history"
                onClick={() => close()}>
            {t('nav_history', 'История')}
            {run.active ? (
              <span className="pop__live">
                <span className="topnav__live" aria-hidden="true" />
                {t('nav_run_live', 'Идёт нарезка')}
              </span>
            ) : null}
          </Link>
          <button
            type="button"
            className="pop__item pop__item--out"
            role="menuitem"
            disabled={signingOut}
            onClick={async () => {
              const outcome = await signOut();
              if (outcome.ok) close();
            }}
          >
            {signingOut
              ? t('acct_signout_pending', 'Выходим…')
              : signOutError
                ? t('acct_signout_retry', 'Повторить выход')
                : t('acct_signout', 'Выйти')}
          </button>
          {signOutError && (
            <p className="acct__signout-error" role="alert">
              {errorText(t, signOutError)}
            </p>
          )}
        </div>
      )}
    </div>
  );
}
