"use client";

import { useSearchParams, useRouter } from "next/navigation";
import { Suspense, useCallback, useEffect, useState } from "react";
import StrategyWorkspace from "@/components/strategy-lab/StrategyWorkspace";
import {
  getRecommendationChartHistory,
  RecommendationChartRecord,
  getStockFundamentals,
  searchSymbols,
} from "@/lib/api";
import {
  Loader2,
  MousePointer,
  TrendingUp,
  Minus,
  Type,
  CalendarDays,
  BrainCircuit,
  Trash2,
  Compass,
  Landmark,
  Activity,
  ChevronRight,
  ChevronLeft,
  Search,
  Star,
  ExternalLink,
  ArrowRightLeft,
  Plus,
  X,
} from "lucide-react";
import { useLanguage } from "@/contexts/LanguageContext";
import { useTheme } from "@/contexts/ThemeContext";
import { useAuth } from "@/contexts/AuthContext";
import { useWatchlist } from "@/contexts/WatchlistContext";

function ChartContent() {
  const searchParams = useSearchParams();
  const router = useRouter();
  const { t, language } = useLanguage();
  const isAr = language === "ar";
  const { theme } = useTheme();

  const rawSymbol = searchParams.get("symbol");
  const rawExchange = searchParams.get("exchange");
  const hasExplicitSymbol = Boolean(rawSymbol);

  const [activeStock, setActiveStock] = useState({
    symbol: (rawSymbol || "COMI").toUpperCase(),
    exchange: (rawExchange || "EGX").toUpperCase(),
  });

  const symbol = activeStock.symbol;
  const exchange = activeStock.exchange;

  useEffect(() => {
    if (rawSymbol) {
      setActiveStock((prev) => {
        const nextSym = rawSymbol.toUpperCase();
        const nextEx = (rawExchange || "EGX").toUpperCase();
        if (prev.symbol === nextSym && prev.exchange === nextEx) return prev;
        return { symbol: nextSym, exchange: nextEx };
      });
    }
  }, [rawSymbol, rawExchange]);

  const handleActiveStockChange = useCallback(
    (newSymbol: string, newExchange: string) => {
      const nextSym = newSymbol.toUpperCase();
      const nextEx = (newExchange || "EGX").toUpperCase();
      setActiveStock((prev) => {
        if (prev.symbol === nextSym && prev.exchange === nextEx) return prev;
        return { symbol: nextSym, exchange: nextEx };
      });
      if (typeof window !== "undefined") {
        const params = new URLSearchParams(window.location.search);
        if (params.get("symbol")?.toUpperCase() !== nextSym) {
          params.set("symbol", nextSym);
          params.set("exchange", nextEx);
          window.history.replaceState(null, "", `/chart?${params.toString()}`);
        }
      }
    },
    [],
  );

  const { user, loading: authLoading } = useAuth();
  const { watchlist, saveSymbol, removeSymbol, removeSymbolBySymbol, isSaved } =
    useWatchlist();

  const handleWatchlistToggle = () => {
    if (!user) {
      router.push(
        `/login?redirect=/chart?symbol=${encodeURIComponent(symbol)}&exchange=${encodeURIComponent(exchange)}`,
      );
      return;
    }

    if (isSaved(symbol)) {
      removeSymbolBySymbol(symbol);
    } else {
      saveSymbol({
        symbol: symbol.toUpperCase(),
        name: fundamentals?.name || symbol,
        source: "tech_scanner",
        metadata: {
          price: fundamentals?.last_close ?? fundamentals?.close,
          name: fundamentals?.name,
          exchange,
        },
        entryPrice: fundamentals?.last_close ?? fundamentals?.close ?? null,
      });
    }
  };

  // States
  const [activeTool, setActiveTool] = useState<string>("cursor");
  const [fundamentals, setFundamentals] = useState<any>(null);
  const [loadingFunds, setLoadingFunds] = useState<boolean>(false);
  const [recommendations, setRecommendations] = useState<
    RecommendationChartRecord[]
  >([]);
  const [loadingRecommendations, setLoadingRecommendations] = useState(true);
  const [recommendationsError, setRecommendationsError] = useState(false);
  const [selectedRecommendationId, setSelectedRecommendationId] = useState<
    string | null
  >(null);
  const [focusTimestamp, setFocusTimestamp] = useState<number | undefined>();
  const [focusRequestId, setFocusRequestId] = useState(0);
  const [rightSidebarOpen, setRightSidebarOpen] = useState<boolean>(true);
  const [rightSidebarWidth, setRightSidebarWidth] = useState<number>(320);
  const [isResizingRightSidebar, setIsResizingRightSidebar] =
    useState<boolean>(false);
  const [activeTab, setActiveTab] = useState<"watchlist" | "details">(
    "details",
  );
  const [mobileDrawOpen, setMobileDrawOpen] = useState<boolean>(false);
  const [mobileSidebarOpen, setMobileSidebarOpen] = useState<boolean>(false);

  useEffect(() => {
    // Disable body scroll when workspace is active
    document.body.classList.add("overflow-hidden");
    return () => {
      document.body.classList.remove("overflow-hidden");
    };
  }, []);

  useEffect(() => {
    if (!isResizingRightSidebar) return;

    const handleMouseMove = (e: MouseEvent) => {
      const newWidth = Math.max(
        240,
        Math.min(480, window.innerWidth - e.clientX),
      );
      setRightSidebarWidth(newWidth);
    };

    const handleMouseUp = () => {
      setIsResizingRightSidebar(false);
      document.body.style.cursor = "default";
      document.body.style.userSelect = "auto";
    };

    document.body.style.cursor = "ew-resize";
    document.body.style.userSelect = "none";
    window.addEventListener("mousemove", handleMouseMove);
    window.addEventListener("mouseup", handleMouseUp);

    return () => {
      window.removeEventListener("mousemove", handleMouseMove);
      window.removeEventListener("mouseup", handleMouseUp);
    };
  }, [isResizingRightSidebar]);

  // Autocomplete / Search states
  const [searchQuery, setSearchQuery] = useState("");
  const [searchResults, setSearchResults] = useState<any[]>([]);
  const [searching, setSearching] = useState(false);
  const [searchFocused, setSearchFocused] = useState(false);

  // Load stock metadata & fundamentals
  useEffect(() => {
    if (!symbol) return;
    setLoadingFunds(true);
    const fullTicker = symbol.includes(".")
      ? symbol
      : exchange
        ? `${symbol}.${exchange}`
        : symbol;
    getStockFundamentals(fullTicker)
      .then((data) => {
        setFundamentals(data);
      })
      .catch((err) => {
        console.error("Failed to load stock details:", err);
      })
      .finally(() => {
        setLoadingFunds(false);
      });
  }, [symbol, exchange]);

  useEffect(() => {
    if (authLoading) return;
    const controller = new AbortController();
    setLoadingRecommendations(true);
    setRecommendationsError(false);
    setRecommendations([]);
    setSelectedRecommendationId(null);
    setFocusTimestamp(undefined);
    getRecommendationChartHistory(symbol, exchange, controller.signal, user?.id ?? null)
      .then((data) => setRecommendations(data.recommendations))
      .catch(() => {
        if (!controller.signal.aborted) setRecommendationsError(true);
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoadingRecommendations(false);
      });
    return () => controller.abort();
  }, [authLoading, symbol, exchange, user?.id]);

  const closedRecommendations = recommendations.filter((row) =>
    ["win", "loss"].includes(String(row.status).toLowerCase()),
  );
  const wins = closedRecommendations.filter(
    (row) => String(row.status).toLowerCase() === "win",
  ).length;
  const averageReturn = closedRecommendations.length
    ? closedRecommendations.reduce(
        (sum, row) => sum + Number(row.profit_loss_pct || 0),
        0,
      ) / closedRecommendations.length
    : null;
  const selectedRecommendation = recommendations.find(
    (row) => row.id === selectedRecommendationId,
  );
  const jumpToDate = (date: string | null | undefined) => {
    if (!date) return;
    const timestamp = Date.parse(date);
    if (Number.isFinite(timestamp)) {
      setFocusTimestamp(Math.floor(timestamp / 1000));
      setFocusRequestId((value) => value + 1);
    }
  };

  useEffect(() => {
    if (!searchQuery.trim()) {
      setSearchResults([]);
      return;
    }

    const delayDebounce = setTimeout(async () => {
      setSearching(true);
      try {
        const results = await searchSymbols(
          searchQuery,
          "Egypt",
          50,
          undefined,
          undefined,
          "EGX",
        );
        setSearchResults(results);
      } catch (err) {
        console.error("Error searching symbols:", err);
      } finally {
        setSearching(false);
      }
    }, 200);

    return () => clearTimeout(delayDebounce);
  }, [searchQuery]);

  const selectSymbol = (sym: string, ex: string) => {
    handleActiveStockChange(sym, ex);
    setMobileSidebarOpen(false);
    router.push(
      `/chart?symbol=${encodeURIComponent(sym)}&exchange=${encodeURIComponent(ex)}`,
    );
  };

  const handleToolClick = (tool: string) => {
    setActiveTool(tool);
  };

  // Helper to format large currencies/market cap
  const formatCompact = (val: any) => {
    if (val === null || val === undefined) return "N/A";
    const num = Number(val);
    if (isNaN(num)) return "N/A";
    return new Intl.NumberFormat("en-US", {
      notation: "compact",
      compactDisplay: "short",
    }).format(num);
  };

  const renderDrawingTools = (isMobile = false) => (
    <>
      <button
        onClick={() => {
          handleToolClick("cursor");
          if (isMobile) setMobileDrawOpen(false);
        }}
        className={`p-2 rounded-xl transition-all duration-200 group relative ${
          activeTool === "cursor"
            ? "bg-indigo-600 text-white"
            : "text-zinc-500 hover:text-zinc-950 hover:bg-zinc-100 dark:text-[#787b86] dark:hover:text-white dark:hover:bg-zinc-800"
        }`}
        title="Crosshair / Pointer"
      >
        <MousePointer className="w-4 h-4" />
        <span className="absolute left-14 top-1/2 -translate-y-1/2 bg-white text-[10px] font-bold text-zinc-900 px-2 py-1 rounded border border-zinc-200 shadow-xl dark:bg-zinc-950 dark:text-white dark:border-white/5 whitespace-nowrap opacity-0 group-hover:opacity-100 transition-opacity z-50 pointer-events-none uppercase tracking-wider">
          Pointer
        </span>
      </button>

      <button
        onClick={() => {
          handleToolClick("trend");
          if (isMobile) setMobileDrawOpen(false);
        }}
        className={`p-2 rounded-xl transition-all duration-200 group relative ${
          activeTool === "trend"
            ? "bg-emerald-600 text-white"
            : "text-zinc-500 hover:text-zinc-950 hover:bg-zinc-100 dark:text-[#787b86] dark:hover:text-white dark:hover:bg-zinc-800"
        }`}
        title="Trend Line"
      >
        <TrendingUp className="w-4 h-4" />
        <span className="absolute left-14 top-1/2 -translate-y-1/2 bg-white text-[10px] font-bold text-zinc-900 px-2 py-1 rounded border border-zinc-200 shadow-xl dark:bg-zinc-950 dark:text-white dark:border-white/5 whitespace-nowrap opacity-0 group-hover:opacity-100 transition-opacity z-50 pointer-events-none uppercase tracking-wider">
          Trend Line
        </span>
      </button>

      <button
        onClick={() => {
          handleToolClick("horizontal");
          if (isMobile) setMobileDrawOpen(false);
        }}
        className={`p-2 rounded-xl transition-all duration-200 group relative ${
          activeTool === "horizontal"
            ? "bg-indigo-600 text-white"
            : "text-zinc-500 hover:text-zinc-950 hover:bg-zinc-100 dark:text-[#787b86] dark:hover:text-white dark:hover:bg-zinc-800"
        }`}
        title="Horizontal Support/Resistance Line"
      >
        <Minus className="w-4 h-4" />
        <span className="absolute left-14 top-1/2 -translate-y-1/2 bg-white text-[10px] font-bold text-zinc-900 px-2 py-1 rounded border border-zinc-200 shadow-xl dark:bg-zinc-950 dark:text-white dark:border-white/5 whitespace-nowrap opacity-0 group-hover:opacity-100 transition-opacity z-50 pointer-events-none uppercase tracking-wider">
          Horizontal Line (Click Chart)
        </span>
      </button>

      <button
        onClick={() => {
          handleToolClick("text");
          if (isMobile) setMobileDrawOpen(false);
        }}
        className={`p-2 rounded-xl transition-all duration-200 group relative ${
          activeTool === "text"
            ? "bg-indigo-600 text-white"
            : "text-zinc-500 hover:text-zinc-950 hover:bg-zinc-100 dark:text-[#787b86] dark:hover:text-white dark:hover:bg-zinc-800"
        }`}
        title="Text Label"
      >
        <Type className="w-4 h-4" />
        <span className="absolute left-14 top-1/2 -translate-y-1/2 bg-white text-[10px] font-bold text-zinc-900 px-2 py-1 rounded border border-zinc-200 shadow-xl dark:bg-zinc-950 dark:text-white dark:border-white/5 whitespace-nowrap opacity-0 group-hover:opacity-100 transition-opacity z-50 pointer-events-none uppercase tracking-wider">
          Text Label (Mock)
        </span>
      </button>

      <button
        onClick={() => {
          handleToolClick("rectangle");
          if (isMobile) setMobileDrawOpen(false);
        }}
        className={`p-2 rounded-xl transition-all duration-200 group relative ${
          activeTool === "rectangle"
            ? "bg-sky-600 text-white"
            : "text-zinc-500 hover:text-zinc-950 hover:bg-zinc-100 dark:text-[#787b86] dark:hover:text-white dark:hover:bg-zinc-800"
        }`}
        title="Rectangle Zone"
      >
        <svg
          className="w-4 h-4"
          fill="none"
          stroke="currentColor"
          viewBox="0 0 24 24"
        >
          <rect x="4" y="6" width="16" height="12" strokeWidth="2" />
        </svg>
        <span className="absolute left-14 top-1/2 -translate-y-1/2 bg-white text-[10px] font-bold text-zinc-900 px-2 py-1 rounded border border-zinc-200 shadow-xl dark:bg-zinc-950 dark:text-white dark:border-white/5 whitespace-nowrap opacity-0 group-hover:opacity-100 transition-opacity z-50 pointer-events-none uppercase tracking-wider">
          Rectangle Zone
        </span>
      </button>

      <button
        onClick={() => {
          handleToolClick("fib");
          if (isMobile) setMobileDrawOpen(false);
        }}
        className={`p-2 rounded-xl transition-all duration-200 group relative ${
          activeTool === "fib"
            ? "bg-amber-600 text-white"
            : "text-zinc-500 hover:text-zinc-950 hover:bg-zinc-100 dark:text-[#787b86] dark:hover:text-white dark:hover:bg-zinc-800"
        }`}
        title="Fibonacci Retracement"
      >
        <Compass className="w-4 h-4" />
        <span className="absolute left-14 top-1/2 -translate-y-1/2 bg-white text-[10px] font-bold text-zinc-900 px-2 py-1 rounded border border-zinc-200 shadow-xl dark:bg-zinc-950 dark:text-white dark:border-white/5 whitespace-nowrap opacity-0 group-hover:opacity-100 transition-opacity z-50 pointer-events-none uppercase tracking-wider">
          Fibonacci
        </span>
      </button>

      <button
        onClick={() => {
          handleToolClick("ray");
          if (isMobile) setMobileDrawOpen(false);
        }}
        className={`p-2 rounded-xl transition-all duration-200 group relative ${
          activeTool === "ray"
            ? "bg-orange-600 text-white"
            : "text-zinc-500 hover:text-zinc-950 hover:bg-zinc-100 dark:text-[#787b86] dark:hover:text-white dark:hover:bg-zinc-800"
        }`}
        title="Ray"
      >
        <TrendingUp className="w-4 h-4" />
        <span className="absolute left-14 top-1/2 -translate-y-1/2 bg-white text-[10px] font-bold text-zinc-900 px-2 py-1 rounded border border-zinc-200 shadow-xl dark:bg-zinc-950 dark:text-white dark:border-white/5 whitespace-nowrap opacity-0 group-hover:opacity-100 transition-opacity z-50 pointer-events-none uppercase tracking-wider">
          Ray
        </span>
      </button>

      <button
        onClick={() => {
          handleToolClick("extendedLine");
          if (isMobile) setMobileDrawOpen(false);
        }}
        className={`p-2 rounded-xl transition-all duration-200 group relative ${
          activeTool === "extendedLine"
            ? "bg-fuchsia-600 text-white"
            : "text-zinc-500 hover:text-zinc-950 hover:bg-zinc-100 dark:text-[#787b86] dark:hover:text-white dark:hover:bg-zinc-800"
        }`}
        title="Extended Line"
      >
        <ArrowRightLeft className="w-4 h-4" />
        <span className="absolute left-14 top-1/2 -translate-y-1/2 bg-white text-[10px] font-bold text-zinc-900 px-2 py-1 rounded border border-zinc-200 shadow-xl dark:bg-zinc-950 dark:text-white dark:border-white/5 whitespace-nowrap opacity-0 group-hover:opacity-100 transition-opacity z-50 pointer-events-none uppercase tracking-wider">
          Extended Line
        </span>
      </button>

      <div className={isMobile ? "hidden" : "flex-1"} />

      <button
        onClick={() => {
          handleToolClick("trash");
          if (isMobile) setMobileDrawOpen(false);
        }}
        className="p-2 rounded-xl text-[#ef5350] hover:text-red-400 hover:bg-red-500/10 transition-all duration-200 group relative"
        title="Clear all drawings"
      >
        <Trash2 className="w-4 h-4" />
        <span className="absolute left-14 top-1/2 -translate-y-1/2 bg-white text-[10px] font-bold text-zinc-900 px-2 py-1 rounded border border-zinc-200 shadow-xl dark:bg-zinc-950 dark:text-white dark:border-white/5 whitespace-nowrap opacity-0 group-hover:opacity-100 transition-opacity z-50 pointer-events-none uppercase tracking-wider">
          Clear Drawings
        </span>
      </button>
    </>
  );

  return (
    <div className="mobile-chart-shell fixed inset-x-0 bottom-[var(--mobile-nav-height,0px)] md:bottom-0 page-below-header z-40 bg-zinc-50 text-zinc-900 dark:bg-[#050816] dark:text-[#d1d4dc] flex overflow-hidden select-none font-sans">
      {/* 1. LEFT TOOLBAR (Drawing tools - Desktop) */}
      <aside className="hidden md:flex w-12 border-r border-zinc-200 bg-white/85 dark:border-[#2a2e39] dark:bg-[#1c2030]/20 flex flex-col items-center py-4 gap-4 shrink-0 z-10 select-none shadow-[4px_0_0_rgba(0,0,0,0.04)] dark:shadow-none">
        {renderDrawingTools(false)}
      </aside>

      {/* Mobile Floating Toggle for Drawing Tools */}
      <button
        onClick={() => setMobileDrawOpen((prev) => !prev)}
        className={`md:hidden fixed left-2 top-36 z-30 flex h-10 w-10 items-center justify-center rounded-xl border shadow-lg backdrop-blur-md active:scale-95 transition-all ${
          activeTool !== "cursor"
            ? "border-emerald-500 bg-emerald-500/20 text-emerald-400"
            : "border-zinc-200 bg-white/90 text-zinc-700 dark:border-white/10 dark:bg-zinc-900/90 dark:text-zinc-200"
        }`}
        aria-label={isAr ? "أدوات الرسم" : "Drawing Tools"}
        title={isAr ? "أدوات الرسم" : "Drawing Tools"}
      >
        <TrendingUp className="h-5 w-5" />
        {activeTool !== "cursor" && (
          <span className="absolute -top-1 -right-1 flex h-2.5 w-2.5">
            <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-emerald-400 opacity-75" />
            <span className="relative inline-flex rounded-full h-2.5 w-2.5 bg-emerald-500" />
          </span>
        )}
      </button>

      {/* Mobile Slide-out Drawer for Drawing Tools */}
      {mobileDrawOpen && (
        <>
          <div
            className="md:hidden fixed inset-0 z-40 bg-black/50 backdrop-blur-xs animate-fade-in"
            onClick={() => setMobileDrawOpen(false)}
          />
          <aside className="md:hidden fixed left-2 top-24 z-50 flex flex-col items-center gap-2 rounded-2xl border border-zinc-200 bg-white/95 p-2 shadow-2xl backdrop-blur-md dark:border-white/15 dark:bg-[#101525]/95 max-h-[calc(100vh-140px)] overflow-y-auto animate-in slide-in-from-left duration-200">
            <div className="flex items-center justify-between w-full px-1 pb-1 border-b border-zinc-200 dark:border-white/10">
              <span className="text-[10px] font-black text-zinc-500 dark:text-zinc-400 uppercase">
                {isAr ? "الرسم" : "Draw"}
              </span>
              <button
                onClick={() => setMobileDrawOpen(false)}
                className="p-1 rounded text-zinc-400 hover:text-zinc-700 dark:hover:text-white"
                aria-label="إغلاق"
              >
                <X className="w-3.5 h-3.5" />
              </button>
            </div>
            {renderDrawingTools(true)}
          </aside>
        </>
      )}

      {/* 2. MAIN CENTER WORKSPACE */}
      <main className="flex-1 min-w-0 h-full bg-zinc-50 dark:bg-[#050816] flex flex-col relative">
        <div className="flex-1 min-h-0 w-full relative">
          <StrategyWorkspace
            symbol={symbol}
            exchange={exchange}
            theme={theme}
            activeTool={activeTool}
            focusTimestamp={focusTimestamp}
            focusRequestId={focusRequestId}
            onToolDrawComplete={() => setActiveTool("cursor")}
            hasExplicitSymbol={hasExplicitSymbol}
            onActiveStockChange={handleActiveStockChange}
          />
        </div>
      </main>

      {/* 3. RIGHT SIDEBAR (Watchlist & Active Stock Profile) */}
      <button
        onClick={() => setRightSidebarOpen(!rightSidebarOpen)}
        style={{ right: rightSidebarOpen ? rightSidebarWidth - 1 : 0 }}
        className="hidden lg:flex absolute top-1/2 z-30 -translate-y-1/2 w-5 h-12 rounded-l-xl bg-white border-l border-y border-zinc-200 hover:bg-zinc-100 flex items-center justify-center text-zinc-500 hover:text-zinc-950 transition-all shadow-xl dark:bg-[#0c0d12] dark:border-[#2a2e39] dark:hover:bg-zinc-900 dark:text-zinc-400 dark:hover:text-white"
      >
        {rightSidebarOpen ? (
          <ChevronRight className="w-3.5 h-3.5" />
        ) : (
          <ChevronLeft className="w-3.5 h-3.5" />
        )}
      </button>

      {/* Mobile Floating Toggle for Watchlist & Details */}
      <button
        onClick={() => setMobileSidebarOpen((prev) => !prev)}
        className="lg:hidden fixed right-2 top-36 z-30 flex h-10 w-10 items-center justify-center rounded-xl border border-zinc-200 bg-white/90 shadow-lg backdrop-blur-md active:scale-95 transition-all dark:border-white/10 dark:bg-zinc-900/90 text-zinc-700 dark:text-zinc-200"
        aria-label={isAr ? "بيانات السهم وقائمة المتابعة" : "Stock details & watchlist"}
        title={isAr ? "بيانات السهم وقائمة المتابعة" : "Stock details & watchlist"}
      >
        <Activity className="h-5 w-5 text-indigo-500" />
      </button>

      {(rightSidebarOpen || mobileSidebarOpen) && (
        <>
          {mobileSidebarOpen && (
            <div
              className="lg:hidden fixed inset-0 z-40 bg-black/60 backdrop-blur-xs animate-fade-in"
              onClick={() => setMobileSidebarOpen(false)}
            />
          )}
          <aside
            style={mobileSidebarOpen ? undefined : { width: rightSidebarWidth }}
            className={`${
              mobileSidebarOpen
                ? "fixed inset-y-0 right-0 z-50 flex w-[88vw] max-w-[390px] shadow-2xl animate-in slide-in-from-right duration-200"
                : "hidden lg:flex"
            } border-l border-zinc-200 bg-white/95 backdrop-blur-2xl flex-col shrink-0 h-full relative dark:border-[#2a2e39] dark:bg-[#0c0d12]`}
          >
            {/* Mobile Header with close button */}
            {mobileSidebarOpen && (
              <div className="lg:hidden flex items-center justify-between px-4 py-3 border-b border-zinc-200 dark:border-white/10 bg-zinc-50 dark:bg-zinc-950 shrink-0">
                <span className="text-xs font-black uppercase text-zinc-900 dark:text-white">
                  {isAr ? "بيانات السهم والمتابعة" : "Symbol & Watchlist"}
                </span>
                <button
                  onClick={() => setMobileSidebarOpen(false)}
                  className="p-1.5 rounded-lg text-zinc-400 hover:text-zinc-700 dark:hover:text-white"
                  aria-label="إغلاق"
                >
                  <X className="w-4 h-4" />
                </button>
              </div>
            )}
            {/* Resize Handle (Desktop Only) */}
            <div
              onMouseDown={() => setIsResizingRightSidebar(true)}
              className="hidden lg:block absolute left-0 top-0 bottom-0 w-1 cursor-ew-resize hover:bg-indigo-500/50 hover:w-1.5 transition-all z-30"
            />
            {/* Tab Selector */}
            <div className="flex border-b border-zinc-200 dark:border-[#2a2e39] h-11 shrink-0">
              <button
                onClick={() => setActiveTab("details")}
                className={`flex-1 text-[10px] font-black uppercase tracking-wider transition-all border-b-2 flex items-center justify-center gap-1.5 ${
                  activeTab === "details"
                    ? "border-indigo-500 text-zinc-950 bg-indigo-50 dark:text-white dark:bg-zinc-900/40"
                    : "border-transparent text-zinc-500 hover:text-zinc-800 dark:hover:text-zinc-300"
                }`}
              >
                <Activity className="w-3.5 h-3.5" />
                {isAr ? "ملف السهم" : "Symbol Profile"}
              </button>
              <button
                onClick={() => setActiveTab("watchlist")}
                className={`flex-1 text-[10px] font-black uppercase tracking-wider transition-all border-b-2 flex items-center justify-center gap-1.5 ${
                  activeTab === "watchlist"
                    ? "border-indigo-500 text-zinc-950 bg-indigo-50 dark:text-white dark:bg-zinc-900/40"
                    : "border-transparent text-zinc-500 hover:text-zinc-800 dark:hover:text-zinc-300"
                }`}
              >
                <Landmark className="w-3.5 h-3.5" />
                {isAr ? "قائمة المتابعة" : "Watchlist"}
              </button>
            </div>

          <div className="flex-1 overflow-y-auto p-4 custom-scrollbar space-y-6">
            {/* TAB CONTENT: DETAILS */}
            {activeTab === "details" && (
              <div className="space-y-6 animate-fade-in">
                {/* Active stock quick header */}
                <div className="p-4 rounded-2xl border border-zinc-200 bg-white relative overflow-hidden shadow-sm dark:border-white/5 dark:bg-zinc-950/40 dark:shadow-none">
                  <div className="absolute top-0 right-0 w-32 h-32 bg-indigo-600/5 blur-2xl rounded-full" />
                  <div className="relative flex items-start justify-between gap-3">
                    <div>
                      <span className="text-[9px] font-black text-indigo-400 uppercase tracking-widest bg-indigo-500/10 px-2 py-0.5 rounded-full border border-indigo-500/20">
                        {exchange}
                      </span>
                      <h3 className="text-xl font-black text-zinc-950 dark:text-white uppercase tracking-tight mt-2">
                        {symbol}
                      </h3>
                      <p className="text-xs text-zinc-400 font-semibold leading-relaxed mt-1">
                        {loadingFunds
                          ? "Loading Profile..."
                          : fundamentals?.name || symbol}
                      </p>
                    </div>

                    <button
                      onClick={handleWatchlistToggle}
                      className={`p-2.5 rounded-xl border transition-all duration-200 active:scale-95 flex items-center justify-center shrink-0 mt-1 ${
                        isSaved(symbol)
                          ? "bg-indigo-600/15 border-indigo-500/30 text-indigo-400 hover:bg-indigo-600/25"
                          : "bg-zinc-50 border-zinc-200 text-zinc-500 hover:text-zinc-950 hover:bg-zinc-100 dark:bg-zinc-900/40 dark:border-white/5 dark:hover:text-white dark:hover:bg-zinc-800"
                      }`}
                      title={
                        isSaved(symbol)
                          ? "Remove from Watchlist"
                          : "Add to Watchlist"
                      }
                    >
                      <Star
                        className={`w-4 h-4 ${isSaved(symbol) ? "fill-indigo-400 text-indigo-400" : ""}`}
                      />
                    </button>
                  </div>
                </div>

                <div className="rounded-2xl border border-cyan-200/70 bg-gradient-to-br from-cyan-50 to-white p-4 dark:border-cyan-400/15 dark:from-cyan-950/25 dark:to-zinc-950/40">
                  <div className="flex items-center gap-2 text-xs font-bold text-cyan-800 dark:text-cyan-200">
                    <CalendarDays className="h-4 w-4 shrink-0" />
                    <span>
                      {isAr ? "تحديث بيانات التحليل" : "Analysis data updates"}
                    </span>
                    <span className="ms-auto rounded-full bg-cyan-600/10 px-2 py-1 text-[10px]">
                      {isAr ? "يوميًا" : "Daily"}
                    </span>
                  </div>
                  <p className="mt-2 text-[11px] leading-relaxed text-zinc-600 dark:text-zinc-400">
                    {isAr
                      ? "مؤشرات وتحليلات المنصة تعتمد على بيانات السوق المتاحة وتُحدّث ضمن دورة التحديث اليومية؛ لذلك قد تختلف عن حركة السعر اللحظية الظاهرة في الرسم."
                      : "The platform’s indicators and analysis use available market data refreshed in the daily update cycle, so they may differ from the live price movement shown on this chart."}
                  </p>
                  <div className="mt-3 flex items-start gap-2 border-t border-cyan-200/70 pt-3 text-[11px] leading-relaxed text-zinc-600 dark:border-cyan-400/10 dark:text-zinc-400">
                    <BrainCircuit className="mt-0.5 h-4 w-4 shrink-0 text-indigo-500" />
                    <span>
                      {isAr
                        ? "قراءة السهم تجمع مؤشرات فنية وسياق السوق؛ والإشارات الفنية السابقة موضحة على الرسم بحسب تاريخها. الأداء السابق لا يضمن النتائج المقبلة."
                        : "Stock analysis combines technical indicators with market context. Past signals appear on the chart by date; past performance does not guarantee future results."}
                    </span>
                  </div>
                </div>

                <section className="p-4 rounded-2xl border border-indigo-200 bg-indigo-50/70 space-y-3 dark:border-indigo-500/15 dark:bg-indigo-500/[0.03]">
                  <h4 className="text-sm font-black text-zinc-950 dark:text-white">
                    {isAr
                      ? "الإشارات الفنية السابقة للسهم"
                      : "Past technical signals for this stock"}
                  </h4>
                  {loadingRecommendations ? (
                    <div className="flex items-center gap-2 text-xs text-zinc-500">
                      <Loader2 className="w-4 h-4 animate-spin" />
                      {isAr
                        ? "جاري تحميل الإشارات..."
                        : "Loading signals..."}
                    </div>
                  ) : recommendationsError ? (
                    <p className="text-xs text-red-500">
                      {isAr
                        ? "تعذر تحميل سجل الإشارات."
                        : "Could not load signal history."}
                    </p>
                  ) : recommendations.length === 0 ? (
                    <p className="text-xs text-zinc-500">
                      {isAr
                        ? "لا توجد إشارات سابقة متاحة لهذا السهم."
                        : "No signals available for this stock."}
                    </p>
                  ) : (
                    <>
                      <div className="grid grid-cols-2 gap-2 text-center">
                        <div className="rounded-lg bg-white/70 p-2 dark:bg-zinc-900/40">
                          <div className="text-lg font-black">
                            {recommendations.length}
                          </div>
                          <div className="text-[10px] text-zinc-500">
                            {isAr ? "إجمالي الإشارات" : "Signals"}
                          </div>
                        </div>
                        <div className="rounded-lg bg-white/70 p-2 dark:bg-zinc-900/40">
                          <div className="text-lg font-black">
                            {closedRecommendations.length}
                          </div>
                          <div className="text-[10px] text-zinc-500">
                            {isAr ? "مغلقة" : "Closed"}
                          </div>
                        </div>
                        <div className="rounded-lg bg-white/70 p-2 dark:bg-zinc-900/40">
                          <div className="text-lg font-black text-emerald-500">
                            {closedRecommendations.length
                              ? `${Math.round((wins / closedRecommendations.length) * 100)}%`
                              : "—"}
                          </div>
                          <div className="text-[10px] text-zinc-500">
                            {isAr ? "نسبة النجاح" : "Win rate"}
                          </div>
                        </div>
                        <div className="rounded-lg bg-white/70 p-2 dark:bg-zinc-900/40">
                          <div
                            className={`text-lg font-black ${averageReturn !== null && averageReturn >= 0 ? "text-emerald-500" : "text-red-500"}`}
                          >
                            {averageReturn === null
                              ? "—"
                              : `${averageReturn.toFixed(1)}%`}
                          </div>
                          <div className="text-[10px] text-zinc-500">
                            {isAr
                              ? "متوسط العائد المغلق"
                              : "Avg. closed return"}
                          </div>
                        </div>
                      </div>
                      <p className="text-[10px] text-zinc-500">
                        {isAr
                          ? "الإحصاءات تخص الإشارات الفنية المتاحة لحسابك فقط."
                          : "Statistics cover signals available to your account."}
                      </p>
                      <div className="space-y-2 max-h-64 overflow-y-auto custom-scrollbar">
                        {recommendations.map((row) => (
                          <div
                            key={row.id}
                            className="rounded-lg border border-zinc-200 bg-white/70 p-2 dark:border-white/10 dark:bg-zinc-900/40"
                          >
                            <button
                              className="w-full text-start flex items-center justify-between text-xs font-semibold"
                              onClick={() => {
                                setSelectedRecommendationId(
                                  row.id === selectedRecommendationId
                                    ? null
                                    : row.id,
                                );
                                jumpToDate(row.created_at);
                              }}
                            >
                              <span>
                                {new Date(row.created_at).toLocaleDateString(
                                  isAr ? "ar-EG" : "en-US",
                                )}
                              </span>
                              <span
                                className={
                                  String(row.status).toLowerCase() === "win"
                                    ? "text-emerald-500"
                                    : String(row.status).toLowerCase() ===
                                        "loss"
                                      ? "text-red-500"
                                      : "text-amber-500"
                                }
                              >
                                {String(row.status || "open").toUpperCase()}
                              </span>
                            </button>
                            <div className="mt-2 flex gap-2">
                              <button
                                onClick={() => {
                                  setSelectedRecommendationId(row.id);
                                  jumpToDate(row.created_at);
                                }}
                                className="rounded bg-emerald-500/15 px-2 py-1 text-[10px] font-bold text-emerald-600 dark:text-emerald-400"
                              >
                                {isAr ? "اذهب للدخول" : "Go to entry"}
                              </button>
                              {row.exit_at && (
                                <button
                                  onClick={() => {
                                    setSelectedRecommendationId(row.id);
                                    jumpToDate(row.exit_at);
                                  }}
                                  className="rounded bg-red-500/15 px-2 py-1 text-[10px] font-bold text-red-600 dark:text-red-400"
                                >
                                  {isAr ? "اذهب للخروج" : "Go to exit"}
                                </button>
                              )}
                            </div>
                          </div>
                        ))}
                      </div>
                      {selectedRecommendation && (
                        <div className="rounded-lg border border-indigo-500/20 p-3 text-xs space-y-1">
                          <div className="font-bold">
                            {isAr ? "تفاصيل الإشارة" : "Signal details"}{" "}
                            · {selectedRecommendation.signal || "BUY"}
                          </div>
                          <div>
                            {isAr ? "الدخول" : "Entry"}:{" "}
                            {selectedRecommendation.entry_price ?? "—"} ·{" "}
                            {isAr ? "الخروج" : "Exit"}:{" "}
                            {selectedRecommendation.exit_price ?? "—"}
                          </div>
                          <div>
                            {isAr ? "الهدف" : "Target"}:{" "}
                            {selectedRecommendation.target_price ?? "—"} ·{" "}
                            {isAr ? "وقف الخسارة" : "Stop"}:{" "}
                            {selectedRecommendation.stop_loss ?? "—"}
                          </div>
                          <div>
                            {isAr ? "العائد" : "Return"}:{" "}
                            {selectedRecommendation.profit_loss_pct == null
                              ? "—"
                              : `${Number(selectedRecommendation.profit_loss_pct).toFixed(2)}%`}
                          </div>
                        </div>
                      )}
                    </>
                  )}
                </section>

                {/* Company Profile Details */}
                <div className="space-y-4">
                  <span className="text-[10px] font-black text-zinc-500 uppercase tracking-wider block border-b border-zinc-200 dark:border-[#2a2e39] pb-1.5">
                    Fundamentals Data
                  </span>

                  {loadingFunds ? (
                    <div className="flex items-center justify-center py-8">
                      <Loader2 className="w-6 h-6 animate-spin text-indigo-500" />
                    </div>
                  ) : (
                    <div className="grid grid-cols-2 gap-4">
                      {/* Market Cap */}
                      <div className="p-3 rounded-xl border border-zinc-200 bg-white flex flex-col gap-1 dark:border-white/5 dark:bg-zinc-900/20">
                        <span className="text-[8px] font-black text-zinc-500 uppercase tracking-wider">
                          Mkt Cap
                        </span>
                        <span className="font-mono font-bold text-zinc-950 dark:text-white text-xs mt-0.5">
                          {formatCompact(
                            fundamentals?.marketCap || fundamentals?.MarketCap,
                          )}
                        </span>
                      </div>

                      {/* PE Ratio */}
                      <div className="p-3 rounded-xl border border-zinc-200 bg-white flex flex-col gap-1 dark:border-white/5 dark:bg-zinc-900/20">
                        <span className="text-[8px] font-black text-zinc-500 uppercase tracking-wider">
                          P/E Ratio
                        </span>
                        <span className="font-mono font-bold text-zinc-950 dark:text-white text-xs mt-0.5">
                          {fundamentals?.peRatio ||
                            fundamentals?.PERatio ||
                            "N/A"}
                        </span>
                      </div>

                      {/* EPS */}
                      <div className="p-3 rounded-xl border border-zinc-200 bg-white flex flex-col gap-1 dark:border-white/5 dark:bg-zinc-900/20">
                        <span className="text-[8px] font-black text-zinc-500 uppercase tracking-wider">
                          EPS
                        </span>
                        <span className="font-mono font-bold text-zinc-950 dark:text-white text-xs mt-0.5">
                          {fundamentals?.eps || fundamentals?.EPS || "N/A"}
                        </span>
                      </div>

                      {/* Beta */}
                      <div className="p-3 rounded-xl border border-zinc-200 bg-white flex flex-col gap-1 dark:border-white/5 dark:bg-zinc-900/20">
                        <span className="text-[8px] font-black text-zinc-500 uppercase tracking-wider">
                          Beta
                        </span>
                        <span className="font-mono font-bold text-zinc-950 dark:text-white text-xs mt-0.5">
                          {fundamentals?.beta || fundamentals?.Beta || "N/A"}
                        </span>
                      </div>

                      {/* Dividend Yield */}
                      <div className="p-3 rounded-xl border border-zinc-200 bg-white flex flex-col gap-1 col-span-2 dark:border-white/5 dark:bg-zinc-900/20">
                        <span className="text-[8px] font-black text-zinc-500 uppercase tracking-wider">
                          Dividend Yield
                        </span>
                        <span className="font-mono font-bold text-zinc-950 dark:text-white text-xs mt-0.5">
                          {fundamentals?.dividendYield !== undefined
                            ? `${(Number(fundamentals?.dividendYield) * 100).toFixed(2)}%`
                            : fundamentals?.DividendYield !== undefined
                              ? `${(Number(fundamentals?.DividendYield) * 100).toFixed(2)}%`
                              : "N/A"}
                        </span>
                      </div>
                    </div>
                  )}
                </div>

                {/* Classification info */}
                {!loadingFunds && fundamentals && (
                  <div className="space-y-3">
                    <span className="text-[10px] font-black text-zinc-500 uppercase tracking-wider block border-b border-zinc-200 dark:border-[#2a2e39] pb-1.5">
                      Categorization
                    </span>
                    <div className="space-y-2 text-xs font-semibold">
                      <div className="flex justify-between py-1 border-b border-zinc-200 dark:border-white/5">
                        <span className="text-zinc-500">Sector:</span>
                        <span className="text-zinc-700 dark:text-zinc-300 text-right">
                          {fundamentals?.sector || "N/A"}
                        </span>
                      </div>
                      <div className="flex justify-between py-1 border-b border-zinc-200 dark:border-white/5">
                        <span className="text-zinc-500">Industry:</span>
                        <span className="text-zinc-700 dark:text-zinc-300 text-right">
                          {fundamentals?.industry || "N/A"}
                        </span>
                      </div>
                      <div className="flex justify-between py-1">
                        <span className="text-zinc-500">Currency:</span>
                        <span className="text-zinc-700 dark:text-zinc-300 text-right uppercase">
                          {fundamentals?.currency || "EGP"}
                        </span>
                      </div>
                    </div>
                  </div>
                )}
              </div>
            )}

            {/* TAB CONTENT: WATCHLIST */}
            {activeTab === "watchlist" && (
              <div className="space-y-4 animate-fade-in h-full flex flex-col min-h-0">
                <div className="flex items-center justify-between gap-3 border-b border-zinc-200 dark:border-[#2a2e39] pb-3">
                  <div className="text-right">
                    <span className="text-[10px] font-black text-zinc-500 uppercase tracking-wider block">
                      قائمة المراقبة
                    </span>
                    <span className="text-[10px] text-zinc-600 font-semibold">
                      {user
                        ? `${watchlist.length} سهم محفوظ`
                        : "سجل الدخول للمزامنة"}
                    </span>
                  </div>
                  <button
                    onClick={handleWatchlistToggle}
                    className={`h-9 w-9 rounded-xl border flex items-center justify-center transition-all active:scale-95 ${
                      isSaved(symbol)
                        ? "bg-indigo-600/15 border-indigo-500/30 text-indigo-300"
                        : "bg-zinc-50 border-zinc-200 text-zinc-500 hover:text-zinc-950 hover:bg-zinc-100 dark:bg-zinc-900/40 dark:border-white/10 dark:text-zinc-400 dark:hover:text-white dark:hover:bg-zinc-800"
                    }`}
                    title={
                      isSaved(symbol)
                        ? "إزالة السهم الحالي"
                        : "إضافة السهم الحالي"
                    }
                  >
                    {isSaved(symbol) ? (
                      <Star className="w-4 h-4 fill-indigo-300" />
                    ) : (
                      <Plus className="w-4 h-4" />
                    )}
                  </button>
                </div>

                <div className="flex-1 flex flex-col gap-2 overflow-y-auto no-scrollbar pb-6 min-h-0">
                  {!user ? (
                    <div className="text-center py-8 px-4 rounded-xl bg-zinc-50 border border-dashed border-zinc-300 space-y-3 dark:bg-zinc-950/25 dark:border-white/10">
                      <Landmark className="w-6 h-6 text-zinc-600 mx-auto" />
                      <p className="text-xs text-zinc-500 leading-relaxed">
                        قم بتسجيل الدخول لمشاهدة وتعديل قائمة المراقبة الحقيقية
                        الخاصة بك.
                      </p>
                      <button
                        onClick={() =>
                          router.push(
                            `/login?redirect=/chart?symbol=${encodeURIComponent(symbol)}&exchange=${encodeURIComponent(exchange)}`,
                          )
                        }
                        className="w-full py-2 text-[10px] font-black bg-indigo-600 text-white rounded-lg hover:bg-indigo-700 transition-colors uppercase tracking-wider"
                      >
                        تسجيل الدخول
                      </button>
                    </div>
                  ) : watchlist.length === 0 ? (
                    <div className="text-center py-8 px-4 rounded-xl bg-zinc-50 border border-dashed border-zinc-300 space-y-3 dark:bg-zinc-950/25 dark:border-white/10">
                      <Star className="w-6 h-6 text-zinc-600 mx-auto" />
                      <p className="text-xs text-zinc-500 leading-relaxed">
                        القائمة فارغة. اضغط زر النجمة لإضافة السهم الحالي.
                      </p>
                    </div>
                  ) : (
                    watchlist.map((item) => (
                      <div
                        key={item.id}
                        className={`group relative p-3 rounded-xl border transition-all active:scale-[0.99] ${
                          symbol.toLowerCase() === item.symbol.toLowerCase()
                            ? "bg-indigo-50 border-indigo-500/30 text-zinc-950 dark:bg-indigo-600/10 dark:text-white"
                            : "bg-white border-zinc-200 hover:bg-zinc-50 text-zinc-600 dark:bg-zinc-900/20 dark:border-white/5 dark:hover:bg-zinc-900/50 dark:text-zinc-400"
                        }`}
                      >
                        <div className="flex items-start justify-between gap-2">
                          <button
                            onClick={() =>
                              selectSymbol(
                                item.symbol,
                                item.metadata?.exchange || exchange || "EGX",
                              )
                            }
                            className="flex-1 text-right flex flex-col min-w-0"
                          >
                            <span className="text-sm font-black text-zinc-950 dark:text-white uppercase">
                              {item.symbol}
                            </span>
                            <span className="text-[10px] text-zinc-500 font-semibold truncate w-full mt-0.5">
                              {item.name || item.symbol}
                            </span>
                          </button>
                          <div className="flex items-center gap-1">
                            <button
                              onClick={() => router.push("/profile")}
                              className="text-zinc-500 hover:text-indigo-600 p-1.5 rounded-lg hover:bg-zinc-100 dark:hover:text-indigo-300 dark:hover:bg-white/5 transition-all"
                              title="تعديل من البروفايل"
                            >
                              <ExternalLink className="w-3.5 h-3.5" />
                            </button>
                            <button
                              onClick={(e) => {
                                e.stopPropagation();
                                removeSymbol(item.id);
                              }}
                              className="text-zinc-500 hover:text-red-500 p-1.5 rounded-lg hover:bg-zinc-100 dark:hover:text-red-400 dark:hover:bg-white/5 transition-all"
                              title="إزالة"
                            >
                              <Trash2 className="w-3.5 h-3.5" />
                            </button>
                          </div>
                        </div>
                      </div>
                    ))
                  )}
                </div>
              </div>
            )}
          </div>
        </aside>
        </>
      )}
    </div>
  );
}

export default function ChartPage() {
  return (
    <Suspense
      fallback={
        <div className="w-screen h-screen flex flex-col items-center justify-center bg-zinc-50 text-zinc-500 dark:bg-[#050816] dark:text-[#787b86]">
          <Loader2 className="w-8 h-8 animate-spin text-[#2962ff] mb-2" />
          <span className="text-xs font-bold uppercase tracking-wider">
            Loading Trading Workspace...
          </span>
        </div>
      }
    >
      <ChartContent />
    </Suspense>
  );
}
