"use client";

import React, { useState, useEffect, useMemo, useCallback, useRef } from "react";
import { createPortal } from "react-dom";
import Link from "next/link";
import {
  Zap,
  Lock,
  ShieldCheck,
  TrendingUp,
  TrendingDown,
  Clock,
  Sparkles,
  ArrowUpRight,
  ArrowDownRight,
  BarChart2,
  CheckCircle2,
  XCircle,
  Info,
  ChevronRight,
  ChevronLeft,
  ChevronDown,
  ChevronUp,
  Flame,
  Calendar as CalendarIcon,
  Layers,
  Award,
  AlertTriangle,
  RefreshCw,
  Search,
  Filter,
  X,
  Target,
  ExternalLink,
  Crown,
  Check,
  Percent,
  Grid,
  List,
  History,
  Activity
} from "lucide-react";
import StockLogo from "./StockLogo";
import RecommendationDetailLevels, { positiveStoredDetailPrice } from "./RecommendationDetailLevels";
import detailStyles from "./RecommendationDetail.module.css";
import type { TradeView } from "./TradeStrategyTabs";
import ShortSwingTradeChart from "./short-swings/TradeChart";
import { requestShortSwings, invalidateShortSwingsRequest } from "@/lib/short-swings-client";
import { formatShortSwingReturn, shortSwingQuote } from "@/lib/short-swings-view";
import { isShariaCompliant } from "@/lib/shariaStocks";
import { useLanguage } from "@/contexts/LanguageContext";
import { useTheme } from "@/contexts/ThemeContext";
import { useMarket } from "@/contexts/MarketContext";

/** Map engine exit reason codes to consistent Arabic labels for trade tables and modals. */
function formatShortSwingExitReason(trade: { reason?: string; exit_reason?: string }): string {
  if (trade.reason === "take_profit") return "جني أرباح المستهدف (+13%)";
  if (trade.reason === "ema10_break") return "إغلاق تحت EMA10 (ركوب اتجاه)";
  if (trade.reason === "ema20_break") return "إغلاق تحت EMA20 (ركوب اتجاه)";
  if (trade.reason === "stop_be") return "وقف حماية الأرباح والتعادل";
  if (trade.reason === "stop_loss") return "وقف خسارة -4%";
  return trade.exit_reason || trade.reason || "انتهاء المدة";
}

export interface ShortSwingTrade {
  symbol: string;
  name_ar?: string;
  name_en?: string;
  sector?: string;
  entry_date: string;
  signal_date?: string;
  exit_date?: string;
  entry_price?: number | null;
  current_price?: number | null;
  exit_price?: number | null;
  return_pct: number | null;
  price_date?: string | null;
  ema10_trend?: number | null;
  trailing_stop?: number | null;
  stop_loss?: number | null;
  take_profit?: number | null;
  is_breakeven_protected?: boolean;
  max_gain_pct?: number;
  trigger_type?: string;
  status?: string;
  sessions?: number;
  reason?: string;
  exit_reason?: string;
  is_locked?: boolean;
  is_pending_entry?: boolean;
  reference_close?: number | null;
  notes?: string;
}

export interface ShortSwingsData {
  is_pro: boolean;
  /** Legacy combined KPI payload is intentionally not used for current/public metrics. */
  kpis?: Record<string, any>;
  display_freshness?: "current_verified" | "previous_verified" | "legacy_unverified" | "unavailable";
  expected_session?: string | null;
  data_health?: string | Record<string, any> | null;
  performance_basis?: string;
  published_signal_kpis?: {
    profit_factor: number;
    win_rate_pct: number;
    total_return_pct: number;
    max_drawdown_pct: number;
    avg_holding_days: number;
    avg_win_pct: number;
    avg_loss_pct: number;
    top_win_pct: number;
    monthly_trades_avg: number;
    total_trades?: number;
  };
  historical_simulation_kpis?: Record<string, any> | null;
  active_trades: ShortSwingTrade[];
  closed_trades: ShortSwingTrade[];
  total_active: number | null;
  total_closed: number;
  as_of?: string;
  phase?: "morning" | "midday" | "close";
  computed_at?: string;
  cutoff_date_15d?: string;
  upgrade_cta?: string;
}

const safeNum = (val: unknown, fallback: number = 0): number => {
  const n = Number(val);
  return Number.isFinite(n) ? n : fallback;
};

const optionalMetric = (value: unknown, digits = 1): string => {
  if ((typeof value !== "number" && typeof value !== "string") || String(value).trim() === "") return "—";
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed.toFixed(digits) : "—";
};

interface ShortSwingsTabProps {
  isPro?: boolean;
  viewerKey?: string;
  viewerReady?: boolean;
  onSelectStock?: (stock: any) => void;
  initialView?: TradeView;
}

