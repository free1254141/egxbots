/**
 * Non-sensitive local hint: this device was signed in last time, so the
 * mobile root should open the phone home immediately instead of flashing
 * the marketing landing while auth restores. Stores no user id, email,
 * token, or account data — just "1". Cleared on sign-out / signed-out
 * auth resolution; a stale hint only ever shows the home skeleton, never
 * account data (portfolio data stays gated on the verified user).
 */
export const MOBILE_HOME_HINT_KEY = "artoro:mobile-home-hint";

export function readMobileHomeHint(): boolean {
    try {
        return window.localStorage.getItem(MOBILE_HOME_HINT_KEY) === "1";
    } catch {
        return false;
    }
}

export function writeMobileHomeHint(signedIn: boolean): void {
    try {
        if (signedIn) window.localStorage.setItem(MOBILE_HOME_HINT_KEY, "1");
        else window.localStorage.removeItem(MOBILE_HOME_HINT_KEY);
    } catch { /* private mode etc. — landing flash only */ }
}
