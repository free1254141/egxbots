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
/**
 * Owner rule: the portfolio snapshot stays in the local cache until the user
 * changes it (portfolio-updated / force refresh overwrites it). There is no
 * TTL expiry. The only automatic refresh is once per Cairo day, so the
 * daily price update flows into the cached holdings' values.
 */
function cairoDayKey(now = Date.now()): string {
  try {
    return new Intl.DateTimeFormat("en-CA", {
      timeZone: "Africa/Cairo",
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
    }).format(new Date(now));
  } catch {
    return new Date(now).toISOString().slice(0, 10);
  }
}

type CachedPortfolioEntry = { ts: number; day?: string; data: PortfolioSnapshot };

function readCachedPortfolioEntry(cacheKey: string): CachedPortfolioEntry | null {
  if (typeof window === "undefined") return null;
  for (const storage of [window.localStorage, window.sessionStorage]) {
    try {
      const raw = storage.getItem(cacheKey);
      if (raw) {
        const parsed = JSON.parse(raw) as CachedPortfolioEntry;
        // No TTL: kept until the user changes the portfolio. Legacy entries
        // without a day stamp derive it from their timestamp.
        if (parsed?.ts && parsed.data?.ok) return { ...parsed, day: parsed.day || cairoDayKey(parsed.ts) };
      }
    } catch {
      // ignore storage errors
    }
  }
  return null;
}

function writeCachedPortfolioSnapshot(cacheKey: string, data: PortfolioSnapshot): void {
  if (typeof window === "undefined" || !data?.ok) return;
  const serialized = JSON.stringify({ ts: Date.now(), day: cairoDayKey(), data });
  for (const storage of [window.sessionStorage, window.localStorage]) {
    try {
      storage.setItem(cacheKey, serialized);
    } catch {
      // ignore quota errors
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
  const activeOwner = useRef(user?.id);
  activeOwner.current = user?.id;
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
          // Same Cairo day: holdings and prices are current, serve from
          // cache with no network. A new day means new daily prices, so
          // revalidate once in the background and overwrite the cache.
          if (cachedEntry.day === cairoDayKey()) {
            setLoading(false);
            return;
          }
          backgroundRevalidate = true;
        }
        const shouldFetchRoute =
          pathname === null ||
          pathname === "/" ||
          pathname.startsWith("/profile") ||
          pathname.startsWith("/chat");
        if (!shouldFetchRoute) {
          setLoading(false);
          return;
        }
      }
      // Force (user changed the portfolio): keep showing the cached snapshot
      // until fresh data arrives, then overwrite it. Never drop it first.
      if (!backgroundRevalidate) setLoading(true);
      try {
        const response = await hfAuthFetch("/api/portfolio", (force || backgroundRevalidate) ? { cache: "no-store" } : undefined, { requireToken: true });
        if (response.ok) {
          const next = await response.json();
          if (generation.current === version && activeOwner.current === user.id) {
            setStored({ owner: user.id, snapshot: next });
            writeCachedPortfolioSnapshot(cacheKey, next);
          }
        }
      } catch {
        // A transient transport failure must not become an unhandled promise
        // rejection or replace a known snapshot with fabricated empty values.
      } finally {
        if (generation.current === version && activeOwner.current === user.id) setLoading(false);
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