export default function ShortSwingsTab({ isPro = false, viewerKey = "anonymous", viewerReady = true, onSelectStock, initialView = "active" }: ShortSwingsTabProps) {
  const { language } = useLanguage();
  const isAr = language === "ar";
  const { theme } = useTheme();
  const { market, isSaudi, currencyLabel } = useMarket();
  const trailLabel = market === "tasi" ? "EMA20" : market === "egx" ? "EMA10" : (isAr ? "حسب السوق" : "market profile");

  const [data, setData] = useState<ShortSwingsData | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [loadError, setLoadError] = useState(false);
  const requestVersion = useRef(0);
  const entitlementRefresh = useRef(false);
  const [viewMode, setViewMode] = useState<TradeView>(initialView);
  useEffect(() => { setViewMode(initialView); }, [initialView]);
  const [isGuideOpen, setIsGuideOpen] = useState(false);
  const toggleGuide = useCallback(() => {
    setIsGuideOpen((prev) => !prev);
  }, []);

  // Helper for YYYY-MM-DD formatting
  const formatYMD = (d: Date) => {
    const y = d.getFullYear();
    const m = String(d.getMonth() + 1).padStart(2, "0");
    const day = String(d.getDate()).padStart(2, "0");
    return `${y}-${m}-${day}`;
  };

  const todayDateStr = useMemo(() => formatYMD(new Date()), []);

  // Calendar Navigation State (Matching RecommendationCalendar)
  const [currentDate, setCurrentDate] = useState(() => new Date());
  const [filterPreset, setFilterPreset] = useState<"this_month" | "last_month" | "30days" | "all">("this_month");
  const [calendarViewType, setCalendarViewType] = useState<"grid" | "list">("grid");
  const [selectedDayTrades, setSelectedDayTrades] = useState<{
    date: string;
    trades: ShortSwingTrade[];
    activeTrades?: ShortSwingTrade[];
    createdTrades?: ShortSwingTrade[];
  } | null>(null);
  const [dayModalFilter, setDayModalFilter] = useState<"all" | "created" | "closed">("all");

  const year = currentDate.getFullYear();
  const month = currentDate.getMonth();

  const monthNamesAr = [
    "يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو",
    "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر"
  ];
  const monthNamesEn = [
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December"
  ];

  const currentMonthName = isAr ? monthNamesAr[month] : monthNamesEn[month];
  const realCurrentMonthIndex = useMemo(() => new Date().getMonth(), []);
  const realCurrentMonthName = isAr ? monthNamesAr[realCurrentMonthIndex] : monthNamesEn[realCurrentMonthIndex];
  const currentMonthStr = `${year}-${String(month + 1).padStart(2, "0")}`;

  const prevMonth = () => {
    setCurrentDate((prev) => new Date(prev.getFullYear(), prev.getMonth() - 1, 1));
    setFilterPreset("this_month");
  };

  const nextMonth = () => {
    setCurrentDate((prev) => new Date(prev.getFullYear(), prev.getMonth() + 1, 1));
    setFilterPreset("this_month");
  };

  const goToToday = () => {
    const today = new Date();
    setCurrentDate(new Date(today.getFullYear(), today.getMonth(), 1));
    setFilterPreset("this_month");
    const todayStr = formatYMD(today);
    const dayTrades = tradesByDate.get(todayStr) || [];
    const dayActive = activeTradesByDate.get(todayStr) || [];
    setSelectedDayTrades({
      date: todayStr,
      trades: dayTrades,
      activeTrades: dayActive.length > 0 ? dayActive : activeTrades,
    });
    setDayModalFilter("all");
  };

  // Active trades state
  const [selectedActiveTrade, setSelectedActiveTrade] = useState<ShortSwingTrade | null>(null);
  const [activeSearchTerm, setActiveSearchTerm] = useState("");
  const [activeSector, setActiveSector] = useState("");
  const [activeShariaOnly, setActiveShariaOnly] = useState(false);

  // Search & filter state
  const [searchTerm, setSearchTerm] = useState("");
  const [selectedSector, setSelectedSector] = useState("");
  const [filterResult, setFilterResult] = useState<"all" | "win" | "loss">("all");
  const [page, setPage] = useState(1);
  const pageSize = 15;
  const [shariaOnly, setShariaOnly] = useState(false);
  const [timeRange, setTimeRange] = useState<"all" | "7d" | "30d">("all");
  const [sortBy, setSortBy] = useState<string>("entry_date");
  const [sortOrder, setSortOrder] = useState<"asc" | "desc">("desc");

  const [allFilterResult, setAllFilterResult] = useState<"all" | "active" | "win" | "loss">("all");
  const [allPage, setAllPage] = useState(1);

  const loadData = useCallback(async (isRefresh = false) => {
    const version = ++requestVersion.current;
    try {
      setLoadError(false);
      if (isRefresh) setRefreshing(true);
      else setLoading(true);

      const response = await requestShortSwings(viewerKey, isRefresh, isSaudi ? "tasi" : "egx");
      if (version !== requestVersion.current) return;
      const json = { ...response, active_trades: (response.active_trades || []).map((trade: ShortSwingTrade) => {
        if (trade.is_pending_entry) return trade;
        const quote = shortSwingQuote(trade, response.as_of);
        return { ...trade, current_price: quote.price, return_pct: quote.returnPct };
      }) };
      setData(json);
    } catch (err) {
      if (version !== requestVersion.current) return;
      setLoadError(true);
      console.error("Failed to load short swings data:", err);
    } finally {
      if (version === requestVersion.current) {
        setLoading(false);
        setRefreshing(false);
      }
    }
  }, [viewerKey, market]);

  useEffect(() => {
    if (!viewerReady) return;
    setData(null);
    loadData();

    // Listen to entitlement changes to unmask immediately on subscription
    const handleEntitlements = () => {
      if (entitlementRefresh.current) return;
      entitlementRefresh.current = true;
      setData(null);
      invalidateShortSwingsRequest(viewerKey, isSaudi ? "tasi" : "egx");
      void loadData().finally(() => { entitlementRefresh.current = false; });
    };
    const handleStorage = (event: StorageEvent) => {
      if (event.key === "egx_entitlements_timestamp" || event.key === "egx_pro_active") handleEntitlements();
    };
    window.addEventListener("egx:entitlements-updated", handleEntitlements);
    window.addEventListener("storage", handleStorage);

    return () => {
      ++requestVersion.current;
      window.removeEventListener("egx:entitlements-updated", handleEntitlements);
      window.removeEventListener("storage", handleStorage);
    };
  }, [loadData, viewerKey, viewerReady, market]);

  const kpis = useMemo(() => {
    // Do not relabel legacy/backtest totals as published signal performance.
    const raw = data?.published_signal_kpis;
    const numeric = (value: unknown): number | null => {
      if ((typeof value !== "number" && typeof value !== "string") || String(value).trim() === "") return null;
      const parsed = Number(value);
      return Number.isFinite(parsed) ? parsed : null;
    };
    return {
      profit_factor: numeric(raw?.profit_factor), win_rate_pct: numeric(raw?.win_rate_pct),
      total_return_pct: numeric(raw?.total_return_pct), max_drawdown_pct: numeric(raw?.max_drawdown_pct),
      avg_holding_days: numeric(raw?.avg_holding_days), avg_win_pct: numeric(raw?.avg_win_pct),
      avg_loss_pct: numeric(raw?.avg_loss_pct), top_win_pct: numeric(raw?.top_win_pct),
      monthly_trades_avg: numeric(raw?.monthly_trades_avg), total_trades: numeric(raw?.total_trades),
    };
  }, [data?.published_signal_kpis]);

  // Strict Deduplication & Integrity Guard for Short Swings
  const cleanClosedTrades = useMemo(() => {
    const seen = new Set<string>();
    const list: ShortSwingTrade[] = [];
    (data?.closed_trades || []).forEach((t) => {
      if (!t || !t.symbol) return;
      const key = (t as any).id || `${t.symbol}_${t.entry_date || t.signal_date}_${t.exit_date}`;
      if (!seen.has(key)) {
        seen.add(key);
        list.push(t);
      }
    });
    return list;
  }, [data?.closed_trades]);

  const cleanActiveTrades = useMemo(() => {
    const closedKeys = new Set(cleanClosedTrades.map((t) => `${t.symbol}_${t.entry_date || t.signal_date}`));
    const seen = new Set<string>();
    const list: ShortSwingTrade[] = [];
    (data?.active_trades || []).forEach((t, index) => {
      if (!t || !t.symbol) return;
      const entryD = t.entry_date || t.signal_date;
      const key = t.is_locked ? `locked_${index}` : ((t as any).id || `${t.symbol}_${entryD}`);
      if (!seen.has(key) && !closedKeys.has(`${t.symbol}_${entryD}`)) {
        seen.add(key);
        list.push(t);
      }
    });
    return list;
  }, [data?.active_trades, cleanClosedTrades]);

  const displayFreshness = data?.display_freshness || "legacy_unverified";
  const activeTrades = displayFreshness === "current_verified" ? cleanActiveTrades : [];
  const closedTrades = cleanClosedTrades;
  const userHasPro = data?.is_pro ?? isPro;

  // Group closed trades by exit_date (when trade finished)
  const tradesByDate = useMemo(() => {
    const map = new Map<string, ShortSwingTrade[]>();
    closedTrades.forEach((t) => {
      if (!t.exit_date) return;
      const arr = map.get(t.exit_date) || [];
      arr.push(t);
      map.set(t.exit_date, arr);
    });
    return map;
  }, [closedTrades]);

  // Group active trades by entry_date (or signal_date if entry_date is not set yet)
  const activeTradesByDate = useMemo(() => {
    const map = new Map<string, ShortSwingTrade[]>();
    activeTrades.forEach((t) => {
      const d = t.entry_date || t.signal_date;
      if (!d) return;
      const arr = map.get(d) || [];
      arr.push(t);
      map.set(d, arr);
    });
    return map;
  }, [activeTrades]);

  // Group all trades by entry_date (when trade was initiated)
  const allTradesByEntryDate = useMemo(() => {
    const map = new Map<string, ShortSwingTrade[]>();
    closedTrades.forEach((t) => {
      const d = t.entry_date || t.signal_date;
      if (!d) return;
      const arr = map.get(d) || [];
      arr.push(t);
      map.set(d, arr);
    });
    activeTrades.forEach((t) => {
      const d = t.entry_date || t.signal_date;
      if (!d) return;
      const arr = map.get(d) || [];
      if (!arr.some((ex) => (ex as any).id && (t as any).id ? (ex as any).id === (t as any).id : ex.symbol === t.symbol && (ex.entry_date || ex.signal_date) === (t.entry_date || t.signal_date))) {
        arr.push(t);
      }
      map.set(d, arr);
    });
    return map;
  }, [closedTrades, activeTrades]);

  // Active trades in current viewed month / preset trades
  const viewedActiveTrades = useMemo(() => {
    if (filterPreset === "all") {
      return activeTrades;
    }
    if (filterPreset === "30days") {
      const now = new Date();
      const thirtyDaysAgo = new Date(now.getTime() - 30 * 24 * 60 * 60 * 1000);
      const cutoffStr = formatYMD(thirtyDaysAgo);
      return activeTrades.filter((t) => {
        const d = t.entry_date || t.signal_date || "";
        return d >= cutoffStr;
      });
    }
    return activeTrades.filter((t) => {
      const d = t.entry_date || t.signal_date || "";
      return d.startsWith(currentMonthStr);
    });
  }, [activeTrades, currentMonthStr, filterPreset]);

  // Current viewed month / preset trades
  const viewedTrades = useMemo(() => {
    if (filterPreset === "all") {
      return closedTrades;
    }
    if (filterPreset === "30days") {
      const now = new Date();
      const thirtyDaysAgo = new Date(now.getTime() - 30 * 24 * 60 * 60 * 1000);
      const cutoffStr = formatYMD(thirtyDaysAgo);
      return closedTrades.filter((t) => t.exit_date && t.exit_date >= cutoffStr);
    }
    return closedTrades.filter((t) => t.exit_date?.startsWith(currentMonthStr));
  }, [closedTrades, currentMonthStr, filterPreset]);

  // Month KPI stats
  const monthStats = useMemo(() => {
    const total = viewedTrades.length;
    if (total === 0) return { total: 0, wins: 0, losses: 0, winRate: 0, netReturn: 0, bestTrade: null };

    const wins = viewedTrades.filter((t) => safeNum(t.return_pct) > 0).length;
    const losses = viewedTrades.filter((t) => safeNum(t.return_pct) <= 0).length;
    const winRate = total > 0 ? (wins / total) * 100 : 0;
    const netReturn = viewedTrades.reduce((acc, t) => acc + safeNum(t.return_pct), 0);
    const bestTrade = [...viewedTrades].sort((a, b) => safeNum(b.return_pct) - safeNum(a.return_pct))[0] || null;

    return { total, wins, losses, winRate, netReturn, bestTrade };
  }, [viewedTrades]);

  // Generate calendar days for current viewed month with standard padding
  const calendarDays = useMemo(() => {
    const firstDay = new Date(year, month, 1);
    const lastDay = new Date(year, month + 1, 0);
    const totalDays = lastDay.getDate();

    const startDayOfWeek = firstDay.getDay(); // 0 = Sunday

    const days = [];

    // Previous month padding
    const prevMonthLastDay = new Date(year, month, 0).getDate();
    for (let i = startDayOfWeek - 1; i >= 0; i--) {
      const dayNum = prevMonthLastDay - i;
      const prevDate = new Date(year, month - 1, dayNum);
      const mStr = String(prevDate.getMonth() + 1).padStart(2, "0");
      const dStr = String(dayNum).padStart(2, "0");
      const dateStr = `${prevDate.getFullYear()}-${mStr}-${dStr}`;
      const dayOfWeek = prevDate.getDay();
      const isWeekend = dayOfWeek === 5 || dayOfWeek === 6;
      days.push({
        dayNum,
        dateStr,
        isCurrentMonth: false,
        isWeekend
      });
    }

    // Days of current month
    for (let d = 1; d <= totalDays; d++) {
      const currDate = new Date(year, month, d);
      const dayOfWeek = currDate.getDay();
      const isWeekend = dayOfWeek === 5 || dayOfWeek === 6; // Friday (5) or Saturday (6)
      const dateStr = `${currentMonthStr}-${String(d).padStart(2, "0")}`;
      days.push({
        dayNum: d,
        dateStr,
        isCurrentMonth: true,
        isWeekend
      });
    }

    // Next month padding to complete rows of 7
    const totalCells = Math.ceil(days.length / 7) * 7;
    const nextPadding = totalCells - days.length;
    for (let n = 1; n <= nextPadding; n++) {
      const nextDate = new Date(year, month + 1, n);
      const mStr = String(nextDate.getMonth() + 1).padStart(2, "0");
      const dStr = String(n).padStart(2, "0");
      const dateStr = `${nextDate.getFullYear()}-${mStr}-${dStr}`;
      const dayOfWeek = nextDate.getDay();
      const isWeekend = dayOfWeek === 5 || dayOfWeek === 6;
      days.push({
        dayNum: n,
        dateStr,
        isCurrentMonth: false,
        isWeekend
      });
    }

    return days;
  }, [year, month, currentMonthStr]);

  // Unique sectors
  const sectors = useMemo(() => {
    const set = new Set<string>();
    closedTrades.forEach((t) => {
      if (t.sector) set.add(t.sector);
    });
    activeTrades.forEach((t) => {
      if (t.sector) set.add(t.sector);
    });
    return Array.from(set).sort();
  }, [closedTrades, activeTrades]);

  const handleHeaderClick = (field: string) => {
    if (sortBy === field) {
      setSortOrder((prev) => (prev === "asc" ? "desc" : "asc"));
    } else {
      setSortBy(field);
      setSortOrder(field === "symbol" || field === "sector" ? "asc" : "desc");
    }
    setPage(1);
    setAllPage(1);
  };

  const renderSortIcon = (field: string) => {
    if (sortBy !== field) return <span className="opacity-30 text-[10px] ml-1">⇅</span>;
    return <span className="ml-1 text-amber-500 font-black text-xs">{sortOrder === "asc" ? "▲" : "▼"}</span>;
  };

  const sortTradesList = useCallback((list: any[]) => {
    return [...list].sort((a, b) => {
      if (sortBy === "symbol") {
        return sortOrder === "asc"
          ? String(a.symbol || "").localeCompare(String(b.symbol || ""))
          : String(b.symbol || "").localeCompare(String(a.symbol || ""));
      } else if (sortBy === "sector") {
        return sortOrder === "asc"
          ? String(a.sector || "").localeCompare(String(b.sector || ""))
          : String(b.sector || "").localeCompare(String(a.sector || ""));
      } else if (sortBy === "entry_date") {
        const dA = String(a.entry_date || a.signal_date || "");
        const dB = String(b.entry_date || b.signal_date || "");
        return sortOrder === "asc" ? dA.localeCompare(dB) : dB.localeCompare(dA);
      } else if (sortBy === "exit_date") {
        const dA = String(a.exit_date || "");
        const dB = String(b.exit_date || "");
        return sortOrder === "asc" ? dA.localeCompare(dB) : dB.localeCompare(dA);
      } else if (sortBy === "entry_price") {
        return sortOrder === "asc"
          ? (Number(a.entry_price) || 0) - (Number(b.entry_price) || 0)
          : (Number(b.entry_price) || 0) - (Number(a.entry_price) || 0);
      } else if (sortBy === "current_price" || sortBy === "exit_price") {
        const pA = Number(a.exit_price || a.current_price || a.entry_price || 0);
        const pB = Number(b.exit_price || b.current_price || b.entry_price || 0);
        return sortOrder === "asc" ? pA - pB : pB - pA;
      } else if (sortBy === "trailing_stop") {
        const sA = Number(a.trailing_stop || a.stop_loss || 0);
        const sB = Number(b.trailing_stop || b.stop_loss || 0);
        return sortOrder === "asc" ? sA - sB : sB - sA;
      } else if (sortBy === "return") {
        const rA = safeNum(a.return_pct);
        const rB = safeNum(b.return_pct);
        return sortOrder === "asc" ? rA - rB : rB - rA;
      } else if (sortBy === "holding_days") {
        return sortOrder === "asc"
          ? (Number(a.holding_days) || 0) - (Number(b.holding_days) || 0)
          : (Number(b.holding_days) || 0) - (Number(a.holding_days) || 0);
      } else if (sortBy === "status") {
        const sA = String(a.exit_reason || a.status || "");
        const sB = String(b.exit_reason || b.status || "");
        return sortOrder === "asc" ? sA.localeCompare(sB) : sB.localeCompare(sA);
      }
      return 0;
    });
  }, [sortBy, sortOrder]);

  // Filtered active trades
  const filteredActiveTrades = useMemo(() => {
    const list = activeTrades.filter((t) => {
      if (activeSector && t.sector !== activeSector) return false;
      if (activeShariaOnly && !isShariaCompliant(t.symbol)) return false;
      if (timeRange !== "all") {
        const days = timeRange === "7d" ? 7 : 30;
        const cutoff = new Date(Date.now() - days * 24 * 60 * 60 * 1000);
        const cutoffStr = formatYMD(cutoff);
        const d = t.entry_date || t.signal_date || "";
        if (d < cutoffStr) return false;
      }
      if (activeSearchTerm.trim()) {
        const q = activeSearchTerm.toLowerCase();
        const sym = (t.symbol || "").toLowerCase();
        const name = (t.name_ar || "").toLowerCase();
        const sector = (t.sector || "").toLowerCase();
        return sym.includes(q) || name.includes(q) || sector.includes(q);
      }
      return true;
    });
    return sortTradesList(list);
  }, [activeTrades, activeSector, activeShariaOnly, activeSearchTerm, timeRange, sortTradesList]);

  // Combined all trades
  const allTrades = useMemo(() => {
    return [
      ...activeTrades.map((t) => ({ ...t, is_active: true })),
      ...closedTrades.map((t) => ({ ...t, is_active: false })),
    ];
  }, [activeTrades, closedTrades]);

  // Filtered closed trades for table view
  const filteredClosedTrades = useMemo(() => {
    const list = closedTrades.filter((t) => {
      if (selectedSector && t.sector !== selectedSector) return false;
      if (shariaOnly && !isShariaCompliant(t.symbol)) return false;
      if (timeRange !== "all") {
        const days = timeRange === "7d" ? 7 : 30;
        const cutoff = new Date(Date.now() - days * 24 * 60 * 60 * 1000);
        const cutoffStr = formatYMD(cutoff);
        const d = t.exit_date || t.entry_date || "";
        if (d < cutoffStr) return false;
      }
      if (filterResult === "win" && (t.return_pct == null || t.return_pct <= 0)) return false;
      if (filterResult === "loss" && (t.return_pct == null || t.return_pct > 0)) return false;
      if (searchTerm.trim()) {
        const q = searchTerm.toLowerCase();
        const sym = (t.symbol || "").toLowerCase();
        const name = (t.name_ar || "").toLowerCase();
        const sector = (t.sector || "").toLowerCase();
        return sym.includes(q) || name.includes(q) || sector.includes(q);
      }
      return true;
    });
    return sortTradesList(list);
  }, [closedTrades, filterResult, searchTerm, selectedSector, shariaOnly, timeRange, sortTradesList]);

  const totalPages = Math.ceil(filteredClosedTrades.length / pageSize) || 1;
  const paginatedTrades = useMemo(() => {
    const start = (page - 1) * pageSize;
    return filteredClosedTrades.slice(start, start + pageSize);
  }, [filteredClosedTrades, page, pageSize]);

  // Filtered all trades for table view
  const filteredAllTrades = useMemo(() => {
    const list = allTrades.filter((t) => {
      if (selectedSector && t.sector !== selectedSector) return false;
      if (shariaOnly && !isShariaCompliant(t.symbol)) return false;
      if (timeRange !== "all") {
        const days = timeRange === "7d" ? 7 : 30;
        const cutoff = new Date(Date.now() - days * 24 * 60 * 60 * 1000);
        const cutoffStr = formatYMD(cutoff);
        const d = t.exit_date || t.entry_date || "";
        if (d < cutoffStr) return false;
      }
      if (allFilterResult === "active" && !t.is_active) return false;
      if (allFilterResult === "win" && (t.is_active || t.return_pct == null || t.return_pct <= 0)) return false;
      if (allFilterResult === "loss" && (t.is_active || t.return_pct == null || t.return_pct > 0)) return false;
      if (searchTerm.trim()) {
        const q = searchTerm.toLowerCase();
        const sym = (t.symbol || "").toLowerCase();
        const name = (t.name_ar || "").toLowerCase();
        const sector = (t.sector || "").toLowerCase();
        return sym.includes(q) || name.includes(q) || sector.includes(q);
      }
      return true;
    });
    return sortTradesList(list);
  }, [allTrades, allFilterResult, searchTerm, selectedSector, shariaOnly, timeRange, sortTradesList]);

  const allTotalPages = Math.ceil(filteredAllTrades.length / pageSize) || 1;
  const paginatedAllTrades = useMemo(() => {
    const start = (allPage - 1) * pageSize;
    return filteredAllTrades.slice(start, start + pageSize);
  }, [filteredAllTrades, allPage, pageSize]);

  return (
    <div className="space-y-6 w-full" dir="ltr">
{/* Compact phone summary first: active count incl. empty state. */}
      {!loading && (
        <section aria-label={isAr ? "خلاصة النظام القصير" : "short system summary"} className="rounded-2xl border border-zinc-200 bg-white p-3 dark:border-zinc-800 dark:bg-zinc-950 md:hidden" dir={isAr ? "rtl" : "ltr"}>
          <p className="text-sm font-black text-black dark:text-white">
            {!data || loadError
              ? (isAr ? "تعذر تأكيد إشارات النظام القصير." : "Short-system signals could not be verified.")
              : activeTrades.length === 0
              ? (isAr ? "لا توجد توصية نشطة حاليًا في النظام القصير" : "No active recommendation in the short system right now")
              : (isAr ? `${activeTrades.length} توصية نشطة في النظام القصير` : `${activeTrades.length} active short-system recommendations`)}
          </p>
        </section>
      )}
            {/* ── 1. COLLAPSIBLE GUIDE & SYSTEMS COMPARISON ── */}
      <div className="strategy-banner border-4 border-black dark:border-white bg-[#FFE600] text-black shadow-[6px_6px_0px_#000] dark:shadow-[6px_6px_0px_#fff] overflow-hidden">
        {/* Header Bar */}
        <div className="p-4 sm:p-5 flex flex-col lg:flex-row lg:items-center justify-between gap-4">
          <div className="space-y-2">
            <div className="flex flex-wrap items-center gap-2">
              <span className="inline-flex items-center gap-1.5 px-3 py-1 border-2 border-black bg-black text-[#FFE600] text-xs font-black uppercase tracking-wider shadow-[2px_2px_0px_#000]">
                <Flame className="w-4 h-4 fill-[#FFE600]" />
                <span>إشارات المدى القصير ⚡ PRO</span>
              </span>
              <span className="inline-flex items-center gap-1 px-2.5 py-1 border-2 border-black bg-white text-black text-xs font-black shadow-[2px_2px_0px_#000]">
                <Zap className="w-3.5 h-3.5 text-amber-600 fill-amber-500" />
                <span>{isAr ? "رصد الزخم (3–10 جلسات إرشادي؛ الحد التشغيلي 20)" : "Momentum (indicative 3–10 sessions; 20-session operational cap)"}</span>
              </span>
              <span className="inline-flex items-center gap-1 px-2.5 py-1 border-2 border-black bg-emerald-400 text-black text-xs font-black shadow-[2px_2px_0px_#000]">
                <ShieldCheck className="w-3.5 h-3.5" />
                <span>{isAr ? "وقف أولي −4% • التنفيذ غير مضمون" : "Initial stop −4% • fills not guaranteed"}</span>
              </span>
            </div>

            <h1 className="text-xl sm:text-2xl lg:text-3xl font-black text-black tracking-tight leading-tight">
              نظام إشارات المدى القصير ورصد موجات الصعود الفائقة
            </h1>

            <p className="hidden md:block text-xs sm:text-sm font-bold text-zinc-900 leading-relaxed max-w-2xl">
              {market === "tasi" ? (isAr ? "إعدادات قصيرة خاصة بـTASI؛ تتبع EMA20 بلا هدف +13% ثابت. الحد التشغيلي 20 جلسة." : "TASI-specific short setup; EMA20 trailing, no fixed +13% target. Operational cap: 20 sessions.") : market === "egx" ? (isAr ? "إعدادات قصيرة خاصة بـEGX؛ هدف +13% مع تتبع EMA10. الحد التشغيلي 20 جلسة." : "EGX-specific short setup; +13% target with EMA10 trailing. Operational cap: 20 sessions.") : (isAr ? "قواعد المدى القصير حسب ملف السوق؛ راجع تفاصيل الإشارة قبل الاعتماد عليها." : "Short-system rules follow the selected market profile; check signal details.")}
            </p>
          </div>

          <div className="strategy-header-actions flex flex-wrap items-center gap-2.5 shrink-0">
            <button
              onClick={() => loadData(true)}
              disabled={refreshing}
              className="h-10 px-4 border-2 border-black bg-white hover:bg-zinc-100 text-black font-black text-xs uppercase flex items-center justify-center gap-2 shadow-[2px_2px_0px_#000] active:translate-x-[1px] active:translate-y-[1px] active:shadow-none transition-all"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${refreshing ? "animate-spin" : ""}`} />
              <span>{refreshing ? "جار التحديث..." : "تحديث الإشارات"}</span>
            </button>

            {!userHasPro && (
              <Link
                href="/pricing"
                className="h-10 px-4 border-2 border-black bg-black hover:bg-zinc-900 text-[#FFE600] font-black text-xs uppercase flex items-center justify-center gap-2 shadow-[2px_2px_0px_#000] active:translate-x-[1px] active:translate-y-[1px] active:shadow-none transition-all"
                prefetch={false}
              >
                <Crown className="w-3.5 h-3.5 text-[#FFE600]" />
                <span>ترقية الحساب إلى PRO</span>
              </Link>
            )}

            <button
              onClick={toggleGuide}
              aria-expanded={isGuideOpen}
              aria-controls={isGuideOpen ? "short-strategy-definition" : undefined}
              className="h-10 px-4 border-2 border-black bg-black text-[#FFE600] hover:bg-zinc-900 font-black text-xs uppercase flex items-center justify-center gap-1.5 shadow-[2px_2px_0px_#000] active:translate-x-[1px] active:translate-y-[1px] transition-all"
            >
              <span>{isGuideOpen ? (isAr ? "إغلاق التعريف ▴" : "Close details ▴") : (isAr ? "تعريف الاستراتيجية ▾" : "Strategy details ▾")}</span>
              {isGuideOpen ? <ChevronUp className="w-4 h-4 text-[#FFE600]" /> : <ChevronDown className="w-4 h-4 text-[#FFE600]" />}
            </button>
          </div>
        </div>

        {/* Collapsible Content: Definition + Comparison */}
        {isGuideOpen && (
          <div id="short-strategy-definition" className="border-t-4 border-black dark:border-white bg-white dark:bg-zinc-950 p-5 sm:p-7 space-y-6">
            {/* 1. تعريف نظام الصفقات القصيرة */}
            <div className="border-2 border-black dark:border-zinc-700 bg-amber-50 dark:bg-amber-950/20 p-4 sm:p-5 space-y-2">
              <div className="flex items-center gap-2 text-amber-700 dark:text-amber-400 font-black text-sm uppercase">
                <Zap className="w-4 h-4" />
                <span>{isAr ? "قواعد واستراتيجية الصفقات القصيرة" : "Short Swings Strategy Rules"}</span>
              </div>
              <p className="text-xs sm:text-sm font-bold text-zinc-900 dark:text-zinc-100 leading-relaxed max-w-4xl">
                {isSaudi
                  ? (isAr ? <>إعداد قصير خاص بـTASI؛ يتبع الوقف المتحرك <strong>EMA20</strong> ولا يفرض هدف +13% ثابتًا. يُجهّز قفل +0.8% بعد +5% مع إغلاق إيجابي، و+4% بعد +9% للجلسة التالية. الحد التشغيلي 20 جلسة؛ التنفيذ والنتيجة غير مضمونين.</> : <>TASI-specific short setup: EMA20 trailing, no fixed +13% target. A +5% gain with a positive close arms +0.8%, and +9% arms +4% for the next session. The operational cap is 20 sessions; execution and outcome are not guaranteed.</>)
                  : market === "egx" ? (isAr ? <>إعداد قصير خاص بـEGX؛ يتبع الوقف المتحرك <strong>EMA10</strong> مع هدف +13%. يُجهّز قفل +0.8% بعد +5% مع إغلاق إيجابي، و+4% بعد +9% للجلسة التالية. الحد التشغيلي 20 جلسة؛ التنفيذ والنتيجة غير مضمونين.</> : <>EGX-specific short setup: EMA10 trailing with a +13% target. A +5% gain with a positive close arms +0.8%, and +9% arms +4% for the next session. The operational cap is 20 sessions; execution and outcome are not guaranteed.</>) : (isAr ? <>ملف السوق الحالي يحدد الوقف والهدف؛ لا نفترض قيم EGX أو TASI هنا. الحد التشغيلي المعروض 20 جلسة، والتنفيذ غير مضمون.</> : <>The selected market profile determines stops and targets; EGX/TASI values are not assumed here. The displayed operational cap is 20 sessions; execution is not guaranteed.</>)}
              </p>
            </div>

            {/* 2. المقارنة بين النظامين (المتوسطة vs القصيرة) - مرتبة من الشمال لليمين */}
            <div className="space-y-4">
              <div className="flex items-center gap-2.5 border-b-2 border-black dark:border-zinc-700 pb-3">
                <div className="w-7 h-7 border-2 border-black bg-[#FFE600] flex items-center justify-center font-black">
                  <Info className="w-4 h-4 text-black" />
                </div>
                <div>
                  <h2 className="text-sm sm:text-base font-black text-black dark:text-white">
                    {isAr ? "مقارنة وتوضيح: ما الفرق بين التوصيات المتوسطة والصفقات القصيرة؟" : "Comparison: Medium vs Short Swings Systems"}
                  </h2>
                  <p className="text-xs font-bold text-zinc-500 dark:text-zinc-400">
                    {isAr ? "دليل لاختيار النظام الأنسب لأسلوب تداولك ومحفظتك" : "Guide to picking the system that matches your trading style"}
                  </p>
                </div>
              </div>

              {/* Grid 2 cards from Left to Right: Card 1 (Medium) on Left, Card 2 (Short) on Right */}
              <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                {/* Card 1: التوصيات المتوسطة */}
                <div className="border-2 border-black dark:border-zinc-700 bg-zinc-50 dark:bg-zinc-900/70 p-4 space-y-3 relative">
                  <div className="flex items-center justify-between">
                    <span className="inline-flex items-center gap-1.5 px-2.5 py-1 border-2 border-black bg-blue-400 text-black text-xs font-black shadow-[2px_2px_0px_#000]">
                      <Layers className="w-3.5 h-3.5" />
                      <span>التوصيات المتوسطة (النظام الأساسي)</span>
                    </span>
                    <span className="text-[11px] font-black text-zinc-500">أفق هادئ</span>
                  </div>

                  <ul className="text-xs font-bold text-zinc-700 dark:text-zinc-300 space-y-2">
                    <li className="flex items-start gap-2">
                      <span className="text-blue-500 font-black">•</span>
                      <span><strong>المدى الزمني:</strong> 2–6 أسابيع كأفق إرشادي؛ لا نعرض متوسطًا ثابتًا هنا.</span>
                    </li>
                    <li className="flex items-start gap-2">
                      <span className="text-blue-500 font-black">•</span>
                      <span><strong>الاستراتيجية:</strong> موجات صعود ونماذج كلاسيكية (قيعان مزدوجة، اختراق قنوات) مع فحص مالي وأساسي.</span>
                    </li>
                    <li className="flex items-start gap-2">
                      <span className="text-blue-500 font-black">•</span>
                      <span><strong>إدارة الوقف:</strong> وقف فني متغير؛ المرشح الجديد يمر بسقف مسافة 10% وحد أدنى للعائد/المخاطرة 1.5، وليس ضمانًا ضد الخسارة.</span>
                    </li>
                    <li className="flex items-start gap-2">
                      <span className="text-blue-500 font-black">•</span>
                      <span><strong>جني الأرباح:</strong> أهداف سعرية رقمية ثابتة (هدف أول وهدف ثانٍ).</span>
                    </li>
                    <li className="flex items-start gap-2">
                      <span className="text-blue-500 font-black">•</span>
                      <span><strong>الأنسب لـ:</strong> المستثمر والمتابع الهادئ الذي يفضل متابعة أسبوعية وعدد صفقات أقل.</span>
                    </li>
                  </ul>
                </div>

                {/* Card 2: الصفقات القصيرة */}
                <div className="border-2 border-black bg-amber-50 dark:bg-amber-950/20 p-4 space-y-3 relative shadow-[2px_2px_0px_#000]">
                  <div className="flex items-center justify-between">
                    <span className="inline-flex items-center gap-1.5 px-2.5 py-1 border-2 border-black bg-[#FFE600] text-black text-xs font-black shadow-[2px_2px_0px_#000]">
                      <Zap className="w-3.5 h-3.5" />
                      <span>الصفقات القصيرة ⚡ PRO (نظام الزخم)</span>
                    </span>
                    <span className="text-[11px] font-black text-amber-600 dark:text-amber-400">حركة سريعة</span>
                  </div>

                  <ul className="text-xs font-bold text-zinc-700 dark:text-zinc-300 space-y-2">
                    <li className="flex items-start gap-2">
                      <span className="text-amber-500 font-black">•</span>
                      <span><strong>المدى الزمني:</strong> 3–10 جلسات كأفق إرشادي؛ الحد التشغيلي الأقصى 20 جلسة، وليس موعد خروج مضمونًا.</span>
                    </li>
                    <li className="flex items-start gap-2">
                      <span className="text-amber-500 font-black">•</span>
                      <span><strong>الاستراتيجية:</strong> إعدادات دخول قصيرة خاصة بالسوق؛ لا تعني عبارة السيولة إثبات تدفق مؤسسي أو تنفيذ العميل.</span>
                    </li>
                    <li className="flex items-start gap-2">
                      <span className="text-amber-500 font-black">•</span>
                      <span><strong>إدارة الوقف:</strong> وقف خسارة صارم (-4.0% كحد أقصى)، مع تأمين متدرج: رفع الوقف إلى +0.8% عند +5.0% وإلى +4.0% عند +9.0% (بشرط إغلاق إيجابي).</span>
                    </li>
                    <li className="flex items-start gap-2">
                      <span className="text-amber-500 font-black">•</span>
                      <span>
                        <strong>جني الأرباح وركوب الاتجاه:</strong>{" "}
                        {isSaudi
                          ? "تتبع الاتجاه بدون سقف ربح ثابت، والوقف المتحرك يتبع متوسط 20 يوماً (EMA20) ما دامت الموجة مستمرة."
                          : "مستهدف جني أرباح مباشر عند +13.0%، والوقف المتحرك يتبع متوسط 10 أيام (EMA10) ما دامت الموجة مستمرة."}
                      </span>
                    </li>
                    <li className="flex items-start gap-2">
                      <span className="text-amber-500 font-black">•</span>
                      <span><strong>الأنسب لـ:</strong> المتداول النشط الباحث عن تدوير السيولة واقتناص الطفرات السريعة.</span>
                    </li>
                  </ul>
                </div>
              </div>
            </div>

            {/* Button to collapse */}
            <div className="flex justify-end pt-2">
              <button
                onClick={toggleGuide}
                className="px-3.5 py-1.5 border-2 border-black bg-zinc-100 hover:bg-zinc-200 text-black text-xs font-black flex items-center gap-1.5 shadow-[2px_2px_0px_#000]"
              >
                <span>{isAr ? "إغلاق السيكشن" : "Close Section"}</span>
                <ChevronUp className="w-3.5 h-3.5" />
              </button>
            </div>
          </div>
        )}
      </div>

      {/* ── 2. FREE USER 15-DAY DELAY NOTICE (Neo-Brutalist) ── */}
      {!userHasPro && (
        <div className="p-4 border-4 border-black dark:border-white bg-sky-200 text-black font-bold flex flex-col sm:flex-row items-stretch sm:items-center justify-between gap-3 text-xs shadow-[4px_4px_0px_#000] dark:shadow-[4px_4px_0px_#fff]">
          <div className="flex items-center gap-2.5">
            <Clock className="w-5 h-5 shrink-0 text-black" />
            <div>
              <span className="font-black block text-sm">ميزة الشفافية والتأخير الزمني (15 يوماً):</span>
              <span className="text-zinc-800 font-bold">
                كافة الصفقات التاريخية الأقدم من 15 يوماً (بما فيها كامل صفقات شهري أغسطس وسبتمبر) معروضة مجاناً بالكامل لك لتدقيق الأداء. الإشارات المفتوحة والصفقات المغلقة في آخر 15 يوماً مشفرة وتتاح فوراً لمشتركي PRO.
              </span>
            </div>
          </div>
          <Link
            href="/pricing"
            className="inline-flex shrink-0 items-center justify-center border-2 border-black bg-black px-4 py-2 font-black text-xs uppercase text-[#FFE600] shadow-[2px_2px_0px_#000] hover:bg-zinc-800 transition-all"
            prefetch={false}
          >
            فتح كل الإشارات الحديثة
          </Link>
        </div>
      )}

      <div className={`border-2 p-3 text-sm font-bold ${displayFreshness === "current_verified" ? "border-emerald-500 bg-emerald-50 dark:bg-emerald-950/30" : "border-amber-500 bg-amber-50 dark:bg-amber-950/30"}`} role="status">
        <strong>{isAr ? "حالة البيانات:" : "Data status:"} </strong>
        {displayFreshness === "current_verified"
          ? (isAr ? "الجلسة الحالية موثقة" : "Current session verified")
          : displayFreshness === "previous_verified"
            ? (isAr ? "آخر بيانات موثقة من جلسة سابقة؛ لا تُعرض كإشارات نشطة حالية" : "Last verified data is from a previous session; not shown as current active signals")
            : displayFreshness === "unavailable"
              ? (isAr ? "البيانات الحالية غير متاحة" : "Current data unavailable")
              : (isAr ? "السجل السابق غير موثق كبيانات حالية" : "Legacy snapshot is not verified as current")}
        <div>{isAr ? "آخر جلسة مسجلة:" : "Last recorded session:"} {data?.as_of || "—"}
          {data?.expected_session && <span> · {isAr ? "الجلسة المتوقعة:" : "Expected session:"} {data.expected_session}</span>}
        </div>
        {data?.phase === "midday" && (isAr ? " • تحديث أثناء الجلسة؛ النتائج مؤقتة حتى الإغلاق" : " • Intraday update; provisional until close")}
        <p className="text-xs mt-1">{isAr ? "الأرشيف التاريخي منفصل عن الإشارات المنشورة؛ لا تمثل الإحصاءات تنفيذ صفقات للعميل أو ضمان ربح." : "Historical archive is separate from published signals; statistics are not customer executions or a profit guarantee."}</p>
      </div>
      {loadError && <div role="alert" className="border-2 border-rose-500 p-3 text-sm font-bold">
        {isAr ? "تعذر تحميل الصفقات المحفوظة. حاول تحديث العرض." : "Saved trades could not be loaded. Refresh the display."}
      </div>}

      {/* ── 4. SUB-TABS NAVIGATION BAR (Identical to Medium Swings) ── */}
      <div className="strategy-subtabs grid grid-cols-2 sm:grid-cols-4 border-4 border-black dark:border-white bg-zinc-100 dark:bg-zinc-900 shadow-[4px_4px_0px_rgba(0,0,0,1)] dark:shadow-[4px_4px_0px_rgba(255,255,255,1)] p-1.5 gap-2 select-none">
        {[
          { id: "active", label: isAr ? "الإشارات النشطة (المفتوحة)" : "Active Swings", count: !loading && data && !loadError ? activeTrades.length : null, icon: Zap },
          { id: "closed", label: isAr ? "أرشيف الإشارات (المغلقة)" : "Closed Trades", count: !loading && data && !loadError ? closedTrades.length : null, icon: History },
          { id: "all", label: isAr ? "جميع الإشارات" : "All Trades", count: !loading && data && !loadError ? activeTrades.length + closedTrades.length : null, icon: Layers },
          { id: "calendar", label: isAr ? "تقويم الأداء والإحصائيات" : "Profit Calendar", count: null, icon: CalendarIcon, isSpecial: true },
        ].map(tab => {
          const isSelected = viewMode === tab.id;
          const Icon = tab.icon;
          return (
            <button
              key={tab.id}
              onClick={() => {
                setViewMode(tab.id as any);
              }}
              className={`py-2.5 sm:py-3 px-3 sm:px-4 font-black text-xs sm:text-sm flex items-center justify-between gap-2 transition-all duration-100 active:scale-98 border-2 ${
                isSelected
                  ? tab.isSpecial
                    ? "bg-[#FFE600] text-black border-black shadow-[2px_2px_0px_#000]"
                    : "bg-black dark:bg-white border-black dark:border-white text-white dark:text-black shadow-[2px_2px_0px_rgba(0,0,0,0.2)]"
                  : "bg-white dark:bg-zinc-950 text-black dark:text-white border-transparent hover:bg-zinc-50 dark:hover:bg-zinc-800"
              }`}
            >
              <div className="flex items-center gap-2 truncate">
                <Icon className={`w-4 h-4 shrink-0 ${isSelected ? (tab.isSpecial ? "text-black" : "text-amber-400 dark:text-zinc-900") : "text-zinc-500"}`} />
                <span className="font-black truncate">{tab.label}</span>
              </div>
              {tab.count != null && (
                <span className={`px-2 py-0.5 text-xs font-bold font-mono shrink-0 ${
                  isSelected
                    ? "bg-zinc-800 dark:bg-zinc-200 text-zinc-100 dark:text-zinc-900"
                    : "bg-zinc-100 dark:bg-zinc-900 text-zinc-600 dark:text-zinc-400 border border-zinc-200 dark:border-zinc-800"
                }`}>
                  {tab.count}
                </span>
              )}
              {tab.isSpecial && (
                <span className={`px-1.5 py-0.5 text-[10px] font-black uppercase tracking-wider shrink-0 ${
                  isSelected
                    ? "bg-black text-[#FFE600] border border-black"
                    : "bg-amber-400 text-black border border-black"
                }`}>
                  PRO
                </span>
              )}
            </button>
          );
        })}
      </div>

      {/* ── 5. KEY SYSTEM KPIs (Neo-Brutalist Grid - Hidden on Calendar to avoid duplicate stats) ── */}
      {viewMode !== "calendar" && !loading && data && !loadError && (
        <details className="mobile-collapse stats-collapse">
          <summary className="flex min-h-12 cursor-pointer list-none items-center justify-between rounded-2xl border border-zinc-200 bg-white px-4 text-sm font-black text-black dark:border-zinc-800 dark:bg-zinc-900 dark:text-white md:hidden">
            {isAr ? "الإحصائيات" : "Statistics"}
            <span aria-hidden="true">▾</span>
          </summary>
          <div className="strategy-kpis mt-3 grid grid-cols-2 lg:grid-cols-4 gap-3 sm:gap-4 md:mt-0">
          {/* KPI 1 */}
          <div className="p-4 border-4 border-black dark:border-white bg-white dark:bg-zinc-950 shadow-[4px_4px_0px_#000] dark:shadow-[4px_4px_0px_#fff]">
            <div className="flex items-center justify-between mb-2">
              <span className="text-xs font-black uppercase text-zinc-500">عامل الربح (Profit Factor)</span>
              <div className="w-7 h-7 border-2 border-black bg-amber-400 flex items-center justify-center font-black text-black">
                <TrendingUp className="w-4 h-4" />
              </div>
            </div>
            <div className="text-2xl sm:text-3xl font-black font-mono text-black dark:text-white">
              {kpis.profit_factor == null ? "—" : kpis.profit_factor.toFixed(2)}
            </div>
            <p className="text-[10px] font-bold text-zinc-500 mt-1">
              إجمالي أرباح الصفقات ÷ إجمالي الخسائر
            </p>
          </div>

          {/* KPI 2 */}
          <div className="p-4 border-4 border-black dark:border-white bg-white dark:bg-zinc-950 shadow-[4px_4px_0px_#000] dark:shadow-[4px_4px_0px_#fff]">
            <div className="flex items-center justify-between mb-2">
              <span className="text-xs font-black uppercase text-zinc-500">نسبة النجاح (Win Rate)</span>
              <div className="w-7 h-7 border-2 border-black bg-emerald-400 flex items-center justify-center font-black text-black">
                <Target className="w-4 h-4" />
              </div>
            </div>
            <div className="text-2xl sm:text-3xl font-black font-mono text-emerald-600 dark:text-emerald-400">
              {kpis.win_rate_pct == null ? "—" : `${kpis.win_rate_pct.toFixed(1)}%`}
            </div>
            <p className="text-[10px] font-bold text-zinc-500 mt-1">
              {kpis.total_trades == null ? "لا تتوفر عينة إشارات منشورة موثقة" : `مبني على ${kpis.total_trades.toLocaleString("en-US")} إشارة منشورة موثقة`}
            </p>
          </div>

          {/* KPI 3 */}
          <div className="p-4 border-4 border-black dark:border-white bg-white dark:bg-zinc-950 shadow-[4px_4px_0px_#000] dark:shadow-[4px_4px_0px_#fff]">
            <div className="flex items-center justify-between mb-2">
              <span className="text-xs font-black uppercase text-zinc-500">متوسط مدة الصفقة</span>
              <div className="w-7 h-7 border-2 border-black bg-sky-400 flex items-center justify-center font-black text-black">
                <Clock className="w-4 h-4" />
              </div>
            </div>
            <div className="text-2xl sm:text-3xl font-black font-mono text-black dark:text-white">
              {kpis.avg_holding_days == null ? "—" : <>{kpis.avg_holding_days.toFixed(1)} <span className="text-sm">جلسات</span></>}
            </div>
            <p className="text-[10px] font-bold text-zinc-500 mt-1">
              سرعة خروج عالية دون تجميد للسيولة
            </p>
          </div>

          {/* KPI 4 */}
          <div className="p-4 border-4 border-black dark:border-white bg-white dark:bg-zinc-950 shadow-[4px_4px_0px_#000] dark:shadow-[4px_4px_0px_#fff]">
            <div className="flex items-center justify-between mb-2">
              <span className="text-xs font-black uppercase text-zinc-500">أعلى صفقة رابحة</span>
              <div className="w-7 h-7 border-2 border-black bg-rose-400 flex items-center justify-center font-black text-black">
                <Award className="w-4 h-4" />
              </div>
            </div>
            <div className="text-2xl sm:text-3xl font-black font-mono text-emerald-600 dark:text-emerald-400">
              {kpis.top_win_pct == null ? "—" : `+${kpis.top_win_pct.toFixed(1)}%`}
            </div>
            <p className="text-[10px] font-bold text-zinc-500 mt-1">
              {kpis.top_win_pct == null ? "لا توجد نتيجة منشورة موثقة" : `نتيجة الإشارة عبر ${trailLabel}`}
            </p>
          </div>
        </div>
        </details>
      )}
      {data?.historical_simulation_kpis && (
        <div className="border border-zinc-400 bg-zinc-50 p-3 text-xs font-bold text-zinc-700 dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-300" aria-label={isAr ? "نتائج المحاكاة التاريخية" : "Historical simulation results"}>
          <strong>{isAr ? "المحاكاة التاريخية (منفصلة عن الإشارات المنشورة): " : "Historical simulation (separate from published signals): "}</strong>
          {isAr ? "نتائج اختبار تاريخي وليست سجل تنفيذ فعلي أو إشارات منشورة للمستخدمين." : "Backtest results, not actual executions or signals published to users."}
          {data.historical_simulation_kpis.as_of && <span> · {isAr ? "حتى" : "as of"} {String(data.historical_simulation_kpis.as_of)}</span>}
          <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1">
            <span>{isAr ? "العينة:" : "Sample:"} {data.historical_simulation_kpis.total_trades == null ? "—" : String(data.historical_simulation_kpis.total_trades)}</span>
            <span>{isAr ? "نسبة النتائج الموجبة:" : "Positive rate:"} {optionalMetric(data.historical_simulation_kpis.win_rate_pct)}{data.historical_simulation_kpis.win_rate_pct == null ? "" : "%"}</span>
            <span>{isAr ? "العائد المسجل:" : "Recorded return:"} {optionalMetric(data.historical_simulation_kpis.total_return_pct)}{data.historical_simulation_kpis.total_return_pct == null ? "" : "%"}</span>
            <span>{isAr ? "عامل الربح:" : "Profit factor:"} {optionalMetric(data.historical_simulation_kpis.profit_factor, 2)}</span>
          </div>
        </div>
      )}

      {/* ── 6. VIEW 1: TRADING CALENDAR (تقويم الصفقات) ── */}
      {viewMode === "calendar" && !loading && data && !loadError && (
        <div className="border-4 border-black dark:border-white bg-white dark:bg-zinc-950 p-4 sm:p-6 shadow-[4px_4px_0px_#000] dark:shadow-[4px_4px_0px_#fff] space-y-6">
          {/* ── 1. Top Control Bar: Title, Presets & View Switcher ── */}
          <div className="flex flex-col lg:flex-row items-stretch lg:items-center justify-between gap-4 border-b-2 border-black dark:border-white pb-4">
            <div className="flex items-center gap-2.5">
              <div className="w-9 h-9 border-2 border-black bg-amber-400 flex items-center justify-center font-black shrink-0">
                <CalendarIcon className="w-5 h-5 text-black" />
              </div>
              <div>
                <h3 className="text-base sm:text-lg font-black text-black dark:text-white">
                  تقويم أرباح وإحصائيات الصفقات القصيرة
                </h3>
                <p className="text-[11px] font-bold text-zinc-500">
                  تتبع الأرباح اليومية، والصفقات الرابحة والخاسرة لشهري 8 و 9 وكامل عام 2026
                </p>
              </div>
            </div>

            {/* Presets and View Switcher */}
            <div className="flex flex-wrap items-center gap-2">
              {/* Presets buttons */}
              <div className="flex items-center border-2 border-black bg-zinc-100 dark:bg-zinc-900 p-0.5 text-xs font-bold overflow-x-auto">
                <button
                  onClick={goToToday}
                  className={`px-2.5 sm:px-3 py-1 transition-all whitespace-nowrap ${
                    filterPreset === "this_month" && currentMonthStr === todayDateStr.slice(0, 7)
                      ? "bg-[#FFE600] text-black font-black border border-black shadow-sm"
                      : "text-zinc-600 dark:text-zinc-400 hover:text-black dark:hover:text-white"
                  }`}
                >
                  {isAr ? `الشهر الحالي (${realCurrentMonthName})` : `This Month (${realCurrentMonthName})`}
                </button>
                <button
                  onClick={() => {
                    setFilterPreset("this_month");
                    setCurrentDate(new Date(2026, 9, 1));
                  }}
                  className={`px-2.5 sm:px-3 py-1 transition-all whitespace-nowrap ${
                    currentMonthStr === "2026-10" && filterPreset !== "30days" && filterPreset !== "all"
                      ? "bg-[#FFE600] text-black font-black border border-black shadow-sm"
                      : "text-zinc-600 dark:text-zinc-400 hover:text-black dark:hover:text-white"
                  }`}
                >
                  {isAr ? "شهر 10 (أكتوبر 2026)" : "October 2026"}
                </button>
                <button
                  onClick={() => {
                    setFilterPreset("this_month");
                    setCurrentDate(new Date(2026, 8, 1));
                  }}
                  className={`px-2.5 sm:px-3 py-1 transition-all whitespace-nowrap ${
                    currentMonthStr === "2026-09" && filterPreset !== "30days" && filterPreset !== "all"
                      ? "bg-[#FFE600] text-black font-black border border-black shadow-sm"
                      : "text-zinc-600 dark:text-zinc-400 hover:text-black dark:hover:text-white"
                  }`}
                >
                  {isAr ? "شهر 9 (سبتمبر 2026)" : "September 2026"}
                </button>
                <button
                  onClick={() => {
                    setFilterPreset("this_month");
                    setCurrentDate(new Date(2026, 7, 1));
                  }}
                  className={`px-2.5 sm:px-3 py-1 transition-all whitespace-nowrap ${
                    currentMonthStr === "2026-08" && filterPreset !== "30days" && filterPreset !== "all"
                      ? "bg-[#FFE600] text-black font-black border border-black shadow-sm"
                      : "text-zinc-600 dark:text-zinc-400 hover:text-black dark:hover:text-white"
                  }`}
                >
                  شهر 8 (أغسطس 2026)
                </button>
                <button
                  onClick={() => {
                    setFilterPreset("30days");
                    setCurrentDate(new Date());
                  }}
                  className={`px-2.5 sm:px-3 py-1 transition-all whitespace-nowrap ${
                    filterPreset === "30days"
                      ? "bg-[#FFE600] text-black font-black border border-black shadow-sm"
                      : "text-zinc-600 dark:text-zinc-400 hover:text-black dark:hover:text-white"
                  }`}
                >
                  آخر 30 يوم
                </button>
                <button
                  onClick={() => {
                    setFilterPreset("all");
                  }}
                  className={`px-2.5 sm:px-3 py-1 transition-all whitespace-nowrap ${
                    filterPreset === "all"
                      ? "bg-[#FFE600] text-black font-black border border-black shadow-sm"
                      : "text-zinc-600 dark:text-zinc-400 hover:text-black dark:hover:text-white"
                  }`}
                >
                  كامل عام 2026 ({closedTrades.length} صفقة مغلقة)
                </button>
              </div>

              {/* View Switcher: Grid vs List */}
              <div className="flex items-center border-2 border-black bg-zinc-100 dark:bg-zinc-900 p-0.5 shrink-0">
                <button
                  onClick={() => setCalendarViewType("grid")}
                  title={isAr ? "عرض التقويم" : "Calendar View"}
                  className={`p-1.5 transition-all ${
                    calendarViewType === "grid"
                      ? "bg-[#FFE600] text-black font-black border border-black"
                      : "text-zinc-400 hover:text-black dark:hover:text-white"
                  }`}
                >
                  <Grid className="w-4 h-4" />
                </button>
                <button
                  onClick={() => setCalendarViewType("list")}
                  title={isAr ? "عرض القائمة" : "List View"}
                  className={`p-1.5 transition-all ${
                    calendarViewType === "list"
                      ? "bg-[#FFE600] text-black font-black border border-black"
                      : "text-zinc-400 hover:text-black dark:hover:text-white"
                  }`}
                >
                  <List className="w-4 h-4" />
                </button>
              </div>
            </div>
          </div>

          {/* ── 2. Month Navigation Bar (Identical to RecommendationCalendar) ── */}
          <div className="flex items-center justify-between border-b-2 border-black dark:border-white pb-3 sm:pb-4">
            <div className="flex items-center gap-2 sm:gap-3 flex-wrap">
              <h3 className="text-base sm:text-lg md:text-xl font-black text-black dark:text-white">
                {currentMonthName} {year}
              </h3>
              <span className="text-[10px] sm:text-xs font-bold text-black dark:text-white bg-zinc-100 dark:bg-zinc-800 px-2 sm:px-2.5 py-0.5 sm:py-1 border border-black dark:border-white">
                {monthStats.total} {isAr ? "صفقة مغلقة في الشهر" : "monthly closed trades"}
              </span>
              {viewedActiveTrades.length > 0 && (
                <span className="text-[10px] sm:text-xs font-black text-black bg-[#FFE600] px-2 sm:px-2.5 py-0.5 sm:py-1 border border-black shadow-[1px_1px_0px_#000]">
                  ⚡ {viewedActiveTrades.length} {isAr ? "قيد التداول" : "active"}
                </span>
              )}
            </div>

            <div className="flex items-center gap-1.5 sm:gap-2">
              <button
                onClick={prevMonth}
                className="p-1.5 sm:p-2 border-2 border-black bg-white dark:bg-zinc-900 text-black dark:text-white hover:bg-zinc-100 dark:hover:bg-zinc-800 shadow-[2px_2px_0px_#000] active:translate-x-[1px] active:translate-y-[1px] active:shadow-none transition-all"
                title={isAr ? "الشهر السابق" : "Previous Month"}
              >
                {isAr ? <ChevronRight className="w-4 h-4 sm:w-5 sm:h-5" /> : <ChevronLeft className="w-4 h-4 sm:w-5 sm:h-5" />}
              </button>
              <button
                onClick={goToToday}
                className="px-2.5 sm:px-3 py-1 sm:py-1.5 border-2 border-black bg-zinc-100 dark:bg-zinc-900 text-black dark:text-white hover:bg-zinc-200 text-xs font-black shadow-[2px_2px_0px_#000] active:translate-x-[1px] active:translate-y-[1px] active:shadow-none transition-all"
              >
                {isAr ? "اليوم" : "Today"}
              </button>
              <button
                onClick={nextMonth}
                className="p-1.5 sm:p-2 border-2 border-black bg-white dark:bg-zinc-900 text-black dark:text-white hover:bg-zinc-100 dark:hover:bg-zinc-800 shadow-[2px_2px_0px_#000] active:translate-x-[1px] active:translate-y-[1px] active:shadow-none transition-all"
                title={isAr ? "الشهر التالي" : "Next Month"}
              >
                {isAr ? <ChevronLeft className="w-4 h-4 sm:w-5 sm:h-5" /> : <ChevronRight className="w-4 h-4 sm:w-5 sm:h-5" />}
              </button>
            </div>
          </div>

          {/* ── 3. Month Summary Bar (With LTR formatting) ── */}
          <div className="grid grid-cols-2 md:grid-cols-4 gap-3 bg-zinc-100 dark:bg-zinc-900 border-2 border-black dark:border-zinc-700 p-3 sm:p-4">
            <div>
              <span className="text-[10px] font-bold text-zinc-500 uppercase block">صفقات الشهر</span>
              <span className="text-xl font-black font-mono text-black dark:text-white">
                {monthStats.total > 0
                  ? `${monthStats.total} مغلقة`
                  : viewedActiveTrades.length > 0
                  ? `0 مغلقة • ${viewedActiveTrades.length} جارية`
                  : "0 صفقة"}
              </span>
            </div>
            <div>
              <span className="text-[10px] font-bold text-zinc-500 uppercase block">
                {monthStats.total > 0 ? "نسبة النجاح للشهر" : "حالة الصفقات"}
              </span>
              {monthStats.total > 0 ? (
                <div className="flex items-center gap-1.5" dir="ltr">
                  <span className="text-xl font-black font-mono text-emerald-600 dark:text-emerald-400">
                    {safeNum(monthStats.winRate).toFixed(1)}%
                  </span>
                  <span className="text-xs font-bold text-zinc-500 font-sans">
                    ({monthStats.wins} رابحة)
                  </span>
                </div>
              ) : viewedActiveTrades.length > 0 ? (
                <span className="text-sm sm:text-base font-black text-amber-600 dark:text-amber-400">
                  قيد التداول ⚡ ({viewedActiveTrades.length})
                </span>
              ) : (
                <span className="text-xl font-black font-mono text-zinc-400">0.0%</span>
              )}
            </div>
            <div>
              <span className="text-[10px] font-bold text-zinc-500 uppercase block">
                {monthStats.total > 0 ? "صافي العائد المحقق" : "العائد اللحظي الجاري"}
              </span>
              {monthStats.total > 0 ? (
                <span
                  dir="ltr"
                  className={`text-xl font-black font-mono block ${
                    safeNum(monthStats.netReturn) >= 0 ? "text-emerald-600 dark:text-emerald-400" : "text-rose-600 dark:text-rose-400"
                  }`}
                >
                  {safeNum(monthStats.netReturn) >= 0 ? "+" : ""}{safeNum(monthStats.netReturn).toFixed(1)}%
                </span>
              ) : viewedActiveTrades.length > 0 ? (
                <span
                  dir="ltr"
                  className={`text-xl font-black font-mono block ${
                    safeNum(viewedActiveTrades[0].return_pct) >= 0 ? "text-emerald-600 dark:text-emerald-400" : "text-rose-600 dark:text-rose-400"
                  }`}
                >
                  {formatShortSwingReturn(viewedActiveTrades[0].return_pct)}
                </span>
              ) : (
                <span className="text-xl font-black font-mono text-zinc-400">0.0%</span>
              )}
            </div>
            <div>
              <span className="text-[10px] font-bold text-zinc-500 uppercase block">
                {monthStats.bestTrade ? "أفضل صفقة في الشهر" : viewedActiveTrades.length > 0 ? "الصفقة النشطة" : "أفضل صفقة"}
              </span>
              <span className="text-base sm:text-lg font-black font-mono text-indigo-600 dark:text-indigo-400 truncate block">
                {monthStats.bestTrade ? (
                  <span dir="ltr">
                    {monthStats.bestTrade.symbol} (+{safeNum(monthStats.bestTrade.return_pct).toFixed(1)}%)
                  </span>
                ) : viewedActiveTrades.length > 0 ? (
                  <span>
                    {viewedActiveTrades[0].symbol}
                    {viewedActiveTrades[0].name_ar ? ` (${viewedActiveTrades[0].name_ar})` : ""}
                  </span>
                ) : (
                  "—"
                )}
              </span>
            </div>
          </div>

          {/* ── 4. CALENDAR GRID VIEW ── */}
          {calendarViewType === "grid" ? (
            <div className="space-y-2">
              {/* Day Names Header */}
              <div className="grid grid-cols-7 gap-1 sm:gap-2 text-center font-black text-[10px] sm:text-xs text-zinc-600 dark:text-zinc-400">
                {["الأحد", "الإثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت"].map((dName, i) => {
                  const shortNames = ["أحد", "إثنين", "ثلاثاء", "أربعاء", "خميس", "جمعة", "سبت"];
                  return (
                    <div
                      key={dName}
                      className={`py-1 sm:py-1.5 border-2 border-black ${
                        i >= 5 ? "bg-zinc-100 dark:bg-zinc-900 border-zinc-400 text-zinc-400" : "bg-zinc-200 dark:bg-zinc-800 text-zinc-900 dark:text-zinc-100"
                      }`}
                    >
                      <span className="hidden sm:inline">{dName}{i >= 5 ? " (عطلة)" : ""}</span>
                      <span className="sm:hidden">{shortNames[i]}</span>
                    </div>
                  );
                })}
              </div>

              {/* Calendar Cells */}
              <div className="grid grid-cols-7 gap-1.5 sm:gap-2">
                {calendarDays.map((cell, idx) => {
                  const dayTrades = tradesByDate.get(cell.dateStr) || [];
                  const dayActive = activeTradesByDate.get(cell.dateStr) || [];
                  const hasClosed = cell.isCurrentMonth && dayTrades.length > 0;
                  const hasActive = cell.isCurrentMonth && dayActive.length > 0;
                  const wins = dayTrades.filter((t) => t.return_pct != null && t.return_pct > 0).length;
                  const losses = dayTrades.filter((t) => t.return_pct != null && t.return_pct <= 0).length;
                  const netDailyPct = dayTrades.reduce((acc, t) => acc + (t.return_pct || 0), 0);
                  const maxGainTrade = dayTrades.length > 0 ? [...dayTrades].sort((a, b) => safeNum(b.return_pct) - safeNum(a.return_pct))[0] : null;
                  const isBigRunnerDay = maxGainTrade && maxGainTrade.return_pct != null && maxGainTrade.return_pct >= 15;
                  const isToday = cell.dateStr === todayDateStr;
                  const isSelected = selectedDayTrades?.date === cell.dateStr;

                  return (
                    <div
                      key={`${cell.dateStr}-${idx}`}
                      onClick={() => {
                        const dayCreated = allTradesByEntryDate.get(cell.dateStr) || [];
                        setSelectedDayTrades({
                          date: cell.dateStr,
                          trades: dayTrades,
                          activeTrades: dayActive.length > 0 ? dayActive : (isToday ? activeTrades : []),
                          createdTrades: dayCreated,
                        });
                        setDayModalFilter("all");
                      }}
                      className={`min-h-[52px] sm:min-h-[100px] p-1 sm:p-2 border-2 flex flex-col justify-between transition-all select-none relative cursor-pointer ${
                        isToday
                          ? "ring-4 ring-amber-400 dark:ring-amber-300 shadow-md shadow-amber-400/20 z-10"
                          : ""
                      } ${
                        isSelected && !isToday
                          ? "ring-2 ring-indigo-500 shadow-sm"
                          : ""
                      } ${
                        !cell.isCurrentMonth
                          ? "border-zinc-200 dark:border-zinc-800/60 bg-zinc-100/30 dark:bg-zinc-900/20 text-zinc-400 dark:text-zinc-600 opacity-30"
                          : cell.isWeekend
                          ? "border-zinc-300 dark:border-zinc-800 bg-zinc-100/70 dark:bg-zinc-900/40 text-zinc-400"
                          : hasClosed
                          ? netDailyPct >= 0
                            ? "border-black dark:border-white bg-emerald-50/70 dark:bg-emerald-950/20 hover:bg-emerald-100 dark:hover:bg-emerald-900/30 shadow-[2px_2px_0px_#000] dark:shadow-[2px_2px_0px_#fff] hover:-translate-x-0.5 hover:-translate-y-0.5"
                            : "border-black dark:border-white bg-rose-50/70 dark:bg-rose-950/20 hover:bg-rose-100 dark:hover:bg-rose-900/30 shadow-[2px_2px_0px_#000] dark:shadow-[2px_2px_0px_#fff] hover:-translate-x-0.5 hover:-translate-y-0.5"
                          : hasActive
                          ? "border-amber-400 dark:border-amber-400 bg-amber-50/80 dark:bg-amber-950/20 hover:bg-amber-100 dark:hover:bg-amber-900/30 shadow-[2px_2px_0px_#f59e0b] hover:-translate-x-0.5 hover:-translate-y-0.5"
                          : "border-zinc-200 dark:border-zinc-800 bg-white/40 dark:bg-zinc-950/40 text-zinc-400"
                      }`}
                    >
                      {/* Desktop Rich View */}
                      <div className="hidden sm:flex flex-col justify-between h-full">
                        <div className="flex items-center justify-between">
                          <div className="flex items-center gap-1">
                            <span
                              className={`text-xs font-black font-mono px-1 py-0.5 ${
                                isToday
                                  ? "bg-amber-400 text-black border border-black shadow-[1px_1px_0px_#000]"
                                  : cell.isCurrentMonth
                                  ? (hasClosed || hasActive)
                                    ? "text-black dark:text-white"
                                    : "text-zinc-500"
                                  : "text-zinc-400"
                              }`}
                            >
                              {cell.dayNum}
                            </span>
                            {isToday && (
                              <span className="px-1.5 py-0.5 border border-black bg-[#FFE600] text-black text-[9px] font-black uppercase shadow-[1px_1px_0px_#000]">
                                {isAr ? "اليوم" : "TODAY"}
                              </span>
                            )}
                          </div>

                          <div className="flex items-center gap-1">
                            {hasClosed && (
                              <span className="px-1.5 py-0.2 border border-black bg-black text-[#FFE600] text-[9px] font-black">
                                {dayTrades.length} صفقات
                              </span>
                            )}
                            {hasActive && (
                              <span className="px-1.5 py-0.2 border border-black bg-amber-400 text-black text-[9px] font-black shadow-[1px_1px_0px_#000]">
                                ⚡ {dayActive.length} نشطة
                              </span>
                            )}
                          </div>
                        </div>

                        {/* Middle: Win/Loss & Return or Active Trade */}
                        {hasClosed ? (
                          <div className="space-y-1 my-1">
                            <div className="flex items-center justify-between text-[10px] font-black">
                              <span className="text-emerald-600 dark:text-emerald-400">{wins} رابحة</span>
                              {losses > 0 && <span className="text-rose-500">{losses} خاسرة</span>}
                            </div>

                            <div
                              dir="ltr"
                              className={`text-xs font-black font-mono text-center px-1 py-0.5 border border-black ${
                                safeNum(netDailyPct) >= 0
                                  ? "bg-emerald-200 dark:bg-emerald-900 text-emerald-900 dark:text-emerald-100"
                                  : "bg-rose-200 dark:bg-rose-900 text-rose-900 dark:text-rose-100"
                              }`}
                            >
                              {safeNum(netDailyPct) >= 0 ? "+" : ""}{safeNum(netDailyPct).toFixed(1)}%
                            </div>
                          </div>
                        ) : hasActive ? (
                          <div className="space-y-1 my-1">
                            <div className="text-[10px] font-black text-amber-600 dark:text-amber-400 text-center">
                              دخول صفقة ⚡
                            </div>
                            <div
                              dir="ltr"
                              className="text-xs font-black font-mono text-center px-1 py-0.5 border border-black bg-amber-200 dark:bg-amber-900 text-amber-950 dark:text-amber-100 truncate"
                            >
                              {dayActive.map((t) => t.symbol).join(", ")}
                            </div>
                          </div>
                        ) : (
                          <div className="text-[10px] text-zinc-300 dark:text-zinc-700 font-bold text-center">
                            {!cell.isCurrentMonth ? "" : cell.isWeekend ? "عطلة" : "لا إغلاقات"}
                          </div>
                        )}

                        {/* Bottom: Big Runner highlight or Active return */}
                        {isBigRunnerDay ? (
                          <div
                            dir="ltr"
                            className="text-[9px] font-black bg-amber-400 text-black px-1 py-0.5 border border-black text-center truncate"
                          >
                            🔥 {maxGainTrade.symbol} +{safeNum(maxGainTrade?.return_pct).toFixed(0)}%
                          </div>
                        ) : hasActive ? (
                          <div
                            dir="ltr"
                            className="text-[9px] font-black bg-amber-300 text-black px-1 py-0.5 border border-black text-center truncate"
                          >
                            {formatShortSwingReturn(dayActive[0].return_pct)}
                          </div>
                        ) : null}
                      </div>

                      {/* Mobile Compact View */}
                      <div className="sm:hidden flex flex-col justify-between h-full space-y-0.5">
                        <div className="flex items-center justify-between">
                          <span className={`text-[11px] font-black font-mono ${isToday ? "bg-amber-400 text-black px-0.5" : ""}`}>
                            {cell.dayNum}
                          </span>
                          {hasClosed ? (
                            <span className="px-0.5 bg-black text-[#FFE600] text-[8px] font-black">
                              {dayTrades.length}
                            </span>
                          ) : hasActive ? (
                            <span className="text-[8px] text-amber-600 font-bold">⚡</span>
                          ) : null}
                        </div>

                        {hasClosed ? (
                          <div className="text-center font-mono">
                            <span
                              className={`text-[8px] font-black px-0.5 py-0.2 border border-black inline-block leading-tight ${
                                safeNum(netDailyPct) >= 0
                                  ? "bg-emerald-200 text-emerald-950"
                                  : "bg-rose-200 text-rose-950"
                              }`}
                            >
                              {safeNum(netDailyPct) >= 0 ? "+" : ""}{safeNum(netDailyPct).toFixed(0)}%
                            </span>
                          </div>
                        ) : hasActive ? (
                          <div className="text-[8px] font-black text-amber-600 text-center truncate">
                            {dayActive.length}⚡
                          </div>
                        ) : (
                          <div className="text-[8px] text-zinc-400 text-center">
                            {cell.isWeekend ? "عطلة" : "—"}
                          </div>
                        )}
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
          ) : (
            /* ── 5. AGENDA / LIST VIEW (When List icon is clicked) ── */
            <div className="space-y-3">
              {viewedTrades.length === 0 && viewedActiveTrades.length === 0 ? (
                <div className="p-6 text-center text-xs font-bold text-zinc-500 border-2 border-black">
                  لا توجد صفقات في هذه الفترة المحددة.
                </div>
              ) : (
                <div className="space-y-4">
                  {/* Active trades section in List View */}
                  {viewedActiveTrades.length > 0 && (
                    <div className="border-2 border-black bg-amber-50 dark:bg-amber-950/30 p-3 space-y-2">
                      <div className="flex items-center justify-between text-xs font-black text-amber-700 dark:text-amber-300">
                        <span className="flex items-center gap-1.5">
                          <Zap className="w-4 h-4 text-amber-500" />
                          صفقات قيد التداول حالياً ({viewedActiveTrades.length})
                        </span>
                        <span className="text-[10px] font-bold text-zinc-500">
                          إشارات مفتوحة
                        </span>
                      </div>
                      <div className="divide-y-2 divide-black border-2 border-black bg-white dark:bg-zinc-950">
                        {viewedActiveTrades.map((t, idx) => (
                          <div
                            key={`active-agenda-${t.symbol}-${idx}`}
                            className="p-3 sm:p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-3 hover:bg-zinc-50 dark:hover:bg-zinc-900"
                          >
                            <div className="flex items-center gap-3">
                              {t.is_locked ? (
                                <div className="w-8 h-8 border-2 border-black bg-amber-400 flex items-center justify-center font-black">
                                  <Lock className="w-4 h-4 text-black" />
                                </div>
                              ) : (
                                <StockLogo symbol={t.symbol} size="sm" />
                              )}
                              <div>
                                <div className="flex items-center gap-2">
                                  <span className="font-black text-sm text-black dark:text-white font-mono">
                                    {t.symbol}
                                  </span>
                                  <span className="px-1.5 py-0.2 border border-black bg-[#FFE600] text-black text-[9px] font-black uppercase">
                                    قيد التداول ⚡
                                  </span>
                                </div>
                                <span className="text-[11px] font-bold text-zinc-500 block">
                                  {t.name_ar || t.sector} • دخول في {t.entry_date}
                                </span>
                              </div>
                            </div>

                            <div className="flex items-center gap-4">
                              <div className="text-right text-xs font-mono">
                                <span className="text-zinc-500 block text-[10px]">سعر الدخول / اللحظي</span>
                                <span>
                                  {t.is_locked ? "🔒" : `${t.entry_price != null ? safeNum(t.entry_price).toFixed(2) : "—"} → ${t.current_price != null ? safeNum(t.current_price).toFixed(2) : "—"} ${currencyLabel}`}
                                </span>
                              </div>

                              <div dir="ltr">
                                <span
                                  className={`inline-block px-2.5 py-1 border-2 border-black font-mono font-black text-xs ${
                                    safeNum(t.return_pct) >= 0 ? "bg-emerald-400 text-black" : "bg-rose-400 text-black"
                                  }`}
                                >
                                  {formatShortSwingReturn(t.return_pct)}
                                </span>
                              </div>
                            </div>
                          </div>
                        ))}
                      </div>
                    </div>
                  )}

                  {/* Closed trades in List View */}
                  {viewedTrades.length > 0 && (
                    <div className="divide-y-2 divide-black border-2 border-black">
                  {viewedTrades.map((t, idx) => {
                    const isWin = safeNum(t.return_pct) > 0;
                    return (
                      <div
                        key={`${t.symbol}-${idx}`}
                        className="p-3 sm:p-4 bg-white dark:bg-zinc-950 flex flex-col sm:flex-row sm:items-center justify-between gap-3 hover:bg-zinc-50 dark:hover:bg-zinc-900"
                      >
                        <div className="flex items-center gap-3">
                          {t.is_locked ? (
                            <div className="w-8 h-8 border-2 border-black bg-amber-400 flex items-center justify-center font-black">
                              <Lock className="w-4 h-4 text-black" />
                            </div>
                          ) : (
                            <StockLogo symbol={t.symbol} size="sm" />
                          )}
                          <div>
                            <span className="font-black text-sm text-black dark:text-white font-mono">
                              {t.symbol}
                            </span>
                            <span className="text-[11px] font-bold text-zinc-500 block">
                              {t.name_ar || t.sector} • خرجت في {t.exit_date}
                            </span>
                          </div>
                        </div>

                        <div className="flex items-center gap-4">
                          <div className="text-right text-xs font-mono">
                            <span className="text-zinc-500 block text-[10px]">الدخول / الخروج</span>
                            <span>{t.is_locked ? "🔒" : `${t.entry_price != null ? safeNum(t.entry_price).toFixed(2) : "—"} → ${t.exit_price != null ? safeNum(t.exit_price).toFixed(2) : "—"} ${currencyLabel}`}</span>
                          </div>

                          <div dir="ltr">
                            <span
                              className={`inline-block px-2.5 py-1 border-2 border-black font-mono font-black text-xs ${
                                isWin ? "bg-emerald-400 text-black" : "bg-rose-400 text-black"
                              }`}
                            >
                              {formatShortSwingReturn(t.return_pct)}
                            </span>
                          </div>
                        </div>
                      </div>
                    );
                  })}
                  </div>
                )}
              </div>
            )}
          </div>
        )}
      </div>
    )}

      {/* ── 7. VIEW 2: ACTIVE TRADES (الصفقات النشطة المفتوحة) ── */}
      {(loading || !data || loadError) && (
        <p role="status" className="border-4 border-black dark:border-white p-8 text-center text-sm font-bold">
          {loading ? (isAr ? "جارٍ تحميل إشارات المدى القصير…" : "Loading short signals…") : (isAr ? "تعذر تأكيد إشارات المدى القصير. حاول التحديث." : "Short signals could not be verified. Try refreshing.")}
        </p>
      )}
      {viewMode === "active" && !loading && data && !loadError && (
        <div className="space-y-4">
          <div className="flex flex-col sm:flex-row items-stretch sm:items-center justify-between gap-3">
            <h3 className="text-lg font-black text-black dark:text-white flex items-center gap-2">
              <Zap className="w-5 h-5 text-amber-500" />
              <span>الصفقات النشطة المفتوحة حالياً ({activeTrades.length})</span>
            </h3>
            <span className="text-xs font-bold text-zinc-500">
              تُراجع أثناء الجلسة وبعد الإغلاق؛ الأسعار حسب آخر بيانات محفوظة
            </span>
          </div>

          {/* Smart Filters Bar for Active Trades */}
          <div className="space-y-3">
            <div className="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-3 lg:grid-cols-5 gap-3 p-3 sm:p-4 border-4 border-black dark:border-white bg-white dark:bg-zinc-950 shadow-[4px_4px_0px_#000] dark:shadow-[4px_4px_0px_#fff]">
              <div className="relative flex items-center">
                <Search className="absolute right-3 w-4 h-4 text-zinc-400" />
                <input
                  type="text"
                  placeholder="بحث بالرمز أو الاسم..."
                  value={activeSearchTerm}
                  onChange={(e) => setActiveSearchTerm(e.target.value)}
                  className="w-full h-11 pr-9 pl-3 border-2 border-black bg-zinc-50 dark:bg-zinc-900 text-xs font-bold text-black dark:text-white focus:outline-none"
                />
              </div>

              <div className="relative flex items-center">
                <Filter className="absolute right-3 w-4 h-4 text-zinc-400 pointer-events-none" />
                <select
                  value={activeSector}
                  onChange={(e) => setActiveSector(e.target.value)}
                  className="w-full h-11 pr-9 pl-3 border-2 border-black bg-zinc-50 dark:bg-zinc-900 text-xs font-bold text-black dark:text-white focus:outline-none appearance-none"
                >
                  <option value="">جميع القطاعات ({sectors.length})</option>
                  {sectors.map((sec) => (
                    <option key={sec} value={sec}>{sec}</option>
                  ))}
                </select>
              </div>

              <div className="relative flex items-center">
                <CalendarIcon className="absolute right-3 w-4 h-4 text-zinc-400 pointer-events-none" />
                <select
                  value={timeRange}
                  onChange={(e) => setTimeRange(e.target.value as any)}
                  className="w-full h-11 pr-9 pl-3 border-2 border-black bg-zinc-50 dark:bg-zinc-900 text-xs font-bold text-black dark:text-white focus:outline-none appearance-none"
                >
                  <option value="all">كل الأوقات</option>
                  <option value="7d">آخر 7 أيام</option>
                  <option value="30d">آخر 30 يوم</option>
                </select>
              </div>

              <div className="relative flex items-center">
                <Filter className="absolute right-3 w-4 h-4 text-zinc-400 pointer-events-none" />
                <select
                  value={`${sortBy}:${sortOrder}`}
                  onChange={(e) => {
                    const [f, o] = e.target.value.split(":");
                    setSortBy(f);
                    setSortOrder(o as "asc" | "desc");
                  }}
                  className="w-full h-11 pr-9 pl-3 border-2 border-black bg-zinc-50 dark:bg-zinc-900 text-xs font-bold text-black dark:text-white focus:outline-none appearance-none"
                >
                  <option value="entry_date:desc">ترتيب: التاريخ (الأحدث)</option>
                  <option value="entry_date:asc">ترتيب: التاريخ (الأقدم)</option>
                  <option value="return:desc">ترتيب: العائد (الأعلى)</option>
                  <option value="return:asc">ترتيب: العائد (الأقل)</option>
                  <option value="symbol:asc">ترتيب: الرمز (أ-ي)</option>
                  <option value="entry_price:desc">ترتيب: السعر (الأعلى)</option>
                </select>
              </div>

              <button
                type="button"
                onClick={() => setActiveShariaOnly(!activeShariaOnly)}
                className={`h-11 px-3 border-2 border-black font-black text-xs flex items-center justify-center gap-1.5 transition-all shadow-[2px_2px_0px_#000] active:translate-x-[1px] active:translate-y-[1px] cursor-pointer ${
                  activeShariaOnly ? "bg-emerald-400 text-black" : "bg-zinc-50 dark:bg-zinc-900 text-zinc-700 dark:text-zinc-300"
                }`}
              >
                <ShieldCheck className="w-4 h-4" />
                <span>حلال فقط</span>
              </button>
            </div>

            {(activeSearchTerm || activeSector || timeRange !== "all" || activeShariaOnly || sortBy !== "entry_date" || sortOrder !== "desc") && (
              <div className="flex items-center justify-between px-3 py-1.5 bg-amber-50 dark:bg-amber-950/20 border-2 border-black text-xs font-bold text-zinc-700 dark:text-zinc-300">
                <span>تم تطبيق فلاتر مخصصة</span>
                <button
                  type="button"
                  onClick={() => {
                    setActiveSearchTerm("");
                    setActiveSector("");
                    setTimeRange("all");
                    setActiveShariaOnly(false);
                    setSortBy("entry_date");
                    setSortOrder("desc");
                  }}
                  className="text-amber-700 dark:text-amber-400 hover:underline font-black cursor-pointer"
                >
                  مسح الفلاتر ✕
                </button>
              </div>
            )}
          </div>

          {filteredActiveTrades.length === 0 ? (
            <div className="border-4 border-black dark:border-white bg-white dark:bg-zinc-950 p-8 text-center shadow-[4px_4px_0px_#000]">
              <Info className="w-8 h-8 text-zinc-400 mx-auto mb-2" />
              <p className="text-sm font-black text-zinc-700 dark:text-zinc-300">
                لا توجد صفقات قصيرة نشطة تطابق معايير البحث الحالية.
              </p>
            </div>
          ) : (
            <div className="border-4 border-black dark:border-white bg-white dark:bg-zinc-950 shadow-[4px_4px_0px_#000] dark:shadow-[4px_4px_0px_#fff] overflow-hidden">
              {/* Mobile Cards View */}
              <div className="md:hidden flex flex-col divide-y-4 divide-black dark:divide-white">
                {filteredActiveTrades.map((trade, idx) => (
                  <div
                    key={`${trade.symbol}-${idx}`}
                    onClick={() => setSelectedActiveTrade(trade)}
                    className="p-4 space-y-3 cursor-pointer hover:bg-zinc-50 dark:hover:bg-zinc-900 transition-all"
                  >
                    <div className="flex items-center justify-between">
                      <div className="flex items-center gap-3">
                        <div className="w-8 h-8 border-2 border-black bg-[#FFE600] flex items-center justify-center font-black font-mono text-sm text-black shadow-[2px_2px_0px_#000]">
                          {idx + 1}
                        </div>
                        {trade.is_locked ? (
                          <div className="w-8 h-8 border-2 border-black bg-amber-400 flex items-center justify-center">
                            <Lock className="w-4 h-4 text-black" />
                          </div>
                        ) : (
                          <StockLogo symbol={trade.symbol} size="md" />
                        )}
                        <div>
                          <div className="flex items-center gap-1.5 flex-wrap">
                            <span className="font-black text-base text-indigo-600 dark:text-indigo-400 font-mono">
                              {trade.is_locked ? "••••••" : trade.symbol}
                            </span>
                            {trade.is_pending_entry && (
                              <span className="px-1.5 py-0.5 border border-black bg-[#FFE600] text-black text-[9px] font-black animate-pulse">
                                ⚡ دخول جلسة الغد
                              </span>
                            )}
                            {!trade.is_locked && isShariaCompliant(trade.symbol) && (
                              <span className="inline-flex items-center gap-0.5 px-1 py-0.2 border border-black bg-emerald-400 text-black text-[8px] font-black uppercase">
                                حلال
                              </span>
                            )}
                            {trade.is_breakeven_protected && (
                              <span className="px-1.5 py-0.2 border border-black bg-emerald-300 text-black text-[9px] font-black">
                                مؤمنة بربح
                              </span>
                            )}
                          </div>
                          <span className="text-xs text-zinc-500 font-bold block truncate max-w-[160px]">
                            {trade.is_locked ? "متاح لمشتركي PRO" : (trade.name_ar || trade.sector)}
                          </span>
                        </div>
                      </div>

                      <div className="text-left font-mono">
                        {trade.is_pending_entry ? (
                          <span className="text-xs font-black px-2 py-1 border border-black bg-amber-100 dark:bg-amber-950/60 text-amber-900 dark:text-amber-200">
                            0.0% (في انتظار الافتتاح)
                          </span>
                        ) : (
                          <span
                            dir="ltr"
                            className={`text-base font-black px-2 py-0.5 border border-black ${
                              safeNum(trade.return_pct) >= 0 ? "bg-emerald-200 text-emerald-900" : "bg-rose-200 text-rose-900"
                            }`}
                          >
                            {formatShortSwingReturn(trade.return_pct)}
                          </span>
                        )}
                      </div>
                    </div>

                    {/* Stats 2x2 */}
                    {!trade.is_locked && (
                      <div className="grid grid-cols-2 gap-2 text-xs font-bold bg-zinc-50 dark:bg-zinc-900 p-2.5 border-2 border-black">
                        <div>
                          <span className="text-zinc-500 block text-[10px]">
                            {trade.is_pending_entry ? "سعر الإغلاق المرجعي:" : "سعر الدخول:"}
                          </span>
                          <span className="font-mono font-black text-black dark:text-white">
                            {trade.is_pending_entry
                              ? `${trade.reference_close != null ? safeNum(trade.reference_close).toFixed(2) : (trade.entry_price != null ? safeNum(trade.entry_price).toFixed(2) : "—")} ${currencyLabel}`
                              : `${trade.entry_price != null ? safeNum(trade.entry_price).toFixed(2) : "—"} ${currencyLabel}`}
                          </span>
                        </div>
                        <div>
                          <span className="text-zinc-500 block text-[10px]">
                            {trade.is_pending_entry ? "التنفيذ المقترح:" : "السعر الحالي:"}
                          </span>
                          <span className="font-black text-black dark:text-white text-[11px]">
                            {trade.is_pending_entry ? "مع افتتاح الغد" : `${trade.current_price != null ? safeNum(trade.current_price).toFixed(2) : "—"} ${currencyLabel}`}
                          </span>
                        </div>
                        <div>
                          <span className="text-zinc-500 block text-[10px]">
                            {trade.is_pending_entry ? "الوقف المبدئي حسب الماسح:" : `الوقف المتحرك (${trailLabel}):`}
                          </span>
                          <span className="font-mono font-black text-amber-600 dark:text-amber-400">
                            {trade.trailing_stop != null ? safeNum(trade.trailing_stop).toFixed(2) : "—"} {currencyLabel}
                          </span>
                        </div>
                        <div>
                          <span className="text-zinc-500 block text-[10px]">موعد الدخول:</span>
                          <span className="font-mono font-black text-black dark:text-white">{trade.entry_date}</span>
                        </div>
                      </div>
                    )}

                    <div className="flex items-center justify-between pt-1">
                      <span className="text-[10px] font-bold text-zinc-500 truncate">
                        {trade.trigger_type || "اختراق قمة 20 جلسة + سيولة"}
                      </span>
                      <button
                        onClick={(e) => {
                          e.stopPropagation();
                          setSelectedActiveTrade(trade);
                        }}
                        className="px-2.5 py-1 border border-black bg-zinc-100 hover:bg-[#FFE600] text-black text-[10px] font-black uppercase flex items-center gap-1 transition-all"
                      >
                        <span>عرض التفاصيل</span>
                        <ChevronLeft className="w-3 h-3" />
                      </button>
                    </div>
                  </div>
                ))}
              </div>

              {/* Desktop Table View */}
              <div className="hidden md:block overflow-x-auto w-full">
                <table className="w-full text-left border-collapse whitespace-nowrap">
                  <thead>
                    <tr className="text-xs font-black uppercase text-black dark:text-white bg-zinc-100 dark:bg-zinc-900 border-b-4 border-black dark:border-white select-none">
                      <th className="px-4 py-3.5 text-center w-12 border-r border-zinc-200 dark:border-zinc-800">#</th>
                      <th 
                        onClick={() => handleHeaderClick("symbol")}
                        className="px-6 py-3.5 text-left border-r border-zinc-200 dark:border-zinc-800 cursor-pointer hover:bg-zinc-200 dark:hover:bg-zinc-800 transition-colors select-none"
                      >
                        <div className="flex items-center justify-between gap-1">
                          <span>السهم والشركة</span>
                          {renderSortIcon("symbol")}
                        </div>
                      </th>
                      <th 
                        onClick={() => handleHeaderClick("sector")}
                        className="px-4 py-3.5 text-center border-r border-zinc-200 dark:border-zinc-800 cursor-pointer hover:bg-zinc-200 dark:hover:bg-zinc-800 transition-colors select-none"
                      >
                        <div className="flex items-center justify-center gap-1">
                          <span>القطاع</span>
                          {renderSortIcon("sector")}
                        </div>
                      </th>
                      <th 
                        onClick={() => handleHeaderClick("entry_date")}
                        className="px-4 py-3.5 text-center border-r border-zinc-200 dark:border-zinc-800 cursor-pointer hover:bg-zinc-200 dark:hover:bg-zinc-800 transition-colors select-none"
                      >
                        <div className="flex items-center justify-center gap-1">
                          <span>تاريخ الدخول</span>
                          {renderSortIcon("entry_date")}
                        </div>
                      </th>
                      <th 
                        onClick={() => handleHeaderClick("entry_price")}
                        className="px-4 py-3.5 text-center border-r border-zinc-200 dark:border-zinc-800 cursor-pointer hover:bg-zinc-200 dark:hover:bg-zinc-800 transition-colors select-none"
                      >
                        <div className="flex items-center justify-center gap-1">
                          <span>سعر الدخول</span>
                          {renderSortIcon("entry_price")}
                        </div>
                      </th>
                      <th 
                        onClick={() => handleHeaderClick("current_price")}
                        className="px-4 py-3.5 text-center border-r border-zinc-200 dark:border-zinc-800 cursor-pointer hover:bg-zinc-200 dark:hover:bg-zinc-800 transition-colors select-none"
                      >
                        <div className="flex items-center justify-center gap-1">
                          <span>السعر الحالي</span>
                          {renderSortIcon("current_price")}
                        </div>
                      </th>
                      <th 
                        onClick={() => handleHeaderClick("trailing_stop")}
                        className="px-4 py-3.5 text-center border-r border-zinc-200 dark:border-zinc-800 cursor-pointer hover:bg-zinc-200 dark:hover:bg-zinc-800 transition-colors select-none"
                      >
                        <div className="flex items-center justify-center gap-1">
                          <span>الوقف المتحرك ({trailLabel})</span>
                          {renderSortIcon("trailing_stop")}
                        </div>
                      </th>
                      <th 
                        onClick={() => handleHeaderClick("return")}
                        className="px-4 py-3.5 text-center border-r border-zinc-200 dark:border-zinc-800 cursor-pointer hover:bg-zinc-200 dark:hover:bg-zinc-800 transition-colors select-none"
                      >
                        <div className="flex items-center justify-center gap-1">
                          <span>العائد الحالي</span>
                          {renderSortIcon("return")}
                        </div>
                      </th>
                      <th 
                        onClick={() => handleHeaderClick("status")}
                        className="px-4 py-3.5 text-center border-r border-zinc-200 dark:border-zinc-800 cursor-pointer hover:bg-zinc-200 dark:hover:bg-zinc-800 transition-colors select-none"
                      >
                        <div className="flex items-center justify-center gap-1">
                          <span>حماية رأس المال</span>
                          {renderSortIcon("status")}
                        </div>
                      </th>
                      <th className="px-4 py-3.5 text-center">إجراء</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y-2 divide-black dark:divide-white">
                    {filteredActiveTrades.map((trade, idx) => {
                      return (
                        <tr
                          key={`${trade.symbol}-${idx}`}
                          onClick={() => setSelectedActiveTrade(trade)}
                          className="hover:bg-zinc-50 dark:hover:bg-zinc-900/60 cursor-pointer transition-colors text-xs font-bold"
                        >
                          {/* Rank */}
                          <td className="px-4 py-4 text-center font-mono font-black border-r border-zinc-200 dark:border-zinc-800">
                            <span className="w-7 h-7 inline-flex items-center justify-center border border-black bg-zinc-100 dark:bg-zinc-800">
                              {idx + 1}
                            </span>
                          </td>

                          {/* Symbol & Name */}
                          <td className="px-6 py-4 border-r border-zinc-200 dark:border-zinc-800 text-left">
                            <div className="flex items-center gap-3">
                              {trade.is_locked ? (
                                <div className="w-9 h-9 border-2 border-black bg-amber-400 flex items-center justify-center">
                                  <Lock className="w-4 h-4 text-black" />
                                </div>
                              ) : (
                                <StockLogo symbol={trade.symbol} size="md" />
                              )}
                              <div>
                                <div className="flex items-center gap-1.5 flex-wrap">
                                  <span className="font-mono font-black text-sm text-indigo-600 dark:text-indigo-400">
                                    {trade.is_locked ? "••••••" : trade.symbol}
                                  </span>
                                  {trade.is_pending_entry && (
                                    <span className="px-1.5 py-0.5 border border-black bg-[#FFE600] text-black text-[9px] font-black animate-pulse">
                                      ⚡ دخول جلسة الغد
                                    </span>
                                  )}
                                  {!trade.is_locked && isShariaCompliant(trade.symbol) && (
                                    <span className="px-1.5 py-0.2 border border-black bg-emerald-400 text-black text-[8px] font-black uppercase">
                                      حلال
                                    </span>
                                  )}
                                </div>
                                <span className="text-[11px] text-zinc-500 font-bold block truncate max-w-[170px]">
                                  {trade.is_locked ? "صفقة مشفرة لـ PRO" : (trade.name_ar || trade.sector)}
                                </span>
                              </div>
                            </div>
                          </td>

                          {/* Sector */}
                          <td className="px-4 py-4 text-center text-zinc-600 dark:text-zinc-400 border-l border-zinc-200 dark:border-zinc-800">
                            {trade.sector || "—"}
                          </td>

                          {/* Entry Date */}
                          <td className="px-4 py-4 text-center font-mono border-l border-zinc-200 dark:border-zinc-800">
                            {trade.is_pending_entry ? (
                              <span className="inline-flex items-center gap-1 px-2 py-0.5 border border-black bg-amber-100 dark:bg-amber-950/60 text-amber-900 dark:text-amber-200 font-black text-[11px]">
                                <Clock className="w-3 h-3 text-amber-600" />
                                <span>{trade.entry_date}</span>
                              </span>
                            ) : (
                              trade.entry_date
                            )}
                          </td>

                          {/* Entry Price */}
                          <td className="px-4 py-4 text-center font-mono border-l border-zinc-200 dark:border-zinc-800">
                            {trade.is_locked ? (
                              "🔒"
                            ) : trade.is_pending_entry ? (
                              <div className="flex flex-col items-center">
                                <span className="text-[11px] font-black text-indigo-700 dark:text-indigo-400">افتتاح الغد</span>
                                <span className="text-[10px] text-zinc-500 font-normal">مرجعي: {safeNum(trade.reference_close || trade.entry_price).toFixed(2)}</span>
                              </div>
                            ) : (
                              `${trade.entry_price != null ? safeNum(trade.entry_price).toFixed(2) : "—"} ${currencyLabel}`
                            )}
                          </td>

                          {/* Current Price */}
                          <td className="px-4 py-4 text-center font-mono font-black border-l border-zinc-200 dark:border-zinc-800">
                            {trade.is_locked ? "🔒" : `${trade.current_price != null ? safeNum(trade.current_price).toFixed(2) : "—"} ${currencyLabel}`}
                          </td>

                          {/* Trailing Stop EMA10 */}
                          <td className="px-4 py-4 text-center font-mono font-black text-amber-600 dark:text-amber-400 border-l border-zinc-200 dark:border-zinc-800">
                            {trade.is_locked ? "🔒" : `${trade.trailing_stop != null ? safeNum(trade.trailing_stop).toFixed(2) : "—"} ${currencyLabel}`}
                          </td>

                          {/* Current Return */}
                          <td className="px-4 py-4 text-center font-mono font-black border-l border-zinc-200 dark:border-zinc-800">
                            {trade.is_pending_entry ? (
                              <span className="inline-block px-2 py-0.5 border border-black bg-amber-100 dark:bg-amber-950/40 text-amber-900 dark:text-amber-200 text-[11px]">
                                0.0% (في انتظار الافتتاح)
                              </span>
                            ) : (
                              <span
                                dir="ltr"
                                className={`inline-block px-2 py-0.5 border border-black ${
                                  safeNum(trade.return_pct) >= 0 ? "bg-emerald-200 text-emerald-900" : "bg-rose-200 text-rose-900"
                                }`}
                              >
                                {formatShortSwingReturn(trade.return_pct)}
                              </span>
                            )}
                          </td>

                          {/* Breakeven Protection */}
                          <td className="px-4 py-4 text-center border-l border-zinc-200 dark:border-zinc-800">
                            {trade.is_pending_entry ? (
                              <span className="inline-flex items-center gap-1 px-2 py-0.5 border border-black bg-[#FFE600] text-black text-[10px] font-black">
                                <Zap className="w-3 h-3 text-black" />
                                <span>إشارة جديدة</span>
                              </span>
                            ) : trade.is_breakeven_protected ? (
                              <span className="inline-flex items-center gap-1 px-2 py-0.5 border border-black bg-emerald-400 text-black text-[10px] font-black">
                                <ShieldCheck className="w-3 h-3" />
                                <span>مؤمنة بربح</span>
                              </span>
                            ) : (
                              <span className="inline-flex items-center gap-1 px-2 py-0.5 border border-zinc-300 bg-zinc-100 dark:bg-zinc-800 text-zinc-600 dark:text-zinc-400 text-[10px] font-bold">
                                <Clock className="w-3 h-3" />
                                <span>قيد التتبع</span>
                              </span>
                            )}
                          </td>

                          {/* Details Button */}
                          <td className="px-4 py-4 text-center">
                            <button
                              onClick={(e) => {
                                e.stopPropagation();
                                setSelectedActiveTrade(trade);
                              }}
                              className="px-3 py-1 border-2 border-black bg-[#FFE600] text-black font-black text-[11px] shadow-[2px_2px_0px_#000] active:translate-x-[1px] active:translate-y-[1px] active:shadow-none transition-all"
                            >
                              التفاصيل والإشارة
                            </button>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </div>
          )}
        </div>
      )}

      {/* ── 8. VIEW 3: CLOSED TRADES LIST & TABLE (قائمة الصفقات المغلقة) ── */}
      {viewMode === "closed" && !loading && data && !loadError && (
        <div className="border-4 border-black dark:border-white bg-white dark:bg-zinc-950 p-4 sm:p-6 shadow-[4px_4px_0px_#000] dark:shadow-[4px_4px_0px_#fff] space-y-4">
          <div className="flex flex-col sm:flex-row items-stretch sm:items-center justify-between gap-3 border-b-2 border-black dark:border-white pb-4">
            <h3 className="text-lg font-black text-black dark:text-white flex items-center gap-2">
              <Layers className="w-5 h-5 text-amber-500" />
              <span>أرشيف صفقات 2026 المغلقة ({closedTrades.length} صفقة)</span>
            </h3>

            {/* Smart Filters Bar for Closed Trades */}
            <div className="flex flex-col gap-2 w-full">
              <div className="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-3 lg:grid-cols-6 gap-2 w-full">
                <div className="relative">
                  <Search className="w-4 h-4 absolute right-2.5 top-2.5 text-zinc-400" />
                  <input
                    type="text"
                    placeholder="بحث برمز السهم..."
                    value={searchTerm}
                    onChange={(e) => {
                      setSearchTerm(e.target.value);
                      setPage(1);
                    }}
                    className="w-full h-9 pr-8 pl-3 border-2 border-black bg-zinc-100 dark:bg-zinc-900 text-xs font-bold text-black dark:text-white focus:outline-none"
                  />
                </div>

                <div className="relative">
                  <select
                    value={selectedSector}
                    onChange={(e) => {
                      setSelectedSector(e.target.value);
                      setPage(1);
                    }}
                    className="w-full h-9 px-3 border-2 border-black bg-zinc-100 dark:bg-zinc-900 text-xs font-bold text-black dark:text-white focus:outline-none"
                  >
                    <option value="">{isAr ? "جميع القطاعات" : "All Sectors"} ({sectors.length})</option>
                    {sectors.map((sec) => (
                      <option key={sec} value={sec}>{sec}</option>
                    ))}
                  </select>
                </div>

                <div className="relative">
                  <select
                    value={filterResult}
                    onChange={(e) => {
                      setFilterResult(e.target.value as any);
                      setPage(1);
                    }}
                    className="w-full h-9 px-3 border-2 border-black bg-zinc-100 dark:bg-zinc-900 text-xs font-bold text-black dark:text-white focus:outline-none"
                  >
                    <option value="all">جميع النتائج</option>
                    <option value="win">صفقات رابحة ✅</option>
                    <option value="loss">صفقات خاسرة 🛑</option>
                  </select>
                </div>

                <div className="relative">
                  <select
                    value={timeRange}
                    onChange={(e) => {
                      setTimeRange(e.target.value as any);
                      setPage(1);
                    }}
                    className="w-full h-9 px-3 border-2 border-black bg-zinc-100 dark:bg-zinc-900 text-xs font-bold text-black dark:text-white focus:outline-none"
                  >
                    <option value="all">كل الأوقات</option>
                    <option value="7d">آخر 7 أيام</option>
                    <option value="30d">آخر 30 يوم</option>
                  </select>
                </div>

                <div className="relative">
                  <select
                    value={`${sortBy}:${sortOrder}`}
                    onChange={(e) => {
                      const [f, o] = e.target.value.split(":");
                      setSortBy(f);
                      setSortOrder(o as "asc" | "desc");
                      setPage(1);
                    }}
                    className="w-full h-9 px-3 border-2 border-black bg-zinc-100 dark:bg-zinc-900 text-xs font-bold text-black dark:text-white focus:outline-none"
                  >
                    <option value="entry_date:desc">ترتيب: التاريخ (الأحدث)</option>
                    <option value="entry_date:asc">ترتيب: التاريخ (الأقدم)</option>
                    <option value="return:desc">ترتيب: العائد (الأعلى)</option>
                    <option value="return:asc">ترتيب: العائد (الأقل)</option>
                    <option value="symbol:asc">ترتيب: الرمز (أ-ي)</option>
                    <option value="entry_price:desc">ترتيب: السعر (الأعلى)</option>
                  </select>
                </div>

                <button
                  type="button"
                  onClick={() => { setShariaOnly(!shariaOnly); setPage(1); }}
                  className={`h-9 px-3 border-2 border-black font-black text-xs flex items-center justify-center gap-1.5 transition-all cursor-pointer ${
                    shariaOnly ? "bg-emerald-400 text-black" : "bg-zinc-100 dark:bg-zinc-900 text-zinc-700 dark:text-zinc-300"
                  }`}
                >
                  <ShieldCheck className="w-3.5 h-3.5" />
                  <span>حلال فقط</span>
                </button>
              </div>

              {(searchTerm || selectedSector || filterResult !== "all" || timeRange !== "all" || shariaOnly || sortBy !== "entry_date" || sortOrder !== "desc") && (
                <div className="flex items-center justify-between px-2 py-1 bg-amber-50 dark:bg-amber-950/20 border border-black text-[11px] font-bold text-zinc-700 dark:text-zinc-300">
                  <span>تم تطبيق فلاتر على أرشيف الصفقات</span>
                  <button
                    type="button"
                    onClick={() => {
                      setSearchTerm("");
                      setSelectedSector("");
                      setFilterResult("all");
                      setTimeRange("all");
                      setShariaOnly(false);
                      setSortBy("entry_date");
                      setSortOrder("desc");
                      setPage(1);
                    }}
                    className="text-amber-700 dark:text-amber-400 hover:underline font-black cursor-pointer"
                  >
                    مسح الفلاتر ✕
                  </button>
                </div>
              )}
            </div>
          </div>

          {/* Table */}
          <div className="overflow-x-auto border-2 border-black">
            <table className="w-full text-left text-xs">
              <thead className="bg-zinc-200 dark:bg-zinc-900 border-b-2 border-black text-zinc-900 dark:text-zinc-100 font-black select-none">
                <tr>
                  <th className="p-3 text-center w-12 border-r border-zinc-300 dark:border-zinc-800">#</th>
                  <th 
                    onClick={() => handleHeaderClick("symbol")}
                    className="p-3 text-left border-r border-zinc-300 dark:border-zinc-800 cursor-pointer hover:bg-zinc-300 dark:hover:bg-zinc-800 transition-colors"
                  >
                    <div className="flex items-center justify-between gap-1">
                      <span>السهم</span>
                      {renderSortIcon("symbol")}
                    </div>
                  </th>
                  <th 
                    onClick={() => handleHeaderClick("sector")}
                    className="p-3 border-r border-zinc-300 dark:border-zinc-800 cursor-pointer hover:bg-zinc-300 dark:hover:bg-zinc-800 transition-colors"
                  >
                    <div className="flex items-center justify-center gap-1">
                      <span>القطاع</span>
                      {renderSortIcon("sector")}
                    </div>
                  </th>
                  <th 
                    onClick={() => handleHeaderClick("entry_date")}
                    className="p-3 border-r border-zinc-300 dark:border-zinc-800 cursor-pointer hover:bg-zinc-300 dark:hover:bg-zinc-800 transition-colors"
                  >
                    <div className="flex items-center justify-center gap-1">
                      <span>تاريخ الدخول</span>
                      {renderSortIcon("entry_date")}
                    </div>
                  </th>
                  <th 
                    onClick={() => handleHeaderClick("exit_date")}
                    className="p-3 border-r border-zinc-300 dark:border-zinc-800 cursor-pointer hover:bg-zinc-300 dark:hover:bg-zinc-800 transition-colors"
                  >
                    <div className="flex items-center justify-center gap-1">
                      <span>تاريخ الخروج</span>
                      {renderSortIcon("exit_date")}
                    </div>
                  </th>
                  <th 
                    onClick={() => handleHeaderClick("entry_price")}
                    className="p-3 border-r border-zinc-300 dark:border-zinc-800 cursor-pointer hover:bg-zinc-300 dark:hover:bg-zinc-800 transition-colors"
                  >
                    <div className="flex items-center justify-center gap-1">
                      <span>سعر الدخول</span>
                      {renderSortIcon("entry_price")}
                    </div>
                  </th>
                  <th 
                    onClick={() => handleHeaderClick("exit_price")}
                    className="p-3 border-r border-zinc-300 dark:border-zinc-800 cursor-pointer hover:bg-zinc-300 dark:hover:bg-zinc-800 transition-colors"
                  >
                    <div className="flex items-center justify-center gap-1">
                      <span>سعر الخروج</span>
                      {renderSortIcon("exit_price")}
                    </div>
                  </th>
                  <th 
                    onClick={() => handleHeaderClick("holding_days")}
                    className="p-3 border-r border-zinc-300 dark:border-zinc-800 cursor-pointer hover:bg-zinc-300 dark:hover:bg-zinc-800 transition-colors"
                  >
                    <div className="flex items-center justify-center gap-1">
                      <span>المدة</span>
                      {renderSortIcon("holding_days")}
                    </div>
                  </th>
                  <th 
                    onClick={() => handleHeaderClick("return")}
                    className="p-3 border-r border-zinc-300 dark:border-zinc-800 cursor-pointer hover:bg-zinc-300 dark:hover:bg-zinc-800 transition-colors"
                  >
                    <div className="flex items-center justify-center gap-1">
                      <span>العائد</span>
                      {renderSortIcon("return")}
                    </div>
                  </th>
                  <th 
                    onClick={() => handleHeaderClick("status")}
                    className="p-3 border-r border-zinc-300 dark:border-zinc-800 cursor-pointer hover:bg-zinc-300 dark:hover:bg-zinc-800 transition-colors"
                  >
                    <div className="flex items-center justify-center gap-1">
                      <span>سبب الخروج</span>
                      {renderSortIcon("status")}
                    </div>
                  </th>
                  <th className="p-3 text-center">{isAr ? "التفاصيل" : "Details"}</th>
                </tr>
              </thead>
              <tbody className="divide-y-2 divide-black font-bold">
                {paginatedTrades.map((t, idx) => {
                  const isWin = t.return_pct != null && t.return_pct > 0;
                  return (
                    <tr
                      key={`${t.symbol}-${idx}`}
                      onClick={() => setSelectedActiveTrade(t)}
                      className="hover:bg-zinc-50 dark:hover:bg-zinc-900/60 transition-colors"
                    >
                      <td className="p-3 text-center font-mono font-black border-r border-zinc-200 dark:border-zinc-800">
                        {(page - 1) * pageSize + idx + 1}
                      </td>
                      <td className="p-3 border-r border-zinc-200 dark:border-zinc-800">
                        <div className="flex items-center gap-2">
                          {t.is_locked ? (
                            <Lock className="w-4 h-4 text-amber-500" />
                          ) : (
                            <StockLogo symbol={t.symbol} size="sm" />
                          )}
                          <span className="font-black text-black dark:text-white font-mono">
                            {t.symbol}
                          </span>
                        </div>
                      </td>
                      <td className="p-3 text-zinc-500">{t.sector || "عام"}</td>
                      <td className="p-3 font-mono text-zinc-600 dark:text-zinc-400">{t.entry_date}</td>
                      <td className="p-3 font-mono text-zinc-600 dark:text-zinc-400">{t.exit_date}</td>
                      <td className="p-3 font-mono">
                        {t.is_locked ? "—" : `${t.entry_price != null ? safeNum(t.entry_price).toFixed(2) : "—"} ${currencyLabel}`}
                      </td>
                      <td className="p-3 font-mono">
                        {t.is_locked ? "—" : `${t.exit_price != null ? safeNum(t.exit_price).toFixed(2) : "—"} ${currencyLabel}`}
                      </td>
                      <td className="p-3 font-mono">{t.sessions ? `${t.sessions} جلسات` : "—"}</td>
                      <td className="p-3 font-mono font-black">
                        <span
                          className={`inline-block px-2 py-0.5 border border-black ${
                            isWin
                              ? "bg-emerald-400 text-black"
                              : "bg-rose-400 text-black"
                          }`}
                        >
                          {formatShortSwingReturn(t.return_pct)}
                        </span>
                      </td>
                      <td className="p-3 text-zinc-500 text-[11px]">
                        {formatShortSwingExitReason(t)}
                      </td>
                      <td className="p-3"><button onClick={(event) => { event.stopPropagation(); setSelectedActiveTrade(t); }} className="px-3 py-1 border-2 border-black dark:border-white bg-[#FFE600] text-black font-black text-xs">{isAr ? "التفاصيل والشارت" : "Details & chart"}</button></td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>

          {/* Pagination */}
          <div className="flex items-center justify-between pt-3">
            <span className="text-xs font-bold text-zinc-500">
              صفحة {page} من {totalPages} ({filteredClosedTrades.length} صفقة)
            </span>

            <div className="flex items-center gap-2">
              <button
                onClick={() => setPage((p) => Math.max(1, p - 1))}
                disabled={page === 1}
                className="px-3 py-1 border-2 border-black text-xs font-black disabled:opacity-40"
              >
                السابق
              </button>
              <button
                onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
                disabled={page === totalPages}
                className="px-3 py-1 border-2 border-black text-xs font-black disabled:opacity-40"
              >
                التالي
              </button>
            </div>
          </div>
        </div>
      )}

      {/* ── 9. VIEW 4: ALL TRADES (جميع الإشارات) ── */}
      {viewMode === "all" && !loading && data && !loadError && (
        <div className="border-4 border-black dark:border-white bg-white dark:bg-zinc-950 p-4 sm:p-6 shadow-[4px_4px_0px_#000] dark:shadow-[4px_4px_0px_#fff] space-y-4">
          <div className="flex flex-col sm:flex-row items-stretch sm:items-center justify-between gap-3 border-b-2 border-black dark:border-white pb-4">
            <h3 className="text-lg font-black text-black dark:text-white flex items-center gap-2">
              <Layers className="w-5 h-5 text-amber-500" />
              <span>سجل جميع الإشارات ({allTrades.length} صفقة)</span>
            </h3>

            {/* Smart Filters Bar for All Trades */}
            <div className="flex flex-col gap-2 w-full">
              <div className="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-3 lg:grid-cols-6 gap-2 w-full">
                <div className="relative">
                  <Search className="w-4 h-4 absolute right-2.5 top-2.5 text-zinc-400" />
                  <input
                    type="text"
                    placeholder="بحث برمز السهم..."
                    value={searchTerm}
                    onChange={(e) => {
                      setSearchTerm(e.target.value);
                      setAllPage(1);
                    }}
                    className="w-full h-9 pr-8 pl-3 border-2 border-black bg-zinc-100 dark:bg-zinc-900 text-xs font-bold text-black dark:text-white focus:outline-none"
                  />
                </div>

                <div className="relative">
                  <select
                    value={selectedSector}
                    onChange={(e) => {
                      setSelectedSector(e.target.value);
                      setAllPage(1);
                    }}
                    className="w-full h-9 px-3 border-2 border-black bg-zinc-100 dark:bg-zinc-900 text-xs font-bold text-black dark:text-white focus:outline-none"
                  >
                    <option value="">{isAr ? "جميع القطاعات" : "All Sectors"} ({sectors.length})</option>
                    {sectors.map((sec) => (
                      <option key={sec} value={sec}>{sec}</option>
                    ))}
                  </select>
                </div>

                <div className="relative">
                  <select
                    value={allFilterResult}
                    onChange={(e) => {
                      setAllFilterResult(e.target.value as any);
                      setAllPage(1);
                    }}
                    className="w-full h-9 px-3 border-2 border-black bg-zinc-100 dark:bg-zinc-900 text-xs font-bold text-black dark:text-white focus:outline-none"
                  >
                    <option value="all">جميع الحالات</option>
                    <option value="active">النشطة ({activeTrades.length})</option>
                    <option value="win">صفقات رابحة ✅</option>
                    <option value="loss">صفقات خاسرة 🛑</option>
                  </select>
                </div>

                <div className="relative">
                  <select
                    value={timeRange}
                    onChange={(e) => {
                      setTimeRange(e.target.value as any);
                      setAllPage(1);
                    }}
                    className="w-full h-9 px-3 border-2 border-black bg-zinc-100 dark:bg-zinc-900 text-xs font-bold text-black dark:text-white focus:outline-none"
                  >
                    <option value="all">كل الأوقات</option>
                    <option value="7d">آخر 7 أيام</option>
                    <option value="30d">آخر 30 يوم</option>
                  </select>
                </div>

                <div className="relative">
                  <select
                    value={`${sortBy}:${sortOrder}`}
                    onChange={(e) => {
                      const [f, o] = e.target.value.split(":");
                      setSortBy(f);
                      setSortOrder(o as "asc" | "desc");
                      setAllPage(1);
                    }}
                    className="w-full h-9 px-3 border-2 border-black bg-zinc-100 dark:bg-zinc-900 text-xs font-bold text-black dark:text-white focus:outline-none"
                  >
                    <option value="entry_date:desc">ترتيب: التاريخ (الأحدث)</option>
                    <option value="entry_date:asc">ترتيب: التاريخ (الأقدم)</option>
                    <option value="return:desc">ترتيب: العائد (الأعلى)</option>
                    <option value="return:asc">ترتيب: العائد (الأقل)</option>
                    <option value="symbol:asc">ترتيب: الرمز (أ-ي)</option>
                    <option value="entry_price:desc">ترتيب: السعر (الأعلى)</option>
                  </select>
                </div>

                <button
                  type="button"
                  onClick={() => { setShariaOnly(!shariaOnly); setAllPage(1); }}
                  className={`h-9 px-3 border-2 border-black font-black text-xs flex items-center justify-center gap-1.5 transition-all cursor-pointer ${
                    shariaOnly ? "bg-emerald-400 text-black" : "bg-zinc-100 dark:bg-zinc-900 text-zinc-700 dark:text-zinc-300"
                  }`}
                >
                  <ShieldCheck className="w-3.5 h-3.5" />
                  <span>حلال فقط</span>
                </button>
              </div>

              {(searchTerm || selectedSector || allFilterResult !== "all" || timeRange !== "all" || shariaOnly || sortBy !== "entry_date" || sortOrder !== "desc") && (
                <div className="flex items-center justify-between px-2 py-1 bg-amber-50 dark:bg-amber-950/20 border border-black text-[11px] font-bold text-zinc-700 dark:text-zinc-300">
                  <span>تم تطبيق فلاتر على جميع الصفقات</span>
                  <button
                    type="button"
                    onClick={() => {
                      setSearchTerm("");
                      setSelectedSector("");
                      setAllFilterResult("all");
                      setTimeRange("all");
                      setShariaOnly(false);
                      setSortBy("entry_date");
                      setSortOrder("desc");
                      setAllPage(1);
                    }}
                    className="text-amber-700 dark:text-amber-400 hover:underline font-black cursor-pointer"
                  >
                    مسح الفلاتر ✕
                  </button>
                </div>
              )}
            </div>
          </div>

          {/* Table */}
          <div className="overflow-x-auto border-2 border-black">
            <table className="w-full text-left text-xs">
              <thead className="bg-zinc-200 dark:bg-zinc-900 border-b-2 border-black text-zinc-900 dark:text-zinc-100 font-black select-none">
                <tr>
                  <th className="p-3 text-center w-12 border-r border-zinc-300 dark:border-zinc-800">#</th>
                  <th 
                    onClick={() => handleHeaderClick("symbol")}
                    className="p-3 text-left border-r border-zinc-300 dark:border-zinc-800 cursor-pointer hover:bg-zinc-300 dark:hover:bg-zinc-800 transition-colors"
                  >
                    <div className="flex items-center justify-between gap-1">
                      <span>السهم</span>
                      {renderSortIcon("symbol")}
                    </div>
                  </th>
                  <th 
                    onClick={() => handleHeaderClick("status")}
                    className="p-3 border-r border-zinc-300 dark:border-zinc-800 cursor-pointer hover:bg-zinc-300 dark:hover:bg-zinc-800 transition-colors"
                  >
                    <div className="flex items-center justify-center gap-1">
                      <span>الحالة</span>
                      {renderSortIcon("status")}
                    </div>
                  </th>
                  <th 
                    onClick={() => handleHeaderClick("sector")}
                    className="p-3 border-r border-zinc-300 dark:border-zinc-800 cursor-pointer hover:bg-zinc-300 dark:hover:bg-zinc-800 transition-colors"
                  >
                    <div className="flex items-center justify-center gap-1">
                      <span>القطاع</span>
                      {renderSortIcon("sector")}
                    </div>
                  </th>
                  <th 
                    onClick={() => handleHeaderClick("entry_date")}
                    className="p-3 border-r border-zinc-300 dark:border-zinc-800 cursor-pointer hover:bg-zinc-300 dark:hover:bg-zinc-800 transition-colors"
                  >
                    <div className="flex items-center justify-center gap-1">
                      <span>تاريخ الدخول</span>
                      {renderSortIcon("entry_date")}
                    </div>
                  </th>
                  <th 
                    onClick={() => handleHeaderClick("exit_date")}
                    className="p-3 border-r border-zinc-300 dark:border-zinc-800 cursor-pointer hover:bg-zinc-300 dark:hover:bg-zinc-800 transition-colors"
                  >
                    <div className="flex items-center justify-center gap-1">
                      <span>تاريخ الخروج</span>
                      {renderSortIcon("exit_date")}
                    </div>
                  </th>
                  <th 
                    onClick={() => handleHeaderClick("entry_price")}
                    className="p-3 border-r border-zinc-300 dark:border-zinc-800 cursor-pointer hover:bg-zinc-300 dark:hover:bg-zinc-800 transition-colors"
                  >
                    <div className="flex items-center justify-center gap-1">
                      <span>سعر الدخول</span>
                      {renderSortIcon("entry_price")}
                    </div>
                  </th>
                  <th 
                    onClick={() => handleHeaderClick("current_price")}
                    className="p-3 border-r border-zinc-300 dark:border-zinc-800 cursor-pointer hover:bg-zinc-300 dark:hover:bg-zinc-800 transition-colors"
                  >
                    <div className="flex items-center justify-center gap-1">
                      <span>سعر الخروج / الحالي</span>
                      {renderSortIcon("current_price")}
                    </div>
                  </th>
                  <th 
                    onClick={() => handleHeaderClick("holding_days")}
                    className="p-3 border-r border-zinc-300 dark:border-zinc-800 cursor-pointer hover:bg-zinc-300 dark:hover:bg-zinc-800 transition-colors"
                  >
                    <div className="flex items-center justify-center gap-1">
                      <span>المدة</span>
                      {renderSortIcon("holding_days")}
                    </div>
                  </th>
                  <th 
                    onClick={() => handleHeaderClick("return")}
                    className="p-3 border-r border-zinc-300 dark:border-zinc-800 cursor-pointer hover:bg-zinc-300 dark:hover:bg-zinc-800 transition-colors"
                  >
                    <div className="flex items-center justify-center gap-1">
                      <span>العائد</span>
                      {renderSortIcon("return")}
                    </div>
                  </th>
                  <th 
                    onClick={() => handleHeaderClick("status")}
                    className="p-3 border-r border-zinc-300 dark:border-zinc-800 cursor-pointer hover:bg-zinc-300 dark:hover:bg-zinc-800 transition-colors"
                  >
                    <div className="flex items-center justify-center gap-1">
                      <span>الاستراتيجية / السبب</span>
                      {renderSortIcon("status")}
                    </div>
                  </th>
                  <th className="p-3 text-center">{isAr ? "التفاصيل" : "Details"}</th>
                </tr>
              </thead>
              <tbody className="divide-y-2 divide-black font-bold">
                {paginatedAllTrades.map((t, idx) => {
                  const isWin = t.return_pct != null && t.return_pct > 0;
                  return (
                    <tr
                      key={`${t.symbol}-${idx}-${t.is_active ? "active" : "closed"}`}
                      onClick={() => setSelectedActiveTrade(t)}
                      className="hover:bg-zinc-50 dark:hover:bg-zinc-900/60 transition-colors"
                    >
                      <td className="p-3 text-center font-mono font-black border-r border-zinc-200 dark:border-zinc-800">
                        {(allPage - 1) * pageSize + idx + 1}
                      </td>
                      <td className="p-3 border-r border-zinc-200 dark:border-zinc-800">
                        <div className="flex items-center gap-2">
                          {t.is_locked ? (
                            <Lock className="w-4 h-4 text-amber-500" />
                          ) : (
                            <StockLogo symbol={t.symbol} size="sm" />
                          )}
                          <span className="font-black text-black dark:text-white font-mono">
                            {t.symbol}
                          </span>
                        </div>
                      </td>
                      <td className="p-3">
                        {t.is_active ? (
                          <span className="px-2 py-0.5 border border-black bg-amber-400 text-black font-black text-[10px]">
                            نشطة ⚡
                          </span>
                        ) : isWin ? (
                          <span className="px-2 py-0.5 border border-black bg-emerald-300 text-emerald-950 font-black text-[10px]">
                            مغلقة (ربح)
                          </span>
                        ) : (
                          <span className="px-2 py-0.5 border border-black bg-rose-300 text-rose-950 font-black text-[10px]">
                            مغلقة (وقف)
                          </span>
                        )}
                      </td>
                      <td className="p-3 text-zinc-500">{t.sector || "عام"}</td>
                      <td className="p-3 font-mono text-zinc-600 dark:text-zinc-400">{t.entry_date}</td>
                      <td className="p-3 font-mono text-zinc-600 dark:text-zinc-400">
                        {t.is_active ? "مستمرة ⚡" : t.exit_date}
                      </td>
                      <td className="p-3 font-mono">
                        {t.is_locked ? "—" : `${t.entry_price != null ? safeNum(t.entry_price).toFixed(2) : "—"} ${currencyLabel}`}
                      </td>
                      <td className="p-3 font-mono">
                        {t.is_locked ? "—" : `${(t.is_active ? t.current_price : t.exit_price) != null ? safeNum(t.is_active ? t.current_price : t.exit_price).toFixed(2) : "—"} ${currencyLabel}`}
                      </td>
                      <td className="p-3 font-mono">{t.sessions ? `${t.sessions} جلسات` : "—"}</td>
                      <td className="p-3 font-mono font-black">
                        <span
                          className={`inline-block px-2 py-0.5 border border-black ${
                            isWin
                              ? "bg-emerald-400 text-black"
                              : "bg-rose-400 text-black"
                          }`}
                        >
                          {formatShortSwingReturn(t.return_pct)}
                        </span>
                      </td>
                      <td className="p-3 text-zinc-500 text-[11px]">
                        {t.is_active
                          ? (t.trigger_type || "اختراق قمة 20 جلسة")
                          : formatShortSwingExitReason(t)}
                      </td>
                      <td className="p-3"><button onClick={(event) => { event.stopPropagation(); setSelectedActiveTrade(t); }} className="px-3 py-1 border-2 border-black dark:border-white bg-[#FFE600] text-black font-black text-xs">{isAr ? "التفاصيل والشارت" : "Details & chart"}</button></td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>

          {/* Pagination */}
          <div className="flex items-center justify-between pt-3">
            <span className="text-xs font-bold text-zinc-500">
              صفحة {allPage} من {allTotalPages} ({filteredAllTrades.length} صفقة)
            </span>

            <div className="flex items-center gap-2">
              <button
                onClick={() => setAllPage((p) => Math.max(1, p - 1))}
                disabled={allPage === 1}
                className="px-3 py-1 border-2 border-black text-xs font-black disabled:opacity-40"
              >
                السابق
              </button>
              <button
                onClick={() => setAllPage((p) => Math.min(allTotalPages, p + 1))}
                disabled={allPage === allTotalPages}
                className="px-3 py-1 border-2 border-black text-xs font-black disabled:opacity-40"
              >
                التالي
              </button>
            </div>
          </div>
        </div>
      )}

      {/* ── 9. DAY DETAILS MODAL (CreatePortal) ── */}
      {selectedDayTrades && typeof document !== "undefined" && createPortal(
        <div
          className="fixed inset-0 z-[2147483647] bg-black/75 backdrop-blur-sm flex items-center justify-center p-4"
          onClick={() => setSelectedDayTrades(null)}
          dir={isAr ? "rtl" : "ltr"}
        >
          <div
            className="w-full max-w-2xl border-4 border-black dark:border-white bg-white dark:bg-zinc-950 p-6 shadow-[8px_8px_0px_#000] dark:shadow-[8px_8px_0px_#fff] space-y-5 max-h-[85vh] overflow-y-auto"
            onClick={(e) => e.stopPropagation()}
          >
            {/* Modal Header */}
            <div className="flex items-center justify-between border-b-2 border-black dark:border-white pb-3">
              <div className="flex items-center gap-2 flex-wrap">
                <CalendarIcon className="w-5 h-5 text-amber-500" />
                <h3 className="text-lg font-black text-black dark:text-white">
                  صفقات يوم {selectedDayTrades.date}
                </h3>
                <div className="flex items-center gap-1.5 mr-2">
                  <span className="px-2 py-0.5 border border-black bg-zinc-100 dark:bg-zinc-800 text-[10px] font-bold">
                    {selectedDayTrades.trades.length} مغلقة
                  </span>
                  {(selectedDayTrades.activeTrades?.length || 0) > 0 && (
                    <span className="px-2 py-0.5 border border-black bg-[#FFE600] text-black text-[10px] font-black">
                      ⚡ {selectedDayTrades.activeTrades!.length} قيد التداول
                    </span>
                  )}
                </div>
              </div>

              <button
                onClick={() => setSelectedDayTrades(null)}
                className="w-8 h-8 border-2 border-black bg-white hover:bg-rose-500 hover:text-white flex items-center justify-center font-black transition-colors"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            {/* Filter tabs if both exist */}
            {(selectedDayTrades.trades.length > 0 || (selectedDayTrades.createdTrades?.length || 0) > 0 || (selectedDayTrades.activeTrades?.length || 0) > 0) && (
              <div className="flex items-center gap-1.5 border-2 border-black bg-zinc-100 dark:bg-zinc-900 p-0.5 text-xs font-bold">
                <button
                  onClick={() => setDayModalFilter("all")}
                  className={`px-3 py-1 transition-all ${
                    dayModalFilter === "all" ? "bg-[#FFE600] text-black font-black border border-black" : "text-zinc-500"
                  }`}
                >
                  الكل ({selectedDayTrades.trades.length + (selectedDayTrades.createdTrades?.length || 0)})
                </button>
                <button
                  onClick={() => setDayModalFilter("created")}
                  className={`px-3 py-1 transition-all ${
                    dayModalFilter === "created" ? "bg-amber-400 text-black font-black border border-black" : "text-zinc-500"
                  }`}
                >
                  إشارات رُصدت بالجلسة ({selectedDayTrades.createdTrades?.length || 0})
                </button>
                <button
                  onClick={() => setDayModalFilter("closed")}
                  className={`px-3 py-1 transition-all ${
                    dayModalFilter === "closed" ? "bg-black text-[#FFE600] font-black border border-black" : "text-zinc-500"
                  }`}
                >
                  صفقات أُغلقت بالجلسة ({selectedDayTrades.trades.length})
                </button>
              </div>
            )}

            {/* List of trades for this day */}
            <div className="space-y-3">
              {selectedDayTrades.trades.length === 0 && (!selectedDayTrades.activeTrades || selectedDayTrades.activeTrades.length === 0) ? (
                <div className="p-8 text-center border-2 border-dashed border-black dark:border-zinc-700 bg-zinc-50 dark:bg-zinc-900 space-y-2">
                  <Clock className="w-8 h-8 mx-auto text-zinc-400" />
                  <p className="font-black text-sm text-black dark:text-white">
                    لا توجد صفقات قصيرة في هذا اليوم ({selectedDayTrades.date})
                  </p>
                  <p className="text-xs text-zinc-500 font-bold">
                    لم تُسجل إشارات دخول أو إغلاقات صفقات في هذه الجلسة.
                  </p>
                </div>
              ) : (
                <>
                  {/* Active Trades */}
                  {dayModalFilter !== "closed" && (selectedDayTrades.activeTrades || []).map((t, i) => (
                    <div
                      key={`day-active-${t.symbol}-${i}`}
                      className="border-2 border-black dark:border-zinc-700 bg-amber-50/70 dark:bg-amber-950/20 p-4 space-y-2 shadow-[2px_2px_0px_#000]"
                    >
                      <div className="flex items-center justify-between">
                        <div className="flex items-center gap-2.5">
                          {t.is_locked ? (
                            <div className="w-8 h-8 border-2 border-black bg-amber-400 flex items-center justify-center font-black">
                              <Lock className="w-4 h-4 text-black" />
                            </div>
                          ) : (
                            <StockLogo symbol={t.symbol} size="sm" />
                          )}

                          <div>
                            <div className="flex items-center gap-2">
                              <span className="font-black text-sm text-black dark:text-white font-mono">
                                {t.symbol}
                              </span>
                              <span className="px-1.5 py-0.2 border border-black bg-[#FFE600] text-black text-[9px] font-black uppercase">
                                قيد التداول ⚡
                              </span>
                              {t.is_breakeven_protected && (
                                <span className="px-1.5 py-0.2 border border-black bg-emerald-400 text-black text-[9px] font-black uppercase">
                                  مؤمّنة BE
                                </span>
                              )}
                            </div>
                            <span className="text-[11px] font-bold text-zinc-500 block">
                              {t.name_ar || t.sector} • دخول في {t.entry_date}
                            </span>
                          </div>
                        </div>

                        <div className="text-left">
                          <span
                            className={`inline-block px-2.5 py-1 border-2 border-black font-mono font-black text-sm ${
                              safeNum(t.return_pct) >= 0 ? "bg-emerald-400 text-black" : "bg-rose-400 text-black"
                            }`}
                          >
                            {formatShortSwingReturn(t.return_pct)}
                          </span>
                        </div>
                      </div>

                      <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-xs font-bold pt-2 border-t border-zinc-200 dark:border-zinc-800">
                        <div>
                          <span className="text-zinc-500 text-[10px] block">سعر الدخول</span>
                          <span className="font-mono text-black dark:text-white">
                            {t.is_locked ? "🔒 مشفر" : `${t.entry_price != null ? safeNum(t.entry_price).toFixed(2) : "—"} ${currencyLabel}`}
                          </span>
                        </div>
                        <div>
                          <span className="text-zinc-500 text-[10px] block">السعر الحالي</span>
                          <span className="font-mono text-black dark:text-white">
                            {t.is_locked ? "🔒 مشفر" : `${t.current_price != null ? safeNum(t.current_price).toFixed(2) : "—"} ${currencyLabel}`}
                          </span>
                        </div>
                        <div>
                          <span className="text-zinc-500 text-[10px] block">وقف الخسارة</span>
                          <span className="font-mono text-rose-600 dark:text-rose-400">
                            {t.is_locked ? "🔒 مشفر" : `${t.stop_loss != null ? safeNum(t.stop_loss).toFixed(2) : "—"} ${currencyLabel}`}
                          </span>
                        </div>
                        <div>
                          <span className="text-zinc-500 text-[10px] block">الوقف المتحرك</span>
                          <span className="font-mono text-indigo-600 dark:text-indigo-400">
                            {t.is_locked ? "🔒 مشفر" : `${t.trailing_stop != null ? safeNum(t.trailing_stop).toFixed(2) : `تتبع ${trailLabel}`}`}
                          </span>
                        </div>
                      </div>
                      <button onClick={() => { setSelectedDayTrades(null); setSelectedActiveTrade(t); }} className="px-3 py-1 border-2 border-black dark:border-white bg-[#FFE600] text-black font-black text-xs">{isAr ? "التفاصيل والشارت" : "Details & chart"}</button>
                    </div>
                  ))}

                  {/* Closed Trades */}
                  {(dayModalFilter === "created" ? (selectedDayTrades.createdTrades || []).filter((x) => x.exit_date) : selectedDayTrades.trades).map((t, i) => {
                    const isWin = t.return_pct != null && t.return_pct > 0;
                    return (
                      <div
                        key={`${t.symbol}-${i}`}
                        className="border-2 border-black dark:border-zinc-700 bg-zinc-50 dark:bg-zinc-900 p-4 space-y-2 shadow-[2px_2px_0px_#000]"
                      >
                        <div className="flex items-center justify-between">
                          <div className="flex items-center gap-2.5">
                            {t.is_locked ? (
                              <div className="w-8 h-8 border-2 border-black bg-amber-400 flex items-center justify-center font-black">
                                <Lock className="w-4 h-4 text-black" />
                              </div>
                            ) : (
                              <StockLogo symbol={t.symbol} size="sm" />
                            )}

                            <div>
                              <span className="font-black text-sm text-black dark:text-white font-mono">
                                {t.symbol}
                              </span>
                              <span className="text-[11px] font-bold text-zinc-500 block">
                                {t.name_ar || t.sector}
                              </span>
                            </div>
                          </div>

                          <div className="text-left">
                            <span
                              className={`inline-block px-2.5 py-1 border-2 border-black font-mono font-black text-sm ${
                                isWin ? "bg-emerald-400 text-black" : "bg-rose-400 text-black"
                              }`}
                            >
                              {formatShortSwingReturn(t.return_pct)}
                            </span>
                          </div>
                        </div>

                        <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-xs font-bold pt-2 border-t border-zinc-200 dark:border-zinc-800">
                          <div>
                            <span className="text-zinc-500 text-[10px] block">تاريخ وسعر الدخول</span>
                            <span className="font-mono text-black dark:text-white">
                              {t.is_locked ? "🔒 مشفر" : `${t.entry_date || t.signal_date ? `${t.entry_date || t.signal_date} • ` : ""}${t.entry_price != null ? safeNum(t.entry_price).toFixed(2) : "—"} ${currencyLabel}`}
                            </span>
                          </div>
                          <div>
                            <span className="text-zinc-500 text-[10px] block">تاريخ وسعر الخروج</span>
                            <span className="font-mono text-black dark:text-white">
                              {t.is_locked ? "🔒 مشفر" : `${t.exit_date ? `${t.exit_date} • ` : ""}${t.exit_price != null ? safeNum(t.exit_price).toFixed(2) : "—"} ${currencyLabel}`}
                            </span>
                          </div>
                          <div>
                            <span className="text-zinc-500 text-[10px] block">مدة الصفقة</span>
                            <span className="font-mono text-black dark:text-white">{t.sessions} جلسات</span>
                          </div>
                          <div>
                            <span className="text-zinc-500 text-[10px] block">سبب الخروج</span>
                            <span className="text-black dark:text-white text-[11px]">
                              {formatShortSwingExitReason(t)}
                            </span>
                          </div>
                        </div>
                        <button onClick={() => { setSelectedDayTrades(null); setSelectedActiveTrade(t); }} className="px-3 py-1 border-2 border-black dark:border-white bg-[#FFE600] text-black font-black text-xs">{isAr ? "التفاصيل والشارت" : "Details & chart"}</button>
                      </div>
                    );
                  })}
                </>
              )}
            </div>

            <div className="flex justify-end pt-2">
              <button
                onClick={() => setSelectedDayTrades(null)}
                className="px-5 py-2 border-2 border-black bg-black text-white font-black text-xs uppercase"
              >
                إغلاق
              </button>
            </div>
          </div>
        </div>,
        document.body
      )}

      {/* Shared open/closed short-trade details */}
      {selectedActiveTrade && createPortal(
        <div
          onClick={() => setSelectedActiveTrade(null)}
          className={`fixed inset-0 z-[2147483647] grid place-items-center bg-black/70 ${detailStyles.overlay}`}
          dir={isAr ? "rtl" : "ltr"}
        >
          <div
            onClick={(e) => e.stopPropagation()}
            role="dialog"
            aria-modal="true"
            aria-label={isAr ? "تفاصيل الصفقة القصيرة" : "Short trade details"}
            className={`relative w-full max-w-5xl overflow-hidden rounded-2xl border border-zinc-300 bg-white text-zinc-900 shadow-2xl dark:border-zinc-700 dark:bg-zinc-950 dark:text-white flex flex-col ${detailStyles.panel}`}
          >
            {/* Header */}
            <div className="shrink-0 border-b border-zinc-200 bg-zinc-50 p-3 text-zinc-900 dark:border-zinc-800 dark:bg-zinc-900 dark:text-white flex items-start justify-between gap-2.5 sm:p-5">
              <div className="flex items-center gap-3 min-w-0">
                {selectedActiveTrade.is_locked ? (
                  <div className="w-10 h-10 border-2 border-black bg-black text-[#FFE600] flex items-center justify-center shrink-0">
                    <Lock className="w-5 h-5" />
                  </div>
                ) : (
                  <StockLogo symbol={selectedActiveTrade.symbol} size="md" />
                )}
                <div className="min-w-0">
                  <p className="text-[11px] font-bold text-zinc-600 dark:text-zinc-400">{isAr ? "تفاصيل الصفقة القصيرة" : "Short trade details"}</p>
                  <div className="flex flex-wrap items-center gap-1.5">
                    <h3 className="break-words text-lg font-black font-mono">
                      {selectedActiveTrade.is_locked ? "••••••" : selectedActiveTrade.symbol}
                    </h3>
                    {!selectedActiveTrade.is_locked && isShariaCompliant(selectedActiveTrade.symbol) && (
                      <span className="px-1.5 py-0.5 border border-black bg-emerald-400 text-black text-[9px] font-black uppercase">
                        حلال
                      </span>
                    )}
                    {!selectedActiveTrade.is_locked && selectedActiveTrade.is_breakeven_protected && (
                      <span className="px-1.5 py-0.5 border border-black bg-emerald-300 text-black text-[9px] font-black">
                        مؤمنة بربح التعادل
                      </span>
                    )}
                  </div>
                  <p className="break-words text-sm leading-snug text-zinc-600 dark:text-zinc-300">
                    {selectedActiveTrade.is_locked
                      ? (isAr ? "متاح للمشتركين" : "Available to subscribers")
                      : (isAr ? selectedActiveTrade.name_ar || selectedActiveTrade.sector : selectedActiveTrade.name_en || selectedActiveTrade.sector || selectedActiveTrade.name_ar)}
                  </p>
                  {!selectedActiveTrade.is_locked && (
                    <p className="mt-1 text-xs font-bold text-zinc-700 dark:text-zinc-200">
                      {selectedActiveTrade.is_pending_entry
                        ? (isAr ? "دخول مشروط · انتظار الافتتاح" : "Conditional entry · Awaiting open")
                        : selectedActiveTrade.exit_date ? (isAr ? "إشارة مغلقة" : "Closed signal") : (isAr ? "قيد المتابعة" : "Tracking")}
                    </p>
                  )}
                </div>
              </div>

              <button
                onClick={() => setSelectedActiveTrade(null)}
                type="button"
                aria-label={isAr ? "إغلاق" : "Close"}
                className={`${detailStyles.action} grid place-items-center rounded-lg border border-zinc-300 bg-white text-zinc-900 hover:bg-zinc-100 dark:border-zinc-700 dark:bg-zinc-800 dark:text-white dark:hover:bg-zinc-700`}
              >
                <X className="w-5 h-5" aria-hidden="true" />
              </button>
            </div>

            {/* Modal Body */}
            {selectedActiveTrade.is_locked ? (
              <div className={`p-5 text-center space-y-4 sm:p-8 ${detailStyles.scroller}`}>
                <div className="w-16 h-16 border-4 border-black bg-amber-400 mx-auto flex items-center justify-center shadow-[4px_4px_0px_#000]">
                  <Lock className="w-8 h-8 text-black" />
                </div>
                <div className="space-y-1">
                  <h4 className="text-xl font-black">هذه الصفقة متاحة حصرياً لمشتركي PRO</h4>
                  <p className="text-xs font-bold text-zinc-600 dark:text-zinc-400 max-w-md mx-auto">
                    الصفقات القصيرة المفتوحة والصفقات الأحدث من 15 يوماً تتطلب اشتراكاً نشطاً للحصول على إشارات الدخول والوقف المتحرك المحدث فور صدورها.
                  </p>
                </div>
                <Link
                  href="/pricing"
                  className={`${detailStyles.action} inline-flex items-center justify-center gap-2 rounded-lg border border-black bg-black px-4 py-2 text-sm font-black text-[#FFE600]`}
                  prefetch={false}
                >
                  <Crown className="w-4 h-4 text-[#FFE600]" />
                  <span>ترقية الحساب إلى PRO الآن</span>
                </Link>
              </div>
            ) : (
              <div className={`space-y-4 p-3 sm:p-6 ${detailStyles.scroller}`}>
                <RecommendationDetailLevels
                  isAr={isAr}
                  dark={theme === "dark"}
                  currencyLabel={currencyLabel}
                  levels={[
                    { kind: "entry", label: isAr ? "سعر الدخول" : "Entry", value: selectedActiveTrade.is_pending_entry ? null : positiveStoredDetailPrice(selectedActiveTrade.entry_price)?.toFixed(2) ?? null },
                    { kind: "target", label: isAr ? "الهدف المسجل" : "Recorded target", value: positiveStoredDetailPrice(selectedActiveTrade.take_profit)?.toFixed(2) ?? null },
                    { kind: "stop", label: selectedActiveTrade.is_pending_entry ? (isAr ? "الوقف المبدئي" : "Initial stop") : (isAr ? "الوقف المسجل" : "Recorded stop"), value: (positiveStoredDetailPrice(selectedActiveTrade.trailing_stop) ?? positiveStoredDetailPrice(selectedActiveTrade.stop_loss))?.toFixed(2) ?? null },
                  ]}
                />
                <div className="grid grid-cols-2 gap-2">
                  <div className="min-w-0 rounded-lg border border-zinc-200 bg-zinc-50 p-2.5 dark:border-zinc-800 dark:bg-zinc-900">
                    <div className="text-xs font-bold text-zinc-600 dark:text-zinc-300">
                      {selectedActiveTrade.exit_date
                        ? (isAr ? "الخروج المسجل" : "Recorded exit")
                        : selectedActiveTrade.is_pending_entry ? (isAr ? "الإغلاق المرجعي" : "Reference close") : (isAr ? "آخر سعر مسجل" : "Last recorded price")}
                    </div>
                    {(() => {
                      const value = selectedActiveTrade.exit_date
                        ? positiveStoredDetailPrice(selectedActiveTrade.exit_price)
                        : selectedActiveTrade.is_pending_entry ? positiveStoredDetailPrice(selectedActiveTrade.reference_close) ?? positiveStoredDetailPrice(selectedActiveTrade.current_price) : positiveStoredDetailPrice(selectedActiveTrade.current_price);
                      return <p className="break-words text-base font-black"><bdi>{value?.toFixed(2) ?? "—"}</bdi>{value !== null && <span className="ms-1 text-xs">{currencyLabel}</span>}</p>;
                    })()}
                  </div>
                  <div className="min-w-0 rounded-lg border border-zinc-200 bg-zinc-50 p-2.5 dark:border-zinc-800 dark:bg-zinc-900">
                    <div className="text-xs font-bold text-zinc-600 dark:text-zinc-300">
                      {selectedActiveTrade.is_pending_entry
                        ? (isAr ? "حالة الإشارة" : "Signal status")
                        : (isAr ? "العائد المسجل" : "Recorded return")}
                    </div>
                    <p className="break-words text-sm font-black">
                      {selectedActiveTrade.is_pending_entry
                        ? (isAr ? "لم يُسجل الدخول بعد" : "Entry not recorded yet")
                        : <bdi>{formatShortSwingReturn(selectedActiveTrade.return_pct, 2)}</bdi>}
                    </p>
                  </div>
                </div>
                {/* Signal Breakdown Section */}
                {!selectedActiveTrade.exit_date && <div className="space-y-3">
                  {/* Card 1: Entry Signal Rationale */}
                  <div className="border-2 border-black bg-emerald-50 dark:bg-emerald-950/20 p-4 space-y-2">
                    <div className="flex items-center gap-2">
                      <TrendingUp className="w-4 h-4 text-emerald-600 dark:text-emerald-400" />
                      <h4 className="text-xs font-black uppercase text-emerald-900 dark:text-emerald-200">
                        {selectedActiveTrade.is_pending_entry ? (isAr ? "إشارة دخول مشروطة" : "Conditional entry setup") : (isAr ? "إشارة وتوقيت الدخول" : "Entry signal & timing")}
                      </h4>
                    </div>
                    <p className="text-xs font-bold text-zinc-800 dark:text-zinc-200 leading-relaxed">
                      {selectedActiveTrade.is_pending_entry ? (
                        <span>
                          {isAr ? "سعر الإغلاق المرجعي:" : "Reference close:"}{" "}
                          <strong><bdi>{(positiveStoredDetailPrice(selectedActiveTrade.reference_close) ?? positiveStoredDetailPrice(selectedActiveTrade.current_price))?.toFixed(2) ?? "—"}</bdi> {currencyLabel}</strong>.{" "}
                          {isAr ? "الدخول مشروط ببيانات الجلسة وقاعدة الفجوة (حتى +2%)، وليس أمرًا منفذًا." : "Entry depends on session data and the gap rule (up to +2%); it is not an execution."}
                        </span>
                      ) : (
                        <span>
                          {isAr ? "مرجع دخول الإشارة:" : "Signal entry reference:"}{" "}
                          <strong><bdi>{positiveStoredDetailPrice(selectedActiveTrade.entry_price)?.toFixed(2) ?? "—"}</bdi> {currencyLabel}</strong>{" "}
                          <bdi>{selectedActiveTrade.entry_date}</bdi>.{" "}
                          {isAr ? "هذا السجل لا يثبت أن العميل نُفّذ له شراء بهذا السعر." : "This does not prove a customer fill at this price."}
                        </span>
                      )}
                    </p>
                  </div>

                  {/* Card 2: Trailing Stop & Exit Rule */}
                  <div className="border-2 border-black bg-amber-50 dark:bg-amber-950/20 p-4 space-y-2">
                    <div className="flex items-center gap-2">
                      <ShieldCheck className="w-4 h-4 text-amber-600 dark:text-amber-400" />
                      <h4 className="text-xs font-black uppercase text-amber-900 dark:text-amber-200">
                        {isAr ? "قاعدة الخروج والوقف المتحرك (" + trailLabel + ")" : "Exit and trailing stop (" + trailLabel + ")"}
                      </h4>
                    </div>
                    <p className="text-xs font-bold text-zinc-800 dark:text-zinc-200 leading-relaxed">
                      {selectedActiveTrade.is_pending_entry ? (
                        <span>
                          الوقف الأولي المحدد −4% من المرجع؛ الوقف المسجل حاليًا <strong>{selectedActiveTrade.trailing_stop != null ? safeNum(selectedActiveTrade.trailing_stop).toFixed(2) : "—"} {currencyLabel}</strong>. بعد إغلاق فوق سعر الدخول، بلوغ +5% يجهّز قفل +0.8% للجلسة التالية؛ +9% يجهّز +4%. {market === "tasi" ? "يتبع الوقف EMA20 دون هدف +13% ثابت." : market === "egx" ? "يتبع الوقف EMA10 مع هدف +13%." : "الوقف والهدف حسب ملف السوق."}
                        </span>
                      ) : (
                        <span>
                          {market === "tasi" ? <>تأمين متدرج مع تتبع EMA20 دون هدف +13% ثابت. الوقف الحالي <strong>{selectedActiveTrade.trailing_stop != null ? safeNum(selectedActiveTrade.trailing_stop).toFixed(2) : "—"} {currencyLabel}</strong>؛ لا يضمن سعر خروج فعليًا.</> : market === "egx" ? <>تأمين متدرج مع هدف +13% وتتبع EMA10. الوقف الحالي <strong>{selectedActiveTrade.trailing_stop != null ? safeNum(selectedActiveTrade.trailing_stop).toFixed(2) : "—"} {currencyLabel}</strong>؛ لا يضمن سعر خروج فعليًا.</> : <>الوقف والهدف حسب ملف السوق؛ الوقف الحالي <strong>{selectedActiveTrade.trailing_stop != null ? safeNum(selectedActiveTrade.trailing_stop).toFixed(2) : "—"} {currencyLabel}</strong> ولا يضمن سعر خروج فعليًا.</>}
                        </span>
                      )}
                    </p>
                  </div>

                  {/* Card 3: Breakeven Protection */}
                  <div className="border-2 border-black bg-sky-50 dark:bg-sky-950/20 p-4 space-y-2">
                    <div className="flex items-center gap-2">
                      <Zap className="w-4 h-4 text-sky-600 dark:text-sky-400" />
                      <h4 className="text-xs font-black uppercase text-sky-900 dark:text-sky-200">
                        بروتوكول حماية الأرباح المتدرج (Two-Tier Lock)
                      </h4>
                    </div>
                    <p className="text-xs font-bold text-zinc-800 dark:text-zinc-200 leading-relaxed">
                      {selectedActiveTrade.is_pending_entry ? (
                        <span>
                          ⏳ عند بلوغ +5.0% مع إغلاق إيجابي يُرفع الوقف إلى +0.8% من الجلسة التالية، وعند +9.0% يُجهّز +4.0%. {market === "tasi" ? "يتتبع TASI EMA20 بلا هدف +13% ثابت." : market === "egx" ? "EGX لديه هدف +13% ويتتبع EMA10." : "الوقف والهدف حسب ملف السوق."}
                        </span>
                      ) : selectedActiveTrade.is_breakeven_protected ? (
                        <span className="text-emerald-700 dark:text-emerald-300">
                          🛡️ <strong>تم تأمين الصفقة:</strong> تم رفع الوقف لحماية الأرباح فوق نقطة الدخول ويواصل التتبع مع {trailLabel}. {market === "tasi" ? "بلا هدف +13% ثابت." : market === "egx" ? "مع هدف +13% لـEGX." : "الهدف حسب ملف السوق."}
                        </span>
                      ) : (
                        <span>
                          ⏳ الصفقة في مرحلة الصعود الأولى. سيتم تأمين الوقف عند +0.8% فور ملامسة +5.0% بإغلاق إيجابي، ثم +4.0% عند +9.0%. لا يضمن ذلك خروجًا بهذا السعر.
                        </span>
                      )}
                    </p>
                  </div>
                </div>}
                <ShortSwingTradeChart key={`${selectedActiveTrade.symbol}-${selectedActiveTrade.entry_date}-${selectedActiveTrade.exit_date || "open"}`} trade={selectedActiveTrade} isAr={isAr} theme={theme === "dark" ? "dark" : "light"} computedAt={data?.computed_at} />

                {/* Footer Buttons */}
                <div className="flex flex-col sm:flex-row items-stretch sm:items-center justify-between gap-3 pt-3 border-t-2 border-black dark:border-white">
                  <Link
                    href={`/chart?symbol=${encodeURIComponent(selectedActiveTrade.symbol)}`}
                    className={`${detailStyles.action} rounded-lg border border-black bg-black px-4 py-2 text-center text-xs font-black text-[#FFE600] flex items-center justify-center gap-2`}
                    prefetch={false}
                  >
                    <BarChart2 className="w-4 h-4" />
                    <span>{isAr ? "عرض الرسم البياني" : "View chart"}</span>
                  </Link>

                  <button
                    onClick={() => setSelectedActiveTrade(null)}
                    className={`${detailStyles.action} rounded-lg border border-zinc-300 bg-white px-4 py-2 text-center text-xs font-black text-zinc-900 hover:bg-zinc-100 dark:border-zinc-700 dark:bg-zinc-800 dark:text-white`}
                  >
                    {isAr ? "إغلاق النافذة" : "Close details"}
                  </button>
                </div>
              </div>
            )}
          </div>
        </div>,
        document.body
      )}
    </div>
  );
}
