import { safeAuthDestination } from "../auth-navigation";
describe("auth return destinations", () => {
  test.each([
    "https://evil.example",
    "//evil.example",
    "/\\evil.example",
    "/login",
    "/auth/callback",
    "/signup?redirect=x",
    "/\n/evil.example",
    "javascript:alert(1)",
  ])("rejects unsafe or looping destination %s", (value) =>
    expect(safeAuthDestination(value)).toBe("/profile"),
  );
  test.each([
    "/chat",
    "/scanner/backtests?tab=bots",
    "/chart?symbol=COMI&exchange=EGX",
    "/profile#telegram",
    "/update-password",
  ])("preserves intended local route %s", (value) =>
    expect(safeAuthDestination(value)).toBe(value),
  );
});
