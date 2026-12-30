/** @jest-environment jsdom */
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import TelegramOnboardingDialog, { OPEN_TELEGRAM_SETUP_EVENT } from "../TelegramOnboardingDialog";
import { OPEN_TRIAL_SETUP_EVENT, TRIAL_CHAT_OFFER_SLOT, notifyTrialChatSlot } from "@/lib/trial-onboarding";
import { broadcastEntitlements } from "@/lib/entitlements";
import { toast } from "sonner";

const mockQuota = jest.fn();
const mockReplacement = jest.fn();
const mockTriggerSuccess = jest.fn();
const mockTrackOffer = jest.fn();
jest.mock("@/lib/trial-journey", () => ({ trackTrialOffer: (...args: unknown[]) => mockTrackOffer(...args) }));
let mockUserId: string | null = "first-user";
let mockPathname = "/profile";
let mockChatOpen = false;
jest.mock("@/lib/user-quota-client", () => ({
  fetchUserQuotaCached: (...args: unknown[]) => mockQuota(...args),
  replacementUserQuota: (...args: unknown[]) => mockReplacement(...args),
  invalidateUserQuotaCache: jest.fn(),
}));
jest.mock("@/contexts/AuthContext", () => ({ useAuth: () => ({ user: mockUserId ? { id: mockUserId } : null }) }));
jest.mock("@/contexts/ChatContext", () => ({ useChat: () => ({ isOpen: mockChatOpen }) }));
jest.mock("@/contexts/LanguageContext", () => ({ useLanguage: () => ({ language: "en" }) }));
jest.mock("next/navigation", () => ({ usePathname: () => mockPathname }));
jest.mock("@/lib/trial-onboarding", () => ({
  ...jest.requireActual("@/lib/trial-onboarding"),
  triggerTrialSuccessModal: (...args: unknown[]) => mockTriggerSuccess(...args),
}));
jest.mock("@/lib/entitlements", () => ({ broadcastEntitlements: jest.fn() }));
jest.mock("sonner", () => ({ toast: { info: jest.fn(), success: jest.fn() } }));
jest.mock("@/lib/device-fingerprint", () => ({ getTrialDeviceFingerprint: jest.fn().mockResolvedValue("fp-123") }));

const offer = () => screen.findByRole("button", { name: "Activate 3-day trial" });
const quota = (plan: Record<string, unknown>) => ({ ok: true, plan });
const respond = (ok: boolean, body: object) => ({ ok, json: async () => body });

beforeEach(() => {
  jest.clearAllMocks();
  localStorage.clear();
  mockUserId = "first-user";
  mockPathname = "/profile";
  mockChatOpen = false;
  global.fetch = jest.fn();
  mockQuota.mockReset().mockResolvedValue(quota({ trial_eligible: true, telegram_linked: false }));
});

test("shows one eligible offer on first authenticated use and never activates on arrival", async () => {
  render(<TelegramOnboardingDialog />);
  await offer();
  expect(screen.getAllByRole("button", { name: "Activate 3-day trial" })).toHaveLength(1);
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(global.fetch).not.toHaveBeenCalled();
});

test("guests, active accounts and native pricing page don't see the early offer", async () => {
  mockUserId = null;
  const view = render(<TelegramOnboardingDialog />);
  expect(mockQuota).not.toHaveBeenCalled();
  mockUserId = "paid";
  mockQuota.mockResolvedValue(quota({ trial_eligible: true, is_pro: true }));
  view.rerender(<TelegramOnboardingDialog />);
  await act(async () => {});
  expect(screen.queryByRole("button", { name: "Activate 3-day trial" })).toBeNull();
  mockPathname = "/pricing";
  mockUserId = "eligible";
  view.rerender(<TelegramOnboardingDialog />);
  expect(mockQuota).toHaveBeenCalledTimes(1);
  expect(global.fetch).not.toHaveBeenCalled();
});

