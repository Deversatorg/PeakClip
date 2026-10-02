const { test } = require('node:test');
const assert = require('node:assert/strict');
const { pathToFileURL } = require('node:url');
const path = require('node:path');

const file = path.join(__dirname, '../../frontend/src/components/auth/inviteLink.js');
const load = () => import(pathToFileURL(file).href);

test('new invitation link opens signup without sending token in the request path', async () => {
  const { readInviteLink } = await load();
  const result = readInviteLink('https://peakclip.example/signup#invite=secret&email=a%2Bb%40example.com');
  assert.deepEqual(result, {
    invite: 'secret', email: 'a+b@example.com', cleanUrl: '/signup',
  });
});

test('old query invitation is accepted and removed while unrelated URL parts stay', async () => {
  const { readInviteLink } = await load();
  const result = readInviteLink('https://peakclip.example/signup?invite=secret&email=a%40example.com&lang=ru#section=x');
  assert.deepEqual(result, {
    invite: 'secret', email: 'a@example.com', cleanUrl: '/signup?lang=ru#section=x',
  });
  assert.equal(readInviteLink('https://peakclip.example/signup?lang=ru'), null);
});
