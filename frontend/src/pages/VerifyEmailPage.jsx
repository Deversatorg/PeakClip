import { useEffect, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { useI18n } from '../useI18n';
import { errorText } from '../components/auth/messages';
import ResendVerification from '../components/auth/ResendVerification';
import MailToClip from '../components/auth/MailToClip';
import { refreshAccount, useAccount } from '../useAccount';
import './VerifyEmailPage.css';

/* Куда ведёт ссылка из письма-подтверждения.

   Страница ничего не спрашивает: токен уже в адресе, остаётся его отдать
   серверу. Поэтому здесь три состояния — «проверяю», «готово» и «ссылка не
   подошла».

   У третьего есть выход: ссылка живёт сутки и одноразовая, и открывают её
   часто уже устаревшей — письмо пролежало в спаме, его открыли второй раз.
   Раньше на этом месте был тупик. Теперь вошедшему — кнопка нового письма,
   гостю — подсказка войти: письмо выписывается на аккаунт, а какой аккаунт
   у гостя, сервер не знает.

   Два случая «не подошла» отказом на самом деле не являются, и у них свой
   экран:
     * ссылку открыли второй раз, а адрес вошедшего уже подтверждён — ему
       незачем читать «ссылка устарела» и искать кнопку нового письма, всё
       уже сделано;
     * сервер не ответил — со ссылкой может быть всё в порядке, и честный
       выход здесь «проверить ещё раз», а не новое письмо.

   Заголовок — сам ответ, а не название страницы: «Адрес подтверждён», а не
   «Подтверждение адреса». Рядом картинка (MailToClip): письмо, которое
   становится клипом. Она только иллюстрирует — всё, что нужно знать и
   нажать, сказано текстом. */

// Проверка обычно укладывается в сотню миллисекунд, и без паузы «Проверяю
// ссылку» мигало бы кадром, который никто не успел прочесть. Пауза — только
// для глаза: при сниженной анимации ответ показывается сразу.
const MIN_CHECK_MS = 900;

function reducedMotion() {
  return typeof window !== 'undefined' && Boolean(window.matchMedia)
    && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
}

// Код отказа. Токен не той формы (422) для человека то же, что устаревшая
// ссылка; 5xx и обрыв — «сервер не ответил», и только их имеет смысл повторить.
async function failureCode(response) {
  const body = await response.json().catch(() => null);
  if (body && typeof body.detail === 'string') return body.detail;
  return response.status < 500 ? 'token_expired' : 'server_unreachable';
}

// Цвет состояния: квадрат над заголовком и выделенное слово. Те же цвета,
// что у картинки справа, — экран читается одним цветом.
const TONE = {
  checking: 'data', done: 'accent', currentVerified: 'accent', failed: 'signal', offline: 'signal',
};

export default function VerifyEmailPage() {
  const { t } = useI18n();
  const { account, ready } = useAccount();
  const [params] = useSearchParams();
  const token = params.get('token');
  // Ссылка без токена — это сразу «не подошла», и знать это можно до запроса:
  // состояние выводится при отрисовке, а не доставляется эффектом.
  const [result, setResult] = useState(() => (token
    ? { state: 'checking', error: null }
    : { state: 'failed', error: 'token_expired' }));
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    if (!token) return undefined;
    let alive = true;
    let timer = null;
    const started = Date.now();
    const hold = reducedMotion() ? 0 : MIN_CHECK_MS;
    const settle = (next) => {
      if (!alive) return;
      timer = setTimeout(() => { if (alive) setResult(next); },
        Math.max(0, hold - (Date.now() - started)));
    };

    fetch('/api/auth/email/verify', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ token }),
    })
      .then(async (response) => {
        if (response.ok) {
          const body = await response.json().catch(() => null);
          const verifiedEmail = typeof body?.email === 'string' ? body.email.trim() : '';
          // Состояние аккаунта в браузере ещё считает адрес неподтверждённым:
          // подтвердил-то сервер. Без этого человек вернулся бы на главную и
          // снова увидел просьбу подтвердить почту — до перезагрузки страницы.
          await refreshAccount();
          settle({ state: 'done', error: null, verifiedEmail });
          return;
        }
        const code = await failureCode(response);
        // Обновить состояние вошедшего аккаунта перед выбором подсказки или
        // повторной отправки. Просроченный токен не сообщает, чей он был.
        if (code === 'token_expired') await refreshAccount();
        settle({ state: 'failed', error: code });
      })
      .catch(() => settle({ state: 'failed', error: 'server_unreachable' }));

    return () => { alive = false; clearTimeout(timer); };
  }, [token, attempt]);

  function retry() {
    setResult({ state: 'checking', error: null });
    setAttempt((count) => count + 1);
  }

  const offline = result.state === 'failed' && result.error === 'server_unreachable';
  const currentAccountVerified = Boolean(ready && account && account.emailVerified === true);
  const currentVerified = result.state === 'failed' && result.error === 'token_expired'
    && currentAccountVerified;
  const view = offline ? 'offline' : (currentVerified ? 'currentVerified' : result.state);
  const verifiedEmail = result.state === 'done' ? result.verifiedEmail : '';
  const accountMatchesVerification = Boolean(verifiedEmail && account
    && account.email?.trim().toLowerCase() === verifiedEmail.toLowerCase()
    && account.emailVerified === true);
  const canLaunchFromCurrentAccount = accountMatchesVerification || currentVerified;
  const email = verifiedEmail || (account && account.email);

  // Ключи выписаны прямыми вызовами t('…'), а не таблицей: так их находит
  // тест словаря (test_account_ui.cjs) и не даёт уехать без перевода.
  let title;
  let lede;
  let hints = null;
  let actions = null;

  const homeLink = (
    <Link className="vmail__link" to="/">{t('auth_verify_home', 'На главную')}</Link>
  );
  const howLink = (
    <Link className="vmail__link" to="/#how">{t('nav_how', 'Как работает')}</Link>
  );
  const nextStep = canLaunchFromCurrentAccount
    ? <Link className="btn" to="/#run">{t('auth_verify_cta', 'Нарезать клип')}</Link>
    : <Link className="btn" to="/login">{t('acct_enter', 'Войти')}</Link>;

  if (view === 'checking') {
    title = [t('auth_verify_checking_a', 'Проверяю'), t('auth_verify_checking_b', 'ссылку')];
    lede = t('auth_verify_checking_lede', 'Сверяю ссылку из письма с аккаунтом. Это пара секунд.');
  } else if (view === 'done') {
    title = [t('auth_verify_done_a', 'Адрес'), t('auth_verify_done_b', 'подтверждён')];
    lede = accountMatchesVerification
      ? t('auth_verify_done_lede',
        'Нарезка открыта. Вставьте ссылку на стрим Twitch или видео YouTube, и Peakclip найдёт в нём лучшие моменты.')
      : (account
        ? t('auth_verify_other_account', 'Этот адрес подтверждён. Войдите в аккаунт с этим адресом, чтобы продолжить.')
        : t('auth_verify_done_guest', 'Осталось войти в аккаунт, и можно нарезать клипы.'));
    if (ready) actions = <>{nextStep}{howLink}</>;
  } else if (view === 'currentVerified') {
    title = [t('auth_verify_again_a', 'Адрес уже'), t('auth_verify_done_b', 'подтверждён')];
    lede = t('auth_verify_expired_current',
      'Ссылка устарела или уже использована. Адрес вошедшего в аккаунт {email} подтверждён — можно продолжить.')
      .replace('{email}', account.email);
    actions = <>{nextStep}{howLink}</>;
  } else if (view === 'offline') {
    title = [t('auth_verify_offline_a', 'Не удалось'), t('auth_verify_offline_b', 'проверить')];
    lede = errorText(t, 'server_unreachable');
    actions = (
      <>
        <button type="button" className="btn" onClick={retry}>
          {t('auth_verify_retry', 'Проверить ещё раз')}
        </button>
        {homeLink}
      </>
    );
  } else {
    // Неразрывный пробел держит «не» при своём слове: иначе перенос оставлял
    // его в конце первой строки заголовка.
    title = [t('auth_verify_failed_a', 'Ссылка'), t('auth_verify_failed_b', 'не подошла')];
    lede = errorText(t, result.error) || errorText(t, 'token_expired');
    hints = (
      <>
        <p className="vmail__hint">
          {t('auth_verify_failed_hint', 'Ссылка из письма действует сутки и срабатывает только один раз.')}
        </p>
        {ready && !account && (
          <p className="vmail__hint">
            {t('auth_verify_signin', 'Войдите — и в плашке вверху страницы можно будет получить новое письмо.')}
          </p>
        )}
      </>
    );
    if (ready && account && account.emailVerified === false) {
      actions = <><ResendVerification t={t} className="vmail__resend" />{homeLink}</>;
    } else if (ready && !account) {
      actions = <>{nextStep}{homeLink}</>;
    } else if (ready) {
      actions = homeLink;
    }
  }

  const stage = view === 'offline' ? 'failed'
    : (view === 'currentVerified' ? 'done' : view);

  return (
    <section className="shell vmail" data-tone={TONE[view]} aria-busy={view === 'checking'}>
      <div className="vmail__copy">
        {/* Вошедшему — его адрес: сразу видно, какой именно подтверждается. */}
        <span className={'eyebrow vmail__eyebrow' + (email ? ' vmail__who' : '')}>
          {email || t('auth_verify_title', 'Подтверждение адреса')}
        </span>

        {/* key пересоздаёт узел при смене состояния — и он заново въезжает. */}
        <h1 className="vmail__title" key={`title-${view}`}>
          {title[0]} <em>{title[1]}</em>
        </h1>

        {/* Живая область стоит на месте, меняется только текст внутри: так
            читалка экрана произносит новый ответ, а не теряет его вместе с
            пересозданным узлом. */}
        <p className="vmail__lede" role="status">
          <span className="vmail__swap" key={`lede-${view}`}>{lede}</span>
        </p>

        {hints}

        <div className="vmail__actions" key={`actions-${view}-${ready}`}>
          {actions}
        </div>
      </div>

      <MailToClip state={stage} reason={offline ? 'offline' : 'expired'} t={t} />
    </section>
  );
}
