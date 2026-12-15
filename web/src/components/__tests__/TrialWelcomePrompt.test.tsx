/** @jest-environment jsdom */
import { render, screen, waitFor } from "@testing-library/react";
import TrialWelcomePrompt from "../TrialWelcomePrompt";

const mockQuota = jest.fn();

jest.mock("@/lib/user-quota-client", () => ({
  fetchUserQuotaCached: (...args: unknown[]) => mockQuota(...args),
  invalidateUserQuotaCache: jest.fn(),
}));
jest.mock("@/contexts/AuthContext", () => ({ useAuth: () => ({ user: { id: "u-1" } }) }));
jest.mock("@/contexts/LanguageContext", () => ({ useLanguage: () => ({ language: "ar" }) }));
jest.mock("next/navigation", () => ({ usePathname: () => "/profile", useRouter: () => ({ push: jest.fn() }) }));
jest.mock("sonner", () => ({ toast: { success: jest.fn(), error: jest.fn() } }));
jest.mock("@/lib/trial-onboarding", () => ({
  prepareTrialAutostart: jest.fn(),
  clearTrialAutostart: jest.fn(),
  TRIAL_AUTOSTART_EVENT: "trial-autostart",
  triggerTrialSuccessModal: jest.fn(),
}));
jest.mock("@/lib/entitlements", () => ({ broadcastEntitlements: jest.fn() }));
jest.mock("@/lib/device-fingerprint", () => ({
  getTrialDeviceFingerprint: jest.fn().mockResolvedValue("fp"),
  notifyTrialActivationError: jest.fn(),
}));
jest.mock("@/components/QuickProfitGuideModal", () => ({ __esModule: true, default: () => null }));

function quota(plan: Record<string, unknown>) {
  return { ok: true, plan };
}

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  mockQuota.mockReset();
  global.fetch = jest.fn().mockResolvedValue({ ok: true, json: async () => ({ messages: 4 }) });
});

test("expired trial with linked Telegram shows the Pro upgrade card", async () => {
  mockQuota.mockResolvedValue(
    quota({
      trial_eligible: false,
      is_pro: false,
      is_trial: true,
      telegram_linked: true,
      trial_expires_at: new Date(Date.now() - 24 * 3600 * 1000).toISOString(),
    })
  );

  render(<TrialWelcomePrompt />);

  expect(await screen.findByText(/كمّل من نفس النقطة بباقة Pro/)).toBeTruthy();
  const cta = screen.getByRole("link", { name: /اشترك في Pro الآن/ });
  expect(cta.getAttribute("href")).toBe("/pricing?plan=pro&from=trial_expired");
  expect(await screen.findByText(/استخدمت الشات 4 مرة/)).toBeTruthy();
});

test("active paid subscriber gets no floating card at all", async () => {
  mockQuota.mockResolvedValue(
    quota({
      trial_eligible: false,
      is_pro: true,
      is_trial: false,
      telegram_linked: true,
      trial_expires_at: null,
    })
  );

  const { container } = render(<TrialWelcomePrompt />);
  await waitFor(() => expect(mockQuota).toHaveBeenCalled());
  expect(container.innerHTML).toBe("");
});

test("eligible user is not interrupted by a floating trial promotion", async () => {
  mockQuota.mockResolvedValue(
    quota({
      trial_eligible: true,
      is_pro: false,
      is_trial: false,
      telegram_linked: false,
      trial_expires_at: null,
    })
  );

  const { container } = render(<TrialWelcomePrompt />);
  await waitFor(() => expect(mockQuota).toHaveBeenCalled());
  expect(container.innerHTML).toBe("");
});
