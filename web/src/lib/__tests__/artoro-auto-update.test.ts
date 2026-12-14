/** @jest-environment jsdom */
import { canReloadArtoro, isArtoroAndroid, watchArtoroRelease } from "../artoro-auto-update";

const current = "deployment_A";
const next = "deployment_B";
const mockFetch = jest.fn();
const originalFetch = globalThis.fetch;
const userAgent = Object.getOwnPropertyDescriptor(window.navigator, "userAgent");
let hidden = false;
let online = true;
let watcher: ReturnType<typeof watchArtoroRelease>;

function response(release: string) {
    return {
        ok: true,
        headers: { get: () => "application/json" },
        json: async () => ({ release }),
    };
}

beforeEach(() => {
    jest.useFakeTimers();
    mockFetch.mockReset().mockResolvedValue(response(next));
    globalThis.fetch = mockFetch;
    window.history.replaceState({}, "", "/?source=twa");
    window.sessionStorage.clear();
    document.body.innerHTML = "";
    hidden = false;
    online = true;
    watcher = undefined;
    Object.defineProperty(navigator, "userAgent", { configurable: true, value: "Mozilla/5.0 (Linux; Android 15) Chrome" });
    Object.defineProperty(navigator, "onLine", { configurable: true, get: () => online });
    Object.defineProperty(document, "hidden", { configurable: true, get: () => hidden });
});

afterEach(() => {
    watcher?.dispose();
    jest.useRealTimers();
    globalThis.fetch = originalFetch;
    if (userAgent) Object.defineProperty(navigator, "userAgent", userAgent);
    else Reflect.deleteProperty(navigator, "userAgent");
    Reflect.deleteProperty(navigator, "onLine");
    Reflect.deleteProperty(document, "hidden");
});

test("only ARTORO Android launches/referrers activate it, not desktop or Android's normal site", () => {
    const url = "https://egxbots.com/";
    expect(isArtoroAndroid(url, "", "Android", false)).toBe(false);
    expect(isArtoroAndroid(url + "?source=twa", "", "Desktop Chrome", false)).toBe(false);
    expect(isArtoroAndroid(url, "android-app://com.egxbots.artoro.evil", "Android", false)).toBe(false);
    expect(isArtoroAndroid(url, "android-app://com.egxbots.artoro/", "Android", false)).toBe(true);
    expect(isArtoroAndroid(url, "", "Android", true)).toBe(true);
});

test("no requests occur while idle, even if a newer version goes live", async () => {
    mockFetch.mockResolvedValueOnce(response(current));
    const reload = jest.fn();
    watcher = watchArtoroRelease(current, reload);
    await watcher!.check();
    expect(jest.getTimerCount()).toBe(0);
    await jest.advanceTimersByTimeAsync(60 * 60 * 1000);
    expect(mockFetch).toHaveBeenCalledTimes(1);
    expect(reload).not.toHaveBeenCalled();
    await watcher!.check();
    expect(mockFetch).toHaveBeenCalledTimes(2);
    expect(reload).toHaveBeenCalledTimes(1);
});

test("open, navigation and resume share the minute budget, including across reloads", async () => {
    mockFetch.mockResolvedValue(response(current));
    const reload = jest.fn();
    watcher = watchArtoroRelease(current, reload);
    await watcher!.check();
    expect(mockFetch).toHaveBeenCalledWith("/artoro-release.json", expect.objectContaining({
        cache: "no-cache", credentials: "omit", redirect: "error",
    }));
    window.history.replaceState({}, "", "/scanner/backtests?tab=bots");
    await watcher!.check();
    window.dispatchEvent(new Event("focus"));
    await jest.advanceTimersByTimeAsync(59_999);
    watcher!.dispose();
    watcher = watchArtoroRelease(current, reload);
    await watcher!.check();
    expect(mockFetch).toHaveBeenCalledTimes(1);
    await jest.advanceTimersByTimeAsync(1);
    await watcher!.check();
    expect(mockFetch).toHaveBeenCalledTimes(2);
});

test("a release is applied only once if the browser briefly reloads stale HTML", async () => {
    const reload = jest.fn();
    watcher = watchArtoroRelease(current, reload);
    await watcher!.check();
    expect(reload).toHaveBeenCalledTimes(1);
    watcher!.dispose();
    await jest.advanceTimersByTimeAsync(60_000);
    watcher = watchArtoroRelease(current, reload);
    await watcher!.check();
    expect(mockFetch).toHaveBeenCalledTimes(2);
    expect(reload).toHaveBeenCalledTimes(1);
});

test("does no work in background and rechecks when returning without manual refresh", async () => {
    const reload = jest.fn();
    hidden = true;
    watcher = watchArtoroRelease(current, reload);
    await watcher!.check();
    await jest.advanceTimersByTimeAsync(120_000);
    expect(mockFetch).not.toHaveBeenCalled();
    hidden = false;
    document.dispatchEvent(new Event("visibilitychange"));
    await jest.advanceTimersByTimeAsync(1);
    expect(reload).toHaveBeenCalledTimes(1);
});

test("chat, checkout, open drawers and editing fields are protected", async () => {
    const reload = jest.fn();
    window.history.replaceState({}, "", "/chat?source=twa");
    watcher = watchArtoroRelease(current, reload);
    await watcher!.check();
    expect(canReloadArtoro("/checkout", document)).toBe(false);
    window.history.replaceState({}, "", "/scanner/backtests");
    document.body.innerHTML = "<div data-artoro-update-block></div>";
    await watcher!.check();
    document.body.innerHTML = "<textarea></textarea>";
    document.querySelector("textarea")!.focus();
    await watcher!.check();
    expect(mockFetch).not.toHaveBeenCalled();
    document.querySelector("textarea")!.blur();
    await watcher!.check();
    await jest.advanceTimersByTimeAsync(1);
    expect(reload).toHaveBeenCalledTimes(1);
});

test("a response arriving after moving into chat cannot refresh it", async () => {
    const reload = jest.fn();
    let sendResponse: (data: ReturnType<typeof response>) => void = () => {};
    mockFetch.mockImplementationOnce(() => new Promise(resolve => { sendResponse = resolve; }));
    watcher = watchArtoroRelease(current, reload);
    const request = watcher!.check();
    window.history.replaceState({}, "", "/chat");
    sendResponse(response(next));
    await request;
    expect(reload).not.toHaveBeenCalled();
});

test("a failed request never schedules a retry or fetches in a loop", async () => {
    const reload = jest.fn();
    mockFetch.mockResolvedValue({ ok: true, headers: { get: () => "text/html" } });
    watcher = watchArtoroRelease(current, reload);
    await watcher!.check();
    expect(jest.getTimerCount()).toBe(0);
    await jest.advanceTimersByTimeAsync(600_000);
    expect(mockFetch).toHaveBeenCalledTimes(1);
    expect(reload).not.toHaveBeenCalled();
    window.dispatchEvent(new Event("focus"));
    await jest.advanceTimersByTimeAsync(1);
    expect(mockFetch).toHaveBeenCalledTimes(2);
});
