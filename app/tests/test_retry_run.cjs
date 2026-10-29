const { test } = require('node:test');
const assert = require('node:assert/strict');
const { pathToFileURL } = require('node:url');
const path = require('node:path');

const file = path.join(__dirname, '../../frontend/src/retryRun.js');

test('retry restoration accepts every run form platform', async () => {
  const { canRetryPlatform } = await import(pathToFileURL(file).href);
  for (const platform of ['twitch', 'youtube', 'kick']) {
    assert.equal(canRetryPlatform(platform), true, `${platform} should be retryable`);
  }
  assert.equal(canRetryPlatform('unknown'), false);
});
