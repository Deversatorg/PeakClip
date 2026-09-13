// Запуск: node --test tests/test_title_overlay.cjs
//
// Живое превью заголовка обязано ломать текст на строки ровно так же, как это
// сделает прожиг: иначе автор правит название, видит две ровные строки, а в
// видео получает три или перекос.
//
// Список случаев общий с питоновской стороной — fixtures/title_overlay_cases.json,
// его же читает app/tests/test_title_style.py. Разница только в склейке: в ASS
// строки разделяет \N, в превью обычный перевод строки.
const { test, before } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { pathToFileURL } = require('node:url');

const SRC = path.join(__dirname, '../../frontend/src');
const CASES = JSON.parse(
  fs.readFileSync(path.join(__dirname, 'fixtures/title_overlay_cases.json'), 'utf8')).cases;

let formatTitleForOverlay;
before(async () => {
  ({ formatTitleForOverlay } = await import(pathToFileURL(path.join(SRC, 'titleOverlay.js')).href));
});

test('раскладка совпадает с той, что уйдёт в кадр', () => {
  assert.ok(CASES.length > 0, 'фикстура пуста');
  for (const item of CASES) {
    assert.equal(formatTitleForOverlay(item.title), item.lines.join('\n'),
      `заголовок ${JSON.stringify(item.title)} лёг не так, как ляжет в видео`);
  }
});

test('пустое название не рисует пустую плашку', () => {
  assert.equal(formatTitleForOverlay(''), '');
  assert.equal(formatTitleForOverlay('   '), '');
  assert.equal(formatTitleForOverlay(null), '');
  assert.equal(formatTitleForOverlay(undefined), '');
});

test('короткое название остаётся одной строкой, длинное ломается надвое', () => {
  assert.equal(formatTitleForOverlay('Финал'), 'ФИНАЛ');
  const long = formatTitleForOverlay('Мелстрой теперь покоряет нарезки твича');
  assert.equal(long.split('\n').length, 2, 'длинный заголовок должен лечь в две строки');
  // Строки должны быть сопоставимы по длине: смысл разбиения в балансе, иначе
  // получится «одно слово сверху, шесть снизу».
  const [first, second] = long.split('\n');
  assert.ok(Math.abs(first.length - second.length) <= Math.max(first.length, second.length) * 0.5,
    `строки разошлись по длине: ${JSON.stringify([first, second])}`);
});

// --- пересчёт ручек в переменные превью --------------------------------------
// Числа в ASS заданы в единицах холста: кегль долей ширины, обводка и тень —
// в тех же единицах. Превью обязано пересчитывать их так же, иначе ползунок
// двигает одно, а в кадр уходит другое.
let previewVars;
before(async () => {
  ({ previewVars } = await import(pathToFileURL(path.join(SRC, 'titleStyle.js')).href));
});

const BASE = 108;    // кегль профиля tiktok_classic в единицах холста
const PLAYER = 540;  // ширина плеера в карточке: ровно половина холста
const EM = 0.6402;   // коэффициент шрифта: ASS-кегль — это высота win-бокса

test('кегль переводится в пиксели кадра с поправкой на метрику шрифта', () => {
  // 108 единиц холста при плеере в половину холста дают 54px «по ASS», но
  // нарисованный глиф меньше: 108 × 0.6402 × 0.5 = 34.57px. Без поправки
  // превью рисовало текст в полтора раза крупнее кадра и переносило строку
  // там, где прожиг оставлял одну.
  const one = previewVars({ colour: '#FFFF00', size: 1, outline: 8, shadow: 3 },
                          BASE, PLAYER, 1080, EM);
  assert.equal(one['--title-size'], '34.57px');
  const bigger = previewVars({ colour: '#FFFF00', size: 1.5, outline: 8, shadow: 3 },
                             BASE, PLAYER, 1080, EM);
  assert.equal(bigger['--title-size'], '51.86px');
});

test('межстрочное расстояние равно кеглю, как в ASS', () => {
  const vars = previewVars({ colour: '#FFFF00', size: 1 }, BASE, PLAYER, 1080, EM);
  assert.equal(vars['--title-line'], '1.562', '1 / 0.6402');
});

test('обводка и тень — те же единицы холста, что в ASS', () => {
  const vars = previewVars({ colour: '#FFFF00', size: 1, outline: 8, shadow: 3 },
                           BASE, PLAYER, 1080, EM);
  assert.equal(vars['--title-stroke'], '4.00px', '8 единиц холста при масштабе 0.5');
  assert.equal(vars['--title-shadow'], '1.50px');
  // Кегль на них не влияет: в ASS обводка задана в единицах холста, а не в em.
  const big = previewVars({ colour: '#FFFF00', size: 1.8, outline: 8, shadow: 3 },
                          BASE, PLAYER, 1080, EM);
  assert.equal(big['--title-stroke'], '4.00px');
});

test('без измеренной ширины размеры не задаются и работают запасные значения CSS', () => {
  // Плеер вертикального клипа до загрузки метаданных ширины не имеет. Соврать
  // масштабом хуже, чем оставить запасные значения из таблицы стилей.
  const vars = previewVars({ colour: '#FFFF00', size: 1, outline: 8 }, BASE, null, 1080, EM);
  assert.equal('--title-size' in vars, false);
  assert.equal('--title-stroke' in vars, false);
  assert.equal(vars['--title-ink'], '#FFFF00', 'цвет от измерения не зависит');
});

test('подложка — ровная плашка со скруглением, обводка остаётся', () => {
  const plated = previewVars({
    colour: '#FFFF00', size: 1, outline: 10, shadow: 0,
    plate: true, plate_colour: '#101010', plate_alpha: 0.8, plate_radius: 24,
  }, BASE, PLAYER, 1080, EM);
  // Подложка рисуется отдельной фигурой, а не режимом BorderStyle=3, поэтому
  // текст сохраняет свою обводку — раньше её приходилось отдавать.
  assert.equal(plated['--title-stroke'], '5.00px');
  assert.equal(plated['--title-pad'], '8.64px 10.80px', 'поля — те же доли кегля, что в ASS');
  assert.equal(plated['--title-radius'], '12.00px', '24 единицы холста при масштабе 0.5');
  assert.equal(plated['--title-plate'], 'rgba(16, 16, 16, 0.8)');
});

test('без подложки фон прозрачный, скругления нет, цвет проходит как есть', () => {
  const vars = previewVars({ colour: '#FF3EA5', size: 1, outline: 8, shadow: 3 },
                           BASE, PLAYER, 1080, EM);
  assert.equal(vars['--title-plate'], 'transparent');
  assert.equal(vars['--title-pad'], '0px');
  assert.equal(vars['--title-radius'], '0px');
  assert.equal(vars['--title-ink'], '#FF3EA5');
});
