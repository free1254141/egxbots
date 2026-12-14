/** @jest-environment jsdom */
import React from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import NotificationBell from "../NotificationBell";

const mockUser = { id: "test-user" };
const mockLimit = jest.fn().mockResolvedValue({
    data: [{ id: "notice-1", type: "dividend_upcoming", title: "Test dividend", body: "Portfolio notice", is_read: false, created_at: "2026-12-14T12:00:00Z" }],
    error: null,
});
const mockEq = jest.fn().mockReturnValue({ order: () => ({ limit: mockLimit }) });
const mockFrom = jest.fn().mockReturnValue({ select: () => ({ eq: mockEq }) });
jest.mock("@/contexts/AuthContext", () => ({ useAuth: () => ({ user: mockUser }) }));
jest.mock("@/contexts/LanguageContext", () => ({ useLanguage: () => ({ language: "en" }) }));
jest.mock("@/lib/supabase/browser", () => ({ createSupabaseBrowserClient: () => ({ from: mockFrom }) }));
jest.mock("@/components/StockLogo", () => () => null);

test("drawer notifications load only when opened and stay scoped to the signed-in account", async () => {
    render(<NotificationBell inDrawer />);
    const button = screen.getByRole("button", { name: "Notifications & Dividends" });
    expect(button.getAttribute("aria-expanded")).toBe("false");
    expect(mockFrom).not.toHaveBeenCalled();

    fireEvent.click(button);
    expect(button.getAttribute("aria-expanded")).toBe("true");
    expect(await screen.findByText("Test dividend")).not.toBeNull();
    expect(mockFrom).toHaveBeenCalledWith("user_notifications");
    expect(mockEq).toHaveBeenCalledWith("user_id", "test-user");
    expect(mockLimit).toHaveBeenCalledWith(15);

    fireEvent.click(button);
    fireEvent.click(button);
    expect(mockFrom).toHaveBeenCalledTimes(1);
});
