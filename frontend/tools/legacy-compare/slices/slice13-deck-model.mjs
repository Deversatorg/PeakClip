/* Этап 5, порция 5.5а: модель колоды (features/clips/deckModel).

   Что сверяется: stablePart, fileIdOf, clipSignature и groupHead. Старая
   сторона — legacy.js на 9b76722 (конец 5.4). groupHead там принимала словарь
   страницы и звала t(tr, …); в модуле она принимает функцию перевода. Обе
   стороны переводят из одного и того же словаря случая.

   Входы: ссылки с запросом и без, пустые, не строки; клипы со случайными
   полями подписи (числа, строки, объекты оформления и цвета, null, мусор),
   files с вертикалью и без; группы chat и ml с разными количествами и словарём,
   где ключа нет, где он пустой и где в переводе {n} стоит в другом месте. */

const urls = r => r.pick([undefined, null, '', '/files/a.mp4', '/files/a.mp4?sig=1&t=2', 'https://s3/x.mp4?X-Amz=abc',
  '?only=query', 'no-query', 0, 5])

function clip(r) {
  const c = {}
  const maybe = (name, values) => { if (r.chance(0.7)) c[name] = r.pick(values) }
  maybe('url', [urls(r)]); maybe('vertical_url', [urls(r)]); maybe('subtitle_url', [urls(r)])
  maybe('vertical_mode', ['crop', 'split', 'blur', '', null])
  maybe('vertical_confidence', [0, 0.4, 0.97, null, '0.5'])
  maybe('vertical_template', ['center', 'face', null, ''])
  maybe('vertical_reason', ['ok', 'no_face', null])
  maybe('subtitle_style', ['tiktok_classic', 'marker_box', null, ''])
  maybe('subtitle_lines', [0, 3, null, '2'])
  maybe('duration_s', [0, 15, 45.5, null, 'x'])
  maybe('event_time', ['0:05:00', 300, null, ''])
  maybe('boundary_source', ['chat', 'audio', null])
  maybe('chat_rank', [1, 2, null, undefined, 0])
  maybe('ml_rank', [1, 3, null])
  maybe('title_style', [null, undefined, { size: 1.2 }, { mode: 'intro', color: '#fff' }, 'raw'])
  maybe('color_grade', [null, { brightness: 0.2 }, '{"contrast":1.3}', 0])
  maybe('title', ['Название', '', null, 'A & B <c>'])
  maybe('clip', ['clip_001.mp4', '', null])
  maybe('restorable', [true, false, null, 1, ''])
  maybe('files', [undefined, null, {}, { vertical: 'v1' }, { horizontal: 'h1' }, { vertical: 'v1', horizontal: 'h1' },
    { vertical: '', horizontal: 'h2' }])
  return c
}

const dictionary = r => r.pick([
  {},
  { js_group_chat: 'Chat top {n}', js_group_chat_note: 'Strongest chat peaks.' },
  { js_group_ml: '{n} ML picks', js_group_ml_note: '' },
  { js_group_chat: '', js_group_ml: 'ML {n} {n}' },
])

export default {
  id: 13, title: 'модель колоды (features/clips/deckModel)', base: '9b76722',
  modules: [],
  // С 6.6г-б раскладка результатов импортирует модель напрямую: legacy.js
  // оставил только обёртку renderClips для других срезов.
  directModules: ['features/clips/deckModel.ts'],
  functions: ['stablePart', 'fileIdOf', 'clipSignature', 'groupHead'],
  oldConsts: ['GROUP_TEXT'],
  stubs() {
    // Перевод страницы в старом legacy.js: словарь тот, что передан, иначе запасной текст.
    return { t: (/** @type {any} */ tr, /** @type {string} */ key, /** @type {string} */ fallback) =>
      (tr && tr[key]) || fallback }
  },
  cases: {
    stablePart(r) { return { args: [urls(r)] } },
    fileIdOf(r) { return { args: [clip(r)] } },
    clipSignature(r) { return { args: [clip(r)] } },
    groupHead(r, env) {
      const tr = dictionary(r)
      const source = r.pick(['chat', 'ml'])
      const count = r.pick([0, 1, 2, 5, 12])
      const translate = (/** @type {string} */ key, /** @type {string} */ fallback) => tr[key] || fallback
      // Аргументы у сторон разные по форме (словарь и функция перевода) и
      // функцией не меняются — после вызова их не сравниваем (watch: null).
      return { args: env.side === 'old' ? [tr, source, count] : [translate, source, count], input: { tr, source, count }, watch: null }
    },
  },
  mutations: [
    { id: 'deck-signature-keeps-query', file: 'features/clips/deckModel.ts',
      from: "return ((url as string) || '').split('?')[0]!", to: "return (url as string) || ''" },
    { id: 'deck-signature-drops-restorable', file: 'features/clips/deckModel.ts',
      from: "c.title || c.clip || '', !!c.restorable].join('|')", to: "c.title || c.clip || ''].join('|')" },
    { id: 'deck-file-prefers-horizontal', file: 'features/clips/deckModel.ts',
      from: 'return files.vertical || files.horizontal', to: 'return files.horizontal || files.vertical' },
    { id: 'deck-group-count-ignored', file: 'features/clips/deckModel.ts',
      from: ".replace('{n}', String(count))", to: ".replace('{n}', '?')" },
  ],
}
