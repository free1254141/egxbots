import { getSupabaseServiceClient } from "@/lib/supabase/route-data";
import crypto from "crypto";
import {
  calculateScannerTradePlan,
  formatTelegramTradePlanSnippet,
  SCANNER_SLIPPAGE_PCT,
  isCountedScannerOutcome,
  TrackedScannerSignal,
  ScannerSignalsKPIs,
} from "@/lib/scannerTradePlan";

export interface ScannerPreferences {
  volume_surge: boolean;
  breakout: boolean;
  rsi_oversold: boolean;
  portfolio_watchlist: boolean;
  disclosures: boolean;
}

export interface AdminScannerConfig {
  is_active: boolean;
  interval_minutes: number;
  market_hours_only: boolean;
  scanners_enabled: {
    volume_surge: boolean;
    breakout: boolean;
    rsi_oversold: boolean;
    portfolio_watchlist: boolean;
    disclosures: boolean;
  };
  last_scan?: {
    timestamp: string;
    duration_ms: number;
    total_symbols_scanned: number;
    /** Price provider and its data delay. TradingView EGX is ~15 minutes behind. */
    provider?: string;
    update_mode?: string;
    data_delay_seconds?: number;
    price_as_of?: string;
    data_source?: string;
    stage_results: {
      volume_surge: Array<{ symbol: string; close: number; change_pct: number; r_vol: number }>;
      breakout: Array<{ symbol: string; close: number; change_pct: number; r_vol: number }>;
      rsi_oversold: Array<{ symbol: string; close: number; rsi_14: number; change_pct: number }>;
      disclosures: Array<{ id: string; title: string; symbol?: string; published_at?: string }>;
    };
    alerts_dispatched: number;
  };
  sent_today?: {
    date: string;
    sent_keys: string[];
  };
  history?: Array<{
    timestamp: string;
    duration_ms: number;
    volume_count: number;
    breakout_count: number;
    oversold_count: number;
    disclosures_count: number;
    recipients_count: number;
    triggered_by: string;
    stage_results?: {
      volume_surge: Array<{ symbol: string; close: number; change_pct: number; r_vol: number }>;
      breakout: Array<{ symbol: string; close: number; change_pct: number; r_vol: number }>;
      rsi_oversold: Array<{ symbol: string; close: number; rsi_14: number; change_pct: number }>;
      disclosures: Array<{ id: string; title: string; symbol?: string; published_at?: string }>;
    };
  }>;
  active_signals?: TrackedScannerSignal[];
  closed_signals?: TrackedScannerSignal[];
  signals_kpis?: ScannerSignalsKPIs;
}

export const DEFAULT_ADMIN_CONFIG: AdminScannerConfig = {
  is_active: true,
  interval_minutes: 15,
  market_hours_only: true,
  scanners_enabled: {
    volume_surge: true,
    breakout: true,
    rsi_oversold: true,
    portfolio_watchlist: true,
    disclosures: true,
  },
  sent_today: {
    date: "",
    sent_keys: [],
  },
  history: [],
  active_signals: [],
  closed_signals: [],
};

const BOT_STATE_KEY = "scanner_alerts";
export const VIP_CHANNEL_CHAT_ID =
  process.env.TELEGRAM_PRO_CHAT_ID || process.env.VIP_CHANNEL_CHAT_ID || "-1003906516349";
export const FREE_CHANNEL_CHAT_ID =
  process.env.TELEGRAM_FREE_CHAT_ID || process.env.TELEGRAM_CHAT_ID || "-1002083067817_153";

export function getCairoNow() {
  const now = new Date();
  const cairoStr = now.toLocaleString("en-US", { timeZone: "Africa/Cairo" });
  const cairoDate = new Date(cairoStr);
  const day = cairoDate.getDay(); // 0 is Sunday, 4 is Thursday
  const hour = cairoDate.getHours();
  const minute = cairoDate.getMinutes();
  const totalMin = hour * 60 + minute;
  // Sunday (0) to Thursday (4)
  const isTradingDay = day >= 0 && day <= 4;
  // EGX hours: 10:00 to 14:35
  const isTradingHours = isTradingDay && totalMin >= 10 * 60 && totalMin <= 14 * 60 + 35;
  const timeStr = `${String(hour).padStart(2, "0")}:${String(minute).padStart(2, "0")}`;
  const dateStr = `${cairoDate.getFullYear()}-${String(cairoDate.getMonth() + 1).padStart(2, "0")}-${String(
    cairoDate.getDate()
  ).padStart(2, "0")}`;

  return { day, hour, minute, totalMin, isTradingDay, isTradingHours, timeStr, dateStr };
}

