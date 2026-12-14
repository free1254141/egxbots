const assert = require('node:assert/strict');
const { test } = require('node:test');
const { unstable_getResponseFromNextConfig } = require('next/experimental/testing/server');
const nextConfig = require('../next.config.js');

function resolve(path) {
  return unstable_getResponseFromNextConfig({
    url: new URL(path, 'https://egxbots.com').href,
    nextConfig,
  });
}

test('the installed Android APK opens Home without opening Chat', async () => {
  const response = await resolve('/chat?source=twa');
  assert.equal(response.status, 307);
  assert.equal(new URL(response.headers.get('location')).pathname, '/');
});

test('direct Chat links and the PWA launch still open Chat', async () => {
  for (const path of ['/chat', '/chat?source=pwa']) {
    const response = await resolve(path);
    assert.equal(response.status, 200);
    assert.equal(response.headers.get('location'), null);
  }
});

test('Trades HTML revalidates in the browser while retaining the Vercel CDN cache', async () => {
  const response = await resolve('/scanner/backtests?tab=bots');
  assert.match(response.headers.get('cache-control'), /max-age=0, must-revalidate/);
  assert.match(response.headers.get('vercel-cdn-cache-control'), /s-maxage=604800/);
});

test('Android launch revalidates both the redirect and Home, without changing regular web cache', async () => {
  const entry = await resolve('/chat?source=twa');
  const home = await resolve('/?source=twa');
  const release = await resolve('/artoro-release.json');
  for (const response of [entry, home, release]) {
    assert.equal(response.headers.get('vercel-cdn-cache-control'), 'public, s-maxage=15');
    assert.match(response.headers.get('cache-control'), /max-age=0, must-revalidate/);
  }
  const webHome = await resolve('/');
  assert.match(webHome.headers.get('vercel-cdn-cache-control'), /s-maxage=604800/);
});
