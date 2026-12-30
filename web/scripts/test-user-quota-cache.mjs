// Offline Node 24+ contract test. Exercises the real cache with deferred
// response bodies and fake storage; never connects to Supabase or a server.
import assert from "node:assert/strict";
import { registerHooks } from "node:module";
import test from "node:test";

const quotaUrl = new URL("../src/lib/user-quota-client.ts", import.meta.url);
const onboardingUrl = new URL("../src/lib/trial-onboarding.ts", import.meta.url);
const fakeHf = "data:text/javascript," + encodeURIComponent(
  "export const hfAuthFetch = (...args) => globalThis.__quotaTestFetch(...args);",
);
const hooks = registerHooks({
  resolve(specifier, context, nextResolve) {
    if (specifier === "@/lib/hf-browser-client") return { url: fakeHf, shortCircuit: true };
    if (specifier === "@/lib/trial-onboarding") return { url: onboardingUrl.href, shortCircuit: true };
    return nextResolve(specifier, context);
  },
});
const { fetchUserQuotaCached, invalidateUserQuotaCache, replacementUserQuota } = await import(quotaUrl);
hooks.deregister();

class MemoryStorage {
  #items = new Map();
  get length() { return this.#items.size; }
  key(index) { return [...this.#items.keys()][index] ?? null; }
  getItem(key) { return this.#items.get(key) ?? null; }
  setItem(key, value) { this.#items.set(key, String(value)); }
  removeItem(key) { this.#items.delete(key); }
}

const browser = Object.assign(new EventTarget(), {
  sessionStorage: new MemoryStorage(),
  localStorage: new MemoryStorage(),
});
globalThis.window = browser;
const prefix = "egxbots_user_quota_v2:";
const free = { ok: true, plan: { is_pro: false, trial_eligible: true } };
const trial = { ok: true, plan: { is_pro: true, is_trial: true, has_chat_pro: true } };
const paid = { ok: true, plan: { is_pro: true, has_chat_pro: false } };
const readStored = (owner, storage = browser.sessionStorage) =>
  JSON.parse(storage.getItem(prefix + owner) || "null")?.data;
const makeDeferred = () => Promise.withResolvers();
function fakeUpstream() {
  const calls = [];
  globalThis.__quotaTestFetch = (path, init, opts) => {
    assert.equal(path, "/api/user/quota");
    assert.equal(init.cache, "no-store");
    assert.equal(opts.requireToken, true);
    const call = makeDeferred();
    calls.push(call);
    return call.promise;
  };
  return calls;
}
function response(value) {
  return { ok: true, json: async () => value };
}
async function waitForCalls(calls, count) {
  for (let i = 0; i < 10 && calls.length < count; i++) await Promise.resolve();
  assert.equal(calls.length, count);
}

test("a cached normal GET is deduplicated by owner", async () => {
  const calls = fakeUpstream();
  const first = fetchUserQuotaCached("coalesced");
  const second = fetchUserQuotaCached("coalesced");
  await waitForCalls(calls, 1);
  calls[0].resolve(response(free));
  assert.deepEqual(await Promise.all([first, second]), [free, free]);
  assert.deepEqual(await fetchUserQuotaCached("coalesced"), free);
  assert.equal(calls.length, 1);
});

test("post-activation refresh defeats an older Free response still parsing", async () => {
  const calls = fakeUpstream();
  const stale = fetchUserQuotaCached("after-trial");
  await waitForCalls(calls, 1);
  const body = makeDeferred();
  const parsing = makeDeferred();
  calls[0].resolve({ ok: true, json: () => { parsing.resolve(); return body.promise; } });
  await parsing.promise;
  invalidateUserQuotaCache("after-trial");
  const fresh = fetchUserQuotaCached("after-trial");
  await waitForCalls(calls, 2);
  calls[1].resolve(response(trial));
  assert.deepEqual(await fresh, trial);
  body.resolve(free);
  assert.equal(await stale, null);
  assert.deepEqual(await fetchUserQuotaCached("after-trial"), trial);
  assert.deepEqual(await replacementUserQuota("after-trial"), trial);
  assert.equal(await replacementUserQuota("other-account"), null);
  assert.deepEqual(readStored("after-trial"), trial);
  assert.deepEqual(readStored("after-trial", browser.localStorage), trial);
  assert.equal(browser.localStorage.getItem("egx_pro_active"), "true");
  assert.equal(browser.localStorage.getItem("egx_chat_pro_active"), "true");
});

test("superseded rejection cannot remove a newer pending request", async () => {
  const calls = fakeUpstream();
  const stale = fetchUserQuotaCached("refresh-in-flight");
  await waitForCalls(calls, 1);
  const current = fetchUserQuotaCached("refresh-in-flight", { force: true });
  await waitForCalls(calls, 2);
  calls[0].reject(new Error("old network error"));
  assert.equal(await stale, null);
  const joining = fetchUserQuotaCached("refresh-in-flight");
  const replacement = replacementUserQuota("refresh-in-flight");
  await Promise.resolve();
  assert.equal(calls.length, 2);
  calls[1].resolve(response(paid));
  assert.deepEqual(await Promise.all([current, joining]), [paid, paid]);
  assert.deepEqual(await replacement, paid);
});

test("global entitlement invalidation stops outstanding replies from repopulating storage", async () => {
  const calls = fakeUpstream();
  const stale = fetchUserQuotaCached("invalidated-all");
  await waitForCalls(calls, 1);
  browser.dispatchEvent(new Event("egx:entitlements-updated"));
  calls[0].resolve(response(trial));
  assert.equal(await stale, null);
  assert.equal(readStored("invalidated-all"), undefined);
  assert.equal(readStored("invalidated-all", browser.localStorage), undefined);
});

test("local sign-out does not allow a stale Pro reply to restore the flags", async () => {
  const calls = fakeUpstream();
  const old = fetchUserQuotaCached("previous-account");
  await waitForCalls(calls, 1);
  browser.localStorage.removeItem("egx_pro_active");
  browser.localStorage.removeItem("egx_chat_pro_active");
  browser.dispatchEvent(new Event("artoro-local-signout"));
  calls[0].resolve(response(trial));
  assert.equal(await old, null);
  assert.equal(readStored("previous-account"), undefined);
  assert.equal(browser.localStorage.getItem("egx_pro_active"), null);
  assert.equal(browser.localStorage.getItem("egx_chat_pro_active"), null);
});
