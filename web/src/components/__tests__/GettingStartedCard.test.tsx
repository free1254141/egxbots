/** @jest-environment jsdom */
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import GettingStartedCard from "../GettingStartedCard";
let mockUser = { id: "first-user" };
jest.mock("@/contexts/AuthContext", () => ({
  useAuth: () => ({ user: mockUser }),
}));
jest.mock("@/contexts/LanguageContext", () => ({
  useLanguage: () => ({ language: "ar" }),
}));
jest.mock("@/components/TelegramOnboardingDialog", () => ({
  OPEN_TELEGRAM_SETUP_EVENT: "open-setup",
}));
jest.mock("@/components/QuickProfitGuideModal", () => ({
  __esModule: true,
  default: ({ isOpen }: { isOpen: boolean }) =>
    isOpen ? <div role="dialog">Guide</div> : null,
}));
beforeEach(() => {
  localStorage.clear();
  mockUser = { id: "first-user" };
});
test("shows a choice of first task without activating anything", async () => {
  render(<GettingStartedCard />);
  expect(await screen.findByText("تحب تبدأ بإيه؟")).toBeTruthy();
  expect(
    screen.getByRole("link", { name: /أفهم تحليل سهم/ }).getAttribute("href"),
  ).toBe("/chat");
  expect(
    screen.getByRole("link", { name: /أتابع محفظتي/ }).getAttribute("href"),
  ).toBe("#portfolio");
});
test("skipping is scoped to the user and the guide remains available", async () => {
  const view = render(<GettingStartedCard />);
  fireEvent.click(await screen.findByRole("button", { name: "تخطي البداية" }));
  expect(localStorage.getItem("egxbots_getting_started_v1:first-user")).toBe(
    "done",
  );
  fireEvent.click(screen.getByRole("button", { name: "دليل البداية" }));
  expect(screen.getByRole("dialog")).toBeTruthy();
  mockUser = { id: "second-user" };
  view.rerender(<GettingStartedCard />);
  await waitFor(() => expect(screen.getByText("تحب تبدأ بإيه؟")).toBeTruthy());
});
test("Telegram setup opens only by deliberate action", async () => {
  const listener = jest.fn();
  window.addEventListener("open-setup", listener);
  render(<GettingStartedCard />);
  expect(listener).not.toHaveBeenCalled();
  fireEvent.click(
    await screen.findByRole("button", { name: /تليجرام وتجربة Pro/ }),
  );
  expect(listener).toHaveBeenCalledTimes(1);
  window.removeEventListener("open-setup", listener);
});
