
/* Лента возможностей под первым экраном. Английский здесь намеренно — это
   акцентная метка, как HOW IT WORKS; лента aria-hidden и читалке не нужна.

   Цвет пункта — его смысл, по ролям палитры (index.css, :root): синий —
   данные на входе (откуда берём), красный — реакция зрителей (по чему
   ищем), кислотный — действие (как режем), розовый — готовое видео (что
   отдаём). Раньше четыре цвета шли по кругу и ничего не значили.

   В ленте только то, что продукт действительно делает. «Local-first» и
   «.srt included» убраны: сервис считает на сервере, а субтитры пайплайн
   пишет в .ass. */
const ITEMS = [
  ['Source', 'Twitch VOD', 'data'],
  ['Source', 'YouTube', 'data'],
  ['Signal', 'Chat spikes', 'signal'],
  ['Signal', 'Most replayed', 'signal'],
  ['Cut', 'Frame-accurate', 'accent'],
  ['Format', '9:16 vertical', 'output'],
  ['Subtitles', 'Burned in', 'output'],
  ['Titles', 'Auto-written', 'output'],
];

export default function Ticker() {
  // Набор идёт дважды подряд: ряд едет на -50%, и второй набор встаёт ровно
  // на место первого — шов незаметен.
  const row = ITEMS.concat(ITEMS);
  return (
    <div className="ticker" aria-hidden="true">
      <div className="ticker__row">
        {row.map(([kind, value, tone], i) => (
          <span className={`ticker__item ticker__item--${tone}`} key={i}>
            <span className="ticker__kind">{kind}</span>
            <span className="ticker__value">{value}</span>
            {/* Разделитель — знак Peakclip в миниатюре: четыре столбика
                 тех же цветов и в том же порядке, что в шапке. Сдвиг фазы
                 у каждого свой, иначе шестнадцать эквалайзеров прыгали бы
                 строем. */}
            <span className="ticker__eq" style={{ '--n': i % 5 }}>
              <i /><i /><i /><i />
            </span>
          </span>
        ))}
      </div>
    </div>
  );
}
