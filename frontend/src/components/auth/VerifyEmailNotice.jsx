import { useEffect, useState } from 'react';
import { useI18n } from '../../useI18n';
import { refreshAccount, useAccount } from '../../useAccount';
import { useAuthEnabled } from '../../useLab';
import { RESEND_COOLDOWN, resendResultText } from '../../resendMail';
import ResendVerification from './ResendVerification';

/* Плашка «подтвердите адрес» для вошедшего человека.

   Неподтверждённый адрес не мешает войти, но мешает запустить прогон (2.5
   плана): видеокарту тратят только те, чью почту мы знаем. Раньше об этом
   человек узнавал отказом после нажатия «Запустить», а выслать письмо заново
   было негде. Теперь напоминание висит сверху с самого входа, и в нём же —
   кнопка повторной отправки.

   Плашка — одна строка, а не абзац: она висит на каждой странице, пока адрес
   не подтверждён, и трёхстрочный блок под шапкой съедал первый экран. Что
   сделать, куда ушла ссылка и кнопка — всё в одной линии. Итог отправки
   встаёт на место текста, а не рядом с ним: так строка не распухает, а ответ
   оказывается там, куда человек и так смотрит.

   Слева — четыре столбика знака Peakclip, и они показывают состояние без
   слов: пока ждём — лазурные, еле дышат; письмо ушло — подпрыгивают
   кислотными; отказ — ложатся в красную черту. Минутная пауза до следующей
   отправки — тонкая линия по нижнему краю, которая тает.

   Пропадает сама. Письмо обычно открывают в другой вкладке, и там адрес
   подтверждается, а эта об этом не знает. Поэтому, пока адрес не
   подтверждён, аккаунт перечитывается, когда вкладка снова оказывается перед
   глазами, — человек возвращается и видит, что плашки уже нет. */

const IDLE = { sending: false, outcome: null, wait: 0 };

// Состояние → цвет плашки и поведение столбиков (см. verify-note.css).
function toneOf({ sending, outcome }) {
  if (sending) return 'send';
  if (!outcome) return 'wait';
  if (!outcome.ok) return 'fail';
  // Письмо записано в журнал сервера, а не отправлено: это не отказ, но и не
  // «ушло» — нейтральный цвет, без прыжка.
  return outcome.delivery === 'log' ? 'note' : 'ok';
}

export default function VerifyEmailNotice() {
  const { t } = useI18n();
  const { account, ready } = useAccount();
  const authEnabled = useAuthEnabled();
  const pending = Boolean(authEnabled && ready && account && account.emailVerified === false);
  const [resend, setResend] = useState(IDLE);

  useEffect(() => {
    if (!pending) return undefined;
    const onBack = () => {
      if (document.visibilityState === 'visible') refreshAccount();
    };
    window.addEventListener('focus', onBack);
    document.addEventListener('visibilitychange', onBack);
    return () => {
      window.removeEventListener('focus', onBack);
      document.removeEventListener('visibilitychange', onBack);
    };
  }, [pending]);

  // Сервер ответил «адрес уже подтверждён» — значит, вкладка отстала от
  // сервера. Лучший ответ здесь не текст «обновите страницу», а сама
  // пропавшая плашка.
  const alreadyVerified = Boolean(resend.outcome && resend.outcome.alreadyVerified);
  useEffect(() => {
    if (alreadyVerified) refreshAccount();
  }, [alreadyVerified]);

  if (!pending) return null;

  const { outcome, wait } = resend;
  const result = outcome ? resendResultText(t, outcome) : '';
  // «Ссылка ушла на {email}»: адрес вставляется отдельным узлом, чтобы
  // набрать его моноширинным, как всё машинное на сайте.
  const [before, after = ''] = t('auth_verify_note_sent', 'Ссылка ушла на {email}').split('{email}');

  return (
    <div className="verify-note" data-tone={toneOf(resend)}
         role="region" aria-label={t('auth_verify_note_aria', 'Подтверждение адреса')}>
      <div className="shell verify-note__in">
        <span className="verify-note__sig" aria-hidden="true"><i /><i /><i /><i /></span>

        <div className="verify-note__msg">
          {!result && (
            <p className="verify-note__text">
              <b>{t('auth_verify_note_lead', 'Подтвердите почту, чтобы нарезать клипы.')}</b>{' '}
              <span className="verify-note__to">
                {before}<span className="verify-note__mail">{account.email}</span>{after}
              </span>
            </p>
          )}
          {/* Живая область стоит всегда, пустая до первой отправки: так
              читалка произносит итог, как только он появился. */}
          <p className="verify-note__result" role="status" aria-atomic="true">
            {result && <span key={result}>{result}</span>}
          </p>
        </div>

        <ResendVerification t={t} compact onState={setResend} />
      </div>

      {wait > 0 && (
        <span className="verify-note__cool" aria-hidden="true"
              style={{ transform: `scaleX(${wait / RESEND_COOLDOWN})` }} />
      )}
    </div>
  );
}
