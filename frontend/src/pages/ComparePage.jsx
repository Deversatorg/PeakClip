import { useEffect } from "react";
import { Link } from "react-router-dom";
import { initCompare } from "../comparison";
import "./ComparePage.css";

export default function ComparePage() {
  useEffect(() => {
    let cleanup;
    try {
      cleanup = initCompare();
    } catch(e) {
      console.error("Compare init error:", e);
    }
    return () => {
      if (typeof cleanup === 'function') cleanup();
    };
  }, []);

  return (
    <div className="page-compare">
      <header className="topbar">
        <div className="shell topbar__inner">
          <Link to="/" className="brand" aria-label="Peakclip, главная">
            <span className="brand__bars" aria-hidden="true">
              <i></i><i></i><i></i><i></i>
            </span>
            <span>Peakclip</span>
          </Link>
          <nav aria-label="Разделы">
            <Link to="/">Нарезка</Link>
            <Link to="/training">Обучение</Link>
            <Link to="/compare" aria-current="page">Проверка 40</Link>
          </nav>
          <div className="save-state" id="saveState" aria-live="polite">Нет активной проверки</div>
        </div>
      </header>

      <main className="shell">
        <section className="hero">
          <div>
            <span className="eyebrow">Graded ML v3 · слепой режим</span>
            <h1>Сначала оцениваем клипы.<br /><em>Потом раскрываем алгоритмы.</em></h1>
            <p>Все 40 кандидатов показываются один раз и в случайном стабильном порядке. До отправки сервер не отдаёт названия алгоритмов, позиции и ML-score.</p>
          </div>
          <ol className="steps" aria-label="Этапы проверки">
            <li data-step="prepare" className="is-active"><b>01</b><span>Подготовка</span></li>
            <li data-step="review"><b>02</b><span>Оценка 0–3</span></li>
            <li data-step="compare"><b>03</b><span>Наборы A/B</span></li>
            <li data-step="reveal"><b>04</b><span>Результат</span></li>
          </ol>
        </section>

        <section className="panel validation-gate hidden" id="v3ValidationPanel" aria-labelledby="v3ValidationTitle">
          <div className="section-head">
            <div>
              <span className="eyebrow">Новая модель · отдельный gate</span>
              <h2 id="v3ValidationTitle">Сравнить baseline и v3</h2>
              <p id="v3ValidationIntro">Оценки 0–3 уже сохранены. Здесь нужно только вслепую выбрать лучший top-10 — без повторной нарезки и разметки.</p>
            </div>
            <span className="gate-pill" id="v3ValidationStatus">Проверяю…</span>
          </div>
          <div className="gate-progress" aria-label="Прогресс слепой проверки">
            <span id="v3ValidationCounter">0 из 3</span>
            <i><b id="v3ValidationBar"></b></i>
          </div>
          <div id="v3ValidationWork" className="hidden">
            <div className="validation-vod">
              <div>
                <span className="eyebrow">Слепой validation</span>
                <h3 id="v3ValidationVod">VOD</h3>
              </div>
              <p>Смотрите именно на качество всей подборки. До голоса названия и позиции алгоритмов не передаются браузеру.</p>
            </div>
            <div className="sets validation-sets">
              <section className="set">
                <h3 id="v3SetATitle">Набор A</h3>
                <div id="v3SetA" className="set__grid"></div>
              </section>
              <section className="set">
                <h3 id="v3SetBTitle">Набор B</h3>
                <div id="v3SetB" className="set__grid"></div>
              </section>
            </div>
            <fieldset className="choice" id="v3Choice">
              <legend>Какой top-10 получился лучше?</legend>
              <label><input type="radio" name="v3Overall" defaultValue="A" /><span>A лучше</span></label>
              <label><input type="radio" name="v3Overall" defaultValue="tie" /><span>Примерно одинаково</span></label>
              <label><input type="radio" name="v3Overall" defaultValue="B" /><span>B лучше</span></label>
            </fieldset>
            <div className="gate-result hidden" id="v3GateReveal" aria-live="polite"></div>
            <div className="submit-row">
              <button className="button button--primary" id="v3SubmitBtn" type="button" disabled>Зафиксировать выбор</button>
              <button className="button hidden" id="v3NextBtn" type="button">Следующий VOD</button>
            </div>
            <p className="error hidden" id="v3ValidationError" role="alert"></p>
          </div>
          <div className="gate-result hidden" id="v3GateSummary" aria-live="polite"></div>
        </section>

        <section className="panel setup" id="setupPanel" aria-labelledby="setupTitle">
          <div className="section-head">
            <div>
              <span className="eyebrow">Новая проверка</span>
              <h2 id="setupTitle">Подготовить полный пул</h2>
            </div>
            <span className="model-pill" id="modelPill">Проверяю модель…</span>
          </div>
          <div className="setup-grid">
            <div className="field field--wide">
              <label htmlFor="vodUrl">Ссылка на Twitch VOD</label>
              <input id="vodUrl" type="url" autoComplete="off" spellCheck="false" placeholder="https://www.twitch.tv/videos/1234567890" />
            </div>
            <div className="field">
              <label htmlFor="labelSource">Роль данных</label>
              <select id="labelSource">
                <option value="training">Training (Обучение)</option>
                <option value="validation">Validation (Проверка)</option>
                <option value="test">Одноразовый test</option>
              </select>
            </div>
            <button className="button button--primary" id="startBtn" type="button">Подготовить 40 клипов</button>
          </div>
          <input id="signalMode" type="hidden" defaultValue="early" />
          <div className="fixed-params" data-api="/api/model-comparison/jobs" aria-label="Параметры запуска">
            <span><b>40</b> кандидатов</span>
            <span><b>10</b> в наборе</span>
            <span><b>720p</b> превью</span>
            <span id="contextAvailability"><b>early</b> без Twitch Clips</span>
          </div>
          <p className="privacy-note">Модель не сканирует видео вместо основного алгоритма: оба рейтинга получают общий пул. Если VOD уже участвовал в обучении, его нужно использовать только для диагностики, а не как test.</p>
          <p className="error hidden" id="formError" role="alert"></p>
        </section>

        <section className="panel progress-panel hidden" id="progressPanel" aria-live="polite">
          <div className="progress-head">
            <div>
              <span className="eyebrow">Подготовка</span>
              <h2 id="progressTitle">Анализирую VOD</h2>
            </div>
            <strong id="progressValue">0 / 40</strong>
          </div>
          <div className="progress-track" aria-hidden="true"><i id="progressBar"></i></div>
          <p id="progressText">Ищу чатовые пики и формирую кандидатов…</p>
          <details><summary>Технический журнал</summary><pre id="log"></pre></details>
        </section>

        <section className="review hidden" id="reviewSection" aria-labelledby="reviewTitle">
          <div className="review-toolbar">
            <div>
              <span className="eyebrow" id="reviewVod">VOD</span>
              <h2 id="reviewTitle">Оцените каждый доступный клип</h2>
            </div>
            <div className="review-progress">
              <b id="ratedCount">0 из 0</b>
              <span>оценено</span>
            </div>
          </div>
          <div className="legend" aria-label="Шкала оценки">
            <span><b>0</b> не публиковать</span>
            <span><b>1</b> слабый клип</span>
            <span><b>2</b> хороший</span>
            <span><b>3</b> очень сильный</span>
            <span><b>I</b> технически сломан</span>
          </div>
          <p className="privacy-note">Порядок, score и источник скрыты. Отсутствие звука отмечайте как <b>invalid</b>, а не нулём.</p>
          <div className="review-grid" id="reviewGrid"></div>
          <div className="sticky-review-bar">
            <span id="draftHint">Оценки сохраняются автоматически</span>
            <button className="button" id="toCompareBtn" type="button" disabled>Перейти к сравнению A/B</button>
          </div>
        </section>

        <section className="panel compare hidden" id="compareSection" aria-labelledby="compareTitle">
          <div className="section-head">
            <div>
              <span className="eyebrow">Слепое сравнение</span>
              <h2 id="compareTitle">Какой top-10 лучше?</h2>
              <p>Названия алгоритмов всё ещё скрыты. Оценки отдельных клипов уже зафиксированы в черновике.</p>
            </div>
          </div>
          <div className="sets">
            <section className="set"><h3>Набор A</h3><div id="setA" className="set__grid"></div></section>
            <section className="set"><h3>Набор B</h3><div id="setB" className="set__grid"></div></section>
          </div>
          <fieldset className="choice">
            <legend>Итоговый выбор</legend>
            <label><input type="radio" name="overall" defaultValue="A" /><span>A лучше</span></label>
            <label><input type="radio" name="overall" defaultValue="tie" /><span>Примерно одинаково</span></label>
            <label><input type="radio" name="overall" defaultValue="B" /><span>B лучше</span></label>
          </fieldset>
          <div className="submit-row">
            <button className="button button--ghost" id="backToReviewBtn" type="button">Вернуться к клипам</button>
            <button className="button button--primary" id="submitBtn" type="button" disabled>Отправить и раскрыть</button>
          </div>
          <p className="error hidden" id="submitError" role="alert"></p>
        </section>

        <section className="reveal hidden" id="revealSection" aria-labelledby="revealTitle">
          <div className="reveal-hero">
            <span className="eyebrow">Результат сохранён</span>
            <h2 id="revealTitle">Алгоритмы раскрыты</h2>
            <p id="revealSummary"></p>
            <button className="button" id="newRunBtn" type="button" style={{ marginTop: '16px' }}>Начать новую проверку</button>
          </div>
          <div className="metric-grid" id="metricGrid"></div>
          <section className="panel disagreements hidden" id="disagreementSection">
            <div className="section-head">
              <div>
                <span className="eyebrow">Главные расхождения</span>
                <h2>Где рейтинги не согласились</h2>
                <p>Не больше шести наиболее важных отличий top-10, отсортированных по вашей оценке.</p>
              </div>
            </div>
            <div className="disagreement-grid" id="disagreementGrid"></div>
          </section>
          <div className="sets sets--revealed">
            <section className="set"><h3 id="revealedATitle">Набор A</h3><div id="revealedA" className="set__grid"></div></section>
            <section className="set"><h3 id="revealedBTitle">Набор B</h3><div id="revealedB" className="set__grid"></div></section>
          </div>
          <section className="panel missed">
            <div className="section-head">
              <div>
                <span className="eyebrow">Recall-аудит</span>
                <h2>Есть хороший момент вне этих 40?</h2>
                <p>Добавьте его — так мы отделим ошибку генератора кандидатов от ошибки ранжирования.</p>
              </div>
            </div>
            <div className="missed-grid">
              <label>Таймкод, сек<input id="missedEvent" type="number" min="0" step="1" placeholder="5420" /></label>
              <label>Начало, сек<input id="missedStart" type="number" min="0" step="1" placeholder="необязательно" /></label>
              <label>Конец, сек<input id="missedEnd" type="number" min="0" step="1" placeholder="необязательно" /></label>
              <label>Оценка<select id="missedGrade"><option value="2">2 — хороший</option><option value="3">3 — очень сильный</option></select></label>
              <label className="field--wide">Ссылка / заметка<input id="missedNote" placeholder="TikTok, Twitch Clip или пояснение" /></label>
              <button className="button" id="saveMissedBtn" type="button">Добавить момент</button>
            </div>
            <p className="notice hidden" id="missedResult"></p>
          </section>
        </section>
      </main>

      <template
        id="reviewCardTemplate"
        dangerouslySetInnerHTML={{
          __html: `<article class="clip-card"><div class="clip-card__head"><span class="clip-number"></span><span class="clip-time"></span></div><div class="video-frame"><video controls preload="metadata"></video><div class="video-state"></div></div><div class="grade-row" role="group" aria-label="Оценка клипа"></div><details class="details"><summary>Тип, проблемы и границы</summary><div class="details__body"></div></details></article>`
        }}
      />
    </div>
  );
}
