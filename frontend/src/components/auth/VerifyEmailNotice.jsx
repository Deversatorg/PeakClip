import { useEffect } from 'react';
import { useI18n } from '../../useI18n';
import { refreshAccount, useAccount } from '../../useAccount';
import { useAuthEnabled } from '../../useLab';
import ResendVerification from './ResendVerification';

/* Плашка «подтвердите адрес» для вошедшего человека.

   Неподтверждённый адрес не мешает войти, но мешает запустить прогон (2.5
   плана): видеокарту тратят только те, чью почту мы знаем. Раньше об этом
   человек узнавал отказом после нажатия «Запустить», а выслать письмо заново
   было негде. Теперь напоминание висит сверху с самого входа, и в нём же —
   кнопка повторной отправки.

   Пропадает сама. Письмо обычно открывают в другой вкладке, и там адрес
   подтверждается, а эта об этом не знает. Поэтому, пока адрес не
   подтверждён, аккаунт перечитывается, когда вкладка снова оказывается перед
   глазами, — человек возвращается и видит, что плашки уже нет. */
export default function VerifyEmailNotice() {
  const { t } = useI18n();
  const { account, ready } = useAccount();
  const authEnabled = useAuthEnabled();
  const pending = Boolean(authEnabled && ready && account && account.emailVerified === false);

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

  if (!pending) return null;

  return (
    <div className="verify-note" role="region" aria-label={t('auth_verify_note_aria', 'Подтверждение адреса')}>
      <div className="shell verify-note__in">
        <p className="verify-note__text">
          {t('auth_verify_note',
            'Подтвердите адрес: мы отправили ссылку на {email}. Пока адрес не подтверждён, нарезка недоступна.')
            .replace('{email}', account.email)}
        </p>
        <ResendVerification t={t} />
      </div>
    </div>
  );
}
