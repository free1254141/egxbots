/** @jest-environment jsdom */
import "@testing-library/jest-dom";
import { render, screen, within } from "@testing-library/react";
import LandingMarketLinks from "./LandingMarketLinks";

jest.mock("next/link", () => ({
  __esModule: true,
  default: ({
    href,
    prefetch,
    children,
    ...props
  }: {
    href: string;
    prefetch?: boolean;
    children: React.ReactNode;
    [key: string]: unknown;
  }) => (
    <a href={href} data-prefetch={String(prefetch)} {...props}>
      {children}
    </a>
  ),
}));

describe("homepage market links", () => {
  test("use existing routes, disable speculative prefetch, and localize labels", () => {
    const { rerender } = render(<LandingMarketLinks isAr />);
    const nav = screen.getByRole("navigation", { name: "روابط السوق" });
    const links = within(nav).getAllByRole("link");

    expect(links.map((link) => link.getAttribute("href"))).toEqual([
      "/stocks",
      "/markets",
      "/markets/saudi",
      "/stocks/egx30",
      "/scanner/market",
    ]);
    expect(
      links.every((link) => link.getAttribute("data-prefetch") === "false"),
    ).toBe(true);
    expect(
      within(nav).getByRole("link", { name: "مؤشر EGX30" }),
    ).toBeInTheDocument();

    rerender(<LandingMarketLinks isAr={false} />);
    expect(
      screen.getByRole("navigation", { name: "Market links" }),
    ).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "EGX30 index" })).toHaveAttribute(
      "href",
      "/stocks/egx30",
    );
  });
});
