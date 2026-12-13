/** @jest-environment jsdom */
import { render, screen, waitFor } from "@testing-library/react";
import TelegramOnboardingDialog from "../TelegramOnboardingDialog";

const mockQuota = jest.fn();
const mockPush = jest.fn();
const mockBroadcast = jest.fn();
const mockTriggerSuccess = jest.fn();
const mockInvalidateQuota = jest.fn();

jest.mock("@/lib/user-quota-client", () => ({
  fetchUserQuotaCached: (...args: unknown[]) => mockQuota(...args),
  invalidateUserQuotaCache: (...args: unknown[]) => mockInvalidateQuota(...args),
}));
jest.mock("@/contexts/AuthContext", () => ({ useAuth: () => ({ user: { id: "u-new-1" } }) }));
jest.mock("@/contexts/LanguageContext", () => ({ useLanguage: () => ({ language: "ar" }) }));
jest.mock("@/contexts/MarketContext", () => ({ useMarket: () => ({ hasChosenMarket: true }) }));
jest.mock("next/navigation", () => ({ useRouter: () => ({ push: mockPush }) }));
jest.mock("sonner", () => ({ toast: { success: jest.fn(), error: jest.fn(), info: jest.fn() } }));
jest.mock("@/lib/trial-onboarding", () => ({
  prepareTrialAutostart: jest.fn().mockReturnValue("A"),
  clearTrialAutostart: jest.fn(),
  triggerTrialSuccessModal: (...args: unknown[]) => mockTriggerSuccess(...args),
}));
jest.mock("@/lib/entitlements", () => ({
  broadcastEntitlements: (...args: unknown[]) => mockBroadcast(...args),
}));
jest.mock("@/lib/device-fingerprint", () => ({
  getTrialDeviceFingerprint: jest.fn().mockResolvedValue("fp-123"),
  notifyTrialActivationError: jest.fn(),
}));

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  mockQuota.mockReset();
  mockPush.mockReset();
  mockBroadcast.mockReset();
  mockTriggerSuccess.mockReset();
  mockInvalidateQuota.mockReset();
  window.history.replaceState({}, "", "/");
  global.fetch = jest.fn();
});

test("auto-activates 3-day free Pro trial for eligible unlinked signup once", async () => {
  mockQuota.mockResolvedValue({
    ok: true,
    plan: {
      trial_eligible: true,
      is_pro: false,
      is_trial: false,
      telegram_linked: false,
    },
  });
  (global.fetch as jest.Mock).mockResolvedValue({
    ok: true,
    json: async () => ({
      success: true,
      invite_link: "https://t.me/+vip",
      expires_at: "2026-12-16T00:00:00Z",
      telegram_sent: false,
    }),
  });

  const { unmount } = render(<TelegramOnboardingDialog />);

  await waitFor(() => expect(global.fetch).toHaveBeenCalledTimes(1));
  expect(global.fetch).toHaveBeenCalledWith(
    "/api/subscription/trial",
    expect.objectContaining({ method: "POST" })
  );
  await waitFor(() => expect(mockBroadcast).toHaveBeenCalledWith(true));
  expect(mockTriggerSuccess).toHaveBeenCalledWith({
    invite_link: "https://t.me/+vip",
    expires_at: "2026-12-16T00:00:00Z",
    telegram_sent: false,
  });
  expect(localStorage.getItem("egxbots_auto_trial_attempted_v1:u-new-1")).toBeTruthy();

  // Remounting even after dismiss TTL expires must NOT fire a duplicate auto-activation POST
  unmount();
  localStorage.removeItem("egxbots_tg_onboard_dismissed_v1:u-new-1");
  render(<TelegramOnboardingDialog />);
  await waitFor(() => expect(mockQuota).toHaveBeenCalledTimes(2));
  expect(global.fetch).toHaveBeenCalledTimes(1);
});

test("terminal anti-abuse error clears silently without blocking modal", async () => {
  mockQuota.mockResolvedValue({
    ok: true,
    plan: {
      trial_eligible: true,
      is_pro: false,
      is_trial: false,
      telegram_linked: false,
    },
  });
  (global.fetch as jest.Mock).mockResolvedValue({
    ok: false,
    json: async () => ({ success: false, error: "TRIAL_ABUSE_IP" }),
  });

  const { container } = render(<TelegramOnboardingDialog />);
  await waitFor(() => expect(global.fetch).toHaveBeenCalledTimes(1));
  expect(mockTriggerSuccess).not.toHaveBeenCalled();
  expect(container.querySelector('[role="dialog"]')).toBeNull();
});

test("preview dialog renders 1-click Pro trial activation before optional Telegram link", () => {
  window.history.replaceState({}, "", "/?preview_tg_dialog=1");
  render(<TelegramOnboardingDialog />);

  expect(screen.getByRole("button", { name: /تفعيل 3 أيام Pro مجاناً الآن/ })).toBeTruthy();
  expect(screen.getByRole("link", { name: /اختياري/ })).toBeTruthy();
});
