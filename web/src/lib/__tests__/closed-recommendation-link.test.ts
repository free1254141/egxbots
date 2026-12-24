import { validClosedRecommendationId, selectExactClosedRecommendation } from "@/lib/closed-recommendation-link";

const closed = { id: 123, exchange: "EGX", status: "win", symbol: "ABUK", is_public: true, entry_price: 10 };
test("the deep link selects only its exact closed record, never a ticker match", () => {
  expect(selectExactClosedRecommendation([closed], "123", "egx")).toBe(closed);
  expect(selectExactClosedRecommendation([{...closed, id: 124}], "123", "egx")).toBeNull();
  expect(selectExactClosedRecommendation([closed, {...closed, id: 124}], "123", "egx")).toBeNull();
  expect(selectExactClosedRecommendation([{...closed, status: "open"}], "123", "egx")).toBeNull();
  expect(selectExactClosedRecommendation([closed], "123", "tasi")).toBeNull();
  expect(selectExactClosedRecommendation([{...closed, is_public: false}], "123", "egx")).toBeNull();
});
test("masked links show only permitted outcome even if an upstream response has extra fields", () => {
  expect(selectExactClosedRecommendation([{...closed, identity_locked: true, profit_loss_pct: 12}], "123", "egx"))
    .toEqual({ id: "123", exchange: "EGX", status: "win", identity_locked: true, profit_loss_pct: 12 });
});
test.each([null, "", "0", "0123", "-1", "123&foo=bar", "9223372036854775808"])("invalid closure id %s", value => {
  expect(validClosedRecommendationId(value)).toBe(false);
});

test("an update resolves the current state of the same record, even if still open", () => {
  const open = {...closed, status:"open"};
  expect(selectExactClosedRecommendation([open], "123", "egx", false)).toBe(open);
  expect(selectExactClosedRecommendation([open], "123", "egx")).toBeNull();
  expect(selectExactClosedRecommendation([closed], "123", "egx", false)).toBe(closed);
});
