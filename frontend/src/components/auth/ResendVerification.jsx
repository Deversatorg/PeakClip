import { useEffect, useState } from 'react';
import {
  RESEND_COOLDOWN, requestResend, resendButtonLabel, resendResultText,
} from '../../resendMail';
import './verify-note.css';

/* «Отправить письмо ещё раз» — кнопка подтверждения адреса.

   Письмо уходит сразу после регистрации, но доходит не всегда: попадает в
   спам, теряется, ссылка в нём живёт сутки. Кнопка стоит там, где человек в
   это упирается: плашка под шапкой и страница устаревшей ссылки. Третье место
   — отказ запуска у кнопки «Нарезать» — живёт в legacy.js без React; запрос,
   пауза и тексты у всех трёх общие (resendMail.js).

   После отправки кнопка молчит минуту. Сервер пускает три письма за десять
   минут, и без паузы нетерпеливый двойной клик тратил бы их впустую — а
   потом человек читал бы «слишком много попыток», хотя письмо уже в пути. */

export default function ResendVerification({ t, className = '' }) {
  const [sending, setSending] = useState(false);
  const [outcome, setOutcome] = useState(null);
  const [wait, setWait] = useState(0);

  useEffect(() => {
    if (wait <= 0) return undefined;
    const timer = setTimeout(() => setWait((left) => left - 1), 1000);
    return () => clearTimeout(timer);
  }, [wait]);

  async function send() {
    setSending(true);
    setOutcome(null);
    const result = await requestResend();
    setSending(false);
    setOutcome(result);
    // Пауза и после успеха, и после отказа по лимиту: в обоих случаях
    // повторять прямо сейчас бессмысленно.
    if (result.ok || result.error === 'rate_limited') setWait(RESEND_COOLDOWN);
  }

  return (
    <span className={'resend ' + className}>
      <button type="button" className="resend__btn" onClick={send}
              disabled={sending || wait > 0}>
        {resendButtonLabel(t, { sending, wait })}
      </button>
      {/* role="status" — читалка скажет о результате, не уводя фокус с
          кнопки: человек, возможно, нажмёт её снова через минуту. */}
      <span className="resend__note" role="status">{resendResultText(t, outcome)}</span>
    </span>
  );
}
