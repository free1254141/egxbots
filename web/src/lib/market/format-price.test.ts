import { formatStockPrice } from "./format-price";

describe("formatStockPrice", () => {
  it("keeps distinct pivot levels distinct on a cheap stock", () => {
    const levels = [0.0841, 0.0826, 0.0812, 0.0798, 0.0785, 0.0763, 0.0749];
    const rendered = levels.map(formatStockPrice);
    expect(new Set(rendered).size).toBe(levels.length);
    expect(rendered).toEqual([
      "0.0841",
      "0.0826",
      "0.0812",
      "0.0798",
      "0.0785",
      "0.0763",
      "0.0749",
    ]);
  });

  it("shows three decimals for sub-1 prices like ARAB", () => {
    expect(formatStockPrice(0.289)).toBe("0.289");
    expect(formatStockPrice(0.29)).toBe("0.290");
    expect(formatStockPrice(0.2864)).toBe("0.2864");
  });

  it("keeps ordinary prices in their familiar shape", () => {
    expect(formatStockPrice(129.97)).toBe("129.97");
    expect(formatStockPrice(5.1)).toBe("5.10");
    expect(formatStockPrice(5.123)).toBe("5.123");
    expect(formatStockPrice(10)).toBe("10.00");
  });

  it("handles tiny and invalid values", () => {
    expect(formatStockPrice(0.00412)).toBe("0.00412");
    expect(formatStockPrice(Number.NaN)).toBe("—");
  });
});