test("continue free is scoped to the account and survives return while explicit re-entry works", async () => {
  const view = render(<TelegramOnboardingDialog />);
  await offer();
  fireEvent.click(screen.getByRole("button", { name: "Continue for free" }));
  expect(screen.queryByRole("button", { name: "Activate 3-day trial" })).toBeNull();
  mockUserId = "second";
  view.rerender(<TelegramOnboardingDialog />);
  await offer();
  mockUserId = "first-user";
  view.rerender(<TelegramOnboardingDialog />);
  expect(screen.queryByRole("button", { name: "Activate 3-day trial" })).toBeNull();
  act(() => window.dispatchEvent(new Event(OPEN_TRIAL_SETUP_EVENT)));
  expect(await screen.findByRole("dialog")).toBeTruthy();
  await offer();
  expect(global.fetch).not.toHaveBeenCalled();
});

test("an opened chat receives the same offer in its own viewport exactly once", async () => {
  mockChatOpen = true;
  render(<><div data-testid="chat-slot" id={TRIAL_CHAT_OFFER_SLOT} /><TelegramOnboardingDialog /></>);
  await offer();
  expect(within(screen.getByTestId("chat-slot")).getByRole("button", { name: "Activate 3-day trial" })).toBeTruthy();
  expect(screen.getAllByRole("button", { name: "Activate 3-day trial" })).toHaveLength(1);
});

test("late chat viewport mount relocates the eligible offer without losing it", async () => {
  mockChatOpen = true;
  const view = render(<><TelegramOnboardingDialog /></>);
  await offer();
  view.rerender(<><TelegramOnboardingDialog /><div id={TRIAL_CHAT_OFFER_SLOT} ref={notifyTrialChatSlot} data-testid="late-slot" /></>);
  await waitFor(() => expect(within(screen.getByTestId("late-slot")).getByRole("button", { name: "Activate 3-day trial" })).toBeTruthy());
  expect(screen.getAllByRole("button", { name: "Activate 3-day trial" })).toHaveLength(1);
  expect(mockTrackOffer).toHaveBeenCalledWith("first-user", "offer_rendered", "chat");
});

test("an obsolete quota request joins the current account refresh without showing an error", async () => {
  mockQuota.mockResolvedValueOnce(null);
  mockReplacement.mockResolvedValueOnce(quota({ trial_eligible: true }));
  render(<TelegramOnboardingDialog />);
  await offer();
  expect(mockReplacement).toHaveBeenCalledWith("first-user");
  expect(mockQuota).toHaveBeenCalledTimes(1);
  expect(mockTrackOffer.mock.calls.some(([, action]) => action === "offer_error")).toBe(false);
});

test("inline eligibility failure offers a retry rather than silently hiding the entry", async () => {
  mockQuota.mockResolvedValueOnce(null).mockResolvedValueOnce(quota({ trial_eligible: true }));
  render(<TelegramOnboardingDialog />);
  fireEvent.click(await screen.findByRole("button", { name: "Retry trial check" }));
  await offer();
  expect(mockTrackOffer).toHaveBeenCalledWith("first-user", "offer_error", "page", "quota_unavailable");
  expect(global.fetch).not.toHaveBeenCalled();
});

test("dismissed chat offer keeps optional re-entry and pricing without automatic activation", async () => {
  mockPathname = "/chat";
  render(<><div id={TRIAL_CHAT_OFFER_SLOT} /><TelegramOnboardingDialog /></>);
  await offer();
  fireEvent.click(screen.getByRole("button", { name: "Continue for free" }));
  expect(screen.queryByRole("button", { name: "Activate 3-day trial" })).toBeNull();
  expect(screen.getByRole("link", { name: "Compare plans" }).getAttribute("href")).toBe("/pricing?from=chat_free_offer");
  fireEvent.click(screen.getByRole("button", { name: "Explore the free Pro trial" }));
  await offer();
  expect(global.fetch).not.toHaveBeenCalled();
});

test.each([[400, "RPC_UNAVAILABLE"], [503, "Trial activation temporarily unavailable"]])("HTTP %i reconciles a committed trial with authenticated quota", async (status, error) => {
  const expiry = new Date(Date.now() + 86400000).toISOString();
  mockQuota.mockResolvedValueOnce(quota({ trial_eligible: true })).mockResolvedValueOnce(quota({ is_trial: true, trial_expires_at: expiry }));
  (global.fetch as jest.Mock).mockResolvedValue({ ...respond(false, { error }), status });
  render(<TelegramOnboardingDialog />);
  fireEvent.click(await offer());
  await waitFor(() => expect(mockTriggerSuccess).toHaveBeenCalledWith({ expires_at: expiry }));
  expect(global.fetch).toHaveBeenCalledTimes(1);
});

