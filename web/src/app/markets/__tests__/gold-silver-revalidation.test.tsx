import GoldSilverMarketPage from "@/app/markets/gold-silver/page";
import { getPublicGccMetalsDirectoryWithPrices } from "@/lib/seo/stock-directory";

jest.mock("@/lib/seo/stock-directory", () => ({
  getPublicGccMetalsDirectoryWithPrices: jest.fn(),
}));
jest.mock("@/components/seo/MarketDirectoryPage", () => ({
  __esModule: true,
  default: () => null,
}));

test("a temporary market-data failure rejects ISR regeneration instead of replacing good HTML with an empty directory", async () => {
  (getPublicGccMetalsDirectoryWithPrices as jest.Mock).mockRejectedValueOnce(
    new Error("temporary source failure"),
  );
  await expect(GoldSilverMarketPage()).rejects.toThrow(
    "temporary source failure",
  );
});
