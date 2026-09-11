// Run with: node --test tests/test_training_preview.cjs
// The UI lives in ../frontend/src as ES modules; they are loaded with import().
const {test, before} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {pathToFileURL} = require('node:url');

const SRC = path.join(__dirname, '../../frontend/src');
const load = name => import(pathToFileURL(path.join(SRC, name)).href);
let bindTrainingPreview, clipCard;
let emptyTrainingRating, trainingRatingValue, setTrainingRating, serializeTrainingRating;
before(async () => {
  ({bindTrainingPreview} = await load('trainingPreview.js'));
  ({clipCard} = await load('training.js'));
  ({emptyTrainingRating, trainingRatingValue, setTrainingRating, serializeTrainingRating} =
    await load('trainingRating.js'));
});

function fixture(duration = 40, readyState = 1) {
  function element(extra = {}) {
    return Object.assign({
      listeners: {}, attributes: {},
      addEventListener(event, handler) { (this.listeners[event] ||= []).push(handler); },
      fire(event) { (this.listeners[event] || []).forEach(handler => handler()); },
      setAttribute(name, value) { this.attributes[name] = value; },
    }, extra);
  }
  const video = element({duration, readyState, currentTime: 0, paused: true, plays: 0,
    pause() { this.paused = true; },
    play() { this.paused = false; this.plays++; this.fire('play'); return Promise.resolve(); },
  });
  const quick = element({dataset: {preview: 'quick'}});
  const full = element({dataset: {preview: 'full'}});
  const status = {};
  const controls = {querySelectorAll: () => [quick, full], querySelector: () => status};
  bindTrainingPreview(video, controls, {start: 4, end: 16});
  return {video, quick, full, status};
}

test('initial window starts around event without autoplay, and pauses at its end', () => {
  const {video, status} = fixture();
  assert.equal(video.currentTime, 4);
  assert.equal(video.plays, 0);
  assert.match(status.textContent, /12 с/);
  video.play(); video.currentTime = 16.2; video.fire('timeupdate');
  assert.equal(video.currentTime, 16);
  assert.equal(video.paused, true);
  video.play();
  assert.equal(video.currentTime, 4);
});

test('full version restarts at zero, plays beyond quick bounds, and can return to quick', () => {
  const {video, full, quick} = fixture();
  full.fire('click');
  assert.equal(video.currentTime, 0);
  assert.equal(full.attributes['aria-pressed'], 'true');
  video.currentTime = 25; video.fire('timeupdate');
  assert.equal(video.paused, false);
  quick.fire('click');
  assert.equal(video.currentTime, 4);
  assert.equal(quick.attributes['aria-pressed'], 'true');
  video.currentTime = 1; video.fire('seeking');
  assert.equal(video.currentTime, 4);
  video.currentTime = 30; video.fire('seeking');
  assert.equal(video.paused, true);
  assert.equal(video.currentTime, 16);
});

test('late metadata and a shorter actual file are handled safely', () => {
  const {video, full, status} = fixture(7, 0);
  assert.equal(video.currentTime, 0);
  video.readyState = 1; video.fire('loadedmetadata');
  assert.equal(video.currentTime, 0);
  assert.match(status.textContent, /7 с/);
  full.fire('click');
  assert.equal(video.currentTime, 0);
  video.fire('error');
  assert.match(status.textContent, /не загрузилось/);
});

test('training page: active cards hide algorithm opinions; grades are saved as annotations', () => {
  const script = fs.readFileSync(path.join(SRC, 'training.js'), 'utf8');
  const page = fs.readFileSync(path.join(SRC, 'pages/TrainingPage.jsx'), 'utf8');
  const card = clipCard({run_id: 'r', selection: {mode: 'active12'}, candidates: {c: {
    selection_reason: 'model_top', rank_percentile: 0.9, time: '0:01:00',
  }}}, {candidate_id: 'c', url: '/files/test.mp4', duration_s: 40, quick_preview: {start: 4, end: 16}}, 0);
  assert.match(card, /Полная версия/);
  assert.match(card, /#t=4/);
  for (const value of ['0', '1', '2', '3', 'invalid']) assert.match(card, new RegExp(`value="${value}"`));
  assert.doesNotMatch(card, /value="approve"|value="reject"|value="skip"/);
  assert.match(script, /\/annotations/);
  assert.doesNotMatch(script, /\/labels`/);
  assert.doesNotMatch(card, /Альтернативный кандидат|chat 90%/);
  // Defaults sit on the <select> itself: React ignores them on <option>.
  assert.match(page, /<select id="selectionMode" defaultValue="active12">/);
  assert.match(page, /<select id="previewCount" defaultValue="12"/);
  assert.match(page, /<select id="candidateCount" defaultValue="40">/);
  assert.match(page, /<select id="maxDuration" defaultValue="40">/);
  assert.doesNotMatch(page, /<option[^>]*defaultValue/);
  assert.match(script, /selection_mode:\$\('selectionMode'\)\.value/);
});

test('all four grades survive serialization, including zero; invalid is not a numeric zero', () => {
  const rating = emptyTrainingRating();
  assert.equal(trainingRatingValue(rating), '');
  assert.throws(() => serializeTrainingRating('c', rating));
  for (const grade of [0, 1, 2, 3]) {
    setTrainingRating(rating, String(grade));
    assert.equal(trainingRatingValue(rating), String(grade));
    assert.equal(serializeTrainingRating('c', rating).relevance, grade);
    assert.equal(rating.review_status, 'graded');
  }
  setTrainingRating(rating, 'invalid');
  assert.equal(trainingRatingValue(rating), 'invalid');
  assert.equal(rating.relevance, null);
  assert.deepEqual(rating.issue_tags, ['technical_error']);
  setTrainingRating(rating, '0');
  assert.equal(rating.review_status, 'graded');
  assert.equal(rating.relevance, 0);
  assert.deepEqual(rating.issue_tags, []);
});

test('DB metadata and legacy flags cannot leak into the graded save payload', () => {
  const rating = {...emptyTrainingRating(), relevance: 3, sample_weight: 0.5,
    label_schema_version: 'legacy-binary-v1', verdict: 'approve', label_source: 'test',
    moment_types: ['humor'], note: 'отличный момент', start_delta: -2};
  const serialized = serializeTrainingRating('c', rating);
  for (const key of ['sample_weight', 'label_schema_version', 'verdict', 'label_source']) {
    assert.equal(Object.hasOwn(serialized, key), false);
  }
  assert.equal(serialized.start_delta, -2);
  assert.deepEqual(serialized.moment_types, ['humor']);
  for (const value of ['approve', 'reject', 'skip', '4', '10', '']) {
    assert.throws(() => setTrainingRating(rating, value));
  }
});
