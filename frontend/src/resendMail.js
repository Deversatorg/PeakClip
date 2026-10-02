/* Повторная отправка письма подтверждения: запрос и то, что сказать человеку.

   Кнопка живёт в трёх местах: плашка под шапкой, страница устаревшей ссылки
   (обе — React) и отказ запуска у кнопки «Нарезать» (legacy.js, без React).
   Поведение у них обязано совпадать до слова, поэтому запрос, пауза и тексты
   живут здесь одни на всех, а места различаются только разметкой.

   Главное, что здесь решается, — не соврать. Раньше ответ сервера был пустым
   204, и кнопка на любой успех говорила «отправили, проверьте почту». На
   машине разработчика почта печатается в журнал сервера, и человек честно
   ждал письма, которое никуда не уходило. Теперь сервер говорит, куда письмо
   ушло (`delivery`), и текст от этого зависит. */

import { errorText } from './components/auth/messages';

// После отправки кнопка молчит минуту: сервер пускает три письма за десять
// минут, и двойной клик иначе сжигал бы лимит впустую.
export const RESEND_COOLDOWN = 60;

export async function requestResend() {
  let response;
  try {
    response = await fetch('/api/auth/email/resend', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: '{}',
    });
  } catch {
    return { ok: false, error: 'server_unreachable' };
  }
  const body = await response.json().catch(() => ({}));
  if (!response.ok) {
    const code = typeof body.detail === 'string' ? body.detail : 'server_unreachable';
    return { ok: false, error: code };
  }
  return { ok: true, delivery: body.delivery || 'email', alreadyVerified: !!body.alreadyVerified };
}

/* Текст под кнопкой по итогу запроса. */
export function resendResultText(t, outcome) {
  if (!outcome) return '';
  if (!outcome.ok) return errorText(t, outcome.error);
  if (outcome.alreadyVerified) {
    return t('auth_resend_already', 'Адрес уже подтверждён — обновите страницу.');
  }
  if (outcome.delivery === 'log') {
    return t('auth_resend_log',
      'Почта на этой установке не настроена: письмо со ссылкой записано в журнал сервера, а не отправлено.');
  }
  return t('auth_resend_sent',
    'Отправили. Проверьте и папку «Спам» — письма от новых адресов часто попадают туда.');
}

export function resendButtonLabel(t, { sending, wait }) {
  if (sending) return t('auth_resend_sending', 'Отправляю…');
  if (wait > 0) return t('auth_resend_wait', 'Ещё раз — через {s} с').replace('{s}', String(wait));
  return t('auth_resend_btn', 'Отправить письмо ещё раз');
}
