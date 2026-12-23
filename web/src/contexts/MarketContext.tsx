"use client";

import React, {
  Suspense,
  createContext,
  useCallback,
  useContext,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useLanguage } from "@/contexts/LanguageContext";
import { readGeoMarketCookie } from "@/lib/geo-market";

const useIsomorphicLayoutEffect =
  typeof window !== "undefined" ? useLayoutEffect : useEffect;

export type MarketMode = "egx" | "tasi" | "uae" | "qatar";

export const MARKET_STORAGE_KEY = "egxbots_market";
export const MARKET_COOKIE_NAME = "egxbots_market";
export const MARKET_CHANGE_EVENT = "egxbots:market-change";

export interface MarketContextValue {
  market: MarketMode;
  setMarket: (m: MarketMode) => void;
  toggleMarket: () => void;
  hasChosenMarket: boolean;
  isSaudi: boolean;
  isUae: boolean;
  isQatar: boolean;
  isGccChatOnly: boolean;
  country: "Egypt" | "Saudi Arabia" | "UAE" | "Qatar";
  exchange: "EGX" | "TADAWUL" | "DFM" | "QSE";
  currencyLabel: string;
  currencyCode: "EGP" | "SAR" | "AED" | "QAR";
  indexLabel: "EGX30" | "TASI" | "DFMGI" | "QSI";
}

const DEFAULT_MARKET_CONTEXT: MarketContextValue = {
  market: "egx",
  setMarket: () => {},
  toggleMarket: () => {},
  hasChosenMarket: true,
  isSaudi: false,
  isUae: false,
  isQatar: false,
  isGccChatOnly: false,
  country: "Egypt",
  exchange: "EGX",
  currencyLabel: "ج.م",
  currencyCode: "EGP",
  indexLabel: "EGX30",
};

const MarketContext = createContext<MarketContextValue | undefined>(undefined);

const SAUDI_VALUES = new Set(["tasi", "tadawul", "saudi", "saudi arabia", "ksa", "sa"]);
const UAE_VALUES = new Set(["uae", "dfm", "adx", "dubai", "abudhabi", "abu dhabi", "ae", "emirates"]);
const QATAR_VALUES = new Set(["qatar", "qse", "qe", "qsi", "qa", "doha"]);
const EGX_VALUES = new Set(["egx", "egypt", "eg"]);

function normalizeMarket(value: string | null | undefined): MarketMode | null {
  if (!value) return null;
  const clean = value.trim().toLowerCase();
  if (SAUDI_VALUES.has(clean)) return "tasi";
  if (UAE_VALUES.has(clean)) return "uae";
  if (QATAR_VALUES.has(clean)) return "qatar";
  if (EGX_VALUES.has(clean)) return "egx";
  return null;
}

function readMarketFromSearch(search: string): MarketMode | null {
  try {
    const params = new URLSearchParams(search);
    return normalizeMarket(params.get("market"));
  } catch {
    return null;
  }
}

function readMarketFromStorage(): MarketMode | null {
  if (typeof window === "undefined") return null;
  try {
    return normalizeMarket(window.localStorage.getItem(MARKET_STORAGE_KEY));
  } catch {
    return null;
  }
}

function readMarketFromCookie(): MarketMode | null {
  if (typeof document === "undefined") return null;
  try {
    const parts = document.cookie.split(";");
    for (const part of parts) {
      const idx = part.indexOf("=");
      if (idx === -1) continue;
      const name = part.slice(0, idx).trim();
      if (name === MARKET_COOKIE_NAME) {
        const val = decodeURIComponent(part.slice(idx + 1).trim());
        return normalizeMarket(val);
      }
    }
  } catch {
    return null;
  }
  return null;
}

function persistMarket(next: MarketMode): void {
  if (typeof window !== "undefined") {
    try {
      window.localStorage.setItem(MARKET_STORAGE_KEY, next);
    } catch {
      // Storage may be unavailable in restricted contexts
    }
  }
  if (typeof document !== "undefined") {
    try {
      document.cookie = `${MARKET_COOKIE_NAME}=${next}; path=/; max-age=31536000; SameSite=Lax`;
    } catch {
      // Cookie write may be blocked
    }
  }
}

function useOptionalLanguage(): "ar" | "en" {
  try {
    return useLanguage().language;
  } catch {
    if (typeof document !== "undefined" && document.documentElement.lang === "en") {
      return "en";
    }
    return "ar";
  }
}

function MarketSearchParamsSync({
  onMarketParam,
}: {
  onMarketParam: (market: MarketMode) => void;
}) {
  const searchParams = useSearchParams();
  const marketParam = searchParams?.get("market") ?? null;

  useIsomorphicLayoutEffect(() => {
    if (marketParam === null) return;
    const normalized = normalizeMarket(marketParam);
    if (normalized) {
      onMarketParam(normalized);
    }
  }, [marketParam, onMarketParam]);

  return null;
}

