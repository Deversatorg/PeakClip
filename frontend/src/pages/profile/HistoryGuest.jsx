import { Link } from 'react-router-dom';
import { openAuthInPlace } from '../../components/auth/openAuth';
import './HistoryGuest.css';

/* Экран истории для того, кто ещё не вошёл.

   Раньше здесь была общая заглушка профиля: заголовок, абзац, кнопка. Она
   отвечала на вопрос «почему пусто», но не на вопрос «а что я теряю» — а
   именно он у человека и есть, когда он нажал «Историю» и упёрся во вход.

   Поэтому справа показана сама история: лента клипов, какой она станет после
   первых прогонов. Лента листается сама — это и есть смысл раздела: список,
   который копится сам собой, пока вы нарезаете. Рисованная, потому что
   настоящих клипов у гостя нет, а подсовывать чужие под видом своих — обман.

   Движение — одно, ровное и медленное; при prefers-reduced-motion лента
   просто стоит (см. CSS), и экран читается целиком. */

// Строки ленты. Длительности настоящие по виду, но выдуманные: это рисунок
// того, как выглядит история, а не чьи-то клипы. Ширина полосок названия
// разная — иначе список читается как таблица, а не как список названий.
const ROWS = [
  { time: '0:34', title: 78, sub: 42 },
  { time: '0:21', title: 62, sub: 55 },
  { time: '0:48', title: 88, sub: 36 },
  { time: '0:29', title: 70, sub: 48 },
];

export default function HistoryGuest({ t }) {
  const text = t || ((_key, fallback) => fallback);
  // Лента едет вверх бесконечно, поэтому список в разметке продублирован: в
  // середине цикла второй экземпляр оказывается ровно на месте первого, и шва
  // не видно. Без дубля лента дёргалась бы в начало на глазах.
  const feed = [...ROWS, ...ROWS];

  return (
    <section className="hguest">
      <div className="hguest__copy">
        <span className="eyebrow eyebrow--data">
          {text('prof_tab_history', 'История клипов')}
        </span>
        <h1 className="hguest__title">
          {text('hguest_title', 'Ваши клипы будут ждать вас здесь')}
        </h1>
        <p className="hguest__lede">
          {text('hguest_lede',
            'История — это аккаунт: каждый прогон остаётся с датой, ссылками на готовые '
            + 'файлы и сроком хранения. Войдите, и она начнёт заполняться с первой нарезки.')}
        </p>

        <ul className="hguest__list">
          <li>{text('hguest_point_1', 'Клипы хранятся 7 дней и скачиваются по личной ссылке')}</li>
          <li>{text('hguest_point_2', 'Видно, откуда взят момент и каким методом выбран')}</li>
          <li>{text('hguest_point_3', 'Прогон продолжается, даже если закрыть вкладку')}</li>
        </ul>

        <div className="hguest__cta">
          {/* Окно входа — здесь же: после входа человек остаётся в истории,
              а не попадает на главную (/login открывает окно поверх неё). */}
          <Link className="btn" to="/login" onClick={(event) => openAuthInPlace(event, 'login')}>
            {text('acct_enter', 'Войти')}
          </Link>
          <Link className="btn btn--ghost" to="/signup"
                onClick={(event) => openAuthInPlace(event, 'signup')}>
            {text('acct_signup', 'Создать аккаунт')}
          </Link>
        </div>
        <p className="hguest__note">
          {text('hguest_note', 'Аккаунт бесплатный, нужен только адрес почты.')}
        </p>
      </div>

      {/* Картинка — украшение, а не сведения: текст слева говорит всё то же
          самое. Поэтому она скрыта от чтения с экрана целиком. */}
      <div className="hguest__art gcard sketchy" aria-hidden="true">
        <div className="hguest__panel">
          <span className="hguest__dot" />
          <span className="hguest__panel-line" />
        </div>
        <div className="hguest__feed">
          <div className="hguest__track">
            {feed.map((row, index) => (
              <div className="hguest__row" key={index}>
                <span className="hguest__thumb">
                  <b className="hguest__time">{row.time}</b>
                </span>
                <span className="hguest__lines">
                  <b style={{ width: `${row.title}%` }} />
                  <i style={{ width: `${row.sub}%` }} />
                </span>
              </div>
            ))}
          </div>
        </div>
      </div>
    </section>
  );
}
