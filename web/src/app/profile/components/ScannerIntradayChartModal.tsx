"use client";

import React, { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import RecommendationDetailLevels, { positiveStoredDetailPrice } from "@/components/RecommendationDetailLevels";
import detailStyles from "@/components/RecommendationDetail.module.css";
import {
  X,
  Calendar as CalendarIcon,
  Loader2,
  Info
} from "lucide-react";
import { SCANNER_PROFILES, type ScannerType } from "@/lib/scannerTradePlan";
import { createChart, ColorType, IChartApi, ISeriesApi, CrosshairMode } from "lightweight-charts";

interface ScannerIntradayChartModalProps {
  isOpen: boolean;
  onClose: () => void;
  symbol: string;
  date: string;
  toDate?: string;
  signalTime?: string;
  signalPrice?: number;
  targetPrice?: number;
  stopPrice?: number;
  stockName?: string;
  outcomeLabel?: string | null;
  currencyLabel?: string;
  exitTime?: string;
  exitPrice?: number;
  status?: string;
  scannerType?: string;
  isAr?: boolean;
  onGainLoaded?: (data: { symbol: string; max_gain_pct: number; peak_price: number; peak_time: string }) => void;
}

interface IntradaySessionPayload {
  symbol: string;
  date: string;
  to_date?: string;
  is_multiday?: boolean;
  session_open: number;
  session_close: number;
  session_high: number;
  peak_time: string;
  peak_datetime?: string;
  session_low: number;
  session_gain_pct: number;
  session_max_gain_pct: number;
  signal: {
    time: string;
    datetime?: string;
    price: number;
    max_gain_pct: number;
  };
  candles: Array<{
    time: string;
    datetime: string;
    open: number;
    high: number;
    low: number;
    close: number;
    volume: number;
  }>;
  bars_count: number;
}

const CLIENT_SESSION_CACHE = new Map<string, IntradaySessionPayload>();

export async function prefetchIntradaySession(
  symbol: string,
  date: string,
  signalTime?: string,
  signalPrice?: number,
  toDate?: string
): Promise<IntradaySessionPayload | null> {
  const cacheKey = `${symbol}_${date}_${toDate || date}_${signalTime || "10:15"}`;
  if (CLIENT_SESSION_CACHE.has(cacheKey)) {
    return CLIENT_SESSION_CACHE.get(cacheKey)!;
  }
  try {
    const params = new URLSearchParams({ symbol, date });
    if (toDate && toDate !== date) params.set("to_date", toDate);
    if (signalTime) params.set("signal_time", signalTime);
    if (signalPrice) params.set("signal_price", String(signalPrice));
    const res = await fetch(`/api/scanner/intraday-session?${params.toString()}`);
    if (res.ok) {
      const json = await res.json();
      CLIENT_SESSION_CACHE.set(cacheKey, json);
      try {
        sessionStorage.setItem(`egx_intraday_${cacheKey}`, JSON.stringify(json));
      } catch {}
      return json;
    }
  } catch {}
  return null;
}

export default function ScannerIntradayChartModal({
  isOpen,
  onClose,
  symbol,
  date,
  toDate,
  signalTime = "10:15",
  signalPrice,
  targetPrice,
  stopPrice,
  stockName,
  outcomeLabel,
  currencyLabel,
  exitTime,
  exitPrice,
  status,
  scannerType = "volume_surge",
  isAr = true,
  onGainLoaded,
}: ScannerIntradayChartModalProps) {
  const unit = currencyLabel ?? (isAr ? "ج.م" : "EGP");
  const [data, setData] = useState<IntradaySessionPayload | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const chartContainerRef = useRef<HTMLDivElement>(null);
  const chartInstanceRef = useRef<IChartApi | null>(null);
  const seriesRef = useRef<ISeriesApi<"Candlestick"> | null>(null);

  // Esc key listener
  useEffect(() => {
    const handleEsc = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    if (!isOpen) return;
    const previousOverflow = document.body.style.overflow;
    window.addEventListener("keydown", handleEsc);
    document.body.style.overflow = "hidden";
    return () => {
      window.removeEventListener("keydown", handleEsc);
      document.body.style.overflow = previousOverflow;
    };
  }, [isOpen, onClose]);

  // Fetch session data with intelligent caching (instant 0ms chart presentation)
  useEffect(() => {
    if (!isOpen || !symbol) return;

    let isCancelled = false;
    const cacheKey = `${symbol}_${date}_${toDate || date}_${signalTime || "10:15"}`;

    // 1. Instant cache check (in-memory or sessionStorage)
    let cached = CLIENT_SESSION_CACHE.get(cacheKey);
    if (!cached && typeof window !== "undefined") {
      try {
        const stored = sessionStorage.getItem(`egx_intraday_${cacheKey}`);
        if (stored) {
          cached = JSON.parse(stored);
          if (cached) CLIENT_SESSION_CACHE.set(cacheKey, cached);
        }
      } catch {}
    }

    if (cached) {
      setData(cached);
      setLoading(false);
      setError(null);
      if (cached?.signal && typeof cached.signal.max_gain_pct === "number") {
        onGainLoaded?.({
          symbol: cached.symbol || symbol,
          max_gain_pct: cached.signal.max_gain_pct,
          peak_price: cached.session_high,
          peak_time: cached.peak_time,
        });
      }
    } else {
      setData(null);
      setLoading(true);
      setError(null);
    }

    const fetchData = async () => {
      try {
        const params = new URLSearchParams({
          symbol,
          date,
        });
        if (toDate && toDate !== date) params.set("to_date", toDate);
        if (signalTime) params.set("signal_time", signalTime);
        if (signalPrice) params.set("signal_price", String(signalPrice));

        const res = await fetch(`/api/scanner/intraday-session?${params.toString()}`);
        if (!res.ok) throw new Error("Failed to fetch session bars");

        const json: IntradaySessionPayload = await res.json();
        CLIENT_SESSION_CACHE.set(cacheKey, json);
        try {
          sessionStorage.setItem(`egx_intraday_${cacheKey}`, JSON.stringify(json));
        } catch {}

        if (!isCancelled) {
          setData(json);
          setLoading(false);
          if (json?.signal && typeof json.signal.max_gain_pct === "number") {
            onGainLoaded?.({
              symbol: json.symbol || symbol,
              max_gain_pct: json.signal.max_gain_pct,
              peak_price: json.session_high,
              peak_time: json.peak_time,
            });
          }
        }
      } catch (err: any) {
        if (!isCancelled) {
          console.error("Intraday fetch error:", err);
          if (!cached) {
            setError(isAr ? "تعذر تحميل شارت الجلسة، حاول مجدداً" : "Failed to load session chart");
          }
        }
      } finally {
        if (!isCancelled) setLoading(false);
      }
    };

    fetchData();

    return () => {
      isCancelled = true;
    };
  }, [isOpen, symbol, date, toDate, signalTime, signalPrice, isAr]);

  // Initialize and populate lightweight-chart
  useEffect(() => {
    if (!chartContainerRef.current || !data || data.candles.length === 0) return;

    // Clean up previous instance
    if (chartInstanceRef.current) {
      chartInstanceRef.current.remove();
      chartInstanceRef.current = null;
    }

    const container = chartContainerRef.current;
    const width = container.clientWidth || 800;
    const height = 360;
    const isMultiDay = Boolean(data.is_multiday || (data.to_date && data.to_date !== data.date));

    const chart = createChart(container, {
      width,
      height,
      layout: {
        background: { type: ColorType.Solid, color: "#09090b" },
        textColor: "#e4e4e7",
        fontSize: 11,
        fontFamily: "monospace",
      },
      grid: {
        vertLines: { color: "#27272a" },
        horzLines: { color: "#27272a" },
      },
      crosshair: {
        mode: CrosshairMode.Normal,
      },
      timeScale: {
        borderColor: "#3f3f46",
        timeVisible: true,
        secondsVisible: false,
        fixLeftEdge: true,
        fixRightEdge: true,
        tickMarkFormatter: (time: number) => {
          const d = new Date(time * 1000);
          const hours = String(d.getHours()).padStart(2, "0");
          const mins = String(d.getMinutes()).padStart(2, "0");
          if (isMultiDay) {
            const m = d.getMonth() + 1;
            const day = d.getDate();
            return `${m}/${day} ${hours}:${mins}`;
          }
          return `${hours}:${mins}`;
        },
      },
      localization: {
        timeFormatter: (time: number) => {
          const d = new Date(time * 1000);
          const hours = String(d.getHours()).padStart(2, "0");
          const mins = String(d.getMinutes()).padStart(2, "0");
          if (isMultiDay) {
            const m = d.getMonth() + 1;
            const day = d.getDate();
            return `${m}/${day} ${hours}:${mins}`;
          }
          return `${hours}:${mins}`;
        },
      },
      rightPriceScale: {
        borderColor: "#3f3f46",
        scaleMargins: {
          top: 0.15,
          bottom: 0.15,
        },
      },
    });

    const series = chart.addCandlestickSeries({
      upColor: "#10b981",
      downColor: "#ef4444",
      borderVisible: false,
      wickUpColor: "#10b981",
      wickDownColor: "#ef4444",
    });

    chartInstanceRef.current = chart;
    seriesRef.current = series;

    // Convert candles to timestamp seconds
    const formattedData = data.candles.map((c, index) => {
      const dtStr = c.datetime ? c.datetime.replace(" ", "T") + ":00" : `${data.date}T${c.time}:00`;
      const parsedTs = Math.floor(new Date(dtStr).getTime() / 1000);
      let high = c.high;
      let low = c.low;
      if (high <= low) {
        const tick = Math.max(0.01, Number((c.close * 0.0008).toFixed(2)));
        high = Number((c.close + tick).toFixed(2));
        low = Number((c.close - tick).toFixed(2));
      }
      return {
        time: (parsedTs || index) as any,
        open: c.open,
        high,
        low,
        close: c.close,
        origTime: c.time,
        origDatetime: c.datetime || `${data.date} ${c.time}`,
      };
    });

    series.setData(formattedData);

    // Build markers for Signal Time, Peak High, and Exit
    const markers: any[] = [];

    // 1. Signal Marker
    const targetSigDt = data.signal.datetime || `${data.date} ${data.signal.time || signalTime || "10:15"}`;
    let sigIndex = formattedData.findIndex((c) => c.origDatetime >= targetSigDt);
    if (sigIndex === -1) {
      sigIndex = formattedData.findIndex((c) => c.origTime >= (data.signal.time || signalTime || "10:15"));
    }
    const signalCandle = sigIndex !== -1 ? formattedData[sigIndex] : formattedData[0];

    if (signalCandle) {
      markers.push({
        time: signalCandle.time,
        position: "belowBar",
        color: "#FFE600",
        shape: "arrowUp",
        text: isAr
          ? `📍 إشارة دخول (${signalCandle.origTime}) • ${data.signal.price || signalCandle.close} ${unit}`
          : `📍 Signal Entry (${signalCandle.origTime}) • ${data.signal.price || signalCandle.close} ${unit}`,
      });
    }

    // 2. Peak High Marker (strictly after signal)
    const postCandles = formattedData.slice(sigIndex);
    const peakCandle = postCandles.length > 0
      ? postCandles.reduce((max, c) => (c.high > max.high ? c : max), signalCandle)
      : signalCandle;

    if (peakCandle) {
      const isPositiveGain = (data.signal.max_gain_pct || 0) > 0;
      markers.push({
        time: peakCandle.time,
        position: "aboveBar",
        color: isPositiveGain ? "#10b981" : "#a1a1aa",
        shape: "arrowDown",
        text: isAr
          ? (isPositiveGain
              ? `🎯 أعلى قمة بعد الإشارة (${peakCandle.origTime}) • ${data.session_high} ${unit} (+${data.signal.max_gain_pct}%)`
              : `🔻 أعلى مستوى بعد الإشارة (${peakCandle.origTime}) • ${data.session_high} ${unit} (0.0%)`)
          : (isPositiveGain
              ? `🎯 Peak After Signal (${peakCandle.origTime}) • ${data.session_high} ${unit} (+${data.signal.max_gain_pct}%)`
              : `🔻 Highest After Signal (${peakCandle.origTime}) • ${data.session_high} ${unit} (0.0%)`),
      });
    }

    // 3. Exit Marker (if closed or stopped out)
    const recordedExit = positiveStoredDetailPrice(exitPrice);
    if (!outcomeLabel && recordedExit !== null) {
      let exitIdx = -1;
      if (toDate && exitTime) {
        exitIdx = formattedData.findIndex((c) => c.origDatetime >= `${toDate} ${exitTime}`);
      }
      if (exitIdx === -1 && toDate) {
        for (let i = formattedData.length - 1; i >= 0; i--) {
          if (formattedData[i].origDatetime.startsWith(toDate)) {
            exitIdx = i;
            break;
          }
        }
      }
      const exitCandle = exitIdx !== -1 ? formattedData[exitIdx] : formattedData[formattedData.length - 1];
      const isWin = status === "target_hit" || (signalPrice && recordedExit > signalPrice);
      markers.push({
        time: exitCandle.time,
        position: isWin ? "aboveBar" : "belowBar",
        color: isWin ? "#10b981" : "#ef4444",
        shape: isWin ? "arrowDown" : "arrowUp",
        text: isAr
          ? (isWin ? `🏁 خروج / جني أرباح • ${recordedExit} ${unit}` : `🛑 كسر الوقف / خروج • ${recordedExit} ${unit}`)
          : (isWin ? `🏁 Exit / Target • ${recordedExit} ${unit}` : `🛑 Stop Loss Hit • ${recordedExit} ${unit}`),
      });
    }

    // Sort markers by time
    markers.sort((a, b) => (Number(a.time) || 0) - (Number(b.time) || 0));
    series.setMarkers(markers);
    chart.timeScale().fitContent();

    // Resize handler
    const handleResize = () => {
      if (chartContainerRef.current && chartInstanceRef.current) {
        chartInstanceRef.current.applyOptions({
          width: chartContainerRef.current.clientWidth,
        });
      }
    };
    window.addEventListener("resize", handleResize);

    return () => {
      window.removeEventListener("resize", handleResize);
      if (chartInstanceRef.current) {
        chartInstanceRef.current.remove();
        chartInstanceRef.current = null;
      }
    };
  }, [data, isAr, signalTime, toDate, status, exitPrice, exitTime, signalPrice, outcomeLabel, unit]);

  if (!isOpen) return null;

  const profile = SCANNER_PROFILES[scannerType as ScannerType];
  const profileTitle = profile ? (isAr ? profile.titleAr : profile.titleEn) : (isAr ? "رصد فني" : "Technical scan");
  const isStoppedOut = status === "stopped_out";
  const isTargetHit = status === "target_hit";
  const isClosed = isStoppedOut || isTargetHit || status === "expired" || status === "breakeven";
  const statusLabel = outcomeLabel || (isStoppedOut
    ? (isAr ? "وقف الخسارة" : "Stop hit")
    : isTargetHit ? (isAr ? "تحقق الهدف" : "Target hit")
    : isClosed ? (isAr ? "إشارة مغلقة" : "Closed signal")
    : status === "active" ? (isAr ? "قيد المتابعة" : "Tracking") : null);
  const storedSignal = positiveStoredDetailPrice(signalPrice);
  const storedExit = outcomeLabel ? null : positiveStoredDetailPrice(exitPrice);
  const priceChange = storedSignal !== null && storedExit !== null
    ? (storedExit / storedSignal - 1) * 100 : null;
  const formatPrice = (value: unknown) => {
    const price = positiveStoredDetailPrice(value);
    return price === null ? null : price.toFixed(price < 2 ? 3 : 2);
  };

  return createPortal(
    <div className={`fixed inset-0 z-[11000] grid place-items-center bg-black/80 ${detailStyles.overlay}`} dir={isAr ? "rtl" : "ltr"} onClick={onClose}>
      <div role="dialog" aria-modal="true" aria-label={isAr ? `تفاصيل الإشارة اللحظية: ${symbol}` : `Intraday signal details: ${symbol}`} className={`relative flex w-full max-w-4xl flex-col overflow-hidden rounded-2xl border border-zinc-700 bg-zinc-950 text-white shadow-2xl ${detailStyles.panel}`} onClick={event => event.stopPropagation()}>
        <header className="flex shrink-0 items-start justify-between gap-2.5 border-b border-zinc-800 bg-zinc-900 px-3 py-2.5 sm:px-5 sm:py-4">
          <div className="min-w-0 flex-1">
            <p className="text-[11px] font-bold text-zinc-400">{isAr ? "تفاصيل الإشارة اللحظية" : "Intraday signal details"}</p>
            <div className="flex flex-wrap items-center gap-1.5">
              <h3 className="min-w-0 break-words text-lg font-black leading-tight text-white sm:text-2xl"><bdi>{symbol}</bdi></h3>
              {statusLabel && <span className="rounded-md border border-amber-800 bg-amber-950 px-2 py-0.5 text-xs font-bold text-amber-200">{statusLabel}</span>}
            </div>
            {stockName && <p className="break-words text-sm leading-snug text-zinc-200">{stockName}</p>}
            <p className="mt-1 flex flex-wrap items-center gap-x-1.5 gap-y-0.5 text-xs text-zinc-300">
              <CalendarIcon className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              <bdi>{data?.is_multiday && data.to_date ? `${data.date} – ${data.to_date}` : date}</bdi>
              <span aria-hidden="true">·</span>
              <span>{isAr ? "شموع 15 دقيقة" : "15-minute candles"}</span>
            </p>
          </div>
          <button type="button" onClick={onClose} aria-label={isAr ? "إغلاق" : "Close"} className={`${detailStyles.action} grid place-items-center rounded-lg border border-zinc-700 bg-zinc-800 text-white hover:bg-zinc-700`}>
            <X className="h-5 w-5" aria-hidden="true" />
          </button>
        </header>

        <div className={`space-y-3 p-3 sm:space-y-4 sm:p-5 ${detailStyles.scroller}`}>
          <RecommendationDetailLevels
            isAr={isAr}
            dark
            currencyLabel={unit}
            levels={[
              { kind: "entry", label: isAr ? "سعر الإشارة" : "Signal price", value: formatPrice(storedSignal) },
              { kind: "target", label: isAr ? "الهدف الأول" : "Target 1", value: formatPrice(targetPrice) },
              { kind: "stop", label: isAr ? "وقف الخسارة" : "Stop loss", value: formatPrice(stopPrice) },
            ]}
          />

          <section className="rounded-xl border border-zinc-800 bg-zinc-900 p-3">
            <h4 className="flex items-center gap-1.5 text-sm font-black text-white"><Info className="h-4 w-4 shrink-0 text-amber-300" aria-hidden="true" />{isAr ? "سبب الرصد" : "Scanner reason"}</h4>
            <p className="mt-1 break-words text-sm text-zinc-300">{profileTitle}</p>
            {outcomeLabel && <p className="mt-1 text-xs text-amber-200">{outcomeLabel} · {isAr ? "لا يوجد تنفيذ مؤكد." : "No confirmed execution."}</p>}
          </section>

          {((loading || !data) && !error) && (
            <div role="status" className="flex items-center gap-3 rounded-lg border border-zinc-800 bg-zinc-900 p-3 text-sm text-zinc-300">
              <Loader2 className="h-5 w-5 shrink-0 animate-spin text-amber-300" aria-hidden="true" />
              {isAr ? "جار تحميل شموع الجلسة..." : "Loading session candles…"}
            </div>
          )}
          {error && !loading && <p role="alert" className="rounded-lg border border-rose-800 bg-rose-950/40 p-3 text-sm text-rose-200">{error}</p>}

          {!loading && !error && data && (
            <>
              <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
                {[
                  { label: isAr ? "افتتاح الجلسة" : "Session open", value: formatPrice(data.session_open) },
                  ...(storedSignal === null && formatPrice(data.signal.price) !== null ? [{ label: isAr ? "سعر مرجعي في الشارت" : "Chart reference price", value: formatPrice(data.signal.price) }] : []),
                  { label: isAr ? "أعلى قمة بعد الإشارة" : "Peak after signal", value: formatPrice(data.session_high), time: data.peak_time },
                  { label: isAr ? "آخر سعر في الشارت" : "Last chart price", value: formatPrice(data.session_close) },
                  { label: isAr ? "الخروج المسجل" : "Recorded exit", value: formatPrice(storedExit) },
                ].map(({ label, value, time }) => (
                  <div key={label} className="min-w-0 rounded-lg border border-zinc-800 bg-zinc-900 p-2.5">
                    <p className="break-words text-xs font-bold text-zinc-300">{label}{time && <small className="ms-1"><bdi>{time}</bdi></small>}</p>
                    <p className="break-words text-sm font-black"><bdi>{value ?? "—"}</bdi>{value !== null && <span className="ms-1 text-xs text-zinc-300">{unit}</span>}</p>
                  </div>
                ))}
              </div>

              <div className="overflow-hidden rounded-xl border border-zinc-800 bg-[#09090b] p-1.5 sm:p-2">
                <div ref={chartContainerRef} className="h-[280px] w-full sm:h-[360px]" />
              </div>

              <p className="rounded-xl border border-zinc-800 bg-zinc-900 p-3 text-sm leading-relaxed text-zinc-300">
                {isAr ? "وقت الإشارة:" : "Signal time:"} <bdi className="font-black text-white">{data.signal.time || "—"}</bdi>.
                {" "}{isAr ? "الحركة القصوى في الشارت:" : "Peak chart move:"}{" "}
                <bdi className="font-black text-white">{Number.isFinite(data.signal.max_gain_pct) ? `${data.signal.max_gain_pct}%` : "—"}</bdi>.
                {priceChange !== null && (
                  <>{" "}{isAr ? "فرق السعر المسجل قبل التكاليف:" : "Recorded price change before costs:"} <bdi className="font-black text-white">{`${priceChange > 0 ? "+" : ""}${priceChange.toFixed(2)}%`}</bdi>.</>
                )}
                {" "}{isAr ? "تعرض هذه البيانات مسار الإشارة، ولا تثبت تنفيذ صفقة للعميل." : "This is signal history, not proof of customer execution."}
              </p>
            </>
          )}
        </div>

        <footer className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-t border-zinc-800 bg-zinc-900 p-3 sm:px-5">
          <span className="min-w-0 text-xs font-bold text-zinc-400">{data && !error ? (isAr ? "أرشيف شموع Supabase" : "Supabase candle archive") : ""}</span>
          <button type="button" onClick={onClose} className={`${detailStyles.action} rounded-lg border border-zinc-700 bg-zinc-800 px-4 text-xs font-black text-white hover:bg-zinc-700`}>
            {isAr ? "إغلاق الشارت" : "Close chart"}
          </button>
        </footer>
      </div>
    </div>,
    document.body
  );
}