/** Provides active market state (`egx` | `tasi`) synced across state, storage, cookie, and URL. */
export function MarketProvider({ children }: { children: ReactNode }) {
  const language = useOptionalLanguage();
  const [market, setMarketState] = useState<MarketMode>("egx");
  const [hasChosenMarket, setHasChosenMarket] = useState<boolean>(true);
  const marketRef = useRef<MarketMode>("egx");

  const commitMarket = useCallback(
    (
      next: MarketMode,
      options: {
        syncUrl?: boolean;
        forceDispatch?: boolean;
        source?: "user" | "url";
      } = {}
    ) => {
      const normalized: MarketMode = normalizeMarket(next) ?? "egx";
      const changed = marketRef.current !== normalized;
      marketRef.current = normalized;
      setMarketState(normalized);
      setHasChosenMarket(true);
      persistMarket(normalized);

      if (typeof window === "undefined") return;

      if (options.syncUrl !== false) {
        try {
          const url = new URL(window.location.href);
          if (url.searchParams.has("market")) {
            url.searchParams.set("market", normalized);
            window.history.replaceState(window.history.state, "", url.toString());
          }
        } catch {
          // Ignore URL sync failures
        }
      }

      if (options.forceDispatch || changed) {
        window.dispatchEvent(
          new CustomEvent(MARKET_CHANGE_EVENT, {
            detail: { market: normalized, source: options.source ?? "user" },
          })
        );
      }
    },
    []
  );

  const setMarket = useCallback(
    (next: MarketMode) => commitMarket(next, { syncUrl: true, forceDispatch: true }),
    [commitMarket]
  );

  const toggleMarket = useCallback(() => {
    setMarket(marketRef.current === "tasi" ? "egx" : "tasi");
  }, [setMarket]);

  useIsomorphicLayoutEffect(() => {
    if (typeof window === "undefined") return;

    const explicitOrSaved =
      readMarketFromSearch(window.location.search) ??
      readMarketFromStorage() ??
      readMarketFromCookie();
    // Geo default (Saudi/Qatari/Emirati visitor, no saved choice):
    // middleware set the egxbots_geo_market cookie from Vercel's country
    // header. It is a default, not a choice — hasChosenMarket stays false
    // and the welcome dialog can still ask — but it is persisted so every
    // subsystem that reads egxbots_market (chat, API header, scanners)
    // agrees on the visitor's home market.
    const geoDefault =
      explicitOrSaved === null
        ? readGeoMarketCookie(document.cookie)
        : null;
    const resolved = explicitOrSaved ?? geoDefault ?? "egx";

    setHasChosenMarket(explicitOrSaved !== null);
    if (resolved !== marketRef.current) {
      marketRef.current = resolved;
      setMarketState(resolved);
    }
    if (explicitOrSaved !== null || geoDefault !== null) {
      persistMarket(resolved);
    }
    if (geoDefault !== null) {
      window.dispatchEvent(
        new CustomEvent(MARKET_CHANGE_EVENT, {
          detail: { market: resolved, source: "geo" },
        })
      );
    }

    const handleStorage = (e: StorageEvent) => {
      if (e.key !== MARKET_STORAGE_KEY) return;
      const next = normalizeMarket(e.newValue);
      if (next) {
        setHasChosenMarket(true);
        if (next !== marketRef.current) {
          marketRef.current = next;
          setMarketState(next);
          persistMarket(next);
        }
      }
    };

    const handleMarketEvent = (e: Event) => {
      const detailMarket = normalizeMarket(
        (e as CustomEvent<{ market?: string }>).detail?.market
      );
      if (detailMarket) {
        setHasChosenMarket(true);
        if (detailMarket !== marketRef.current) {
          marketRef.current = detailMarket;
          setMarketState(detailMarket);
          persistMarket(detailMarket);
        }
      }
    };

    window.addEventListener("storage", handleStorage);
    window.addEventListener(MARKET_CHANGE_EVENT, handleMarketEvent);
    return () => {
      window.removeEventListener("storage", handleStorage);
      window.removeEventListener(MARKET_CHANGE_EVENT, handleMarketEvent);
    };
  }, []);

  const handleParamMarket = useCallback(
    (paramMarket: MarketMode) =>
      commitMarket(paramMarket, { syncUrl: false, forceDispatch: false, source: "url" }),
    [commitMarket]
  );

  const value = useMemo<MarketContextValue>(() => {
    const isSaudi = market === "tasi";
    const isUae = market === "uae";
    const isQatar = market === "qatar";
    const isGccChatOnly = isUae || isQatar;
    const isArabic = language === "ar";
    const country: MarketContextValue["country"] = isSaudi
      ? "Saudi Arabia"
      : isUae
      ? "UAE"
      : isQatar
      ? "Qatar"
      : "Egypt";
    const exchange: MarketContextValue["exchange"] = isSaudi
      ? "TADAWUL"
      : isUae
      ? "DFM"
      : isQatar
      ? "QSE"
      : "EGX";
    const currencyCode: MarketContextValue["currencyCode"] = isSaudi
      ? "SAR"
      : isUae
      ? "AED"
      : isQatar
      ? "QAR"
      : "EGP";
    const currencyLabel = isSaudi
      ? (isArabic ? "ر.س" : "SAR")
      : isUae
      ? (isArabic ? "د.إ" : "AED")
      : isQatar
      ? (isArabic ? "ر.ق" : "QAR")
      : (isArabic ? "ج.م" : "EGP");
    const indexLabel: MarketContextValue["indexLabel"] = isSaudi
      ? "TASI"
      : isUae
      ? "DFMGI"
      : isQatar
      ? "QSI"
      : "EGX30";

    return {
      market,
      setMarket,
      toggleMarket,
      hasChosenMarket,
      isSaudi,
      isUae,
      isQatar,
      isGccChatOnly,
      country,
      exchange,
      currencyLabel,
      currencyCode,
      indexLabel,
    };
  }, [hasChosenMarket, language, market, setMarket, toggleMarket]);

  return (
    <MarketContext.Provider value={value}>
      <Suspense fallback={null}>
        <MarketSearchParamsSync onMarketParam={handleParamMarket} />
      </Suspense>
      {children}
    </MarketContext.Provider>
  );
}

