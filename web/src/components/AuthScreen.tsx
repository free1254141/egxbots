"use client";

import { useEffect, useState, type FormEvent } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import {
  ArrowLeft,
  ArrowRight,
  CheckCircle2,
  Eye,
  EyeOff,
  Loader2,
  ShieldCheck,
} from "lucide-react";
import { useAuth } from "@/contexts/AuthContext";
import { useLanguage } from "@/contexts/LanguageContext";
import { isAllowedAdminEmail } from "@/lib/admin-auth-client";
import { authErrorMessage, safeAuthDestination } from "@/lib/auth-navigation";
import { createSupabaseBrowserClient } from "@/lib/supabase/browser";
import { trackEvent } from "@/lib/gtm";

type Mode = "login" | "signup" | "forgot" | "reset";
type Field = "email" | "password" | "confirm";
type FieldIssue = "required" | "format" | "length" | "mismatch";

export default function AuthScreen({ mode }: { mode: Mode }) {
  const { user, loading, signIn, signUp, signInWithGoogle } = useAuth();
  const { language } = useLanguage();
  const isAr = language === "ar";
  const router = useRouter();
  const params = useSearchParams();
  const destination = safeAuthDestination(
    params.get("redirect") || params.get("next"),
  );
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [busy, setBusy] = useState<"email" | "google" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [fieldErrors, setFieldErrors] = useState<Partial<Record<Field, FieldIssue>>>({});
  const [sent, setSent] = useState(false);
  const isSignup = mode === "signup";
  const isRecovery = mode === "forgot" || mode === "reset";
  const Arrow = isAr ? ArrowLeft : ArrowRight;
  const text = (ar: string, en: string) => (isAr ? ar : en);
  const title =
    mode === "login"
      ? text("أهلاً برجوعك", "Welcome back")
      : isSignup
        ? text("ابدأ رحلتك مع EGX BOTS", "Get started with EGX BOTS")
        : mode === "forgot"
          ? text("نسيت كلمة المرور؟", "Forgot your password?")
          : text("اختار كلمة مرور جديدة", "Choose a new password");
  const passwordLength = mode === "login" ? 6 : 8;

  function clearFieldError(field: Field) {
    setFieldErrors((previous) => ({
      ...previous,
      [field]: undefined,
      ...(field === "password" && previous.confirm === "mismatch"
        ? { confirm: undefined }
        : {}),
    }));
  }

  function fieldMessage(field: Field) {
    switch (fieldErrors[field]) {
      case "required":
        return field === "email"
          ? text("اكتب بريدك الإلكتروني.", "Enter your email address.")
          : field === "confirm"
            ? text("أكّد كلمة المرور.", "Confirm your password.")
            : text("اكتب كلمة المرور.", "Enter your password.");
      case "format":
        return text(
          "اكتب بريد إلكتروني صحيح، زي name@example.com.",
          "Enter a valid email address, like name@example.com.",
        );
      case "length":
        return text(
          `كلمة المرور لازم تكون ${passwordLength} أحرف على الأقل.`,
          `Use at least ${passwordLength} characters for your password.`,
        );
      case "mismatch":
        return text("كلمتا المرور مش متطابقتين.", "Passwords don't match.");
      default:
        return null;
    }
  }

  function inlineError(field: Field) {
    const message = fieldMessage(field);
    return message && (
      <p id={`auth-${field}-error`} role="alert" className="text-sm text-red-700 dark:text-red-300">
        {message}
      </p>
    );
  }

  const authLink = (path: string) =>
    `${path}?redirect=${encodeURIComponent(destination)}`;

  useEffect(() => {
    if (!loading && user && !isRecovery && !sent) {
      const isAdmin =
        user.app_metadata?.role === "admin" || isAllowedAdminEmail(user.email);
      router.replace(isAdmin ? "/admin" : destination);
    }
  }, [loading, user, isRecovery, sent, destination, router]);
  useEffect(() => {
    if (isSignup) trackEvent("signup_start", { method: "email_or_google" });
  }, [isSignup]);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    setError(null);
    const form = event.currentTarget;
    const emailInput = form.elements.namedItem("email") as HTMLInputElement | null;
    const nextErrors: Partial<Record<Field, FieldIssue>> = {};
    if (mode !== "reset") {
      if (!email.trim()) nextErrors.email = "required";
      else if (emailInput?.validity.typeMismatch) nextErrors.email = "format";
    }
    if (mode !== "forgot") {
      if (!password) nextErrors.password = "required";
      else if (password.length < passwordLength) nextErrors.password = "length";
    }
    if (mode === "reset") {
      if (!confirm) nextErrors.confirm = "required";
      else if (password !== confirm) nextErrors.confirm = "mismatch";
    }
    setFieldErrors(nextErrors);
    const firstError = (["email", "password", "confirm"] as const)
      .find((field) => nextErrors[field]);
    if (firstError) {
      (form.elements.namedItem(firstError) as HTMLInputElement | null)?.focus();
      return;
    }
    setBusy("email");
    try {
      if (mode === "forgot") {
        const result =
          await createSupabaseBrowserClient().auth.resetPasswordForEmail(
            email.trim(),
            {
              redirectTo: `${window.location.origin}/auth/callback?next=${encodeURIComponent("/update-password")}`,
            },
          );
        if (result.error) throw result.error;
        setSent(true);
      } else if (mode === "reset") {
        const client = createSupabaseBrowserClient();
        const {
          data: { session },
        } = await client.auth.getSession();
        if (!session) {
          setError(
            text(
              "رابط الاسترجاع انتهى أو غير صالح. اطلب رابط جديد.",
              "This recovery link has expired or is invalid. Request a new one.",
            ),
          );
          return;
        }
        const result = await client.auth.updateUser({ password });
        if (result.error) throw result.error;
        setSent(true);
      } else if (isSignup) {
        const result = await signUp(email.trim(), password, destination);
        if (result.error) throw new Error(result.error);
        if (!result.hasSession) setSent(true);
        else {
          trackEvent("signup_complete", { method: "email" });
          router.replace(destination);
        }
      } else {
        const result = await signIn(email.trim(), password);
        if (result.error) throw new Error(result.error);
        const isAdmin =
          result.user?.app_metadata?.role === "admin" ||
          isAllowedAdminEmail(result.user?.email);
        router.replace(isAdmin ? "/admin" : destination);
      }
    } catch (err) {
      setError(authErrorMessage(err instanceof Error ? err.message : "", isAr));
    } finally {
      setBusy(null);
    }
  }

  async function google() {
    if (busy) return;
    setError(null);
    setBusy("google");
    try {
      if (isSignup) trackEvent("signup_google_start", {});
      const result = await signInWithGoogle(destination);
      if (result.error) throw new Error(result.error);
    } catch (err) {
      setError(authErrorMessage(err instanceof Error ? err.message : "", isAr));
    } finally {
      setBusy(null);
    }
  }

  const inputClass =
    "onboarding-input h-12 w-full px-3 text-base outline-none disabled:opacity-60";
  return (
    <section
      className="auth-screen neobrutal-layout mx-auto grid w-full max-w-5xl items-center gap-8 py-5 sm:py-12 lg:grid-cols-2"
      dir={isAr ? "rtl" : "ltr"}
    >
      <aside className="hidden lg:block space-y-6 p-8">
        <span className="onboarding-badge inline-block px-3 py-1.5 text-sm font-black">
          ARTORO · EGX BOTS
        </span>
        <h2 className="text-4xl font-black leading-tight">
          {text(
            "افهم سهمك.\nوتابع محفظتك.",
            "Understand your stocks. Track your portfolio.",
          )}
        </h2>
        <p className="text-base leading-8 text-zinc-600 dark:text-zinc-400">
          {text(
            "تحليل الأسهم، قائمة مراقبة شخصية، وتنبيهات اختيارية. ابدأ بأداة واحدة واكتشف الباقي على راحتك.",
            "Stock research, a personal watchlist, and optional alerts. Start with one tool and explore at your pace.",
          )}
        </p>
        <div className="onboarding-example p-5 text-sm leading-7">
          {text("مثال لسؤالك الأول", "Your first question")}
          <p className="mt-2 font-bold">
            {text(
              "«اشرح لي تحليل سهم أختاره بلغة بسيطة»",
              "“Explain the analysis of a stock I choose in simple terms.”",
            )}
          </p>
        </div>
      </aside>
      <div className="onboarding-surface w-full max-w-md justify-self-center p-5 sm:p-8">
        <div className="mb-6">
          <p className="mb-3 text-xs font-black tracking-widest onboarding-link">
            EGX BOTS / ARTORO
          </p>
          <h1 className="text-2xl sm:text-3xl font-black leading-tight">
            {title}
          </h1>
          <p className="mt-2 text-sm leading-6 text-zinc-600 dark:text-zinc-400">
            {mode === "forgot"
              ? text(
                  "اكتب بريد حسابك وهنبعت لك رابط لتغييره.",
                  "Enter your account email and we'll send a reset link.",
                )
              : mode === "reset"
                ? text(
                    "استخدم 8 حروف على الأقل، ويفضل خليط حروف وأرقام.",
                    "Use at least 8 characters, ideally a mix of letters and numbers.",
                  )
                : text(
                    "تحليلاتك وقائمة مراقبتك في مكان واحد.",
                    "Your research and watchlist, together.",
                  )}
          </p>
        </div>
        {isSignup && !sent && (
          <p className="onboarding-example mb-5 flex items-start gap-2 p-3 text-sm font-bold leading-6">
            <ShieldCheck aria-hidden="true" className="mt-1 h-4 w-4 shrink-0" />
            {text(
              "إنشاء الحساب من غير بطاقة. التجربة المجانية اختيارية ومش محتاجة بطاقة.",
              "No card needed to sign up. The free trial is optional and doesn't require a card.",
            )}
          </p>
        )}
        {sent ? (
          <div role="status" className="space-y-4">
            <CheckCircle2 className="h-10 w-10 text-black dark:text-yellow-300" />
            <h2 className="text-lg font-black">
              {mode === "reset"
                ? text("تم تغيير كلمة المرور", "Password updated")
                : text("راجع بريدك الإلكتروني", "Check your email")}
            </h2>
            <p className="text-sm leading-7 text-zinc-600 dark:text-zinc-400">
              {mode === "reset"
                ? text(
                    "تقدر تكمل لحسابك بكلمة المرور الجديدة.",
                    "You can continue to your account with your new password.",
                  )
                : mode === "forgot"
                  ? text(
                      "لو البريد مسجّل عندنا، هتوصلك رسالة فيها رابط الاسترجاع. راجع مجلد الرسائل غير المرغوب فيها كمان.",
                      "If this email is registered, you'll receive a recovery link. Check your spam folder too.",
                    )
                  : text(
                      "افتح رسالة التأكيد واضغط الرابط لتفعيل حسابك. لو مش ظاهرة، راجع الرسائل غير المرغوب فيها.",
                      "Open the confirmation email to activate your account. Check spam if you don't see it.",
                    )}
            </p>
            <Link
              href={mode === "reset" ? destination : authLink("/login")}
              prefetch={false}
              className="auth-primary"
            >
              {mode === "reset"
                ? text("الذهاب لحسابي", "Continue to my account")
                : text("العودة لتسجيل الدخول", "Back to sign in")}
            </Link>
          </div>
        ) : (
          <>
            {!isRecovery && (
              <>
                <button
                  type="button"
                  disabled={Boolean(busy) || loading}
                  onClick={google}
                  className="auth-primary gap-2"
                >
                  {busy === "google" ? (
                    <Loader2 className="h-5 w-5 animate-spin" />
                  ) : (
                    <span
                      className="grid h-6 w-6 place-items-center rounded-full bg-white text-blue-600 font-black"
                      aria-hidden="true"
                    >
                      G
                    </span>
                  )}
                  {text("المتابعة باستخدام Google", "Continue with Google")}
                </button>
                <div className="my-5 flex items-center gap-3 text-xs text-zinc-500">
                  <span className="h-px flex-1 bg-black dark:bg-white" />
                  {text("أو بالبريد الإلكتروني", "or with email")}
                  <span className="h-px flex-1 bg-black dark:bg-white" />
                </div>
              </>
            )}
            <form noValidate onSubmit={submit} className="space-y-4">
              {mode !== "reset" && (
                <div className="space-y-2">
                  <label htmlFor="auth-email" className="text-sm font-bold">
                    {text("البريد الإلكتروني", "Email address")}
                  </label>
                  <input
                    id="auth-email"
                    name="email"
                    type="email"
                    dir="ltr"
                    autoComplete="email"
                    inputMode="email"
                    autoCapitalize="none"
                    spellCheck={false}
                    required
                    value={email}
                    onChange={(e) => {
                      setEmail(e.target.value);
                      clearFieldError("email");
                    }}
                    aria-invalid={Boolean(fieldErrors.email)}
                    aria-describedby={fieldErrors.email ? "auth-email-error" : undefined}
                    placeholder="you@example.com"
                    disabled={Boolean(busy)}
                    className={inputClass}
                  />
                  {inlineError("email")}
                </div>
              )}
              {mode !== "forgot" && (
                <div className="space-y-2">
                  <div className="flex items-center justify-between gap-2">
                    <label
                      htmlFor="auth-password"
                      className="text-sm font-bold"
                    >
                      {text("كلمة المرور", "Password")}
                    </label>
                    {mode === "login" && (
                      <Link
                        href={authLink("/forgot-password")}
                        prefetch={false}
                        className="inline-flex min-h-11 items-center text-xs font-bold onboarding-link underline underline-offset-4"
                      >
                        {text("نسيت كلمة المرور؟", "Forgot password?")}
                      </Link>
                    )}
                  </div>
                  <div className="relative">
                    <input
                      id="auth-password"
                      name="password"
                      type={showPassword ? "text" : "password"}
                      dir="ltr"
                      autoComplete={
                        mode === "login" ? "current-password" : "new-password"
                      }
                      minLength={passwordLength}
                      required
                      value={password}
                      onChange={(e) => {
                        setPassword(e.target.value);
                        clearFieldError("password");
                      }}
                      aria-invalid={Boolean(fieldErrors.password)}
                      disabled={Boolean(busy)}
                      className={`${inputClass} pr-12`}
                      aria-describedby={
                        [
                          fieldErrors.password && "auth-password-error",
                          mode !== "login" && "password-hint",
                        ].filter(Boolean).join(" ") || undefined
                      }
                    />
                    <button
                      type="button"
                      onClick={() => setShowPassword((v) => !v)}
                      aria-label={
                        showPassword
                          ? text("إخفاء كلمة المرور", "Hide password")
                          : text("إظهار كلمة المرور", "Show password")
                      }
                      className="absolute right-1 top-0 grid h-12 w-11 place-items-center text-zinc-500"
                    >
                      {showPassword ? (
                        <EyeOff className="h-5 w-5" />
                      ) : (
                        <Eye className="h-5 w-5" />
                      )}
                    </button>
                  </div>
                  {inlineError("password")}
                  {mode !== "login" && (
                    <p id="password-hint" className="text-xs text-zinc-500">
                      {text("8 حروف على الأقل", "At least 8 characters")}
                    </p>
                  )}
                </div>
              )}
              {mode === "reset" && (
                <div className="space-y-2">
                  <label htmlFor="auth-confirm" className="text-sm font-bold">
                    {text("تأكيد كلمة المرور", "Confirm password")}
                  </label>
                  <input
                    id="auth-confirm"
                    name="confirm"
                    type={showPassword ? "text" : "password"}
                    dir="ltr"
                    autoComplete="new-password"
                    required
                    minLength={8}
                    value={confirm}
                    onChange={(e) => {
                      setConfirm(e.target.value);
                      clearFieldError("confirm");
                    }}
                    aria-invalid={Boolean(fieldErrors.confirm)}
                    aria-describedby={fieldErrors.confirm ? "auth-confirm-error" : undefined}
                    className={inputClass}
                    disabled={Boolean(busy)}
                  />
                  {inlineError("confirm")}
                </div>
              )}
              {(error || params.get("error")) && (
                <p
                  role="alert"
                  className="rounded-xl border border-red-300 bg-red-50 dark:bg-red-950/40 p-3 text-sm leading-6 text-red-700 dark:text-red-300"
                >
                  {error ||
                    text(
                      "تعذر إكمال تسجيل الدخول. جرّب مرة أخرى، أو استخدم البريد وكلمة المرور.",
                      "Sign-in couldn't be completed. Try again or use email and password.",
                    )}
                </p>
              )}
              <button
                type="submit"
                disabled={Boolean(busy) || loading}
                className="auth-secondary gap-2"
              >
                {busy === "email" ? (
                  <Loader2 className="h-5 w-5 animate-spin" />
                ) : (
                  <Arrow className="h-4 w-4" />
                )}
                {mode === "forgot"
                  ? text("إرسال رابط الاسترجاع", "Send recovery link")
                  : mode === "reset"
                    ? text("حفظ كلمة المرور", "Save password")
                    : isSignup
                      ? text("إنشاء حساب بالبريد", "Create account with email")
                      : text("تسجيل الدخول", "Sign in")}
              </button>
            </form>
            {isRecovery ? (
              <Link
                href={authLink(
                  mode === "reset" ? "/forgot-password" : "/login",
                )}
                prefetch={false}
                className="mt-4 flex min-h-11 items-center justify-center text-sm font-bold onboarding-link"
              >
                {mode === "reset"
                  ? text("طلب رابط استرجاع جديد", "Request a new recovery link")
                  : text("العودة لتسجيل الدخول", "Back to sign in")}
              </Link>
            ) : (
              <p className="mt-5 text-center text-sm text-zinc-600 dark:text-zinc-400">
                {isSignup
                  ? text("عندك حساب؟", "Already have an account?")
                  : text("أول مرة هنا؟", "New here?")}{" "}
                <Link
                  prefetch={false}
                  href={authLink(isSignup ? "/login" : "/signup")}
                  className="inline-flex min-h-11 items-center font-bold onboarding-link underline underline-offset-4"
                >
                  {isSignup
                    ? text("سجل الدخول", "Sign in")
                    : text("إنشاء حساب", "Create an account")}
                </Link>
              </p>
            )}
          </>
        )}
        <p className="mt-5 flex items-center justify-center gap-2 text-xs text-zinc-500">
          <ShieldCheck className="h-4 w-4" />
          {text(
            "تليجرام اختياري · بدون بطاقة للبدء",
            "Telegram is optional · No card to get started",
          )}
        </p>
      </div>
    </section>
  );
}
