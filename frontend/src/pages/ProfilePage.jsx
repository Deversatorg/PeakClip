import { useCallback, useEffect, useRef, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { useI18n } from '../useI18n';
import { refreshAccount, useAccount } from '../useAccount';
import { useAuthEnabled } from '../useLab';
import ClipHistoryTab from './profile/ClipHistoryTab';
import HistoryGuest from './profile/HistoryGuest';
import PresetsTab from './profile/PresetsTab';
import SettingsTab from './profile/SettingsTab';
import { accountStats, dayLabel, hours, initialOf } from './profile/format';
import { humanMinutes, resetLabel } from '../quota';
import { devHeaders } from '../quotaForm';
import { cancelJob } from '../shared/api/jobs';
import { openAuthInPlace } from '../components/auth/openAuth';
import './ProfilePage.css';

/* Профиль: шапка со статистикой и три вкладки.

   Вкладки — тот же рубильник, что в окне входа: контакты моно-капсом, кислотное
   подчёркивание переезжает на активную. Один механизм на два экрана, а не два
   похожих.

   Активная вкладка живёт в адресе (?tab=presets), поэтому ссылка открывает
   нужную, а кнопка «Назад» возвращает на предыдущую, а не уводит со страницы. */

const TABS = [
  { id: 'history', key: 'prof_tab_history', fallback: 'История клипов' },
  { id: 'presets', key: 'prof_tab_presets', fallback: 'Пресеты нарезки' },
  { id: 'settings', key: 'prof_tab_settings', fallback: 'Настройки' },
];

export default function ProfilePage() {
  const accountState = useAccount();
  // A late response for the previous session must never populate the next
  // account's history, quota, or storage in this long-lived route.
  const accountKey = accountState.account?.email ?? 'guest';
  return <ProfilePageContent key={accountKey} accountState={accountState} />;
}

function ProfilePageContent({ accountState }) {
  const { t, lang } = useI18n();
  const { account, ready, pending, error, signOut, changePassword, deleteAccount,
          clearError } = accountState;
  const [params, setParams] = useSearchParams();
  const authEnabled = useAuthEnabled();
  /* История прогонов и занятое место — с сервера (этап 4). Форму ответа
     задал бывший мок профиля, поэтому вкладки при подключении не менялись. */
  const [runs, setRuns] = useState([]);
  const [runsLoaded, setRunsLoaded] = useState(false);
  const [runsError, setRunsError] = useState(false);
  const [runsTotal, setRunsTotal] = useState(null);
  // Идущий прогон (план 2026-10-07): сервер отдаёт его рядом с историей, а
  // не в ней. Карточка «режется» стоит первой в своём дне.
  const [activeRun, setActiveRun] = useState(null);
  const [storage, setStorage] = useState({ outputBytes: 0, cacheBytes: 0, freeBytes: 0 });
  const [quota, setQuota] = useState(null);
  // Аккаунт только что удалён: экран говорит об этом прямо. Раньше после
  // удаления оставалась заглушка «профиль открывается после входа» — и
  // человек не знал, удалилось ли что-нибудь.
  const [deleted, setDeleted] = useState(false);
  const removeAccount = useCallback((password) => deleteAccount(password).then((outcome) => {
    if (outcome.ok) setDeleted(true);
    return outcome;
  }), [deleteAccount]);
  // История перечитывается и после окна правки (ClipHistoryTab): новое
  // название и вшитый файл должны появиться в списке без перезагрузки.
  const aliveRef = useRef(true);
  const runsRequestRef = useRef(0);
  const storageRequestRef = useRef(0);
  const quotaRequestRef = useRef(0);
  const loadRuns = useCallback(async () => {
    const request = ++runsRequestRef.current;
    try {
      const response = await fetch('/api/runs');
      if (response.status === 401) {
        if (!aliveRef.current || request !== runsRequestRef.current) return;
        await refreshAccount();
        return;
      }
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const data = await response.json();
      if (!aliveRef.current || request !== runsRequestRef.current) return;
      setRuns(Array.isArray(data.runs) ? data.runs : []);
      setRunsTotal(Number.isFinite(data.total) ? data.total : null);
      setActiveRun(data.active || null);
      setRunsLoaded(true);
      setRunsError(false);
    } catch {
      if (aliveRef.current && request === runsRequestRef.current) setRunsError(true);
    }
  }, []);
  const loadStorage = useCallback(() => {
    const request = ++storageRequestRef.current;
    fetch('/api/account/storage')
      .then((response) => (response.ok ? response.json() : null))
      .then((data) => {
        if (aliveRef.current && request === storageRequestRef.current && data) setStorage(data);
      })
      .catch(() => {});
  }, []);
  // После удаления в истории меняется и список, и занятое место (план
  // 2026-10-05): вкладка «Настройки» и окно очистки показывают свежее число.
  const reloadAfterChange = useCallback(() => {
    loadRuns();
    loadStorage();
  }, [loadRuns, loadStorage]);
  useEffect(() => {
    aliveRef.current = true;
    return () => { aliveRef.current = false; };
  }, []);
  useEffect(() => {
    if (!account) return undefined;
    let alive = true;
    loadRuns();
    window.addEventListener('peakclip:job-finished', loadRuns);
    loadStorage();
    // Остаток минут (этап 5): узнавать о лимите в момент отказа поздно.
    const loadQuota = () => {
      const request = ++quotaRequestRef.current;
      return fetch('/api/account/quota', { headers: devHeaders() })
        .then((response) => (response.ok ? response.json() : null))
        .then((data) => {
          if (alive && request === quotaRequestRef.current) setQuota(data);
        })
        .catch(() => {});
    };
    loadQuota();
    // DEV переключили прямо на профиле — сняты ли лимиты, решает сервер заново.
    window.addEventListener('peakclip:devmode', loadQuota);
    return () => {
      alive = false;
      window.removeEventListener('peakclip:devmode', loadQuota);
      window.removeEventListener('peakclip:job-finished', loadRuns);
    };
  }, [account, loadRuns, loadStorage]);
  const railRef = useRef(null);

  const requested = params.get('tab');
  const active = TABS.some((tab) => tab.id === requested) ? requested : 'history';

  /* Опрос идущего прогона — пока открыта вкладка истории. Лёгкий ответ
     (/api/runs/active), раз в 2.5 с; в фоне вкладки браузера — пропуск
     тактов: смотреть некому. Прогон закончился — история перечитывается
     целиком, и та же карточка (тот же ключ) становится законченной на своём
     месте: прогресс сменяется кольцом итога, а не карточка исчезает и
     появляется заново. */
  const activeId = activeRun ? activeRun.runId : null;
  useEffect(() => {
    if (!activeId || active !== 'history') return undefined;
    let alive = true;
    let timer = null;
    const tick = async () => {
      if (!document.hidden) {
        try {
          const response = await fetch('/api/runs/active');
          if (response.status === 401) {
            await refreshAccount();
            return;
          }
          const data = response.ok ? await response.json() : null;
          if (!alive) return;
          if (data) {
            if (data.run && data.run.runId === activeId) {
              setActiveRun(data.run);
            } else {
              reloadAfterChange();
              window.dispatchEvent(new CustomEvent('peakclip:run',
                { detail: { jobId: activeId, active: false } }));
              return;
            }
          }
        } catch {
          // Сеть моргнула — следующий такт спросит снова.
        }
      }
      if (alive) timer = setTimeout(tick, 2500);
    };
    timer = setTimeout(tick, 2500);
    return () => { alive = false; clearTimeout(timer); };
  }, [activeId, active, reloadAfterChange]);

  /* «Остановить» на карточке: та же мягкая отмена, что и кнопкой на главной.
     Нарезанное до остановки остаётся в истории. */
  const stopRun = useCallback(async (run) => {
    // Отказ сервера — не остановка: карточка не должна навсегда застыть на
    // «Останавливаю», пока прогон идёт дальше. Кнопка остаётся под рукой.
    // Запрос и сбой сети — в shared/api/jobs; принятой считается только отмена
    // с ответом 2xx (404 «задачи нет» здесь — отказ, как и раньше).
    const reply = await cancelJob(run.runId);
    if (reply.kind !== 'accepted') {
      loadRuns();
      return false;
    }
    setActiveRun((current) => (current && current.runId === run.runId
      ? { ...current, live: { ...current.live, stopping: true } } : current));
    return true;
  }, [loadRuns]);

  function select(id) {
    if (id === 'history') setParams({});
    else setParams({ tab: id });
  }

  // Стрелки влево-вправо по вкладкам: этого ждёт любой, кто пришёл с
  // клавиатуры, а role="tablist" это прямо обещает.
  function onRailKeyDown(event) {
    const step = event.key === 'ArrowRight' ? 1 : event.key === 'ArrowLeft' ? -1 : 0;
    if (!step) return;
    event.preventDefault();
    const index = TABS.findIndex((tab) => tab.id === active);
    const next = TABS[(index + step + TABS.length) % TABS.length];
    select(next.id);
    const buttons = railRef.current ? railRef.current.querySelectorAll('[role="tab"]') : [];
    const target = buttons[TABS.indexOf(next)];
    if (target) target.focus();
  }

  /* Ответа сервера ещё нет: показать экран гостя вошедшему человеку хуже, чем
     подождать. Но пустая страница в этот миг неотличима от поломки — а если
     сервер не отвечает вовсе, она такой и останется. Поэтому здесь надпись, а
     не пустота. */
  /* Локальный инструмент: аккаунтов нет вовсе. Раньше здесь была заглушка
     гостя «Войти / Создать аккаунт» — кнопки вели в окно входа, которому
     некуда входить. Тот же разговор, что у /history (HistoryPage). */
  if (authEnabled === false) {
    return (
      <div className="shell" style={{ paddingTop: 'var(--s7)', paddingBottom: 'var(--s8)' }}>
        <h1>{t('prof_local_title', 'Профиль')}</h1>
        <p className="lede" style={{ marginTop: 'var(--s3)' }}>
          {t('prof_local',
            'Профиль — это аккаунт, а этот сервер запущен как локальный инструмент без аккаунтов. '
            + 'Готовые клипы лежат в папке output рядом с приложением.')}
        </p>
      </div>
    );
  }

  if (!ready) {
    return (
      <div className="shell prof">
        <p className="lede" style={{ paddingTop: 'var(--s7)' }}>
          {t('prof_loading', 'Загружаю профиль…')}
        </p>
      </div>
    );
  }

  if (!account && deleted) {
    return (
      <div className="shell prof prof--guest">
        <div className="prof__empty gcard sketchy" role="status">
          <h1>{t('prof_deleted_title', 'Аккаунт удалён')}</h1>
          <p>
            {t('prof_deleted_text',
              'Вход закрыт, адрес почты освобождён, история и готовые клипы стёрты.')}
          </p>
          <Link className="btn" to="/">{t('prof_deleted_home', 'На главную')}</Link>
        </div>
      </div>
    );
  }

  if (!account) {
    // На вкладку истории гость приходит по кнопке в шапке, и разговор у него
    // ровно про историю: что она хранит и почему для этого нужен вход. Общая
    // заглушка профиля отвечала бы не на тот вопрос.
    if (active === 'history') return <div className="shell"><HistoryGuest t={t} /></div>;
    return (
      <div className="shell prof prof--guest">
        <div className="prof__empty gcard sketchy">
          <h1>{t('prof_guest_title', 'Профиль открывается после входа')}</h1>
          <p>
            {t('prof_guest_text',
              'В профиле лежит история нарезки, сохранённые наборы настроек и состояние хранилища.')}
          </p>
          {/* Окно входа — здесь же: после входа человек остаётся в профиле. */}
          <Link className="btn" to="/login" onClick={(event) => openAuthInPlace(event, 'login')}>
            {t('acct_enter', 'Войти')}
          </Link>
        </div>
      </div>
    );
  }

  // Пресеты пока пустые: сохранение набора настроек появится отдельно, и
  // показывать вошедшему человеку чужие демонстрационные нельзя.
  const presets = [];
  const stats = accountStats(runs);

  return (
    <div className="shell prof">
      <header className="prof__head">
        <span className="prof__ava" aria-hidden="true">{initialOf(account.name)}</span>
        <div className="prof__who">
          <span className="eyebrow eyebrow--data">{t('prof_eyebrow', 'Аккаунт')}</span>
          <h1 className="prof__name">{account.name}</h1>
          <p className="prof__mail">{account.email}</p>
        </div>

        <dl className="prof__stats" aria-label={t('prof_stats', 'Сводка по аккаунту')}>
          <div className="stat">
            <b>{stats.clips}</b>
            <span>{t('prof_stat_clips', 'клипов нарезано')}</span>
          </div>
          <div className="stat">
            <b>{hours(stats.scannedHours, lang)}</b>
            <span>{t('prof_stat_hours', 'часов записи просмотрено')}</span>
          </div>
          <div className="stat">
            <b>{stats.lastRunAt ? dayLabel(stats.lastRunAt, undefined, lang) : '—'}</b>
            <span>{t('prof_stat_last', 'последний прогон')}</span>
          </div>
          {quota && quota.unlimited ? (
            <div className="stat">
              <b>∞</b>
              <span>{t('prof_stat_unlimited', 'без лимитов — режим разработчика')}</span>
            </div>
          ) : null}
          {quota && !quota.unlimited ? (
            <div className="stat">
              <b>{humanMinutes(quota.remainingMinutes, t)}</b>
              <span>
                {t('prof_stat_left', 'видео осталось до {date}')
                  .replace('{date}', resetLabel(quota.resetsAt, lang))}
              </span>
            </div>
          ) : null}
        </dl>
      </header>

      <div className="prof__rail" role="tablist" ref={railRef} onKeyDown={onRailKeyDown}
           aria-label={t('prof_tabs', 'Разделы профиля')}>
        {TABS.map((tab) => (
          <button
            key={tab.id}
            type="button"
            role="tab"
            id={`prof-tab-${tab.id}`}
            aria-selected={active === tab.id}
            aria-controls={`prof-panel-${tab.id}`}
            tabIndex={active === tab.id ? 0 : -1}
            className={'prof__tab' + (active === tab.id ? ' is-on' : '')}
            onClick={() => select(tab.id)}
          >
            {t(tab.key, tab.fallback)}
          </button>
        ))}
      </div>

      <div
        className="prof__panel"
        role="tabpanel"
        id={`prof-panel-${active}`}
        aria-labelledby={`prof-tab-${active}`}
        tabIndex={-1}
      >
        {active === 'history' ? (
          <>
            {runsError ? (
              <div role="alert" className="prof__load-error">
                <p>{t('prof_history_load_error', 'Не удалось загрузить историю. Проверьте подключение и попробуйте ещё раз.')}</p>
                <button type="button" className="btn" onClick={loadRuns}>
                  {t('prof_history_retry', 'Попробовать снова')}
                </button>
              </div>
            ) : null}
            {!runsLoaded && !runsError ? (
              <p role="status" className="lede">{t('prof_loading', 'Загружаю профиль…')}</p>
            ) : null}
            {runsLoaded ? (
              <ClipHistoryTab runs={runs} total={runsTotal} storage={storage} t={t} lang={lang}
                              active={activeRun} onStopRun={stopRun}
                              onEdited={loadRuns} onChanged={reloadAfterChange} />
            ) : null}
          </>
        ) : null}
        {active === 'presets' ? <PresetsTab presets={presets} t={t} lang={lang} /> : null}
        {active === 'settings' ? (
          <SettingsTab account={account} storage={storage} onSignOut={signOut} t={t} lang={lang}
                       pending={pending} error={error}
                       onChangePassword={changePassword}
                       onDeleteAccount={removeAccount}
                       onClearError={clearError} />
        ) : null}
      </div>
    </div>
  );
}
