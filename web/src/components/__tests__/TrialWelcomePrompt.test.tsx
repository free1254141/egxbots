/** @jest-environment jsdom */
import { fireEvent, render, screen } from "@testing-library/react";
import TrialWelcomePrompt from "../TrialWelcomePrompt";

test("the early offer presents explicit activation and free continuation", () => {
  const activate = jest.fn();
  const dismiss = jest.fn();
  render(<TrialWelcomePrompt isAr={false} eligible activating={false} message={null}
    onActivate={activate} onDismiss={dismiss} />);
  expect(activate).not.toHaveBeenCalled();
  expect(screen.getByText(/No card or automatic charge. Telegram is optional./)).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Activate 3-day trial" }));
  expect(activate).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByRole("button", { name: "Continue for free" }));
  expect(dismiss).toHaveBeenCalledTimes(1);
});

test("the pending Arabic state remains dismissible and terminal reasons show no activation", () => {
  const actions = { onActivate: jest.fn(), onDismiss: jest.fn() };
  const view = render(<TrialWelcomePrompt isAr eligible activating message={null} {...actions} placement="chat" />);
  expect((screen.getByRole("button", { name: "جاري التفعيل…" }) as HTMLButtonElement).disabled).toBe(true);
  expect(screen.getByRole("button", { name: "إخفاء" })).toBeTruthy();
  view.rerender(<TrialWelcomePrompt isAr eligible={false} activating={false} message="التجربة غير متاحة" {...actions} placement="chat" />);
  expect(screen.getByRole("status").textContent).toBe("التجربة غير متاحة");
  expect(screen.queryByRole("button", { name: "فعّل تجربة الـ3 أيام" })).toBeNull();
});
