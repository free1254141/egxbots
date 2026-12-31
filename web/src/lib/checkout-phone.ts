/** Checkout input parity with api.payment_common. No PII goes to analytics. */
export function checkoutAsciiDigits(value: string): string {
  return value.replace(/[٠-٩۰-۹]/g, digit =>
    String(digit.charCodeAt(0) - (digit >= "۰" ? 0x06f0 : 0x0660)));
}

export function checkoutDigits(value: string): string {
  return checkoutAsciiDigits(value).replace(/[^0-9]/g, "");
}

export function normalizeCheckoutMobile(value: unknown): string | null {
  if (typeof value !== "string") return null;
  let mobile = checkoutAsciiDigits(value).replace(/[\s\-()]/g, "");
  if (mobile.startsWith("00")) mobile = "+" + mobile.slice(2);
  const egypt = /^\+?20(?:20)?0?(1[0125][0-9]{8})$/.exec(mobile);
  if (egypt) return "0" + egypt[1];
  if (/^01[0125][0-9]{8}$/.test(mobile)) return mobile;
  if (mobile.startsWith("+20") || /^20[0-9]{10,13}$/.test(mobile)) return null;
  mobile = mobile.replace(/^\+(966|971|965|974|973|968|962|961)\1/, "+$1");
  return /^\+?[1-9][0-9]{6,14}$/.test(mobile) ? mobile : null;
}
