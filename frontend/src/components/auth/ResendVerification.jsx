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
   потом человек читал бы «слишком много попыток», хотя письмо уже в пути.

   Два вида. Обычный — кнопка с итогом под ней (страница ссылки). Компактный
   (`compact`) — для узкой плашки под шапкой: короткая подпись, вместо «Ещё
   раз — через 42 с» просто 0:42, а итог кнопка не пишет сама — его показывает
   плашка на месте своего текста. Для этого состояние отдаётся наружу через
   `onState`; передавать туда нужно сеттер useState или другую постоянную
   функцию, иначе эффект ниже будет звать её на каждой отрисовке. */

// 42 → «0:42». Пауза короче десяти минут, так что минуты — одна цифра.
function clock(seconds) {
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`;
}

export default function ResendVerification({ t, className = '', compact = false, onState }) {
  const [sending, setSending] = useState(false);
  const [outcome, setOutcome] = useState(null);
  const [wait, setWait] = useState(0);

  useEffect(() => {
    if (wait <= 0) return undefined;
    const timer = setTimeout(() => {
      // Пауза кончилась — в плашке итог прошлой отправки больше не новость, и
      // на его место возвращается обычный текст. На странице ссылки итог
      // остаётся: там он не занимает ничьего места.
      if (wait === 1 && compact) setOutcome(null);
      setWait(wait - 1);
    }, 1000);
    return () => clearTimeout(timer);
  }, [wait, compact]);

  useEffect(() => {
    if (onState) onState({ sending, outcome, wait });
  }, [sending, outcome, wait, onState]);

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

  const busy = sending || wait > 0;

  if (compact) {
    const label = wait > 0 && !sending
      ? clock(wait)
      : (sending
        ? t('auth_resend_sending', 'Отправляю…')
        : t('auth_resend_short', 'Прислать ещё раз'));
    return (
      <span className={'resend resend--compact ' + className}>
        {/* Цифры на кнопке читалке ничего не скажут, поэтому у неё полная
            подпись — «Ещё раз — через 42 с». */}
        <button type="button" className={'resend__btn' + (wait > 0 ? ' is-wait' : '')}
                onClick={send} disabled={busy}
                aria-label={wait > 0 ? resendButtonLabel(t, { sending, wait }) : undefined}>
          {label}
        </button>
      </span>
    );
  }

  return (
    <span className={'resend ' + className}>
      <button type="button" className="resend__btn" onClick={send} disabled={busy}>
        {resendButtonLabel(t, { sending, wait })}
      </button>
      {/* role="status" — читалка скажет о результате, не уводя фокус с
          кнопки: человек, возможно, нажмёт её снова через минуту. */}
      <span className="resend__note" role="status">{resendResultText(t, outcome)}</span>
    </span>
  );
}
