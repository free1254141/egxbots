/** @jest-environment jsdom */
import React from "react";
import { render, screen } from "@testing-library/react";
import MobileAccountLanding from "../MobileAccountLanding";

const mockReplace = jest.fn();
let mockUser: { id: string } | null;
let mockLoading = false;
let mobile = false;
const mockRouter = { replace: mockReplace };
jest.mock("next/navigation", () => ({ useRouter: () => mockRouter }));
jest.mock("@/contexts/AuthContext", () => ({ useAuth: () => ({ user: mockUser, loading: mockLoading }) }));
jest.mock("@/contexts/LanguageContext", () => ({ useLanguage: () => ({ language: "ar" }) }));

beforeEach(() => {
    mockReplace.mockClear();
    sessionStorage.clear();
    history.replaceState({}, "", "/");
    mockUser = { id: "A" };
    mockLoading = false;
    mobile = false;
    window.matchMedia = jest.fn(() => ({
        matches: mobile, addEventListener: jest.fn(), removeEventListener: jest.fn(),
    } as unknown as MediaQueryList));
});
afterEach(() => jest.restoreAllMocks());
const mount = () => render(<MobileAccountLanding><div>Marketing homepage</div></MobileAccountLanding>);

test("desktop keeps the public homepage", () => {
    mount();
    expect(screen.getByText("Marketing homepage")).toBeTruthy();
    expect(mockReplace).not.toHaveBeenCalled();
});
test("signed-in mobile root opens account instead of a second dashboard", () => {
    mobile = true;
    mount();
    expect(screen.queryByText("Marketing homepage")).toBeNull();
    expect(mockReplace).toHaveBeenCalledWith("/profile#account");
});
test("mobile public visitors retain marketing and registration", () => {
    mobile = true;
    mockUser = null;
    mount();
    expect(screen.getByText("Marketing homepage")).toBeTruthy();
    expect(mockReplace).not.toHaveBeenCalled();
});
test("Android app waits for auth and opens account after login", () => {
    mobile = true;
    mockUser = null;
    mockLoading = true;
    history.replaceState({}, "", "/?source=twa");
    jest.spyOn(navigator, "userAgent", "get").mockReturnValue("Android Chrome");
    const view = mount();
    expect(screen.queryByText("Marketing homepage")).toBeNull();
    expect(mockReplace).not.toHaveBeenCalled();
    mockLoading = false;
    view.rerender(<MobileAccountLanding><div>Marketing homepage</div></MobileAccountLanding>);
    expect(mockReplace).toHaveBeenCalledWith("/login?redirect=%2Fprofile%23account");
});
test("Android app signed-in launch lands in account", () => {
    mobile = true;
    history.replaceState({}, "", "/?source=twa");
    jest.spyOn(navigator, "userAgent", "get").mockReturnValue("Android Chrome");
    mount();
    expect(mockReplace).toHaveBeenCalledWith("/profile#account");
});
