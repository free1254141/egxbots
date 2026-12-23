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
jest.mock("../MobileHome", () => () => <div>Mobile home</div>);

beforeEach(() => {
    mockReplace.mockClear();
    sessionStorage.clear();
    localStorage.clear();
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
test("signed-in mobile root opens the mobile home, not the account page", () => {
    mobile = true;
    mount();
    expect(screen.queryByText("Marketing homepage")).toBeNull();
    expect(screen.getByText("Mobile home")).toBeTruthy();
    expect(mockReplace).not.toHaveBeenCalled();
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
test("Android app signed-in launch lands on the mobile home", () => {
    mobile = true;
    history.replaceState({}, "", "/?source=twa");
    jest.spyOn(navigator, "userAgent", "get").mockReturnValue("Android Chrome");
    mount();
    expect(screen.getByText("Mobile home")).toBeTruthy();
    expect(mockReplace).not.toHaveBeenCalled();
});

test("returning signed-in phone shows mobile home during auth restore, no landing", () => {
    mobile = true;
    mockUser = null;
    mockLoading = true;
    localStorage.setItem("artoro:mobile-home-hint", "1");
    mount();
    expect(screen.queryByText("Marketing homepage")).toBeNull();
    expect(screen.getByText("Mobile home")).toBeTruthy();
});
test("hint is saved after verified sign-in and cleared when signed out", () => {
    mobile = true;
    const view = mount();
    expect(localStorage.getItem("artoro:mobile-home-hint")).toBe("1");
    mockUser = null;
    view.rerender(<MobileAccountLanding><div>Marketing homepage</div></MobileAccountLanding>);
    expect(localStorage.getItem("artoro:mobile-home-hint")).toBeNull();
    expect(screen.getByText("Marketing homepage")).toBeTruthy();
});
