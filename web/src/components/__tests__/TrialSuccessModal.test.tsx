/** @jest-environment jsdom */
import { act, fireEvent, render, screen } from "@testing-library/react";
import TrialSuccessModal from "../TrialSuccessModal";
import { ONBOARDING_CHAT_DRAFT_EVENT, triggerTrialSuccessModal } from "@/lib/trial-onboarding";

let mockUserId = "user";
jest.mock("@/contexts/AuthContext", () => ({ useAuth: () => ({ user: { id: mockUserId } }) }));
jest.mock("@/contexts/LanguageContext", () => ({ useLanguage: () => ({ language: "en" }) }));
beforeEach(() => {
  sessionStorage.clear();
  mockUserId = "user";
});

test("opens only after an activation result and presents the optional invite", () => {
  const view = render(<TrialSuccessModal />);
  expect(view.container.firstChild).toBeNull();
  act(() => triggerTrialSuccessModal({
    invite_link: "https://t.me/+mock_vip_link",
    expires_at: new Date(Date.now() + 86_400_000).toISOString(),
    telegram_sent: true,
  }));
  expect(screen.getByRole("dialog")).toBeTruthy();
  expect(screen.getByText("Your Pro trial is active")).toBeTruthy();
  expect(screen.getByText(/Cairo time/)).toBeTruthy();
  expect(screen.getByText("Telegram is optional")).toBeTruthy();
  expect(screen.getByRole("link", { name: "Join the VIP channel" }).getAttribute("href")).toBe("https://t.me/+mock_vip_link");
  expect(screen.getByText(/Telegram bot chat/)).toBeTruthy();
});

test.each([
  ["Understand a stock", "ticker", false],
  ["Review my portfolio with ARTORO", "position weights", true],
])("%s opens an editable draft only after selection", (label, fragment, portfolio) => {
  const drafted = jest.fn();
  window.addEventListener(ONBOARDING_CHAT_DRAFT_EVENT, drafted);
  render(<TrialSuccessModal />);
  act(() => triggerTrialSuccessModal({}));
  expect(drafted).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: label }));
  expect(drafted).toHaveBeenCalledTimes(1);
  const detail = drafted.mock.calls[0][0].detail;
  expect(detail.prompt).toContain(fragment);
  expect(detail.returnToPortfolio).toBe(portfolio);
  expect(screen.queryByRole("dialog")).toBeNull();
  window.removeEventListener(ONBOARDING_CHAT_DRAFT_EVENT, drafted);
});

test.each(["close", "escape", "backdrop", "browse"])("%s closes without opening a chat draft", (action) => {
  const drafted = jest.fn();
  window.addEventListener(ONBOARDING_CHAT_DRAFT_EVENT, drafted);
  render(<TrialSuccessModal />);
  act(() => triggerTrialSuccessModal({}));
  if (action === "close") fireEvent.click(screen.getByRole("button", { name: "Close" }));
  if (action === "escape") fireEvent.keyDown(document, { key: "Escape" });
  if (action === "backdrop") fireEvent.click(screen.getByRole("dialog"));
  if (action === "browse") fireEvent.click(screen.getByRole("button", { name: "Browse platform" }));
  expect(drafted).not.toHaveBeenCalled();
  expect(screen.queryByRole("dialog")).toBeNull();
  window.removeEventListener(ONBOARDING_CHAT_DRAFT_EVENT, drafted);
});

test("the portfolio settings shortcut is internal and a new account cannot see an old invite", () => {
  const view = render(<TrialSuccessModal />);
  act(() => triggerTrialSuccessModal({ invite_link: "https://t.me/+private" }));
  expect(screen.getByRole("link", { name: "Open my portfolio" }).getAttribute("href")).toBe("/profile#portfolio");
  mockUserId = "second";
  view.rerender(<TrialSuccessModal />);
  expect(screen.queryByRole("dialog")).toBeNull();
});