export async function getAdminConfig(client?: any): Promise<AdminScannerConfig> {
  const serviceClient = client || getSupabaseServiceClient();
  try {
    const { data } = await serviceClient
      .from("bot_states")
      .select("state")
      .eq("bot_id", BOT_STATE_KEY)
      .maybeSingle();

    if (data?.state) {
      return {
        ...DEFAULT_ADMIN_CONFIG,
        ...data.state,
        scanners_enabled: {
          ...DEFAULT_ADMIN_CONFIG.scanners_enabled,
          ...(data.state?.scanners_enabled || {}),
        },
        sent_today: data.state?.sent_today || { date: "", sent_keys: [] },
        history: data.state?.history || [],
        active_signals: data.state?.active_signals || [],
        closed_signals: data.state?.closed_signals || [],
        signals_kpis: data.state?.signals_kpis || undefined,
      };
    }
  } catch (err) {
    console.warn("Error fetching admin scanner config:", err);
  }
  return DEFAULT_ADMIN_CONFIG;
}

export async function saveAdminConfig(_config: AdminScannerConfig, _client?: any): Promise<never> {
  throw new Error("Legacy unfenced scanner writes disabled; use the HF admin settings endpoint");
}

function escapeHtml(str: string): string {
  return str
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

/** Send individual Telegram message with fallback to relay URL */
export async function sendTelegramAlert(chatId: string | number, text: string): Promise<boolean> {
  const token = (process.env.ARTORO_AI_BOT || process.env.TELEGRAM_BOT_TOKEN)?.trim();
  if (!token || !chatId) {
    console.warn(`[SCANNER_ALERTS] Missing bot token or chatId: token=${Boolean(token)}, chatId=${chatId}`);
    return false;
  }

  let targetChatId: string | number = chatId;
  let targetThreadId: number | undefined = undefined;
  if (typeof chatId === "string" && !chatId.startsWith("@") && chatId.includes("_")) {
    const [c, t] = chatId.split("_", 2);
    targetChatId = c;
    if (t && !isNaN(Number(t))) {
      targetThreadId = Number(t);
    }
  }

  const relayUrl = (process.env.TELEGRAM_RELAY_URL || "https://api.telegram.org").replace(/\/$/, "");
  const payload: any = {
    chat_id: targetChatId,
    text,
    parse_mode: "HTML",
    disable_web_page_preview: true,
  };
  if (targetThreadId !== undefined) {
    payload.message_thread_id = targetThreadId;
  }

  for (const base of [relayUrl, "https://api.telegram.org"]) {
    try {
      const res = await fetch(`${base}/bot${token}/sendMessage`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
        cache: "no-store",
        signal: AbortSignal.timeout(8000),
      });
      const data = await res.json().catch(() => ({}));
      if (res.ok && data?.ok) return true;
      console.warn(`[SCANNER_ALERTS] Telegram send failed from ${base}:`, data?.description || res.statusText);
      const desc = String(data?.description || "").toLowerCase();
      if (desc.includes("can't parse") || desc.includes("parse_mode") || desc.includes("entities")) {
        const fallbackPayload: any = { ...payload, text: text.replace(/<[^>]+>/g, "") };
        delete fallbackPayload.parse_mode;
        const retryRes = await fetch(`${base}/bot${token}/sendMessage`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(fallbackPayload),
          cache: "no-store",
          signal: AbortSignal.timeout(8000),
        });
        const retryData = await retryRes.json().catch(() => ({}));
        if (retryRes.ok && retryData?.ok) return true;
      }
      if (base === relayUrl) continue;
    } catch (err: any) {
      console.warn(`[SCANNER_ALERTS] Telegram send exception from ${base}:`, err?.message || err);
      if (base === relayUrl) continue;
    }
  }
  return false;
}

function countTradingDaysBetween(entryDate?: string, currentDate?: string): number {
  if (!entryDate || !currentDate) return 1;
  try {
    const startMs = Date.parse(`${entryDate}T00:00:00Z`);
    const endMs = Date.parse(`${currentDate}T00:00:00Z`);
    if (Number.isFinite(startMs) && Number.isFinite(endMs) && endMs >= startMs) {
      let count = 0;
      let cur = new Date(startMs);
      const end = new Date(endMs);
      while (cur <= end) {
        const d = cur.getUTCDay();
        if (d >= 0 && d <= 4) count++;
        cur.setUTCDate(cur.getUTCDate() + 1);
      }
      return Math.max(1, count);
    }
  } catch {}
  return 1;
}

