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
let mockLanguage = "ar";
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
  useLanguage: () => ({ language: mockLanguage }),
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
  mockLanguage = "ar";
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

test("switching language updates the form and direction without losing input", () => {
  const view = render(<AuthScreen mode="login" />);
  emailAndPassword();
  expect(view.container.querySelector("section")?.getAttribute("dir")).toBe("rtl");
  mockLanguage = "en"; view.rerender(<AuthScreen mode="login" />);
  expect(screen.getByRole("heading", {name:"Welcome back"})).toBeTruthy();
  expect(view.container.querySelector("section")?.getAttribute("dir")).toBe("ltr");
  expect((screen.getByLabelText("Email address") as HTMLInputElement).value).toBe("test@example.com");
  expect((screen.getByLabelText("Password", {exact:true}) as HTMLInputElement).value).toBe("test-password");
  expect(screen.getByRole("link", {name:"Forgot password?"})).toBeTruthy();
  expect(screen.getByRole("button", {name:"Show password"})).toBeTruthy();
});

test.each([ ["signup","Get started with EGX BOTS","Create account with email"], ["forgot","Forgot your password?","Send recovery link"], ["reset","Choose a new password","Save password"] ])("%s has translated headings and actions", (mode,title,action) => {
  mockLanguage = "en";
  render(<AuthScreen mode={mode as "signup" | "forgot" | "reset"} />);
  expect(screen.getByRole("heading", {name:title})).toBeTruthy();
  expect(screen.getByRole("button", {name:action})).toBeTruthy();
});

test("Arabic signup explains the optional trial and validates fields without an auth request", async () => {
  render(<AuthScreen mode="signup" />);
  expect(screen.getByText(/التجربة المجانية اختيارية ومش محتاجة بطاقة/)).toBeTruthy();
  const email = screen.getByLabelText("البريد الإلكتروني");
  const password = screen.getByLabelText("كلمة المرور", { exact: true });
  const submit = screen.getByRole("button", { name: "إنشاء حساب بالبريد" });
  fireEvent.click(submit);
  expect(screen.getByText("اكتب بريدك الإلكتروني.").id).toBe("auth-email-error");
  expect(screen.getByText("اكتب كلمة المرور.").id).toBe("auth-password-error");
  expect(email.getAttribute("aria-describedby")).toBe("auth-email-error");
  expect(email.getAttribute("aria-invalid")).toBe("true");
  expect(document.activeElement).toBe(email);

  fireEvent.change(email, { target: { value: "bad-email" } });
  fireEvent.change(password, { target: { value: "1234567" } });
  fireEvent.click(submit);
  expect(screen.getByText(/اكتب بريد إلكتروني صحيح/)).toBeTruthy();
  expect(screen.getByText(/8 أحرف على الأقل/)).toBeTruthy();
  expect(password.getAttribute("aria-describedby")).toBe("auth-password-error password-hint");
  expect(mockSignUp).not.toHaveBeenCalled();

  mockSignUp.mockResolvedValue({ user: { id: "u1" }, hasSession: false, error: null });
  emailAndPassword();
  expect(email.getAttribute("aria-invalid")).toBe("false");
  fireEvent.click(submit);
  await waitFor(() => expect(mockSignUp).toHaveBeenCalledWith("test@example.com", "test-password", "/scanner/technical"));
});

test("short Arabic sign-in input keeps the existing six-character minimum", () => {
  render(<AuthScreen mode="login" />);
  emailAndPassword();
  const password = screen.getByLabelText("كلمة المرور", { exact: true });
  fireEvent.change(password, { target: { value: "12345" } });
  fireEvent.click(screen.getByRole("button", { name: "تسجيل الدخول" }));
  expect(screen.getByText(/6 أحرف على الأقل/)).toBeTruthy();
  expect(document.activeElement).toBe(password);
  expect(mockSignIn).not.toHaveBeenCalled();
});

test("English recovery errors are localized and never call auth for bad email", () => {
  mockLanguage = "en";
  render(<AuthScreen mode="forgot" />);
  fireEvent.change(screen.getByLabelText("Email address"), { target: { value: "bad-email" } });
  fireEvent.click(screen.getByRole("button", { name: "Send recovery link" }));
  expect(screen.getByRole("alert").textContent).toMatch(/Enter a valid email address/);
  expect(mockReset).not.toHaveBeenCalled();
});
