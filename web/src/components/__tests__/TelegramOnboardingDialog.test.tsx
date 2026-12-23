/** @jest-environment jsdom */
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import TelegramOnboardingDialog, { OPEN_TELEGRAM_SETUP_EVENT, OPEN_TRIAL_SETUP_EVENT } from "../TelegramOnboardingDialog";
const mockQuota = jest.fn();
const mockTriggerSuccess = jest.fn();
jest.mock("@/lib/user-quota-client", () => ({ fetchUserQuotaCached: (...args: unknown[]) => mockQuota(...args), invalidateUserQuotaCache: jest.fn() }));
jest.mock("@/contexts/AuthContext", () => ({ useAuth: () => ({ user: { id: "u-new-1" } }) }));
jest.mock("@/contexts/LanguageContext", () => ({ useLanguage: () => ({ language: "ar" }) }));
jest.mock("next/navigation", () => ({ useRouter: () => ({ push: jest.fn() }) }));
jest.mock("sonner", () => ({ toast: { success: jest.fn(), error: jest.fn(), info: jest.fn() } }));
jest.mock("@/lib/trial-onboarding", () => ({ prepareTrialAutostart: jest.fn().mockReturnValue("A"), clearTrialAutostart: jest.fn(), triggerTrialSuccessModal: (...args: unknown[]) => mockTriggerSuccess(...args) }));
jest.mock("@/lib/entitlements", () => ({ broadcastEntitlements: jest.fn() }));
jest.mock("@/lib/device-fingerprint", () => ({ getTrialDeviceFingerprint: jest.fn().mockResolvedValue("fp-123"), notifyTrialActivationError: jest.fn() }));
beforeEach(() => { jest.clearAllMocks(); localStorage.clear(); sessionStorage.clear(); global.fetch = jest.fn(); mockQuota.mockResolvedValue({ ok: true, plan: { trial_eligible: true, telegram_linked: false } }); });
test("visiting the app does not activate a trial or open setup", () => {
  const { container } = render(<TelegramOnboardingDialog />);
  expect(global.fetch).not.toHaveBeenCalled();
  expect(mockQuota).not.toHaveBeenCalled();
  expect(container.innerHTML).toBe("");
});
test("an explicit setup action opens optional Telegram without activating a trial", async () => {
  render(<TelegramOnboardingDialog />);
  act(() => window.dispatchEvent(new Event(OPEN_TELEGRAM_SETUP_EVENT)));
  expect(await screen.findByRole("dialog")).toBeTruthy();
  expect(screen.getByRole("link", { name: /اختياري/ })).toBeTruthy();
  expect(global.fetch).not.toHaveBeenCalled();
});
test("only the activation button starts a trial and shows success", async () => {
  (global.fetch as jest.Mock).mockResolvedValue({ ok: true, json: async () => ({ success: true, invite_link: "https://t.me/+vip", expires_at: "2026-12-18T00:00:00Z", telegram_sent: false }) });
  render(<TelegramOnboardingDialog />);
  act(() => window.dispatchEvent(new Event(OPEN_TELEGRAM_SETUP_EVENT)));
  fireEvent.click(await screen.findByRole("button", { name: /تفعيل 3 أيام Pro مجاناً الآن/ }));
  await waitFor(() => expect(global.fetch).toHaveBeenCalledTimes(1));
  expect(global.fetch).toHaveBeenCalledWith("/api/subscription/trial", expect.objectContaining({ method: "POST" }));
  await waitFor(() => expect(mockTriggerSuccess).toHaveBeenCalledWith(expect.objectContaining({ invite_link: "https://t.me/+vip" })));
});
test("trial entry is separate and does not activate until explicit confirmation", async () => {
  render(<TelegramOnboardingDialog />);
  act(() => window.dispatchEvent(new Event(OPEN_TRIAL_SETUP_EVENT)));
  expect(await screen.findByRole("dialog")).toBeTruthy();
  await screen.findByRole("button", { name: /تفعيل 3 أيام Pro مجاناً الآن/ });
  expect(global.fetch).not.toHaveBeenCalled();
});
test("ineligible users cannot activate a trial from the dialog", async () => {
  mockQuota.mockResolvedValueOnce({ ok: true, plan: { trial_eligible: false, is_pro: true, telegram_linked: false } });
  render(<TelegramOnboardingDialog />);
  act(() => window.dispatchEvent(new Event(OPEN_TRIAL_SETUP_EVENT)));
  expect((await screen.findByRole("status")).textContent).toMatch(/التجربة غير متاحة/);
  expect(screen.queryByRole("button", { name: /تفعيل 3 أيام Pro مجاناً الآن/ })).toBeNull();
  expect(global.fetch).not.toHaveBeenCalled();
});