test("only an explicit click posts activation and uses the verified result", async () => {
  (global.fetch as jest.Mock).mockResolvedValue(respond(true, { success: true, invite_link: "https://t.me/+vip", expires_at: "2026-12-18T00:00:00Z" }));
  render(<TelegramOnboardingDialog />);
  const action = await offer();
  fireEvent.click(action);
  fireEvent.click(action);
  await waitFor(() => expect(mockTriggerSuccess).toHaveBeenCalledWith(expect.objectContaining({ invite_link: "https://t.me/+vip" })));
  expect(global.fetch).toHaveBeenCalledTimes(1);
  expect(global.fetch).toHaveBeenCalledWith("/api/subscription/trial", expect.objectContaining({ method: "POST" }));
});

test("a previously started trial is recovered only from authenticated quota with a future expiry", async () => {
  const expiry = new Date(Date.now() + 86_400_000).toISOString();
  mockQuota.mockResolvedValueOnce(quota({ trial_eligible: true })).mockResolvedValueOnce(quota({ is_trial: true, trial_expires_at: expiry }));
  (global.fetch as jest.Mock).mockResolvedValue(respond(false, { error: "TRIAL_ALREADY_USED" }));
  render(<TelegramOnboardingDialog />);
  fireEvent.click(await offer());
  await waitFor(() => expect(mockTriggerSuccess).toHaveBeenCalledWith({ expires_at: expiry }));
  expect(mockQuota).toHaveBeenCalledWith("first-user", { force: true });
  expect(broadcastEntitlements).toHaveBeenCalledWith(true);
});

test("a paid conflict refreshes verified capabilities without claiming a trial", async () => {
  mockQuota.mockResolvedValueOnce(quota({ trial_eligible: true }))
    .mockResolvedValueOnce(quota({ is_pro: true, has_chat_pro: false }));
  (global.fetch as jest.Mock).mockResolvedValue(respond(false, { error: "ALREADY_PRO" }));
  render(<TelegramOnboardingDialog />);
  fireEvent.click(await offer());
  await waitFor(() => expect(toast.info).toHaveBeenCalledWith("Your subscription is already active."));
  expect(broadcastEntitlements).toHaveBeenCalledWith(true, false);
  expect(mockTriggerSuccess).not.toHaveBeenCalled();
});

test("dismissing during an explicit activation doesn't reopen a modal on success", async () => {
  let finish!: (response: object) => void;
  (global.fetch as jest.Mock).mockImplementation(() => new Promise((resolve) => { finish = resolve; }));
  render(<TelegramOnboardingDialog />);
  fireEvent.click(await offer());
  fireEvent.click(screen.getByRole("button", { name: "Dismiss" }));
  await waitFor(() => expect(global.fetch).toHaveBeenCalledTimes(1));
  await act(async () => finish(respond(true, { success: true })));
  expect(mockTriggerSuccess).not.toHaveBeenCalled();
  expect(toast.success).toHaveBeenCalledWith("Your Pro trial is active.");
});

test("explicit setup allows checking again if the initial quota lookup failed", async () => {
  mockQuota.mockResolvedValueOnce(null).mockResolvedValueOnce(null)
    .mockResolvedValueOnce(quota({ trial_eligible: true }));
  render(<TelegramOnboardingDialog />);
  await act(async () => {});
  expect(screen.queryByRole("button", { name: "Activate 3-day trial" })).toBeNull();
  act(() => window.dispatchEvent(new Event(OPEN_TRIAL_SETUP_EVENT)));
  fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
  await offer();
  expect(global.fetch).not.toHaveBeenCalled();
});

