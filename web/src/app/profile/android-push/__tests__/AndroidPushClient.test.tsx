/** @jest-environment jsdom */
import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import AndroidPushClient from "../AndroidPushClient";

const mockAuth = { user: null as { id: string } | null, loading: false };
const mockFetch = jest.fn();
const savedFetch = globalThis.fetch;

jest.mock("@/contexts/AuthContext", () => ({ useAuth: () => mockAuth }));
jest.mock("@/contexts/LanguageContext", () => ({ useLanguage: () => ({ language: "ar" }) }));

beforeEach(() => {
    mockAuth.user = null;
    mockAuth.loading = false;
    mockFetch.mockReset();
    globalThis.fetch = mockFetch;
});
afterEach(() => { globalThis.fetch = savedFetch; });

test("direct link explains sign-in and does not query test configuration while signed out", () => {
    render(<AndroidPushClient />);
    expect(screen.getByRole("link", { name: "تسجيل الدخول" }).getAttribute("href")).toBe("/login");
    expect(mockFetch).not.toHaveBeenCalled();
});

test("doesn't show a sign-in prompt while restoring the app session", () => {
    mockAuth.loading = true;
    render(<AndroidPushClient />);
    expect(screen.queryByRole("link", { name: "تسجيل الدخول" })).toBeNull();
    expect(mockFetch).not.toHaveBeenCalled();
});

test("an ineligible signed-in account is not shown the enrollment or test controls", async () => {
    mockAuth.user = { id: "nonpilot" };
    mockFetch.mockResolvedValue({ status: 404 });
    render(<AndroidPushClient />);
    expect(await screen.findByText(/الاختبار مش متاح للحساب/)).not.toBeNull();
    expect(screen.queryByRole("button", { name: "تسجيل الموبايل ده" })).toBeNull();
    expect(screen.queryByRole("button", { name: "إرسال إشعار تجريبي" })).toBeNull();
});

test("Android's display check does not send a network push or enroll the device", async () => {
    const showNotification = jest.fn().mockResolvedValue(undefined);
    const workerPath = new URL("/artoro-push-sw.js", location.origin).href;
    const getRegistration = jest.fn().mockResolvedValue({
        active: { scriptURL: workerPath, state: "activated" },
        showNotification,
    });
    const props: Array<[object, string, unknown]> = [
        [window, "Notification", { permission: "granted" }],
        [window, "PushManager", {}],
        [window, "isSecureContext", true],
        [navigator, "userAgent", "Android Chrome"],
        [navigator, "serviceWorker", { getRegistration }],
    ];
    const original = props.map(([target, key]) => Object.getOwnPropertyDescriptor(target, key));
    try {
        for (const [target, key, value] of props) Object.defineProperty(target, key, { value, configurable: true });
        mockAuth.user = { id: "pilot" };
        mockFetch.mockResolvedValue({ ok: true, json: async () => ({ publicKey: "test-key", enrolled: false }) });
        render(<AndroidPushClient />);
        fireEvent.click(await screen.findByRole("button", { name: "اختبار عرض الإشعار على الموبايل ده" }));
        await waitFor(() => expect(showNotification).toHaveBeenCalledWith("ARTORO", expect.objectContaining({
            tag: "artoro-android-local-test",
        })));
        expect(await screen.findByRole("status")).toBeTruthy();
        expect(mockFetch).toHaveBeenCalledTimes(1);
        expect(mockFetch.mock.calls[0][0]).toBe("/api/android-push");
        expect(mockFetch.mock.calls[0][1]?.method).toBeUndefined();
    } finally {
        props.forEach(([target, key], index) => {
            const prev = original[index];
            if (prev) Object.defineProperty(target, key, prev);
            else Reflect.deleteProperty(target, key);
        });
    }
});
