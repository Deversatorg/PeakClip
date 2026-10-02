import { useEffect } from 'react';
import { Link } from 'react-router-dom';
import { initTraining } from '../training';
import './TrainingPage.css';

export default function TrainingPage() {
  useEffect(() => {
    let cleanup;
    try {
      cleanup = initTraining();
    } catch (e) {
      console.error('Training init error:', e);
    }
    return () => {
      if (typeof cleanup === 'function') cleanup();
    };
  }, []);

  return (
    <div className="page-training">
      <header className="topbar">
        <div className="shell topbar__in">
          <Link to="/" className="brand">
            <svg width="26" height="26" viewBox="0 0 26 26" aria-hidden="true">
              <rect y="14" width="5" height="12" fill="#3da9fc" />
              <rect x="7" y="8" width="5" height="18" fill="#d8ff3e" />
              <rect x="14" width="5" height="26" fill="#ff4d2e" />
              <rect x="21" y="11" width="5" height="15" fill="#ff5fc4" />
            </svg>
            <span className="brand__name">Peakclip</span>
          </Link>
          <nav className="nav" aria-label="Разделы Peakclip">
            <Link to="/"><span>Нарезка</span></Link>
            <Link className="active" to="/training" aria-current="page">Обучение</Link>
            <Link to="/compare">Сравнение</Link>
          </nav>
        </div>
      </header>

      <section className="hero">
        <div className="shell hero__row">
          <div>
            <span className="eyebrow">Dataset workspace</span>
            <h1>Научи Peakclip <em>своему выбору</em></h1>
            <p>12 разных моментов с каждого стрима. Сначала — 12 секунд вокруг события. Зацепило или не хватает контекста? Открой полную версию и оцени момент. Разметка сохраняется локально.</p>
          </div>
          <div className="stats" aria-label="Состояние датасета">
            <div className="stat"><b id="statLabels">0</b><span>обучающих оценок 0–3</span></div>
            <div className="stat"><b id="statVods">0</b><span>разных VOD</span></div>
            <div className="stat"><b id="statInvalid">0</b><span>Invalid · не обучают модель</span></div>
          </div>
        </div>
      </section>

      <main className="shell">
        <section className="panel" aria-labelledby="addTitle">
          <div className="panel__head">
            <div>
              <h2 id="addTitle">Добавить стримы в разметку</h2>
              <p>Ссылки обрабатываются по очереди. Готовый VOD появится ниже, пока остальные продолжают готовиться.</p>
            </div>
            <span className="chip">всё локально</span>
          </div>
          <div className="form-grid">
            {/* Источник задаёт и способ поиска моментов, и то, в какой датасет
                лягут оценки: у Twitch это чат, у YouTube — карта перемоток.
                Модели у них разные, строки не смешиваются. */}
            <div>
              <label htmlFor="trainPlatform">Источник</label>
              <select id="trainPlatform" defaultValue="twitch">
                <option value="twitch">Twitch — моменты по чату</option>
                <option value="youtube">YouTube — моменты по перемоткам</option>
              </select>
            </div>
            <div>
              <label htmlFor="vodUrls" id="vodUrlsLabel">Twitch VOD-ссылки — по одной на строку</label>
              <textarea id="vodUrls" placeholder="https://www.twitch.tv/videos/1234567890&#10;https://www.twitch.tv/videos/0987654321" spellCheck="false"></textarea>
              <p className="helper" id="vodUrlsHelper">За один запуск — до 10 стримов.</p>
            </div>
            <div>
              <label htmlFor="selectionMode">Режим разметки</label>
              {/* Выбор по умолчанию задаётся defaultValue на самом <select>: на
                  <option> React его игнорирует, и быстрый режим уходил на сервер
                  с 8 превью из пула 20 длиной 30 с вместо 12 / 40 / 40. */}
              <select id="selectionMode" defaultValue="active12">
                <option value="active12">Быстрый · 12 моментов</option>
                <option value="informative">Информативный отбор · прежний</option>
                <option value="baseline">Лучшие по чату</option>
              </select>
            </div>
            <div>
              <label htmlFor="previewCount">Превью со стрима</label>
              <select id="previewCount" defaultValue="12" disabled>
                <option value="8">8 клипов</option>
                <option value="10">10 клипов</option>
                <option value="12">12 клипов</option>
              </select>
            </div>
            <div>
              <label htmlFor="candidateCount">Пул поиска</label>
              <select id="candidateCount" defaultValue="40">
                <option value="20">20 кандидатов</option>
                <option value="30">30 кандидатов</option>
                <option value="40">40 кандидатов</option>
              </select>
            </div>
            <div>
              <label htmlFor="maxDuration">Полная версия момента</label>
              <select id="maxDuration" defaultValue="40">
                <option value="30">до 30 секунд</option>
                <option value="40">до 40 секунд</option>
              </select>
            </div>
            <div>
              <label htmlFor="signalMode">Контекст по времени</label>
              <select id="signalMode" defaultValue="auto">
                <option value="auto">Автоматически</option>
                <option value="early">Сразу после стрима</option>
                <option value="mature">Через 6+ часов</option>
              </select>
            </div>
          </div>
          <div className="options-row">
            <label className="toggle">
              <input type="checkbox" id="refine" defaultChecked /> Уточнять лучшие области вторым проходом
            </label>
            <button className="btn" id="startBtn" type="button">Подготовить превью</button>
          </div>
          <div className="notice">
            <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
              <circle cx="12" cy="12" r="9" />
              <path d="M12 11v5M12 8h.01" />
            </svg>
            <p id="selectionHelp">3 лидера чата · 2 лидера модели · 3 расхождения · 2 около границы top-10 · 1 необычный · 1 случайный из нижней половины. Без повторов. Порядок перемешан, оценки алгоритмов скрыты. При маленьком пуле или недоступной модели часть квот заменяется.</p>
          </div>
          <p className="error hidden" id="formError" role="alert"></p>
        </section>

        <section className="panel hidden" id="statusPanel" aria-live="polite">
          <div className="progress-row">
            <b id="statusTitle">Подготавливаю датасет</b>
            <span id="statusPercent">0%</span>
          </div>
          <div className="bar"><div id="statusBar"></div></div>
          <p className="stage" id="statusText">Запуск…</p>
          <details className="log">
            <summary>Технический журнал</summary>
            <pre id="log"></pre>
          </details>
        </section>

        <div id="vodResults"></div>
      </main>

      <footer className="footer">
        <div className="shell">Оценки 0–3 хранятся локально с полным весом. Invalid исключается из обучения. После оценки всех карточек нажми «Сохранить разметку VOD» — до этого не обновляй страницу.</div>
      </footer>
    </div>
  );
}
