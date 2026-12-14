const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { test } = require("node:test");

function worker() {
    const handlers = new Map();
    const shown = [];
    const opened = [];
    const source = fs.readFileSync(path.join(__dirname, "../public/artoro-push-sw.js"), "utf8");
    vm.runInNewContext(source, { URL, self: {
        addEventListener: (event, handler) => handlers.set(event, handler),
        registration: { showNotification: async (...args) => { shown.push(args); } },
        location: { origin: "https://egxbots.com" },
        clients: { matchAll: async () => [], openWindow: async (url) => { opened.push(url); } },
    } });
    return { handlers, shown, opened };
}

test("worker shows the pilot system notification and does not intercept site requests", async () => {
    const { handlers, shown } = worker();
    let pending;
    handlers.get("push")({
        data: { json: () => ({ kind: "artoro_android_test", body: "unexpected body" }) },
        waitUntil: (promise) => { pending = promise; },
    });
    await pending;
    assert.equal(handlers.has("fetch"), false);
    assert.equal(shown.length, 1);
    assert.equal(shown[0][0], "ARTORO");
    assert.equal(shown[0][1].tag, "artoro-android-test");
    assert.notEqual(shown[0][1].body, "unexpected body");
});

test("worker ignores bad/unrecognized push and test click opens the status page, not chat", async () => {
    const { handlers, shown, opened } = worker();
    handlers.get("push")({ data: { json: () => { throw new Error("bad payload"); } } });
    handlers.get("push")({ data: { json: () => ({ kind: "unknown" }) } });
    assert.equal(shown.length, 0);
    let pending;
    let closed = false;
    handlers.get("notificationclick")({
        notification: { tag: "artoro-android-test", close: () => { closed = true; } },
        waitUntil: (promise) => { pending = promise; },
    });
    await pending;
    assert.equal(closed, true);
    assert.deepEqual(opened, ["https://egxbots.com/profile/android-push"]);
});

test("clicking a local display diagnostic also opens the test screen", async () => {
    const { handlers, opened } = worker();
    let pending;
    handlers.get("notificationclick")({
        notification: { tag: "artoro-android-local-test", close() {} },
        waitUntil: (promise) => { pending = promise; },
    });
    await pending;
    assert.deepEqual(opened, ["https://egxbots.com/profile/android-push"]);
});