test("a past trial isn't treated as active, and a transient failure permits retry", async () => {
  const expiry = new Date(Date.now() - 86_400_000).toISOString();
  mockQuota.mockResolvedValueOnce(quota({ trial_eligible: true })).mockResolvedValueOnce(quota({ is_trial: true, trial_expires_at: expiry }));
  (global.fetch as jest.Mock)
    .mockRejectedValueOnce(new Error("offline"))
    .mockResolvedValueOnce(respond(false, { error: "TRIAL_ALREADY_USED" }));
  render(<TelegramOnboardingDialog />);
  fireEvent.click(await offer());
  expect((await screen.findByRole("status")).textContent).toContain("Try again");
  fireEvent.click(await offer());
  await waitFor(() => expect(screen.getByRole("status").textContent).toContain("unavailable"));
  expect(mockTriggerSuccess).not.toHaveBeenCalled();
  expect(broadcastEntitlements).not.toHaveBeenCalled();
  expect(screen.getByRole("button", { name: "Continue for free" })).toBeTruthy();
});

test("switching users discards a prior account's pending activation response", async () => {
  let finish!: (response: object) => void;
  (global.fetch as jest.Mock).mockImplementation(() => new Promise((resolve) => { finish = resolve; }));
  const view = render(<TelegramOnboardingDialog />);
  fireEvent.click(await offer());
  await waitFor(() => expect(global.fetch).toHaveBeenCalledTimes(1));
  mockUserId = "second";
  view.rerender(<TelegramOnboardingDialog />);
  await act(async () => finish(respond(true, { success: true, invite_link: "https://t.me/+private" })));
  expect(mockTriggerSuccess).not.toHaveBeenCalled();
  expect(broadcastEntitlements).not.toHaveBeenCalled();
  await offer();
});

test("a verified trial on Telegram return hides the offer without attributing a web click", async () => {
  mockQuota.mockResolvedValueOnce(quota({ trial_eligible: true }))
    .mockResolvedValueOnce(quota({ telegram_linked: true, is_pro: true, is_trial: true, has_chat_pro: true,
      trial_expires_at: new Date(Date.now() + 86400000).toISOString() }));
  render(<TelegramOnboardingDialog />);
  await offer();
  act(() => window.dispatchEvent(new Event(OPEN_TELEGRAM_SETUP_EVENT)));
  const dialog = screen.getByRole("dialog");
  fireEvent.click(within(dialog).getByRole("link", { name: "Link your Telegram account" }));
  fireEvent.click(await within(dialog).findByRole("button", { name: "Check link status" }));
  await within(dialog).findByText("Telegram is linked and your Pro trial is active.");
  fireEvent.click(dialog);
  expect(screen.queryByRole("button", { name: "Activate 3-day trial" })).toBeNull();
  expect(broadcastEntitlements).toHaveBeenCalledWith(true, true);
  expect(mockTrackOffer.mock.calls.some(([, action]) => action === "offer_activate")).toBe(false);
  expect(global.fetch).not.toHaveBeenCalled();
});

test("Telegram can be opened directly or copied, and the return is checked once after user action", async () => {
  Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText: jest.fn().mockResolvedValue(undefined) } });
  mockQuota.mockResolvedValueOnce(quota({ trial_eligible: true }))
    .mockResolvedValueOnce(quota({ trial_eligible: true, telegram_linked: true }));
  render(<TelegramOnboardingDialog />);
  await offer();
  act(() => window.dispatchEvent(new Event(OPEN_TELEGRAM_SETUP_EVENT)));
  const dialog = screen.getByRole("dialog");
  const link = within(dialog).getByRole("link", { name: "Link your Telegram account" });
  expect(link.getAttribute("href")).toBe("https://t.me/egxbots_bot?start=first-user");
  fireEvent.click(within(dialog).getByRole("button", { name: "Copy the Telegram setup code" }));
  await within(dialog).findByRole("button", { name: "Check link status" });
  expect(navigator.clipboard.writeText).toHaveBeenCalledWith("/start first-user");
  act(() => {
    document.dispatchEvent(new Event("visibilitychange"));
    document.dispatchEvent(new Event("visibilitychange"));
  });
  expect(await within(dialog).findByRole("link", { name: "Open Telegram settings" })).toBeTruthy();
  expect(mockQuota).toHaveBeenCalledTimes(2);
  expect(global.fetch).not.toHaveBeenCalled();
  expect(screen.queryByRole("button", { name: "Activate 3-day trial" })).toBeNull();
});
