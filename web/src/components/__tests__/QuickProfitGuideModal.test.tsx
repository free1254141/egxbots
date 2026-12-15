/** @jest-environment jsdom */
import { fireEvent, render, screen } from "@testing-library/react";
import QuickProfitGuideModal from "../QuickProfitGuideModal";
let mockLanguage = "ar";
beforeEach(() => {mockLanguage="ar";});
jest.mock("@/contexts/LanguageContext", () => ({
  useLanguage: () => ({ language: mockLanguage }),
}));
jest.mock("@/contexts/MarketContext", () => ({
  useMarket: () => ({ market: "tasi" }),
}));
test("steps use the selected market and end with a draft instead of sending a message", () => {
  const close = jest.fn();
  render(<QuickProfitGuideModal isOpen onClose={close} />);
  expect(screen.getByText(/مثال: ابحث عن 2222/)).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "التالي" }));
  expect(screen.getByText(/اشرح لي تحليل سهم 2222/)).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "التالي" }));
  expect(screen.getByText(/المنصة لا تنفذ شراء أو بيع/)).toBeTruthy();
  const href = screen
    .getByRole("link", { name: "جرّب المثال في الشات" })
    .getAttribute("href")!;
  expect(href).toMatch(/^\/chat\?prompt=/);
  expect(decodeURIComponent(href)).toContain("2222");
});
test("Escape and skip close the guide", () => {
  const close = jest.fn();
  render(<QuickProfitGuideModal isOpen onClose={close} />);
  fireEvent.keyDown(document, { key: "Escape" });
  expect(close).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByRole("button", { name: "تخطي، واستكشف بنفسي" }));
  expect(close).toHaveBeenCalledTimes(2);
});

test("language can change during the guide without resetting the current step", () => {
  const view = render(<QuickProfitGuideModal isOpen onClose={() => {}} />);
  fireEvent.click(screen.getByRole("button", {name:"التالي"}));
  mockLanguage="en"; view.rerender(<QuickProfitGuideModal isOpen onClose={() => {}} />);
  expect(screen.getByRole("heading", {name:"Ask ARTORO in your own words"})).toBeTruthy();
  expect(screen.getByRole("dialog").parentElement?.getAttribute("dir")).toBe("ltr");
  expect(screen.getByRole("button", {name:"Next"})).toBeTruthy();
});
