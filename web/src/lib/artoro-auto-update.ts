const SESSION_KEY = "artoro:android-shell";
const ATTEMPT_KEY = "artoro:release-reload";
const ANDROID_REFERRER = "android-app://com.egxbots.artoro";
export const RELEASE_URL = "/artoro-release.json";
const LAST_CHECK_KEY = "artoro:release-checked-at";
const MIN_CHECK_GAP_MS = 60_000;
const FETCH_TIMEOUT_MS = 6_000;
const EDITABLE_SELECTOR = 'input, textarea, select, [contenteditable]:not([contenteditable="false"]), [role="textbox"]';

export function isRelease(value: unknown): value is string {
    return typeof value === "string" && /^[A-Za-z0-9_-]{7,80}$/.test(value)
        && value === value.trim();
}

export function isArtoroAndroid(url: string, referrer: string, userAgent: string, remembered: boolean) {
    if (!/\bAndroid\b/i.test(userAgent)) return false;
    return remembered || new URL(url).searchParams.get("source") === "twa"
        || referrer === ANDROID_REFERRER || referrer.startsWith(ANDROID_REFERRER + "/");
}

export function canReloadArtoro(path: string, doc: Document) {
    // Read-only pages only: never discard a chat, portfolio edit, account setting,
    // sign-in, admin operation, or checkout just to land a new deployment.
    const pathKey = path.replace(/\/$/, "") || "/";
    return ["/", "/scanner/backtests", "/scanner/technical"].includes(pathKey)
        && !doc.activeElement?.closest(EDITABLE_SELECTOR)
        && !doc.querySelector('[role="dialog"], dialog[open], .mobile-nav-support-panel, [data-artoro-update-block]');
}

export function watchArtoroRelease(current: string, reload: () => void) {
    if (!isRelease(current)) return;
    let storage: Storage;
    try {
        storage = window.sessionStorage;
        if (!isArtoroAndroid(location.href, document.referrer, navigator.userAgent, storage.getItem(SESSION_KEY) === "1")) return;
        storage.setItem(SESSION_KEY, "1");
    } catch {
        // Without persistent loop protection, leave normal browser navigation alone.
        return;
    }

    let active: AbortController | undefined;
    let disposed = false;
    let reloading = false;
    const eligible = () => !disposed && !reloading && !document.hidden && navigator.onLine
        && canReloadArtoro(location.pathname, document);

    async function check() {
        if (!eligible() || active) return;
        const now = Date.now();
        try {
            const last = storage.getItem(LAST_CHECK_KEY);
            if (last !== null && now >= Number(last) && now - Number(last) < MIN_CHECK_GAP_MS) return;
            storage.setItem(LAST_CHECK_KEY, String(now));
        } catch {
            return;
        }

        const aborter = new AbortController();
        active = aborter;
        // A deadline for this single request, not an interval or scheduled retry.
        const timeout = window.setTimeout(() => aborter.abort(), FETCH_TIMEOUT_MS);
        try {
            const response = await fetch(RELEASE_URL, {
                cache: "no-cache",
                credentials: "omit",
                redirect: "error",
                signal: aborter.signal,
            });
            if (!response.ok || !response.headers.get("content-type")?.includes("application/json")) return;
            const { release } = await response.json();
            if (!isRelease(release) || release === current || !eligible() || aborter.signal.aborted) return;
            // A stale document during CDN rollout cannot cause a reload loop.
            const attempted = (storage.getItem(ATTEMPT_KEY) || "").split(",").filter(isRelease);
            if (attempted.includes(release)) return;
            storage.setItem(ATTEMPT_KEY, [...attempted.slice(-7), release].join(","));
            reloading = true;
            reload();
        } catch {
            // An error doesn't schedule any work. Wait for the next real app event.
        } finally {
            window.clearTimeout(timeout);
            active = undefined;
        }
    }

    function onResume() {
        if (document.hidden || !navigator.onLine) {
            active?.abort();
            return;
        }
        void check();
    }
    function onWindowFocus(event: FocusEvent) {
        if (event.target === window) onResume();
    }
    document.addEventListener("visibilitychange", onResume);
    window.addEventListener("pageshow", onResume);
    window.addEventListener("focus", onWindowFocus);
    window.addEventListener("online", onResume);
    window.addEventListener("offline", onResume);

    return {
        check,
        dispose() {
            disposed = true;
            active?.abort();
            document.removeEventListener("visibilitychange", onResume);
            window.removeEventListener("pageshow", onResume);
            window.removeEventListener("focus", onWindowFocus);
            window.removeEventListener("online", onResume);
            window.removeEventListener("offline", onResume);
        },
    };
}
