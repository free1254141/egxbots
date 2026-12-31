import { checkoutDigits, normalizeCheckoutMobile } from "../checkout-phone";

describe("checkout phone", () => {
  test.each(["01012345678", "٠١٠١٢٣٤٥٦٧٨", "۰۱۰۱۲۳۴۵۶۷۸",
    "+٢٠ (٠١٠) ١٢٣-٤٥٦٧٨", "00201012345678", "+20201012345678"])(
    "normalizes Egyptian input %s",
    (input) => expect(normalizeCheckoutMobile(input)).toBe("01012345678"),
  );
  test.each([null, 1012345678, "+201312345678", "201312345678",
    "01312345678", "+201012345678 ext 4"])(
    "rejects malformed input %s", (input) => expect(normalizeCheckoutMobile(input)).toBeNull(),
  );
  test("normalizes Arabic digits without removing the valid GCC country code", () => {
    expect(checkoutDigits("(٠١٠) ۱۲۳٤٥٦٧٨")).toBe("01012345678");
    expect(normalizeCheckoutMobile("+٩٦٦٥١٢٣٤٥٦٧٨")).toBe("+966512345678");
  });
});
