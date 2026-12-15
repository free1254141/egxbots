/** Accept only same-origin app paths, including their query and hash. */
export function safeAuthDestination(
  value: string | null | undefined,
  fallback = "/profile",
): string {
  if (
    !value ||
    !value.startsWith("/") ||
    value.startsWith("//") ||
    /[\\\s\u0000-\u001f]/.test(value)
  )
    return fallback;
  try {
    const url = new URL(value, "https://egxbots.com");
    if (
      url.origin !== "https://egxbots.com" ||
      /^\/(login|signup|forgot-password|auth)(\/|$)/.test(url.pathname)
    )
      return fallback;
    return `${url.pathname}${url.search}${url.hash}`;
  } catch {
    return fallback;
  }
}

export function authErrorMessage(message: string, isAr: boolean): string {
  if (/invalid login credentials/i.test(message))
    return isAr
      ? "البريد أو كلمة المرور غير صحيحين. جرّب تاني أو استرجع كلمة المرور."
      : "Email or password is incorrect. Try again or reset your password.";
  if (/email not confirmed/i.test(message))
    return isAr
      ? "افتح رسالة تأكيد البريد أولاً، ثم سجل الدخول."
      : "Confirm your email first, then sign in.";
  if (/rate limit|too many|security purposes/i.test(message))
    return isAr
      ? "محاولات كتير في وقت قصير. انتظر شوية وجرب تاني."
      : "Too many attempts. Please wait and try again.";
  if (/already registered|already been registered/i.test(message))
    return isAr
      ? "البريد ده مسجّل بالفعل. سجل الدخول أو استرجع كلمة المرور."
      : "This email is already registered. Sign in or reset your password.";
  if (/password.*(weak|short|least)/i.test(message))
    return isAr
      ? "اختار كلمة مرور أقوى، 8 حروف على الأقل."
      : "Choose a stronger password with at least 8 characters.";
  return isAr
    ? "تعذر إكمال الخطوة. تأكد من الاتصال وحاول مرة أخرى."
    : "We couldn't complete this step. Check your connection and try again.";
}
