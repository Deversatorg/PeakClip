const { test, before } = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const { pathToFileURL } = require('node:url');

let api;
before(async () => {
  const src = path.join(__dirname, '../../frontend/src/colorGrade.js');
  api = await import(pathToFileURL(src).href);
});

test('цветокор сериализует только известные числовые поля', () => {
  assert.deepEqual(api.pickColorGrade({ brightness: 0.1, contrast: 1.2,
    saturation: 0.8, gamma: 1.1, extra: 99 }), {
    brightness: 0.1, contrast: 1.2, saturation: 0.8, gamma: 1.1,
  });
});

test('у уже вшитого цветокора нейтральный относительный preview', () => {
  const grade = { brightness: 0.1, contrast: 1.3, saturation: 1.2, gamma: 0.9 };
  assert.equal(api.previewFilter(grade, grade),
    'brightness(1.000) contrast(1.000) saturate(1.000)');
});

test('сохранённый JSON снова становится настройками карточки', () => {
  assert.deepEqual(api.parseColorGrade('{"brightness":0.2,"contrast":1.1}'),
    { brightness: 0.2, contrast: 1.1 });
});
