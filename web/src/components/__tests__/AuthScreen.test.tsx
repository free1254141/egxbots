/** @jest-environment jsdom */
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import AuthScreen from "../AuthScreen";
const mockReplace = jest.fn();
const mockSignIn = jest.fn();
const mockSignUp = jest.fn();
const mockGoogle = jest.fn();
const mockReset = jest.fn();
const mockUpdate = jest.fn();
const mockSession = jest.fn();
let mockParams = "redirect=%2Fscanner%2Ftechnical";
jest.mock("next/navigation", () => ({
  useRouter: () => ({ replace: mockReplace }),
  useSearchParams: () => new URLSearchParams(mockParams),
}));
jest.mock("@/contexts/AuthContext", () => ({
  useAuth: () => ({
    user: null,
    loading: false,
    signIn: mockSignIn,
    signUp: mockSignUp,
    signInWithGoogle: mockGoogle,
  }),
}));
jest.mock("@/contexts/LanguageContext", () => ({
  useLanguage: () => ({ language: "ar" }),
}));
jest.mock("@/lib/gtm", () => ({ trackEvent: jest.fn() }));
jest.mock("@/lib/admin-auth-client", () => ({
  isAllowedAdminEmail: () => false,
}));
jest.mock("@/lib/supabase/browser", () => ({
  createSupabaseBrowserClient: () => ({
    auth: {
      resetPasswordForEmail: mockReset,
      updateUser: mockUpdate,
      getSession: mockSession,
    },
  }),
}));
beforeEach(() => {
  jest.clearAllMocks();
  mockParams = "redirect=%2Fscanner%2Ftechnical";
});
function emailAndPassword() {
  fireEvent.change(screen.getByLabelText("البريد الإلكتروني"), {
    target: { value: "test@example.com" },
  });
  fireEvent.change(screen.getByLabelText("كلمة المرور", { exact: true }), {
    target: { value: "test-password" },
  });
}
test("login returns to the originally requested tool", async () => {
  mockSignIn.mockResolvedValue({ user: { id: "u1" }, error: null });
  render(<AuthScreen mode="login" />);
  emailAndPassword();
  fireEvent.click(screen.getByRole("button", { name: "تسجيل الدخول" }));
  await waitFor(() =>
    expect(mockReplace).toHaveBeenCalledWith("/scanner/technical"),
  );
});
test("Google receives the same return path", async () => {
  mockGoogle.mockResolvedValue({ error: null });
  render(<AuthScreen mode="login" />);
  fireEvent.click(
    screen.getByRole("button", { name: /المتابعة باستخدام Google/ }),
  );
  await waitFor(() =>
    expect(mockGoogle).toHaveBeenCalledWith("/scanner/technical"),
  );
});
test("signup without a session explains email confirmation instead of pretending to log in", async () => {
  mockSignUp.mockResolvedValue({
    user: { id: "u1" },
    hasSession: false,
    error: null,
  });
  render(<AuthScreen mode="signup" />);
  emailAndPassword();
  fireEvent.click(screen.getByRole("button", { name: "إنشاء حساب بالبريد" }));
  expect(await screen.findByText("راجع بريدك الإلكتروني")).toBeTruthy();
  expect(mockReplace).not.toHaveBeenCalled();
});
test("recovery points to the recovery callback and gives a non-enumerating result", async () => {
  mockReset.mockResolvedValue({ error: null });
  render(<AuthScreen mode="forgot" />);
  fireEvent.change(screen.getByLabelText("البريد الإلكتروني"), {
    target: { value: "test@example.com" },
  });
  fireEvent.click(screen.getByRole("button", { name: "إرسال رابط الاسترجاع" }));
  await waitFor(() =>
    expect(mockReset).toHaveBeenCalledWith(
      "test@example.com",
      expect.objectContaining({
        redirectTo: expect.stringContaining(
          "/auth/callback?next=%2Fupdate-password",
        ),
      }),
    ),
  );
  expect(await screen.findByText(/لو البريد مسجّل عندنا/)).toBeTruthy();
});
test("password mismatch never sends an update", () => {
  render(<AuthScreen mode="reset" />);
  fireEvent.change(screen.getByLabelText("كلمة المرور", { exact: true }), {
    target: { value: "password-one" },
  });
  fireEvent.change(screen.getByLabelText("تأكيد كلمة المرور"), {
    target: { value: "password-two" },
  });
  fireEvent.click(screen.getByRole("button", { name: "حفظ كلمة المرور" }));
  expect(screen.getByRole("alert").textContent).toMatch(/مش متطابقتين/);
  expect(mockUpdate).not.toHaveBeenCalled();
});
test("an expired recovery link never updates the password", async () => {
  mockSession.mockResolvedValue({ data: { session: null } });
  render(<AuthScreen mode="reset" />);
  fireEvent.change(screen.getByLabelText("كلمة المرور", { exact: true }), {
    target: { value: "password-one" },
  });
  fireEvent.change(screen.getByLabelText("تأكيد كلمة المرور"), {
    target: { value: "password-one" },
  });
  fireEvent.click(screen.getByRole("button", { name: "حفظ كلمة المرور" }));
  expect(await screen.findByRole("alert")).toBeTruthy();
  expect(mockUpdate).not.toHaveBeenCalled();
});