/** Reads the active market context, falling back to EGX outside a provider. */
export function useMarket(): MarketContextValue {
  const context = useContext(MarketContext);
  return context ?? DEFAULT_MARKET_CONTEXT;
}

/** Guards EGX-only routes when TASI (Saudi market) is active. */
export function EgxOnlyGuard({
  children,
  sectionNameAr,
  sectionNameEn,
}: {
  children: ReactNode;
  sectionNameAr?: string;
  sectionNameEn?: string;
}) {
  const { isSaudi, setMarket } = useMarket();
  const language = useOptionalLanguage();
  const isAr = language === "ar";

  if (!isSaudi) {
    return <>{children}</>;
  }

  return (
    <div
      dir={isAr ? "rtl" : "ltr"}
      className="mx-auto max-w-2xl px-4 py-16 sm:py-24"
    >
      <div className="border-4 border-black dark:border-white bg-white dark:bg-zinc-950 p-6 sm:p-8 shadow-[6px_6px_0px_0px_rgba(0,0,0,1)] dark:shadow-[6px_6px_0px_0px_rgba(255,255,255,0.25)] space-y-5">
        <div className="inline-flex items-center gap-2 px-3 py-1 bg-[#FFE600] text-black border-2 border-black text-xs font-black uppercase tracking-wider">
          <span>{isAr ? "قسم مخصص للسوق المصري (EGX)" : "EGX-Only Section"}</span>
        </div>

        <h1 className="text-xl sm:text-2xl font-black text-zinc-950 dark:text-white leading-snug">
          {isAr
            ? `صفحة ${sectionNameAr ? `«${sectionNameAr}» ` : ""}مخصصة حالياً للبورصة المصرية (EGX) فقط`
            : `${sectionNameEn ? `${sectionNameEn} is` : "This section is"} currently dedicated to the Egyptian Exchange (EGX) only`}
        </h1>

        <p className="text-sm leading-relaxed text-zinc-600 dark:text-zinc-300">
          {isAr
            ? "أنت تتصفح المنصة حالياً بوضع السوق السعودي (تاسي TASI). هذا القسم يعرض بيانات خاصة بالبورصة المصرية ولا يدعم السوق السعودي بعد."
            : "You are currently browsing in Saudi Market (TASI) mode. This section covers Egyptian Exchange (EGX) data and is not yet available for TASI."}
        </p>

        <div className="flex flex-wrap items-center gap-3 pt-2">
          <button
            type="button"
            onClick={() => setMarket("egx")}
            className="inline-flex items-center justify-center gap-2 px-4 py-2.5 bg-[#FFE600] hover:bg-amber-300 text-black text-xs sm:text-sm font-black border-2 border-black shadow-[3px_3px_0px_0px_rgba(0,0,0,1)] transition-transform hover:-translate-y-0.5 cursor-pointer"
          >
            {isAr
              ? "التبديل للسوق المصري (EGX) وعرض الصفحة"
              : "Switch to Egyptian Market (EGX)"}
          </button>

          <Link
            href="/"
            className="inline-flex items-center justify-center gap-2 px-4 py-2.5 bg-emerald-400 hover:bg-emerald-300 text-black text-xs sm:text-sm font-black border-2 border-black shadow-[3px_3px_0px_0px_rgba(0,0,0,1)] transition-transform hover:-translate-y-0.5"
          >
            {isAr
              ? "العودة إلى السوق السعودي (TASI)"
              : "Back to Saudi Market (TASI)"}
          </Link>
        </div>
      </div>
    </div>
  );
}
