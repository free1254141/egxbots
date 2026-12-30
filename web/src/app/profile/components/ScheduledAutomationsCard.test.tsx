/** @jest-environment jsdom */
import React from "react";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import ScheduledAutomationsCard, { formatAutomationPresetTime } from "./ScheduledAutomationsCard";

jest.mock("@/contexts/AuthContext", () => ({ useAuth: () => ({ user: { id: "automation-qa" } }) }));

const originalFetch = global.fetch;

function media(matches: boolean) {
  window.matchMedia = jest.fn().mockImplementation((query: string) => ({
    matches, media: query, addEventListener: jest.fn(), removeEventListener: jest.fn(),
  }));
}
function mockGet(automations: unknown[] = []) {
  global.fetch = jest.fn().mockResolvedValue({
    ok: true, json: async () => ({ automations, telegram_linked: true }),
  }) as jest.Mock;
}

afterEach(() => {
  global.fetch = originalFetch;
  window.sessionStorage.clear();
  jest.restoreAllMocks();
});

test.each([
  ["00:00", "12:00 ص", "12:00 AM"],
  ["08:30", "08:30 ص", "08:30 AM"],
  ["10:30", "10:30 ص", "10:30 AM"],
  ["12:00", "12:00 م", "12:00 PM"],
  ["14:00", "02:00 م", "02:00 PM"],
  ["23:59", "11:59 م", "11:59 PM"],
])("formats Cairo wall clock %s without changing stored 24-hour time", (input, ar, en) => {
  expect(formatAutomationPresetTime(input, true)).toBe(ar);
  expect(formatAutomationPresetTime(input, false)).toBe(en);
});

test.each([false, true])("scopes launcher suppression to mounted editor and restores focus (phone=%s)", async (phone) => {
  media(phone);
  mockGet();
  const view = render(<ScheduledAutomationsCard isPro telegramLinked />);
  await screen.findByText("إنشاء أول استشارة مجدولة الآن");
  const add = screen.getByRole("button", { name: "إضافة استشارة مجدولة" });
  add.focus();
  fireEvent.click(add);
  const editor = await screen.findByRole("dialog");
  expect(editor.hasAttribute("data-scheduled-automation-editor")).toBe(true);
  expect(phone ? editor.parentElement === document.body : view.container.contains(editor)).toBe(true);
  expect(document.activeElement).toBe(within(editor).getByRole("button", { name: "إغلاق نموذج الأتمتة" }));
  const input = editor.querySelector('input[type="time"]') as HTMLInputElement;
  const midday = within(editor).getByRole("button", { name: /فحص أسهم المحفظة/ });
  expect(midday.textContent).toContain("12:00 م");
  fireEvent.click(midday);
  expect(input.value).toBe("12:00");
  const afternoon = within(editor).getByRole("button", { name: /تجميع وايكوف والارتداد/ });
  expect(afternoon.textContent).toContain("02:00 م");
  fireEvent.click(afternoon);
  expect(input.value).toBe("14:00");
  fireEvent.click(within(editor).getByRole("button", { name: "إلغاء" }));
  expect(document.querySelector("[data-scheduled-automation-editor]")).toBeNull();
  await waitFor(() => expect(document.activeElement).toBe(screen.getByRole("button", { name: "إضافة استشارة مجدولة" })));
});

test("saves the exact 14:00 Cairo value and not the label", async () => {
  media(false);
  mockGet();
  render(<ScheduledAutomationsCard isPro telegramLinked />);
  await screen.findByText("إنشاء أول استشارة مجدولة الآن");
  fireEvent.click(screen.getByRole("button", { name: "إضافة استشارة مجدولة" }));
  const editor = screen.getByRole("dialog");
  fireEvent.click(within(editor).getByRole("button", { name: /تجميع وايكوف والارتداد/ }));
  fireEvent.click(within(editor).getByRole("button", { name: "حفظ وتفعيل الأتمتة" }));
  await waitFor(() => {
    const call = (global.fetch as jest.Mock).mock.calls.find(([, options]) => options?.method === "POST");
    expect(call).toBeTruthy();
    expect(JSON.parse(call[1].body).scheduled_time).toBe("14:00");
  });
});

test("shows partial and unavailable reports separately from success", async () => {
  media(false);
  const sample = {
    user_id: "automation-qa", prompt: "طلب تجريبي", scheduled_time: "09:30", days_of_week: "trading_days",
    telegram_chat_id: null, is_active: true, last_error: null, created_at: "2026-12-29T11:00:00Z",
    last_run_at: "2026-12-29T10:00:00Z",
  };
  mockGet([{...sample, id: "a", name: "اختبار جزئي", last_status: "report_partial"},
    {...sample, id: "b", name: "اختبار لم يكتمل", last_status: "report_unavailable"},
    {...sample, id: "c", name: "اختبار اكتمل", last_status: "success"}]);
  render(<ScheduledAutomationsCard isPro telegramLinked />);
  expect(await screen.findByText("تقرير جزئي — بيانات غير مكتملة")).toBeTruthy();
  expect(screen.getByText("تعذر إعداد التقرير")).toBeTruthy();
  expect(screen.getAllByText("ناجح")).toHaveLength(1);
  expect(screen.getAllByText(/آخر تشغيل:/)).toHaveLength(3);
});
