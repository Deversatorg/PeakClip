// Запуск: node --test app/tests/test_framing_burn_regression.cjs
//
// Проверка сохранения ссылки на исходный 16:9 клип при перерендере кадрирования,
// переключении версий и последующей правке заголовка, а также восстановления
// повреждённых карточек и валидации ссылок перед отправкой запросов.

const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const SRC_PATH = path.join(__dirname, '../../frontend/src/legacy.js');
const src = fs.readFileSync(SRC_PATH, 'utf8');

function createSandbox() {
  const sandbox = {
    console,
    CLIP_STORE: new Map(),
    titleStyles: new Map(),
    colorGrades: new Map(),
    framingStates: new Map(),
    currentTr: () => ({}),
    t: (tr, key, def) => (tr && tr[key]) || def,
    esc: (s) => (s ? String(s).replace(/"/g, '&quot;') : ''),
    mediaUrl: (u) => u,
    clipDomKey: (c, i) => (c && (c.candidate_id || c.clip)) ? 'k_' + (c.candidate_id || c.clip) : 'i' + i,
    downloadName: (t, u) => (t || 'clip') + '.mp4',
    applyTitlePreview: () => {},
    applyColorPreview: () => {},
    syncTileTitle: (card) => {
      if (card && card._tile && card.querySelector) {
        const inp = card.querySelector('.clip__title-input');
        if (inp && card._tile.querySelector) {
          const name = card._tile.querySelector('.cliptile__name');
          if (name) name.textContent = inp.value;
        }
      }
    },
    markTileBurned: () => {},
    unmarkTileBurned: () => {},
    // Вкладка «Вставка» после прожига отмечает, что теперь вшито в файл
    // (legacy.js: settleFootage). Ссылкам клипа это не нужно.
    settleFootage: () => {},
    // Полоса «Версии» под плеером (legacy.js: setClipVersions) — ссылкам не нужна.
    setClipVersions: () => {},
    // Наложение субтитров в окне клипа (legacy.js: applySubtitlePreview) — ссылкам не нужно.
    applySubtitlePreview: () => {},
    // Отметка «что вшито в файл» для выбора перед скачиванием (legacy.js: markBaked).
    markBaked: () => {},
    burnTicker: () => () => {},
    pickStyle: () => 'tiktok_classic',
    pickColorGrade: () => null,
    framingState: (key) => {
      if (!sandbox.framingStates.has(key)) {
        sandbox.framingStates.set(key, { mode: 'auto' });
      }
      return sandbox.framingStates.get(key);
    },
    twinCards: (card) => card._twins || [],
  };

  const matchFn = (name) => {
    const start = src.indexOf('function ' + name);
    if (start === -1) throw new Error('Function not found in legacy.js: ' + name);
    let depth = 0;
    let idx = src.indexOf('{', start);
    for (let i = idx; i < src.length; i++) {
      if (src[i] === '{') depth++;
      else if (src[i] === '}') {
        depth--;
        if (depth === 0) return src.slice(start, i + 1);
      }
    }
    throw new Error('Could not parse function body: ' + name);
  };

  [
    'isNonEmptyString',
    'isValidClipUrl',
    'recoverClipUrl',
    'storeClipData',
    'applyBurnResult',
    'applyFramingResult'
  ].forEach(fn => {
    vm.runInNewContext(matchFn(fn), sandbox);
  });

  return sandbox;
}

function createCard(id, clipUrl, vertUrl, title = 'Тестовый клип', origUrl = null) {
  const field = {
    value: title,
    dataset: {
      clipId: id,
      url: clipUrl,
      origUrl: origUrl !== null ? origUrl : clipUrl,
      vurl: vertUrl,
      sub: '/files/test/clip.ass'
    }
  };
  const player = {
    src: vertUrl,
    currentTime: 1.5,
    paused: true,
    dataset: {},
    load() {},
    play() { return Promise.resolve(); }
  };
  const cta = { href: vertUrl, download: '' };
  const tileName = { textContent: title };
  const tile = {
    dataset: { clipKey: id },
    querySelector(s) {
      if (s === '.cliptile__name') return tileName;
      return null;
    }
  };
  const versionsContainer = {
    classList: {
      _classes: new Set(['hidden']),
      remove(c) { this._classes.delete(c); },
      add(c) { this._classes.add(c); },
      contains(c) { return this._classes.has(c); }
    }
  };
  const versionsPills = { innerHTML: '' };
  const badge = { textContent: '' };
  const files169 = {
    textContent: '16:9 оригинал',
    getAttribute(attr) { return attr === 'href' ? clipUrl : null; },
    href: clipUrl
  };
  const files916 = {
    textContent: '9:16 видео',
    getAttribute(attr) { return attr === 'href' ? vertUrl : null; },
    href: vertUrl
  };

  const card = {
    dataset: {
      clipKey: id,
      candidate: id
    },
    field,
    player,
    cta,
    _tile: tile,
    _twins: [],
    querySelector(sel) {
      if (sel === '.clip__title-input') return this.field;
      if (sel === '.clip__player') return this.player;
      if (sel === '.clip__cta a') return this.cta;
      if (sel === '.clip__versions-container') return versionsContainer;
      if (sel === '.clip__versions-pills') return versionsPills;
      if (sel === '[data-framing-badge]') return badge;
      return null;
    },
    querySelectorAll(sel) {
      if (sel === '.clip__files a') return [files169, files916];
      return [];
    }
  };

  return card;
}

test('isNonEmptyString и isValidClipUrl валидируют ссылки и блокируют мусор', () => {
  const sb = createSandbox();
  assert.equal(sb.isNonEmptyString('/files/run/clip.mp4'), true);
  assert.equal(sb.isNonEmptyString('https://s3.local/users/1/video.mp4'), true);
  assert.equal(sb.isNonEmptyString(''), false);
  assert.equal(sb.isNonEmptyString('   '), false);
  assert.equal(sb.isNonEmptyString(null), false);
  assert.equal(sb.isNonEmptyString(undefined), false);
  assert.equal(sb.isNonEmptyString('undefined'), false);
  assert.equal(sb.isNonEmptyString('null'), false);

  assert.equal(sb.isValidClipUrl('/files/run/clip%201.mp4'), true);
  assert.equal(sb.isValidClipUrl('undefined'), false);
  assert.equal(sb.isValidClipUrl('null'), false);
  assert.equal(sb.isValidClipUrl(''), false);
  assert.equal(sb.isValidClipUrl(undefined), false);
});

test('регрессия: ответ только с vertical_url сохраняет исходный dataset.url', () => {
  const sb = createSandbox();
  const card = createCard('c1', '/files/run/clip_1.mp4', '/files/run/clip_1_vertical.mp4');

  // Сервер при перерендере возвращает только vertical_url, version_id, versions
  const responseData = {
    ok: true,
    vertical_url: '/files/run/clip_1_vertical.v2.mp4?t=100',
    version_id: 'v2',
    versions: [
      { version_id: 'v1', active: false },
      { version_id: 'v2', active: true }
    ]
  };

  sb.applyBurnResult(card, responseData, 'Тестовый клип', {});

  assert.equal(card.field.dataset.url, '/files/run/clip_1.mp4',
    'исходный dataset.url НЕ должен затираться при отсутствии url в ответе');
  assert.equal(card.field.dataset.vurl, '/files/run/clip_1_vertical.v2.mp4?t=100',
    'vertical_url обязан обновиться на новую версию');
  assert.notEqual(card.field.dataset.url, 'undefined', 'dataset.url не должен стать "undefined"');
});

test('два последовательных перерендера одной карточки без перезагрузки страницы', () => {
  const sb = createSandbox();
  const card = createCard('c2', '/files/run/clip_2.mp4', '/files/run/clip_2_vertical.mp4');

  // Первый перерендер: получение версии v2
  sb.applyFramingResult(card, {
    ok: true,
    vertical_url: '/files/run/clip_2_vertical.v2.mp4?t=101',
    version_id: 'v2',
    mode: 'crop',
    template: 'crop',
    versions: [
      { version_id: 'v1', mode: 'auto', active: false },
      { version_id: 'v2', mode: 'crop', active: true }
    ]
  }, card.field.value, {});

  assert.equal(card.field.dataset.url, '/files/run/clip_2.mp4',
    'после 1-го перерендера исходный dataset.url сохранён');
  assert.equal(card.field.dataset.vurl, '/files/run/clip_2_vertical.v2.mp4?t=101');
  assert.equal(sb.framingState('c2').active_version, 'v2');

  // Второй перерендер на той же карточке без перезагрузки страницы: получение v3
  sb.applyFramingResult(card, {
    ok: true,
    vertical_url: '/files/run/clip_2_vertical.v3.mp4?t=102',
    version_id: 'v3',
    mode: 'smart',
    template: 'smart',
    versions: [
      { version_id: 'v1', mode: 'auto', active: false },
      { version_id: 'v2', mode: 'crop', active: false },
      { version_id: 'v3', mode: 'smart', active: true }
    ]
  }, card.field.value, {});

  assert.equal(card.field.dataset.url, '/files/run/clip_2.mp4',
    'после 2-го перерендера исходный dataset.url по-прежнему сохранён');
  assert.equal(card.field.dataset.vurl, '/files/run/clip_2_vertical.v3.mp4?t=102');
  assert.equal(sb.framingState('c2').active_version, 'v3');
});

test('переключение v1 -> v2 и третий перерендер сохраняют исходную ссылку', () => {
  const sb = createSandbox();
  const card = createCard('c3', '/files/run/clip_3.mp4', '/files/run/clip_3_vertical.mp4');

  // Предыдущие версии v1 и v2 уже были отрендерены
  // 1. Переключение v1 -> v2 (вызов applyFramingResult из switchCardVersion)
  sb.applyFramingResult(card, {
    ok: true,
    active_version: 'v2',
    version_id: 'v2',
    vertical_url: '/files/run/clip_3_vertical.mp4?t=200',
    versions: [
      { version_id: 'v1', mode: 'auto', active: false },
      { version_id: 'v2', mode: 'crop', active: true }
    ]
  }, card.field.value, {});

  assert.equal(card.field.dataset.url, '/files/run/clip_3.mp4',
    'при переключении версии на v2 исходный dataset.url сохранён');
  assert.equal(sb.framingState('c3').active_version, 'v2');

  // 2. Третий перерендер: получение версии v4 (например, в режиме blur)
  sb.applyFramingResult(card, {
    ok: true,
    vertical_url: '/files/run/clip_3_vertical.v4.mp4?t=201',
    version_id: 'v4',
    mode: 'blur',
    template: 'blur',
    versions: [
      { version_id: 'v1', mode: 'auto', active: false },
      { version_id: 'v2', mode: 'crop', active: false },
      { version_id: 'v4', mode: 'blur', active: true }
    ]
  }, card.field.value, {});

  assert.equal(card.field.dataset.url, '/files/run/clip_3.mp4',
    'после третьего перерендера исходный dataset.url сохранён');
  assert.equal(card.field.dataset.vurl, '/files/run/clip_3_vertical.v4.mp4?t=201');
  assert.equal(sb.framingState('c3').active_version, 'v4');
});

test('последующая правка заголовка и карточка того же клипа в другом представлении', () => {
  const sb = createSandbox();
  const cardChat = createCard('cand_4', '/files/run/clip_4.mp4', '/files/run/clip_4_vertical.v2.mp4', 'Заголовок Чат');
  const cardMl = createCard('cand_4', '/files/run/clip_4.mp4', '/files/run/clip_4_vertical.v2.mp4', 'Заголовок ML');

  cardChat._twins = [cardMl];
  cardMl._twins = [cardChat];

  // 1. Перерендер кадрирования на карточке Chat обновляет обе
  sb.applyFramingResult(cardChat, {
    ok: true,
    vertical_url: '/files/run/clip_4_vertical.v3.mp4?t=300',
    version_id: 'v3',
    versions: [{ version_id: 'v1' }, { version_id: 'v2' }, { version_id: 'v3' }]
  }, cardChat.field.value, {});

  sb.applyFramingResult(cardMl, {
    ok: true,
    vertical_url: '/files/run/clip_4_vertical.v3.mp4?t=300',
    version_id: 'v3',
    versions: [{ version_id: 'v1' }, { version_id: 'v2' }, { version_id: 'v3' }]
  }, cardChat.field.value, {});

  assert.equal(cardChat.field.dataset.url, '/files/run/clip_4.mp4');
  assert.equal(cardMl.field.dataset.url, '/files/run/clip_4.mp4');

  // 2. Последующая правка названия: burnSingleCard завершается успешно и зовёт applyBurnResult
  const newTitle = 'Новое проверенное название';
  cardChat.field.value = newTitle;

  const burnResult = {
    ok: true,
    url: '/files/run/clip_4.mp4',
    vertical_url: '/files/run/clip_4_vertical.v3.mp4?t=301',
    title: newTitle,
    restorable: true
  };

  [cardChat].concat(sb.twinCards(cardChat)).forEach(target => {
    sb.applyBurnResult(target, burnResult, newTitle, {});
  });

  assert.equal(cardChat.field.value, newTitle);
  assert.equal(cardMl.field.value, newTitle);
  assert.equal(cardChat.field.dataset.url, '/files/run/clip_4.mp4');
  assert.equal(cardMl.field.dataset.url, '/files/run/clip_4.mp4');
  assert.equal(cardChat._tile.querySelector('.cliptile__name').textContent, newTitle);
});

test('восстановление уже повреждённых карточек: строгая изоляция по run_id и запрет угадывания через _vertical', () => {
  const sb = createSandbox();

  // 1. Восстановление из data-orig-url
  const cardDamaged1 = createCard('c_dam_1', 'undefined', '/files/run/clip_5_vertical.mp4', 'Повреждённый 1', '/files/run/clip_5.mp4');
  assert.equal(sb.isValidClipUrl(cardDamaged1.field.dataset.url), false);
  const rec1 = sb.recoverClipUrl(cardDamaged1);
  assert.equal(rec1, '/files/run/clip_5.mp4');
  assert.equal(cardDamaged1.field.dataset.url, '/files/run/clip_5.mp4');

  // 2. Восстановление из парной карточки (twin)
  const cardDamaged2 = createCard('c_dam_2', '', '/files/run/clip_6_vertical.mp4', 'Повреждённый 2', '');
  const twinValid = createCard('c_dam_2', '/files/run/clip_6.mp4', '/files/run/clip_6_vertical.mp4');
  cardDamaged2._twins = [twinValid];
  const rec2 = sb.recoverClipUrl(cardDamaged2);
  assert.equal(rec2, '/files/run/clip_6.mp4');
  assert.equal(cardDamaged2.field.dataset.url, '/files/run/clip_6.mp4');

  // 3. Строгая изоляция CLIP_STORE по run_id и candidate_id (исключение коллизий одинаковых имен между разными прогонами)
  sb.storeClipData({
    run_id: 'run_A',
    candidate_id: 'cand_1',
    clip: 'clip_common_name.mp4',
    url: '/files/run_A/clip_common_name.mp4',
    vertical_url: '/files/run_A/clip_common_name_vertical.mp4'
  }, 0, 'run_A');

  sb.storeClipData({
    run_id: 'run_B',
    candidate_id: 'cand_1',
    clip: 'clip_common_name.mp4',
    url: '/files/run_B/clip_common_name.mp4',
    vertical_url: '/files/run_B/clip_common_name_vertical.mp4'
  }, 0, 'run_B');

  // Карточка из прогона B должна получить URL из run_B, а не из run_A
  const cardRunB = createCard('cand_1', 'null', '/files/run_B/clip_common_name_vertical.mp4', 'Клип B', 'null');
  cardRunB.dataset.runId = 'run_B';
  cardRunB.field.dataset.runId = 'run_B';
  const recRunB = sb.recoverClipUrl(cardRunB);
  assert.equal(recRunB, '/files/run_B/clip_common_name.mp4', 'восстанавливает URL именно из своего run_id');

  // Карточка из неизвестного прогона C не должна подтянуть чужие данные
  const cardRunC = createCard('cand_1', 'null', '/files/run_C/clip_common_name_vertical.mp4', 'Клип C', 'null');
  cardRunC.dataset.runId = 'run_C';
  cardRunC.field.dataset.runId = 'run_C';
  const recRunC = sb.recoverClipUrl(cardRunC);
  assert.equal(recRunC, null, 'не возвращает чужой URL при несовпадении run_id');

  // 4. ЗАПРЕТ УГАДЫВАНИЯ URL ЧЕРЕЗ УДАЛЕНИЕ _vertical:
  // Если у карточки есть только вертикальная ссылка (например, подписанный URL MinIO),
  // система НЕ ДОЛЖНА угадывать горизонтальную ссылку удалением _vertical
  const cardSignedMinio = createCard('cand_minio', 'undefined', 'https://minio.local/bucket/run_X/clip_1_vertical.mp4?token=xyz123', 'MinIO', '');
  cardSignedMinio.dataset.candidate = '';
  cardSignedMinio.dataset.clipKey = '';
  cardSignedMinio.querySelectorAll = () => [];
  const recSigned = sb.recoverClipUrl(cardSignedMinio);
  assert.equal(recSigned, null, 'угадывание ссылок удалением _vertical запрещено, возвращается null');

  // 5. Карточка без данных для восстановления возвращает null (пользователю предлагается обновить список)
  const cardHopeless = createCard('c_empty', 'undefined', '', 'Пустой', '');
  cardHopeless.querySelectorAll = () => [];
  cardHopeless.dataset.candidate = '';
  const recHopeless = sb.recoverClipUrl(cardHopeless);
  assert.equal(recHopeless, null, 'если достоверных данных нет, recoverClipUrl возвращает null');
});