export async function sendTelegramAlertWithReceipt(chatId: string | number, text: string): Promise<{ ok: boolean; messageId?: number }> {
  const token = (process.env.ARTORO_AI_BOT || process.env.TELEGRAM_BOT_TOKEN)?.trim();
  if (!token || !chatId) {
    console.warn(`[SCANNER_ALERTS] Missing bot token or chatId: token=${Boolean(token)}, chatId=${chatId}`);
    return { ok: false };
  }

  let targetChatId: string | number = chatId;
  let targetThreadId: number | undefined = undefined;
  if (typeof chatId === "string" && !chatId.startsWith("@") && chatId.includes("_")) {
    const [c, t] = chatId.split("_", 2);
    targetChatId = c;
    if (t && !isNaN(Number(t))) {
      targetThreadId = Number(t);
    }
  }

  const relayUrl = (process.env.TELEGRAM_RELAY_URL || "https://api.telegram.org").replace(/\/$/, "");
  const payload: any = {
    chat_id: targetChatId,
    text,
    parse_mode: "HTML",
    disable_web_page_preview: true,
  };
  if (targetThreadId !== undefined) {
    payload.message_thread_id = targetThreadId;
  }

  for (const base of [relayUrl, "https://api.telegram.org"]) {
    try {
      const res = await fetch(`${base}/bot${token}/sendMessage`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
        cache: "no-store",
        signal: AbortSignal.timeout(8000),
      });
      const data = await res.json().catch(() => ({}));
      if (res.ok && data?.ok) {
        return { ok: true, messageId: data.result?.message_id };
      }
      const desc = String(data?.description || "").toLowerCase();
      if (desc.includes("can't parse") || desc.includes("parse_mode") || desc.includes("entities")) {
        const fallbackPayload: any = { ...payload, text: text.replace(/<[^>]+>/g, "") };
        delete fallbackPayload.parse_mode;
        const retryRes = await fetch(`${base}/bot${token}/sendMessage`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(fallbackPayload),
          cache: "no-store",
          signal: AbortSignal.timeout(8000),
        });
        const retryData = await retryRes.json().catch(() => ({}));
        if (retryRes.ok && retryData?.ok) {
          return { ok: true, messageId: retryData.result?.message_id };
        }
      }
      if (base === relayUrl) continue;
    } catch (err: any) {
      if (base === relayUrl) continue;
    }
  }
  return { ok: false };
}

async function acquireDispatchSlot(
  client: any,
  chatId: string | number,
  dateStr: string,
  symbols: string[],
  category: string = "intraday_scan",
  cooldownSeconds: number = 300,
  forceBypass: boolean = false
): Promise<{ allowed: boolean; dispatchId?: string }> {
  if (forceBypass) return { allowed: true };
  try {
    const cleanChat = String(chatId).trim().split("_")[0];
    const sortedSyms = Array.from(new Set(symbols.map((s) => s.toUpperCase()))).sort();
    const batchRaw = `${cleanChat}_${dateStr}_${category}_${sortedSyms.join(",")}`;
    const batchHash = crypto.createHash("sha256").update(batchRaw).digest("hex").slice(0, 16);
    const serviceClient = client || getSupabaseServiceClient();
    const { data, error } = await serviceClient.rpc("acquire_scanner_dispatch_lock", {
      p_chat_id: cleanChat,
      p_date: dateStr,
      p_batch_hash: batchHash,
      p_symbols: sortedSyms,
      p_category: category,
      p_worker: "vercel",
      p_cooldown_seconds: cooldownSeconds,
    });
    if (error) {
      console.warn("[SCANNER_LOCK_TS] acquire_scanner_dispatch_lock error:", error);
      return { allowed: true };
    }
    if (data && typeof data === "object") {
      if (data.allowed === true) {
        return { allowed: true, dispatchId: data.dispatch_id };
      } else {
        console.info(`[SCANNER_LOCK_TS] Blocked duplicate dispatch: ${data.reason} (${category}: ${sortedSyms.join(",")})`);
        return { allowed: false };
      }
    }
  } catch (err) {
    console.warn("[SCANNER_LOCK_TS] acquireDispatchSlot exception:", err);
  }
  return { allowed: true };
}

async function confirmDispatchSlot(client: any, dispatchId?: string, messageId?: number) {
  if (!dispatchId) return;
  try {
    const serviceClient = client || getSupabaseServiceClient();
    await serviceClient.rpc("confirm_scanner_dispatch", {
      p_dispatch_id: dispatchId,
      p_message_id: messageId || null,
    });
  } catch (err) {
    console.warn("[SCANNER_LOCK_TS] confirmDispatchSlot error:", err);
  }
}

async function releaseDispatchSlot(client: any, dispatchId?: string) {
  if (!dispatchId) return;
  try {
    const serviceClient = client || getSupabaseServiceClient();
    await serviceClient.rpc("delete_pending_dispatch", {
      p_dispatch_id: dispatchId,
    });
  } catch (err) {
    console.warn("[SCANNER_LOCK_TS] releaseDispatchSlot error:", err);
  }
}

export interface RunScannerOptions {
  trigger?: string;
  forceMarketHours?: boolean;
  forceDispatch?: boolean;
  singleRecipientChatId?: string | number;
}

export async function executeScannerEngine(_options: RunScannerOptions = {}): Promise<never> {
  throw new Error("Legacy EGX scanner execution disabled; use the fenced Python backend");
}
