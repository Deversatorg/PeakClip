import { useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { useI18n } from '../../useI18n';
import { useAccount } from '../../useAccount';
import { useAuthEnabled } from '../../useLab';
import { initialOf } from '../../pages/profile/format';
import './account-chip.css';

/* Управление аккаунтом в шапке: гостю — кнопка входа, вошедшему — инициал с
   меню.

   Меню повторяет устройство выбора языка, который стоит рядом: кнопка с
   aria-haspopup, список со штриховой обводкой, закрытие по Esc и по клику
   мимо. Две соседние кнопки шапки, ведущие себя по-разному, читались бы как
   недоделка. */

export default function AccountChip({ onOpenAuth }) {
  const { t } = useI18n();
  const { account, ready, signOut } = useAccount();
  const authEnabled = useAuthEnabled();
  const [open, setOpen] = useState(false);
  const boxRef = useRef(null);

  useEffect(() => {
    if (!open) return;
    const onAway = (event) => {
      if (boxRef.current && !boxRef.current.contains(event.target)) setOpen(false);
    };
    const onKey = (event) => { if (event.key === 'Escape') setOpen(false); };
    document.addEventListener('mousedown', onAway);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onAway);
      document.removeEventListener('keydown', onKey);
    };
  }, [open]);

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
      <button type="button" className="acct__enter" onClick={() => onOpenAuth('login')}>
        {t('acct_enter', 'Войти')}
      </button>
    );
  }

  return (
    <div className="acct" ref={boxRef}>
      <button
        type="button"
        className={'acct__btn' + (open ? ' is-on' : '')}
        aria-haspopup="menu"
        aria-expanded={open}
        onClick={() => setOpen((on) => !on)}
      >
        <span className="acct__ava" aria-hidden="true">{initialOf(account.name)}</span>
        <span className="acct__name">{account.name}</span>
      </button>

      {open ? (
        <div className="acct__menu sketchy" role="menu" aria-label={t('acct_menu', 'Аккаунт')}>
          <Link className="acct__item" role="menuitem" to="/profile" onClick={() => setOpen(false)}>
            {t('acct_profile', 'Профиль')}
          </Link>
          <button
            type="button"
            className="acct__item acct__item--out"
            role="menuitem"
            onClick={() => { setOpen(false); signOut(); }}
          >
            {t('acct_signout', 'Выйти')}
          </button>
        </div>
      ) : null}
    </div>
  );
}
