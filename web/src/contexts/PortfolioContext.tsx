"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { useAuth } from "./AuthContext";
import { usePathname } from "next/navigation";
import { hfAuthFetch } from "@/lib/hf-browser-client";

export type PortfolioRow = {
  id: string;
  symbol: string;
  name: string | null;
  quantity: number | null;
  entry_price: number | null;
  last_price: number | null;
  market_value: number | null;
  cost_basis: number | null;
  profit_pct: number | null;
  profit_value: number | null;
  price_updated_at?: string | null;
  price_source?: "live" | "stock_prices" | "unavailable";
};

export type PortfolioSnapshot = {
  ok: boolean;
  positions: PortfolioRow[];
  cash_balance: number;
  totals: {
    positions_count: number;
    cost_basis: number | null;
    market_value: number | null;
    profit_value: number | null;
    profit_pct: number | null;
    equity: number | null;
  };
  market_symbols?: Array<{ symbol: string; name: string | null }>;
  portfolio_limit?: number | null;
  is_pro?: boolean;
};

type PortfolioContextValue = {
  snapshot: PortfolioSnapshot | null;
  loading: boolean;
  refresh: (force?: boolean) => Promise<void>;
};

const PortfolioContext = createContext<PortfolioContextValue | null>(null);
const PORTFOLIO_CACHE_PREFIX = "egxbots_portfolio_snapshot_v1:";
const PORTFOLIO_CACHE_TTL_MS = 6 * 60 * 60 * 1000;
const PROFILE_REVALIDATE_AFTER_MS = 60 * 1000;

function readCachedPortfolioEntry(cacheKey: string): { ts: number; data: PortfolioSnapshot } | null {
  if (typeof window === "undefined") return null;
  for (const storage of [window.sessionStorage, window.localStorage]) {
    try {
      const raw = storage.getItem(cacheKey);
      if (raw) {
        const parsed = JSON.parse(raw) as { ts: number; data: PortfolioSnapshot };
        if (parsed?.ts && Date.now() - parsed.ts < PORTFOLIO_CACHE_TTL_MS && parsed.data?.ok) {
          return parsed;
        }
      }
    } catch {
      // ignore storage errors
    }
  }
  return null;
}

function writeCachedPortfolioSnapshot(cacheKey: string, data: PortfolioSnapshot): void {
  if (typeof window === "undefined" || !data?.ok) return;
  const serialized = JSON.stringify({ ts: Date.now(), data });
  for (const storage of [window.sessionStorage, window.localStorage]) {
    try {
      storage.setItem(cacheKey, serialized);
    } catch {
      // ignore quota errors
    }
  }
}

function removeCachedPortfolioSnapshot(cacheKey: string): void {
  if (typeof window === "undefined") return;
  for (const storage of [window.sessionStorage, window.localStorage]) {
    try {
      storage.removeItem(cacheKey);
    } catch {
      // ignore storage errors
    }
  }
}

export function PortfolioProvider({ children }: { children: ReactNode }) {
  const { user } = useAuth();
  const pathname = usePathname();
  const [stored, setStored] = useState<{
    owner: string;
    snapshot: PortfolioSnapshot;
  } | null>(null);
  const snapshot = stored && stored.owner === user?.id ? stored.snapshot : null;
  const generation = useRef(0);
  const [loading, setLoading] = useState(false);

  const refresh = useCallback(
    async (force = false) => {
      const version = ++generation.current;
      if (!user) {
        setStored(null);
        setLoading(false);
        return;
      }
      const cacheKey = `${PORTFOLIO_CACHE_PREFIX}${user.id}`;
      let backgroundRevalidate = false;
      if (!force) {
        const cachedEntry = readCachedPortfolioEntry(cacheKey);
        if (cachedEntry) {
          setStored({ owner: user.id, snapshot: cachedEntry.data });
          const isStaleOnProfile =
            pathname !== null &&
            pathname.startsWith("/profile") &&
            Date.now() - cachedEntry.ts >= PROFILE_REVALIDATE_AFTER_MS;
          if (!isStaleOnProfile) {
            setLoading(false);
            return;
          }
          backgroundRevalidate = true;
        }
        const shouldFetchRoute =
          pathname === null ||
          pathname.startsWith("/profile") ||
          pathname.startsWith("/chat") ||
          // The authenticated mobile homepage has a compact portfolio overview.
          // Reuse the normal per-user cache above; only fetch when that cache is
          // absent, and never make this request for desktop or guest visitors.
          (pathname === "/" && typeof window !== "undefined" &&
            window.matchMedia("(max-width: 767px)").matches);
        if (!shouldFetchRoute) {
          setLoading(false);
          return;
        }
      } else {
        removeCachedPortfolioSnapshot(cacheKey);
      }
      if (!backgroundRevalidate) setLoading(true);
      try {
        const response = await hfAuthFetch("/api/portfolio", (force || backgroundRevalidate) ? { cache: "no-store" } : undefined, { requireToken: true });
        if (response.ok) {
          const next = await response.json();
          if (generation.current === version) {
            setStored({ owner: user.id, snapshot: next });
            writeCachedPortfolioSnapshot(cacheKey, next);
          }
        }
      } finally {
        if (generation.current === version) setLoading(false);
      }
    },
    [pathname, user?.id],
  );

  useEffect(() => {
    void refresh();
  }, [refresh]);

  useEffect(() => {
    const handleUpdated = () => {
      void refresh(true);
    };
    const handleStorage = (e: StorageEvent) => {
      if (
        e.key === "egx_entitlements_timestamp" ||
        e.key === "egx_pro_active"
      ) {
        void refresh(true);
      }
    };
    window.addEventListener("portfolio-updated", handleUpdated);
    window.addEventListener("egx:entitlements-updated", handleUpdated);
    window.addEventListener("storage", handleStorage);
    return () => {
      window.removeEventListener("portfolio-updated", handleUpdated);
      window.removeEventListener("egx:entitlements-updated", handleUpdated);
      window.removeEventListener("storage", handleStorage);
    };
  }, [refresh]);

  return (
    <PortfolioContext.Provider value={{ snapshot, loading, refresh }}>
      {children}
    </PortfolioContext.Provider>
  );
}

export function usePortfolio() {
  const context = useContext(PortfolioContext);
  if (!context)
    throw new Error("usePortfolio must be used inside PortfolioProvider");
  return context;
}
