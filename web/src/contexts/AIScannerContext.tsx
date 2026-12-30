"use client";

import { SAUDI_MEDIUM_PUBLISHED_KIND } from "@/lib/saudi-signal-provenance";

import React, { createContext, useCallback, useContext, useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react";

const useIsomorphicLayoutEffect = typeof window !== "undefined" ? useLayoutEffect : useEffect;
import { scanAiFastWithParams, evaluateScan, getPublicScanSettings, type ScanAiParams, type ScanResult } from "@/lib/api";
import type { PredictResponse } from "@/lib/types";
import { createSupabaseBrowserClient, createMarketSupabaseBrowserClient } from "@/lib/supabase/browser";
import { useRefreshOnVisibility } from "@/hooks/useRealtimeRefresh";
import { useAuth } from "./AuthContext";
import { usePathname } from "next/navigation";
import { hfAuthFetch } from "@/lib/hf-browser-client";

export type ActiveMarket = "egx" | "tasi";

const MARKET_STORAGE_KEY = "egxbots_market";
const MARKET_CHANGE_EVENT = "egxbots:market-change";

function normalizeMarketValue(value: unknown): ActiveMarket | null {
    if (typeof value !== "string") return null;
    const normalized = value.trim().toLowerCase();
    if (
        normalized === "tasi" ||
        normalized === "tadawul" ||
        normalized === "saudi" ||
        normalized === "saudi arabia" ||
        normalized === "sr"
    ) {
        return "tasi";
    }
    if (normalized === "egx" || normalized === "egypt") {
        return "egx";
    }
    return null;
}

function readStoredMarket(): ActiveMarket {
    if (typeof window === "undefined") return "egx";
    try {
        return normalizeMarketValue(window.localStorage.getItem(MARKET_STORAGE_KEY)) ?? "egx";
    } catch {
        return "egx";
    }
}

function countryForMarket(market: ActiveMarket): string {
    return market === "tasi" ? "Saudi Arabia" : "Egypt";
}

function exchangeForMarket(market: ActiveMarket): string {
    return market === "tasi" ? "TADAWUL" : "EGX";
}

type AiScannerState = {
    country: string;
    scanAllMarket: boolean;
    limit: number;
    modelName: string;
    startDate: string;
    endDate: string;
    results: ScanResult[];
    progress: { current: number; total: number };
    hasScanned: boolean;
    scanHistory: Array<{
        id?: string;
        createdAt: number;
        params: ScanAiParams;
        results: ScanResult[];
        scannedCount: number;
        durationMs?: number;
    }>;
    showPrecisionInfo: boolean;
    selected: ScanResult | null;
    detailData: PredictResponse | null;
    rfPreset: "fast" | "default" | "accurate";
    rfParamsJson: string;
    chartType: "candle" | "area";
    lastScanStartedAt: number | null;
    lastScanEndedAt: number | null;
    lastDurationMs: number | null;
    showEma50: boolean;
    showEma200: boolean;
    showBB: boolean;
    showRsi: boolean;
    showVolume: boolean;
    showMacd: boolean;
    scanDays: number;
    scanAllHistory: boolean;
    targetPct: number;
    stopLossPct: number;
    lookForwardDays: number;
    buyThreshold: number;
    councilModel: string;
    validatorModel: string;
};

interface AIScannerContextType {
    state: AiScannerState;
    setAiScanner: React.Dispatch<React.SetStateAction<AiScannerState>>;
    loading: boolean;
    error: string | null;
    runAiScan: (opts: {
        rfParams: Record<string, unknown> | null;
        minPrecision?: number;
        force?: boolean;
        shouldSave?: boolean;
        buy_threshold?: number;
        target_pct?: number;
        stop_loss_pct?: number;
        look_forward_days?: number;
        councilModel?: string;
        validatorModel?: string;
    }) => Promise<void>;
    stopAiScan: () => void;
    clearAiScannerView: () => void;
    restoreLastAiScan: () => boolean;
    resetAiScanner: () => void;
    fetchScanHistory: (filters?: { country?: string; model?: string; isPublic?: boolean }) => Promise<any[]>;
    fetchScanResults: (scanId: string) => Promise<any[]>;
    fetchLatestScanForModel: (modelName: string, onlyPublic?: boolean) => Promise<{ history: any; results: any[] } | null>;
    refreshScanPerformance: (scanId: string) => Promise<{ count: number; message: string }>;
    saveCurrentScan: (isPublic?: boolean) => Promise<boolean>;
    saveSelectedResults: (results: ScanResult[], isPublic: boolean) => Promise<boolean>;
    fetchPublishedResults: (filters?: { country?: string; model?: string; startDate?: string; endDate?: string }) => Promise<ScanResult[]>;
    toggleResultPublicStatus: (id: string, isPublic: boolean) => Promise<boolean>;
    bulkUpdatePublicStatus: (ids: string[], isPublic: boolean) => Promise<boolean>;
    fetchPublicScanDates: (modelName: string) => Promise<string[]>;
    fetchScanResultsByDate: (modelName: string, date: string) => Promise<any[]>;
    fetchGlobalModelStats: (modelName: string) => Promise<{ winRate: number; avgPl: number; total: number }>;

    updateResultStatus: (id: string, status: "win" | "loss") => Promise<boolean>;
    
    activeMarket: ActiveMarket;
    recommendations: any[];
    recsLoading: boolean;
    recsError: string | null;
    loadRecommendations: (isLandingPage?: boolean, force?: boolean, requestedLimit?: number, explicitMarket?: ActiveMarket) => Promise<void>;
}

const DEFAULT_STATE: AiScannerState = {
    country: "Egypt",
    scanAllMarket: true,
    limit: 100,
    modelName: "",
    startDate: "",
    endDate: "",
    results: [],
    progress: { current: 0, total: 0 },
    hasScanned: false,
    scanHistory: [],
    showPrecisionInfo: false,
    selected: null,
    detailData: null,
    rfPreset: "fast",
    rfParamsJson: "{}",
    chartType: "candle",
    lastScanStartedAt: null,
    lastScanEndedAt: null,
    lastDurationMs: null,
    showEma50: false,
    showEma200: false,
    showBB: false,
    showRsi: false,
    showVolume: false,
    showMacd: true,
    scanDays: 450,
    scanAllHistory: false,
    targetPct: 0.10,
    stopLossPct: 0.05,
    lookForwardDays: 20,
    buyThreshold: 0.45,
    councilModel: "",
    validatorModel: ""
};

const AIScannerContext = createContext<AIScannerContextType | undefined>(undefined);

export const AIScannerProvider = ({ children }: { children: ReactNode }) => {

    const { user } = useAuth();
    const pathname = usePathname();
    const isAiScannerPage = pathname.startsWith("/scanner/ai");
    // Auth & user tables (positions, profiles) always stay on Primary Supabase.
    const supabase = useMemo(() => createSupabaseBrowserClient(), []);
    const [activeMarket, setActiveMarket] = useState<ActiveMarket>(() => readStoredMarket());
    const activeMarketRef = useRef<ActiveMarket>(activeMarket);
    activeMarketRef.current = activeMarket;
    const marketClientsRef = useRef<Partial<Record<ActiveMarket, ReturnType<typeof createSupabaseBrowserClient>>>>({});
    const getMarketClient = useCallback((market: ActiveMarket = activeMarketRef.current) => {
        if (!marketClientsRef.current[market]) {
            marketClientsRef.current[market] =
                typeof createMarketSupabaseBrowserClient === "function"
                    ? createMarketSupabaseBrowserClient(market)
                    : supabase;
        }
        return marketClientsRef.current[market]!;
    }, [supabase]);
    const [state, setAiScanner] = useState<AiScannerState>(() => ({
        ...DEFAULT_STATE,
        country: countryForMarket(readStoredMarket()),
    }));
    const [loading, setLoading] = useState(false);
    const [error, setError] = useState<string | null>(null);
    const [recommendations, setRecommendationsState] = useState<any[]>([]);
    const recommendationsRef = useRef<any[]>([]);
    const recommendationsUserRef = useRef<string | null | undefined>(undefined);
    const recommendationsMarketRef = useRef<ActiveMarket | null>(null);
    const loadedLimitRef = useRef<number | undefined>(undefined);
    const setRecommendations = useCallback((val: any[]) => {
        recommendationsRef.current = val;
        setRecommendationsState(val);
    }, []);
    const loadedLandingRef = useRef<boolean | null>(null);
    const recommendationsLoadedAtRef = useRef(0);
    const recommendationsReqVersionRef = useRef(0);
    const recommendationsInFlightRef = useRef<{ key: string; promise: Promise<void> } | null>(null);
    // The daily worker is the source of truth. Keep the browser snapshot for
    // 30 minutes and only refresh explicitly or after the next daily cycle.
    const RECOMMENDATIONS_FRESH_MS = 30 * 60 * 1000;
    const [recsLoading, setRecsLoading] = useState(false);
    const [recsError, setRecsError] = useState<string | null>(null);
    const abortRef = useRef<AbortController | null>(null);

    const saveScanToSupabase = useCallback(async (
        scanParams: ScanAiParams,
        results: ScanResult[],
        scannedCount: number,
        durationMs: number,
        isPublic: boolean = false
    ) => {
        if (!user) return;

        try {
            const batchId = crypto.randomUUID();
            const targetMarket = normalizeMarketValue(scanParams.country) ?? activeMarketRef.current;
            const marketClient = getMarketClient(targetMarket);

            // Insert rows directly into scan_results with all metadata
            // Use the scan's end date (to_date) as created_at so records are saved with the selected date
            const scanDate = scanParams.to_date
                ? new Date(scanParams.to_date + 'T12:00:00Z').toISOString()
                : new Date().toISOString();

            const rows = results.map(r => ({
                batch_id: batchId,
                user_id: user.id,
                symbol: r.symbol,
                exchange: r.exchange || exchangeForMarket(targetMarket),
                name: r.name,
                model_name: scanParams.modelName || "unknown",
                country: scanParams.country,
                last_close: r.last_close,
                precision: r.precision,
                signal: r.signal,
                is_public: isPublic,
                from_date: scanParams.from_date || null,
                to_date: scanParams.to_date || null,
                scanned_count: scannedCount,
                duration_ms: durationMs,
                status: 'open',
                entry_price: r.last_close,
                target_price: r.target_price,
                stop_loss: r.stop_loss,
                logo_url: r.logo_url,
                top_reasons: r.top_reasons,
                features: r.features ? JSON.stringify({
                    ...((Array.isArray(r.features) ? {} : r.features) as any), // Handle array vs object legacy
                    raw_features: Array.isArray(r.features) ? r.features : [],
                    technical_score: r.technical_score || 0,
                    fundamental_score: r.fundamental_score || 0,
                    council_score: r.council_score || 0,
                    consensus_ratio: r.consensus_ratio || ""
                }) : JSON.stringify({
                    technical_score: r.technical_score || 0,
                    fundamental_score: r.fundamental_score || 0,
                    council_score: r.council_score || 0,
                    consensus_ratio: r.consensus_ratio || ""
                }),
                created_at: scanDate,
                council_model: scanParams.councilModel || null,
                validator_model: scanParams.validatorModel || null
            }));

            if (rows.length > 0) {
                const { error: resultsErr } = await marketClient
                    .from("scan_results")
                    .insert(rows);
                if (resultsErr) throw resultsErr;
            }

            // Also save BUY signals to the positions table so they are tracked by the live bot
            const buyResults = results.filter(r => r.signal === 'BUY');
            if (buyResults.length > 0) {
                const defaultTarget = 10.0;
                const defaultStop = 3.5;
                const positionRows = buyResults.map(r => {
                    const targetPct = scanParams.target_pct !== undefined ? (scanParams.target_pct < 1.0 ? scanParams.target_pct * 100 : scanParams.target_pct) : defaultTarget;
                    const stopPct = scanParams.stop_loss_pct !== undefined ? (scanParams.stop_loss_pct < 1.0 ? scanParams.stop_loss_pct * 100 : scanParams.stop_loss_pct) : defaultStop;

                    return {
                        user_id: user.id,
                        symbol: r.symbol.toUpperCase(),
                        name: r.name || r.symbol,
                        source: 'ai_scanner', // matches symbol_source enum
                        entry_price: r.last_close,
                        entry_at: scanDate,
                        target_pct: targetPct,
                        stop_pct: stopPct,
                        target_price: r.target_price,
                        stop_price: r.stop_loss,
                        status: 'open', // matches position_status enum
                        metadata: {
                            bot_id: 'primary', // to ensure live bot exit scanner monitors it
                            bars_held: 0,
                            last_held_ts: scanDate,
                            trail_mode: 'NONE',
                            regime: 'BULL',
                            quality_score: (r.precision || 0.5) * 100,
                            batch_id: batchId,
                            model_name: scanParams.modelName,
                            top_reasons: r.top_reasons || [],
                            precision: r.precision
                        },
                        added_at: scanDate,
                        created_at: scanDate,
                        updated_at: scanDate
                    };
                });

                const { error: posErr } = await supabase
                    .from("positions")
                    .insert(positionRows);
                if (posErr) {
                    console.error("Failed to save recommendations to positions:", posErr);
                } else {
                    console.log(`Saved ${positionRows.length} recommendations to positions for exit/risk tracking`);
                }
            }

            console.log(`Saved batch ${batchId} to scan_results with ${rows.length} items`);
        } catch (err) {
            console.error("Failed to save scan results:", err);
        }
    }, [user, supabase, getMarketClient]);

    const saveCurrentScan = useCallback(async (isPublic: boolean = false): Promise<boolean> => {
        if (!state.results.length || !user) return false;
        const scannedCount = state.progress.total || state.results.length;
        const durationMs = state.lastDurationMs || 0;
        const targetEndDate = state.endDate || new Date().toISOString().split('T')[0];
        const lookback = state.scanDays || 450;
        const calculatedFromDate = state.scanAllHistory
            ? "2010-01-01"
            : new Date(new Date(targetEndDate).getTime() - lookback * 24 * 60 * 60 * 1000).toISOString().split('T')[0];
        const params: ScanAiParams = {
            country: state.country,
            limit: state.limit,
            modelName: state.modelName,
            from_date: calculatedFromDate,
            to_date: targetEndDate,
            scanAll: state.scanAllMarket,
            minPrecision: state.buyThreshold,
            rfPreset: state.rfPreset,
            rfParamsJson: state.rfParamsJson,
            rfParams: null,
            target_pct: state.targetPct,
            stop_loss_pct: state.stopLossPct,
            look_forward_days: state.lookForwardDays,
            buy_threshold: state.buyThreshold,
            councilModel: state.councilModel,
            validatorModel: state.validatorModel
        };

        try {
            await saveScanToSupabase(params, state.results, scannedCount, durationMs, isPublic);
            return true;
        } catch (err) {
            console.error("Save Current Scan failed:", err);
            return false;
        }
    }, [state.results, state.progress.total, state.lastDurationMs, state.country, state.limit, state.modelName, state.endDate, state.scanAllMarket, state.rfPreset, state.rfParamsJson, saveScanToSupabase, user, state.councilModel, state.validatorModel]);

    const saveSelectedResults = useCallback(async (selectedResults: ScanResult[], isPublic: boolean = true): Promise<boolean> => {
        if (!selectedResults.length || !user) return false;
        const scannedCount = state.progress.total || state.results.length;
        const durationMs = state.lastDurationMs || 0;
        const targetEndDate = state.endDate || new Date().toISOString().split('T')[0];
        const lookback = state.scanDays || 450;
        const calculatedFromDate = state.scanAllHistory
            ? "2010-01-01"
            : new Date(new Date(targetEndDate).getTime() - lookback * 24 * 60 * 60 * 1000).toISOString().split('T')[0];
        const params: ScanAiParams = {
            country: state.country,
            limit: state.limit,
            modelName: state.modelName,
            from_date: calculatedFromDate,
            to_date: targetEndDate,
            scanAll: state.scanAllMarket,
            minPrecision: state.buyThreshold,
            rfPreset: state.rfPreset,
            rfParamsJson: state.rfParamsJson,
            rfParams: null,
            target_pct: state.targetPct,
            stop_loss_pct: state.stopLossPct,
            look_forward_days: state.lookForwardDays,
            buy_threshold: state.buyThreshold,
            councilModel: state.councilModel,
            validatorModel: state.validatorModel
        };

        try {
            // Save only the selected results
            await saveScanToSupabase(params, selectedResults, scannedCount, durationMs, isPublic);
            return true;
        } catch (err) {
            console.error("Save Selected Results failed:", err);
            return false;
        }
    }, [state.results, state.progress.total, state.lastDurationMs, state.country, state.limit, state.modelName, state.endDate, state.scanAllMarket, state.rfPreset, state.rfParamsJson, saveScanToSupabase, user, state.councilModel, state.validatorModel]);
    const fetchScanHistory = useCallback(async (filters?: { country?: string; model?: string; isPublic?: boolean }) => {
        if (!user) return [];
        const marketClient = getMarketClient(normalizeMarketValue(filters?.country) ?? activeMarketRef.current);

        // Query unique batch_ids to simulate history
        let query = marketClient
            .from("scan_results")
            .select("batch_id, created_at, model_name, country, from_date, to_date, scanned_count, duration_ms, is_public")
            .order("created_at", { ascending: false })
            .limit(1000);

        if (filters?.country) query = query.eq("country", filters.country);
        if (filters?.model) query = query.eq("model_name", filters.model);
        if (filters?.isPublic !== undefined) query = query.eq("is_public", filters.isPublic);
        else query = query.eq("user_id", user.id);

        const { data, error } = await query;
        if (error) {
            console.error("Error fetching scan history:", error);
            return [];
        }

        // Deduplicate by batch_id on client side (or use distinct in SQL if available)
        const uniqueBatches: any[] = [];
        const seen = new Set();
        for (const item of data) {
            if (!seen.has(item.batch_id)) {
                uniqueBatches.push(item);
                seen.add(item.batch_id);
            }
        }

        return uniqueBatches;
    }, [user, getMarketClient]);

    const fetchScanResults = useCallback(async (batchId: string) => {
        const marketClient = getMarketClient(activeMarketRef.current);
        if (!marketClient) return [];
        const { data, error } = await marketClient
            .from("scan_results")
            .select("id, batch_id, user_id, symbol, exchange, name, model_name, country, last_close, precision, signal, status, entry_price, target_price, stop_loss, risk_adjusted_return, is_public, created_at, updated_at, exit_price, profit_loss_pct, top_reasons, adjustments, features")
            .eq("batch_id", batchId)
            .order("precision", { ascending: false });
        if (error) {
            console.error("Error fetching scan results:", error);
            return [];
        }
        return (data || []).map((row: any) => {
            let tech = row.technical_score;
            let fund = row.fundamental_score;
            if ((tech === undefined || tech === null) && row.features) {
                try {
                    const f = typeof row.features === 'string' ? JSON.parse(row.features) : row.features;
                    if (f && typeof f.technical_score === 'number') tech = f.technical_score;
                    if (f && typeof f.fundamental_score === 'number') fund = f.fundamental_score;
                } catch (e) { }
            }
            return { ...row, technical_score: tech || 0, fundamental_score: fund || 0 };
        });
    }, [getMarketClient]);

    const fetchLatestScanForModel = useCallback(async (modelName: string, onlyPublic: boolean = true) => {
        const marketClient = getMarketClient(activeMarketRef.current);
        if (!marketClient) return null;

        // 1. Get the latest batch_id or date for this model
        let query = marketClient
            .from("scan_results")
            .select("batch_id, created_at")
            .eq("model_name", modelName)
            .order("created_at", { ascending: false });

        if (onlyPublic) {
            query = query.eq("is_public", true);
        }

        const { data, error } = await query.limit(1);

        if (error || !data || data.length === 0) return null;

        const latestCreatedAt = data[0].created_at;
        const dateStr = new Date(latestCreatedAt).toISOString().split('T')[0];

        // 2. Fetch results for that specific date (or batch if preferred, but user wants date pagination)
        // Include features column for fallback extraction of technical_score, fundamental_score, sentiment_score
        const { data: results, error: resultsErr } = await marketClient
            .from("scan_results")
            .select("id, batch_id, user_id, symbol, exchange, name, model_name, country, last_close, precision, signal, status, entry_price, target_price, stop_loss, risk_adjusted_return, is_public, created_at, updated_at, exit_price, profit_loss_pct, top_reasons, adjustments, features")
            .eq("model_name", modelName)
            .gte("created_at", `${dateStr}T00:00:00`)
            .lte("created_at", `${dateStr}T23:59:59`)
            .eq("is_public", true)
            .order("precision", { ascending: false });

        if (resultsErr || !results) return null;

        const mappedResults = (results || []).map((row: any) => {
            let tech = row.technical_score;
            let fund = row.fundamental_score;
            if ((tech === undefined || tech === null) && row.features) {
                try {
                    const f = typeof row.features === 'string' ? JSON.parse(row.features) : row.features;
                    if (f && typeof f.technical_score === 'number') tech = f.technical_score;
                    if (f && typeof f.fundamental_score === 'number') fund = f.fundamental_score;
                } catch (e) { }
            }
            return { ...row, technical_score: tech || 0, fundamental_score: fund || 0 };
        });

        return { history: mappedResults[0], results: mappedResults };
    }, [getMarketClient]);

    const toggleResultPublicStatus = useCallback(async (id: string, isPublic: boolean) => {
        const marketClient = getMarketClient(activeMarketRef.current);
        if (!marketClient) return false;
        const { error } = await marketClient
            .from("scan_results")
            .update({ is_public: isPublic })
            .eq("id", id);
        if (error) {
            console.error("Error toggling public status:", error);
            return false;
        }
        return true;
    }, [getMarketClient]);

    const bulkUpdatePublicStatus = useCallback(async (ids: string[], isPublic: boolean) => {
        const marketClient = getMarketClient(activeMarketRef.current);
        if (!marketClient || ids.length === 0) return false;
        const { error } = await marketClient
            .from("scan_results")
            .update({ is_public: isPublic })
            .in("id", ids);
        if (error) {
            console.error("Error bulk updating public status:", error);
            return false;
        }
        return true;
    }, [getMarketClient]);

    const fetchPublicScanDates = useCallback(async (modelName: string) => {
        const marketClient = getMarketClient(activeMarketRef.current);
        if (!marketClient) return [];
        // Get unique dates where results are public
        const { data, error } = await marketClient
            .from("scan_results")
            .select("created_at")
            .eq("model_name", modelName)
            .eq("is_public", true)
            .order("created_at", { ascending: false });

        if (error) {
            console.error("Error fetching public scan dates:", error);
            return [];
        }

        const dates = Array.from(new Set(data.map((d: any) => new Date(d.created_at).toISOString().split('T')[0])));
        return dates;
    }, [getMarketClient]);

    const fetchScanResultsByDate = useCallback(async (modelName: string, date: string) => {
        const marketClient = getMarketClient(activeMarketRef.current);
        if (!marketClient) return [];
        const { data, error } = await marketClient
            .from("scan_results")
            .select("id, batch_id, user_id, symbol, exchange, name, model_name, country, last_close, precision, signal, status, entry_price, target_price, stop_loss, risk_adjusted_return, is_public, created_at, updated_at, exit_price, profit_loss_pct, top_reasons, adjustments, features")
            .eq("model_name", modelName)
            .eq("is_public", true)
            .gte("created_at", `${date}T00:00:00`)
            .lte("created_at", `${date}T23:59:59`)
            .order("precision", { ascending: false });

        if (error) {
            console.error("Error fetching scan results by date:", error);
            return [];
        }
        return (data || []).map((row: any) => {
            let tech = row.technical_score;
            let fund = row.fundamental_score;
            if ((tech === undefined || tech === null) && row.features) {
                try {
                    const f = typeof row.features === 'string' ? JSON.parse(row.features) : row.features;
                    if (f && typeof f.technical_score === 'number') tech = f.technical_score;
                    if (f && typeof f.fundamental_score === 'number') fund = f.fundamental_score;
                } catch (e) { }
            }
            return { ...row, technical_score: tech || 0, fundamental_score: fund || 0, council_score: row.council_score || 0, consensus_ratio: row.consensus_ratio || "" };
        });
    }, [getMarketClient]);

    const fetchGlobalModelStats = useCallback(async (modelName: string) => {
        const marketClient = getMarketClient(activeMarketRef.current);
        if (!marketClient) return { winRate: 0, avgPl: 0, total: 0 };
        const { data, error } = await marketClient
            .from("scan_results")
            .select("status, profit_loss_pct")
            .eq("model_name", modelName)
            .eq("is_public", true);

        if (error || !data) {
            console.error("Error fetching global model stats:", error);
            return { winRate: 0, avgPl: 0, total: 0 };
        }

        const wins = data.filter((r: any) => r.status === 'win').length;
        const total = data.length;
        const winRate = total > 0 ? (wins / total) * 100 : 0;
        const avgPl = total > 0 ? (data.reduce((acc: number, r: any) => acc + (r.profit_loss_pct || 0), 0) / total) : 0;

        return { winRate, avgPl, total };
    }, [getMarketClient]);

    const fetchPublishedResults = useCallback(async (filters?: { country?: string; model?: string; startDate?: string; endDate?: string }) => {
        const marketClient = getMarketClient(normalizeMarketValue(filters?.country) ?? activeMarketRef.current);
        if (!marketClient) return [];
        // Include features column for fallback extraction of technical_score, fundamental_score, sentiment_score
        let query = marketClient
            .from("scan_results")
            .select("id, batch_id, user_id, symbol, exchange, name, model_name, country, last_close, precision, signal, status, entry_price, target_price, stop_loss, risk_adjusted_return, is_public, created_at, updated_at, exit_price, profit_loss_pct, top_reasons, adjustments, features")
            .eq("is_public", true)
            .order("created_at", { ascending: false });

        if (filters?.country) query = query.eq("country", filters.country);
        if (filters?.model) query = query.eq("model_name", filters.model);
        if (filters?.startDate) query = query.gte("created_at", `${filters.startDate}T00:00:00`);
        if (filters?.endDate) query = query.lte("created_at", `${filters.endDate}T23:59:59`);

        const { data, error } = await query;

        if (error) {
            console.error("Error fetching published results:", error);
            return [];
        }
        return (data || []).map((row: any) => {
            let tech = row.technical_score;
            let fund = row.fundamental_score;
            let council = row.council_score;
            let ratio = row.consensus_ratio;

            // Unpack from features JSON if missing from columns
            if (row.features) {
                try {
                    const f = typeof row.features === 'string' ? JSON.parse(row.features) : row.features;
                    if (f && typeof f.technical_score === 'number') tech = f.technical_score;
                    if (f && typeof f.fundamental_score === 'number') fund = f.fundamental_score;
                    if (f && typeof f.council_score === 'number') council = f.council_score;
                    if (f && typeof f.consensus_ratio === 'string') ratio = f.consensus_ratio;
                } catch (e) { /* ignore parse error */ }
            }
            return {
                ...row,
                technical_score: tech || 0,
                fundamental_score: fund || 0,
                council_score: council || 0,
                consensus_ratio: ratio || ""
            };
        });
    }, [getMarketClient]);

    const updateResultStatus = useCallback(async (id: string, status: "win" | "loss") => {
        const marketClient = getMarketClient(activeMarketRef.current);
        if (!marketClient) return false;

        // Calculate P/L if status is set
        // In a real app we might fetch the actual price, but for now we just mark status
        const { error } = await marketClient
            .from("scan_results")
            .update({
                status: status,
                // If it's closed, naturally it's no longer 'open'
                // We'll use a virtual 'closed' status logic or just check the status field
            })
            .eq("id", id);

        if (error) {
            console.error("Error updating result status:", error);
            return false;
        }
        return true;
    }, [getMarketClient]);

    const refreshScanPerformance = useCallback(async (scanId: string) => {
        try {
            const res = await evaluateScan(scanId);
            return res;
        } catch (err) {
            console.error("Error refreshing scan performance:", err);
            throw err;
        }
    }, []);

    // Read only the public setting; full operational config requires admin auth.
    useEffect(() => {
        if (!isAiScannerPage) return;
        getPublicScanSettings().then(cfg => {
            if (cfg.scanDays) {
                setAiScanner(prev => ({ ...prev, scanDays: cfg.scanDays! }));
            }
        }).catch(err => console.error("Failed to sync initial scanDays:", err));
    }, [isAiScannerPage]);

    // Load History from Supabase on mount (Trade data should be cloud-only)
    useEffect(() => {
        if (!user || !isAiScannerPage) return;

        async function loadHistory() {
            setLoading(true);
            try {
                const history = await fetchScanHistory(); // Already defined to fetch from Supabase
                if (history && history.length > 0) {
                    setAiScanner(prev => ({ ...prev, scanHistory: history }));
                }
            } catch (err) {
                console.error("Failed to load history from Supabase:", err);
            } finally {
                setLoading(false);
            }
        }

        void loadHistory();
    }, [user, fetchScanHistory, isAiScannerPage]);

    // Save History to Supabase whenever it changes (Individual results already saved in runAiScan)
    // Here we ensure the summary history list is consistent
    useEffect(() => {
        // Individual scan results are already persisted row-by-row in saveScanToSupabase
        // and fetched via fetchScanHistory. No need for redundant bulk state-sync of the array.
    }, [state.scanHistory]);
    const stopAiScan = useCallback(() => {
        if (abortRef.current) {
            abortRef.current.abort();
            abortRef.current = null;
            setLoading(false);
        }
    }, []);

    const runAiScan = useCallback(async (opts: {
        rfParams: Record<string, unknown> | null;
        minPrecision?: number;
        force?: boolean;
        shouldSave?: boolean;
        buy_threshold?: number;
        target_pct?: number;
        stop_loss_pct?: number;
        look_forward_days?: number;
        councilModel?: string;
        validatorModel?: string;
    }) => {
        if (loading) return;

        const controller = new AbortController();
        abortRef.current = controller;

        const { country, limit, modelName } = state;
        setLoading(true);
        setError(null);

        // Show loading state initially (0 total means "fetching count...")
        setAiScanner(prev => ({
            ...prev,
            results: [],
            hasScanned: false,
            progress: { current: 0, total: 0 },
            lastScanStartedAt: Date.now(),
            lastScanEndedAt: null,
            lastDurationMs: null,
        }));

        let totalToScan = limit; // Default to user-specified limit
        try {
            // Dynamically fetch actual symbol count for this country
            const { getSyncedSymbols } = await import("@/lib/api");
            const allSymbols = await getSyncedSymbols(country, "local");
            if (allSymbols && allSymbols.length > 0) {
                totalToScan = state.scanAllMarket ? allSymbols.length : Math.min(limit, allSymbols.length);
            }
        } catch (err) {
            console.error("Failed to fetch symbol count for progress:", err);
            // If we can't get the count, use a reasonable estimate based on scanAllMarket
            totalToScan = state.scanAllMarket ? 500 : limit;
        }

        // Update progress with the actual total
        setAiScanner(prev => ({
            ...prev,
            progress: { current: 0, total: totalToScan },
        }));

        const targetEndDate = state.endDate || new Date().toISOString().split('T')[0];
        const lookback = state.scanDays || 450;
        const calculatedFromDate = state.scanAllHistory
            ? "2010-01-01"
            : new Date(new Date(targetEndDate).getTime() - lookback * 24 * 60 * 60 * 1000).toISOString().split('T')[0];

        const params: ScanAiParams = {
            country,
            limit: totalToScan,
            modelName: modelName,
            minPrecision: opts.minPrecision ?? state.buyThreshold,
            rfPreset: state.rfPreset,
            rfParamsJson: state.rfParamsJson,
            rfParams: opts.rfParams,
            scanAll: state.scanAllMarket,
            from_date: calculatedFromDate,
            to_date: targetEndDate,
            target_pct: opts.target_pct ?? state.targetPct,
            stop_loss_pct: opts.stop_loss_pct ?? state.stopLossPct,
            look_forward_days: opts.look_forward_days ?? state.lookForwardDays,
            buy_threshold: opts.buy_threshold ?? state.buyThreshold,
            councilModel: opts.councilModel ?? state.councilModel,
            validatorModel: opts.validatorModel ?? state.validatorModel
        };

        const startedAt = Date.now();

        try {
            const res = await scanAiFastWithParams(params, controller.signal);
            const sortedResults = (res.results || []).slice().sort((a, b) => (b.precision ?? 0) - (a.precision ?? 0));
            const endedAt = Date.now();
            const duration = endedAt - startedAt;

            setAiScanner(prev => {
                const newEntry = {
                    createdAt: endedAt,
                    params,
                    results: sortedResults,
                    scannedCount: res.scanned_count,
                    durationMs: duration
                };
                return {
                    ...prev,
                    results: sortedResults,
                    progress: { current: totalToScan, total: totalToScan },
                    hasScanned: true,
                    lastScanEndedAt: endedAt,
                    lastDurationMs: duration,
                    scanHistory: [newEntry, ...prev.scanHistory].slice(0, 10),
                };
            });

            // Save to Supabase in background if requested
            if (opts.shouldSave !== false) {
                saveScanToSupabase(params, sortedResults, res.scanned_count, duration);
            }

        } catch (err: any) {
            if (err.name === 'AbortError') {
                console.log('AI Scan aborted');
            } else {
                setError(err instanceof Error ? err.message : 'Scan failed');
            }
        } finally {
            setLoading(false);
            abortRef.current = null;
        }
    }, [state, loading, saveScanToSupabase]);

    const clearAiScannerView = useCallback(() => {
        setAiScanner(prev => ({
            ...prev,
            results: [],
            hasScanned: false,
            selected: null,
            progress: { current: 0, total: 0 }
        }));
    }, []);

    const restoreLastAiScan = useCallback(() => {
        if (state.scanHistory.length === 0) return false;
        const last = state.scanHistory[0];
        setAiScanner(prev => ({
            ...prev,
            results: last.results,
            hasScanned: true,
            progress: { current: last.scannedCount, total: last.scannedCount },
            lastDurationMs: last.durationMs || null,
            lastScanEndedAt: last.createdAt,
        }));
        return true;
    }, [state.scanHistory]);

    const resetAiScanner = useCallback(() => {
        setAiScanner({
            ...DEFAULT_STATE,
            country: countryForMarket(activeMarketRef.current),
        });
    }, []);

    const rowMatchesMarket = (row: any, targetMarket: ActiveMarket): boolean => {
        if (!row || row.locked === true) return true;
        const ex = String(row.exchange || "").toUpperCase();
        const cur = String(row.currency || "").toUpperCase();
        const sym = String(row.symbol || "").trim().toUpperCase().split(".")[0];
        const rowIsSaudi = cur === "SAR" || ex === "TADAWUL" || ex === "TASI" || (/^\d{4}$/.test(sym) && cur !== "EGP" && ex !== "EGX");
        return targetMarket === "tasi" ? rowIsSaudi : !rowIsSaudi;
    };

    const loadRecommendations = useCallback(async (isLandingPage: boolean = false, force: boolean = false, requestedLimit?: number, explicitMarket?: ActiveMarket) => {
        const currentMarket = explicitMarket ?? activeMarketRef.current ?? readStoredMarket();
        if (explicitMarket && explicitMarket !== activeMarketRef.current) {
            activeMarketRef.current = explicitMarket;
            setActiveMarket(explicitMarket);
            recommendationsReqVersionRef.current += 1;
            recommendationsInFlightRef.current = null;
            setRecommendations([]);
            setRecsError(null);
        }
        const userId = user?.id ?? null;
        const sameViewer = recommendationsUserRef.current === userId;
        const sameMarket = recommendationsMarketRef.current === currentMarket;
        if (recommendationsRef.current.length > 0 && !force && sameViewer && sameMarket && loadedLandingRef.current === isLandingPage) {
            return;
        }
        const isPublicScope = !userId || isLandingPage;
        const recsSessionKey = `egxbots_ai_recs_${currentMarket === "tasi" ? "v6" : "v5"}:${currentMarket}:${isPublicScope ? "pub" : userId}:${isLandingPage ? "landing" : "full"}:${requestedLimit ?? "default"}`;
        if (!force && typeof window !== "undefined") {
            try {
                const rawCached = window.sessionStorage.getItem(recsSessionKey);
                if (rawCached) {
                    const parsed = JSON.parse(rawCached) as { ts: number; data: any[] };
                    if (parsed?.ts && Date.now() - parsed.ts < RECOMMENDATIONS_FRESH_MS && Array.isArray(parsed.data)) {
                        const marketScopedCache = parsed.data.filter((row: any) => rowMatchesMarket(row, currentMarket));
                        setRecommendations(marketScopedCache);
                        recommendationsUserRef.current = userId;
                        recommendationsMarketRef.current = currentMarket;
                        loadedLandingRef.current = isLandingPage;
                        loadedLimitRef.current = requestedLimit;
                        recommendationsLoadedAtRef.current = parsed.ts;
                        return;
                    }
                }
            } catch {
                // Ignore sessionStorage failures
            }
        }
        const inFlightKey = `${currentMarket}:${userId ?? "anon"}:${isLandingPage}:${requestedLimit ?? "all"}`;
        if (!force && recommendationsInFlightRef.current?.key === inFlightKey) {
            return recommendationsInFlightRef.current.promise;
        }
        const reqVersion = ++recommendationsReqVersionRef.current;
        const runPromise = (async () => {
        setRecsLoading(true);
        setRecsError(null);
        try {
            let scanData: any[] | null = null;
            let scanErr: any = null;
            let sectorMap: Record<string, string> = {};

            // The public home page and anonymous visitors must share one CDN-cached
            // public response (?scope=public) so 100k visitors cause 0 Lambda hits.
            if (isLandingPage) {
                const fetchLimit = requestedLimit ? Math.min(requestedLimit * 2, 20) : 6;
                const response = await hfAuthFetch(`/api/ai_bot/recommendations?limit=${fetchLimit}&scope=public&market=${currentMarket}`, force ? { cache: "no-store" } : undefined, { requireToken: false });
                if (!response.ok) throw new Error("Failed to load public recommendations");
                scanData = await response.json();
                sectorMap = Object.fromEntries((scanData || []).map((row: any) => [row.symbol, row.sector || "General"]));
            } else {
                const scopeParam = isPublicScope ? "public" : "user";
                const response = await hfAuthFetch(`/api/ai_bot/recommendations?limit=200&scope=${scopeParam}&market=${currentMarket}`, force ? { cache: "no-store" } : undefined, { requireToken: false });
                if (!response.ok) throw new Error("Failed to load recommendations");
                scanData = await response.json();
            }

            if (reqVersion !== recommendationsReqVersionRef.current || activeMarketRef.current !== currentMarket) return;
            if (scanErr) throw new Error(scanErr.message);
            if (currentMarket === "tasi" && scanData?.some(row => row?.publication_kind !== SAUDI_MEDIUM_PUBLISHED_KIND)) {
                throw new Error("Saudi published signal provenance unavailable");
            }
            if (!scanData || scanData.length === 0) {
                setRecommendations([]);
                recommendationsUserRef.current = userId;
                recommendationsMarketRef.current = currentMarket;
                loadedLandingRef.current = isLandingPage;
                loadedLimitRef.current = requestedLimit;
                recommendationsLoadedAtRef.current = Date.now();
                setRecsLoading(false);
                return;
            }

            const normalizeSymbolKey = (value: string | null | undefined) => (value || "").toUpperCase().split(".")[0];
            const symbolKeys = Array.from(new Set((scanData as any[]).map((r: any) => normalizeSymbolKey(r.symbol)).filter(Boolean)));
            const positionSymbols = Array.from(new Set((scanData as any[]).flatMap((r: any) => {
                const rawSymbol = (r.symbol || "").toUpperCase();
                const baseSymbol = normalizeSymbolKey(rawSymbol);
                return [rawSymbol, baseSymbol].filter(Boolean);
            })));
            const openPositionMap: Record<string, any[]> = {};

            if (user && !isLandingPage && positionSymbols.length > 0) {
                const { data: positionData, error: positionErr } = await supabase
                    .from("positions")
                    .select("id,symbol,source,entry_price,entry_at,target_price,stop_price,status,status_price,metadata,updated_at,added_at")
                    .eq("status", "open")
                    .eq("user_id", user.id)
                    .in("symbol", positionSymbols);

                if (!positionErr && positionData) {
                    positionData.forEach(position => {
                        const key = normalizeSymbolKey(position.symbol);
                        (openPositionMap[key] = openPositionMap[key] || []).push(position);
                    });
                }
            }

            const positionMetaOf = (position: any) =>
                position?.metadata && typeof position.metadata === "object" ? position.metadata : {};

            const mapped = (scanData as any[])
                .filter((row: any) => String(row?.status || "").toLowerCase() !== "cancelled")
                .map((row: any) => {
                if (row.identity_locked === true) {
                    return {
                        id: row.id,
                        identity_locked: true,
                        symbol: null,
                        name: null,
                        logo_url: null,
                        exchange: row.exchange || exchangeForMarket(currentMarket),
                        status: row.status,
                        precision: Number(row.precision) || 0,
                        profit_loss_pct: row.profit_loss_pct != null ? Number(row.profit_loss_pct) : null,
                        high_return_pro: row.high_return_pro === true,
                        recommendation_age_days: row.recommendation_age_days != null ? Number(row.recommendation_age_days) : null,
                        created_at: row.created_at,
                        updated_at: row.updated_at || row.created_at,
                        sector: null,
                        last_close: null,
                        entry_price: null,
                        exit_price: null,
                        technical_score: 0,
                        fundamental_score: 0,
                        sentiment_score: 0,
                        delayed: false,
                    };
                }
                if (row.locked === true) {
                    // Keep the identity and prices encrypted while retaining
                    // the public status and model/risk ratings.
                    return {
                        id: row.id,
                        locked: true,
                        symbol: null,
                        name: null,
                        logo_url: null,
                        signal: row.signal || "BUY",
                        precision: Number(row.precision) || 0,
                        exchange: row.exchange || exchangeForMarket(currentMarket),
                        country: null,
                        status: row.status || "open",
                        created_at: row.created_at,
                        updated_at: row.created_at,
                        technical_score: Number(row.technical_score) || 0,
                        fundamental_score: Number(row.fundamental_score) || 0,
                        sentiment_score: Number(row.sentiment_score) || 0,
                        safety_rate: Number(row.safety_rate) || null,
                        sector: null,
                        last_close: null,
                        entry_price: null,
                        target_price: undefined,
                        stop_loss: undefined,
                        exit_price: null,
                        profit_loss_pct: row.profit_loss_pct != null && Number.isFinite(Number(row.profit_loss_pct))
                            ? Number(row.profit_loss_pct)
                            : null,
                        high_return_pro: row.high_return_pro === true,
                        recommendation_age_days: row.recommendation_age_days != null ? Number(row.recommendation_age_days) : null,
                        change_pct: null,
                        top_reasons: null,
                        delayed: true,
                        snapshot_cutoff: row.snapshot_cutoff || null,
                    };
                }
                let tech = row.technical_score || 0;
                let fund = row.fundamental_score || 0;
                let sentiment = row.sentiment_score || 0;
                // A position may only override this recommendation's numbers when it
                // was created from the very same scan batch (source "ai_scanner",
                // metadata.batch_id === row.batch_id). Personal holdings (chatbot /
                // watchlist entries carrying the user's own entry price) must never
                // rewrite the recommendation's entry price or P&L.
                const openPosition = (openPositionMap[normalizeSymbolKey(row.symbol)] || []).find(p => {
                    const meta = positionMetaOf(p);
                    return !!row.batch_id && meta.batch_id === row.batch_id;
                }) || null;
                const positionMeta = positionMetaOf(openPosition);
                const rawPlPct = row.profit_loss_pct != null ? Number(row.profit_loss_pct) : null;
                const referencePrice = (row.status === "win" || row.status === "loss") && row.exit_price ? Number(row.exit_price) : Number(row.last_close);
                const recoveredEntryPrice = rawPlPct && rawPlPct !== -100 ? (referencePrice / (1 + rawPlPct / 100)) : Number(row.last_close);

                const currentPrice = row.price_date
                    ? Number(row.last_close) || 0
                    : openPosition
                    ? Number(openPosition.status_price || positionMeta.current_price || row.last_close) || 0
                    : Number(row.last_close) || 0;
                const entryPrice = openPosition
                    ? Number(openPosition.entry_price || positionMeta.entry_price || row.entry_price || row.last_close) || 0
                    : (row.entry_price ? Number(row.entry_price) : (recoveredEntryPrice || undefined));
                const positionChangePct = !row.price_date && positionMeta.price_change_pct != null
                    ? Number(positionMeta.price_change_pct)
                    : (entryPrice && currentPrice ? ((currentPrice - entryPrice) / entryPrice) * 100 : null);

                if (row.features) {
                    try {
                        const f = typeof row.features === 'string' ? JSON.parse(row.features) : row.features;
                        if (f) {
                            if (typeof f.technical_score === 'number') tech = f.technical_score;
                            if (typeof f.fundamental_score === 'number') fund = f.fundamental_score;
                            if (typeof f.sentiment_score === 'number') sentiment = f.sentiment_score;
                        }
                    } catch (e) {}
                }

                if (!sentiment) {
                    sentiment = Math.round(row.precision * 10 - 1.2);
                    if (sentiment < 1) sentiment = 1;
                    if (sentiment > 10) sentiment = 10;
                }
                if (!tech) {
                    tech = Math.round(row.precision * 10 - 0.5);
                    if (tech < 1) tech = 1;
                    if (tech > 10) tech = 10;
                }
                if (!fund) {
                    fund = Math.round(row.precision * 10 - 0.8);
                    if (fund < 1) fund = 1;
                    if (fund > 10) fund = 10;
                }

                return {
                    id: row.id,
                    symbol: row.symbol,
                    name: row.name || row.symbol,
                    signal: row.signal || "BUY",
                    precision: row.precision || 0.5,
                    exchange: row.exchange || exchangeForMarket(currentMarket),
                    last_close: currentPrice,
                    price_date: row.price_date || null,
                    price_volume: row.price_volume ?? null,
                    price_updated_at: row.price_updated_at || null,
                    target_price: openPosition?.target_price ? Number(openPosition.target_price) : (row.target_price ? Number(row.target_price) : undefined),
                    stop_loss: openPosition?.stop_price ? Number(openPosition.stop_price) : (row.stop_loss ? Number(row.stop_loss) : undefined),
                    created_at: row.created_at,
                    rich_details: row.rich_details || null,
                    technical_score: tech,
                    fundamental_score: fund,
                    sentiment_score: sentiment,
                    sector: row.sector || sectorMap[row.symbol] || "General",
                    logo_url: row.logo_url,
                    top_reasons: row.top_reasons || null,
                    adjustments: Array.isArray(row.adjustments) ? row.adjustments : [],
                    status: openPosition?.status || row.status || "open",
                    profit_loss_pct: openPosition ? positionChangePct : (row.profit_loss_pct != null ? Number(row.profit_loss_pct) : null),
                    entry_price: entryPrice,
                    exit_price: row.exit_price ? Number(row.exit_price) : undefined,
                    exit_reason: row.exit_reason || null,
                    exit_reason_ar: row.exit_reason_ar || null,
                    exit_reason_en: row.exit_reason_en || null,
                    position_id: openPosition?.id,
                    position_updated_at: openPosition?.updated_at,
                    latest_price_date: positionMeta.latest_price_date,
                    latest_volume: positionMeta.latest_volume,
                    change_pct: row.change_pct != null ? Number(row.change_pct) : null,
                    updated_at: row.updated_at || row.created_at,
                    delayed: row.delayed === true,
                    anonymous: row.anonymous === true,
                    locked: row.locked === true,
                    snapshot_cutoff: row.snapshot_cutoff || null,
                };
            });

            if (reqVersion !== recommendationsReqVersionRef.current || activeMarketRef.current !== currentMarket) return;
            let visibleRecommendations = mapped;
            if (!isLandingPage) {
                // The recommendations route row-masks fresh and high-safety
                // picks for Free users (locked=true rows) and never returns
                // them to anonymous visitors; settled closed rows (win/loss) are public.
                if (!user) {
                    visibleRecommendations = mapped.filter((row: any) =>
                        row.locked === true ||
                        row.identity_locked === true ||
                        row.anonymous === true ||
                        row.status === "win" ||
                        row.status === "loss"
                    );
                }
            }
            // Strict Deduplication & Market Isolation Guard
            const seenRecKeys = new Set<string>();
            const dedupedRecommendations = visibleRecommendations.filter((row: any) => {
                if (!rowMatchesMarket(row, currentMarket)) return false;
                const key = row.id || `${row.symbol}_${row.created_at}_${row.status}`;
                if (seenRecKeys.has(key)) return false;
                seenRecKeys.add(key);
                return true;
            });
            setRecommendations(dedupedRecommendations);
            recommendationsUserRef.current = userId;
            recommendationsMarketRef.current = currentMarket;
            loadedLandingRef.current = isLandingPage;
            loadedLimitRef.current = requestedLimit;
            recommendationsLoadedAtRef.current = Date.now();
            if (typeof window !== "undefined") {
                try {
                    window.sessionStorage.setItem(
                        recsSessionKey,
                        JSON.stringify({ ts: recommendationsLoadedAtRef.current, data: dedupedRecommendations })
                    );
                } catch {
                    // Ignore storage quota errors
                }
            }
        } catch (err: any) {
            if (reqVersion !== recommendationsReqVersionRef.current || activeMarketRef.current !== currentMarket) return;
            console.error("Error loading recommendations in context:", err);
            setRecsError(err.message || "Failed to fetch data");
        } finally {
            if (recommendationsInFlightRef.current?.key === inFlightKey) {
                recommendationsInFlightRef.current = null;
            }
            if (reqVersion === recommendationsReqVersionRef.current) {
                setRecsLoading(false);
            }
        }
        })();
        recommendationsInFlightRef.current = { key: inFlightKey, promise: runPromise };
        return runPromise;
    }, [supabase, user?.id, setRecommendations]);

    // React to global market switcher events from Header/Navbar before child effects run.
    useIsomorphicLayoutEffect(() => {
        if (typeof window === "undefined") return;

        const applyMarketSwitch = (nextMarket: ActiveMarket) => {
            if (nextMarket === activeMarketRef.current) return;
            activeMarketRef.current = nextMarket;
            setActiveMarket(nextMarket);
            if (abortRef.current) {
                abortRef.current.abort();
                abortRef.current = null;
                setLoading(false);
            }
            setAiScanner(prev => ({
                ...prev,
                country: countryForMarket(nextMarket),
                results: [],
                hasScanned: false,
                selected: null,
                detailData: null,
                progress: { current: 0, total: 0 },
            }));
            recommendationsReqVersionRef.current += 1;
            recommendationsInFlightRef.current = null;
            recommendationsMarketRef.current = nextMarket;
            recommendationsLoadedAtRef.current = 0;
            setRecommendations([]);
            setRecsError(null);
            if (loadedLandingRef.current !== null) {
                void loadRecommendations(
                    loadedLandingRef.current,
                    true,
                    loadedLimitRef.current
                );
            }
        };

        const storedMarket = readStoredMarket();
        if (storedMarket !== activeMarketRef.current) {
            applyMarketSwitch(storedMarket);
        }

        const handleMarketChange = (event: Event) => {
            const custom = event as CustomEvent<any>;
            const detailMarket = normalizeMarketValue(
                typeof custom?.detail === "string" ? custom.detail : custom?.detail?.market
            );
            applyMarketSwitch(detailMarket ?? readStoredMarket());
        };

        const handleStorageChange = (event: StorageEvent) => {
            if (event.key === MARKET_STORAGE_KEY) {
                applyMarketSwitch(normalizeMarketValue(event.newValue) ?? "egx");
            }
        };

        window.addEventListener(MARKET_CHANGE_EVENT, handleMarketChange);
        window.addEventListener("storage", handleStorageChange);
        return () => {
            window.removeEventListener(MARKET_CHANGE_EVENT, handleMarketChange);
            window.removeEventListener("storage", handleStorageChange);
        };
    }, [loadRecommendations, setRecommendations]);

    // Recommendations are produced by the daily job and served through the
    // API cache. Do not keep a Supabase Realtime subscription here: every scan
    // result event would trigger a full recommendations query and increase
    // egress without changing the daily snapshot.
    useRefreshOnVisibility(() => {
        if (
            loadedLandingRef.current !== null &&
            Date.now() - recommendationsLoadedAtRef.current >= RECOMMENDATIONS_FRESH_MS
        ) {
            return loadRecommendations(loadedLandingRef.current, true, loadedLimitRef.current);
        }
    }, Boolean(user));

    const value = useMemo(() => ({
        state,
        setAiScanner,
        loading,
        error,
        runAiScan,
        stopAiScan,
        clearAiScannerView,
        restoreLastAiScan,
        resetAiScanner,
        fetchScanHistory,
        fetchScanResults,
        fetchLatestScanForModel,
        refreshScanPerformance,
        saveCurrentScan,
        saveSelectedResults,
        toggleResultPublicStatus,
        bulkUpdatePublicStatus,
        fetchPublicScanDates,
        fetchScanResultsByDate,
        fetchGlobalModelStats,
        updateResultStatus,
        fetchPublishedResults,
        activeMarket,
        recommendations,
        recsLoading,
        recsError,
        loadRecommendations,
    }), [state, loading, error, runAiScan, stopAiScan, clearAiScannerView, restoreLastAiScan, resetAiScanner, fetchScanHistory, fetchScanResults, fetchLatestScanForModel, refreshScanPerformance, saveCurrentScan, saveSelectedResults, toggleResultPublicStatus, bulkUpdatePublicStatus, fetchPublicScanDates, fetchScanResultsByDate, fetchGlobalModelStats, updateResultStatus, fetchPublishedResults, activeMarket, recommendations, recsLoading, recsError, loadRecommendations]);

    return <AIScannerContext.Provider value={value}>{children}</AIScannerContext.Provider>;
};

export const useAIScanner = () => {
    const context = useContext(AIScannerContext);
    if (!context) throw new Error("useAIScanner must be used within an AIScannerProvider");
    return context;
};
