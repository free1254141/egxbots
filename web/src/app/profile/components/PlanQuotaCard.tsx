"use client";

import { useEffect, useState, useCallback, useRef } from "react";
import Link from "next/link";
import { useLanguage } from "@/contexts/LanguageContext";
import { useAuth } from "@/contexts/AuthContext";
import { broadcastEntitlements } from "@/lib/entitlements";
import { fetchUserQuotaCached } from "@/lib/user-quota-client";
import { hfAuthFetch } from "@/lib/hf-browser-client";
import { getTrialDeviceFingerprint, notifyTrialActivationError } from "@/lib/device-fingerprint";
import { triggerTrialSuccessModal } from "@/lib/trial-onboarding";
import {
  Zap,
  MessageSquare,
  BarChart3,
  Crown,
  RefreshCw,
  Loader2,
  ArrowRight,
  ShieldCheck,
  Calendar,
  AlertCircle,
  CheckCircle2,
  Clock,
  ChevronDown,
  ChevronUp,
} from "lucide-react";

interface QuotaData {
  ok: boolean;
  plan: {
    id: string;
    label: string;
    is_pro: boolean;
    has_chat_pro?: boolean;
    has_vip_access?: boolean;
    is_lifetime?: boolean;
    status: string;
    current_period_end: string | null;
    created_at: string | null;
    is_founding_member?: boolean;
    founding_member_number?: number | null;
    is_trial?: boolean;
    trial_eligible?: boolean;
    bonus_credits?: number;
    telegram_linked?: boolean;
  };
  quota: {
    chat_messages: {
      used: number;
      limit: number;
      remaining: number;
      percent: number;
      period?: "daily" | "monthly" | "lifetime";
    };
    portfolio_stocks: {
      used: number;
      limit: number;
      remaining: number;
      percent: number;
    };
    signals: {
      delay_days: number;
      is_instant: boolean;
    };
  };
}

interface Props {
  refreshTrigger?: number;
  onQuotaLoaded?: (data: QuotaData) => void;
  hideCollapseToggle?: boolean;
}

export default function PlanQuotaCard({ refreshTrigger = 0, onQuotaLoaded, hideCollapseToggle = false }: Props) {
  const { language } = useLanguage();
  const { user } = useAuth();
  const userId = user?.id ?? null;
  const isAr = language === "ar";

  const [data, setData] = useState<QuotaData | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const lastReturnSyncRef = useRef<number>(0);

  const [isCollapsed, setIsCollapsed] = useState<boolean>(() => {
    if (typeof window !== "undefined") {
      try {
        return localStorage.getItem("egx_profile_plan_collapsed") === "true";
      } catch {
        return false;
      }
    }
    return false;
  });

  const toggleCollapse = () => {
    setIsCollapsed((prev) => {
      const next = !prev;
      try {
        localStorage.setItem("egx_profile_plan_collapsed", String(next));
      } catch {}
      return next;
    });
  };
  const effectiveCollapsed = hideCollapseToggle ? false : isCollapsed;

  const fetchQuota = useCallback(async (isSilent = false, fromBroadcast = false, forceRefresh = false) => {
    if (!isSilent) setRefreshing(true);
    try {
      const shouldForce = fromBroadcast || forceRefresh || refreshTrigger > 0;
      const json = userId
        ? await fetchUserQuotaCached(userId, { force: shouldForce })
        : await hfAuthFetch("/api/user/quota", { cache: "no-store" }, { requireToken: true })
            .then((res) => (res.ok ? res.json() : null))
            .catch(() => null);
      if (json?.ok) {
        setData(json);
        onQuotaLoaded?.(json);
        if (!fromBroadcast && json.plan?.is_pro === true) {
          try {
            const hasChatPro = json.plan?.has_chat_pro ?? json.plan?.id !== "vip_only";
            if (
              localStorage.getItem("egx_pro_active") !== "true" ||
              localStorage.getItem("egx_chat_pro_active") !== String(hasChatPro)
            ) {
              broadcastEntitlements(true, hasChatPro);
            }
          } catch {}
        }
      }
    } catch (e) {
      console.error("[PlanQuotaCard] fetch error:", e);
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, [onQuotaLoaded, refreshTrigger, userId]);

  useEffect(() => {
    fetchQuota();
    const handleUpdate = () => { void fetchQuota(false, true); };
    const handleStorage = (e: StorageEvent) => {
      if (e.key === "egx_entitlements_timestamp" || e.key === "egx_pro_active") {
        void fetchQuota(false, true);
      }
    };
    const handleReturnSync = () => {
      if (typeof document !== "undefined" && document.visibilityState === "hidden") return;
      const now = Date.now();
      if (now - lastReturnSyncRef.current < 4000) return;
      lastReturnSyncRef.current = now;
      void fetchQuota(true, false, true);
    };
    window.addEventListener("egx:entitlements-updated", handleUpdate);
    window.addEventListener("egx:chat-quota-updated", handleUpdate);
    window.addEventListener("storage", handleStorage);
    window.addEventListener("focus", handleReturnSync);
    document.addEventListener("visibilitychange", handleReturnSync);
    return () => {
      window.removeEventListener("egx:entitlements-updated", handleUpdate);
      window.removeEventListener("egx:chat-quota-updated", handleUpdate);
      window.removeEventListener("storage", handleStorage);
      window.removeEventListener("focus", handleReturnSync);
      document.removeEventListener("visibilitychange", handleReturnSync);
    };
  }, [fetchQuota, refreshTrigger]);

  if (loading) {
    return (
      <div className="neobrutal-card p-6 bg-white dark:bg-zinc-900 border-4 border-black dark:border-white shadow-[6px_6px_0px_rgba(0,0,0,1)] dark:shadow-[6px_6px_0px_rgba(255,255,255,1)] flex items-center justify-center min-h-[220px]">
        <Loader2 className="w-7 h-7 animate-spin text-emerald-500" />
      </div>
    );
  }

  const isPro = data?.plan?.is_pro ?? false;
  const chat = data?.quota?.chat_messages;
  const portfolio = data?.quota?.portfolio_stocks;
  const signals = data?.quota?.signals;

  const getProgressColor = (percent: number) => {
    if (percent >= 90) return "bg-red-500";
    if (percent >= 70) return "bg-amber-500";
    return "bg-emerald-500";
  };

  const formatDate = (isoStr: string | null) => {
    if (!isoStr) return "—";
    try {
      const d = new Date(isoStr);
      return d.toLocaleDateString(isAr ? "ar-EG" : "en-US", {
        year: "numeric",
        month: "short",
        day: "numeric",
      });
    } catch {
      return isoStr.slice(0, 10);
    }
  };

  return (
    <div
      className={`neobrutal-card min-w-0 p-4 sm:p-7 border-2 sm:border-4 border-black dark:border-white shadow-[6px_6px_0px_rgba(0,0,0,1)] dark:shadow-[6px_6px_0px_rgba(255,255,255,1)] relative transition-all ${
        isPro
          ? "bg-gradient-to-br from-emerald-50/80 via-white to-emerald-50/40 dark:from-emerald-950/20 dark:via-zinc-900 dark:to-emerald-950/10"
          : "bg-white dark:bg-zinc-900"
      }`}
    >
      {/* ── Top Header ── */}
      <div className={`flex flex-col sm:flex-row sm:items-center justify-between gap-4 transition-all ${
        effectiveCollapsed ? "mb-0 pb-0 border-b-0" : "border-b-4 border-black dark:border-zinc-800 pb-5 mb-6"
      }`}>
        <div className="flex items-start sm:items-center gap-3 min-w-0">
          <div
            className={`h-11 w-11 border-4 border-black dark:border-white flex items-center justify-center shadow-[3px_3px_0px_rgba(0,0,0,1)] dark:shadow-[3px_3px_0px_rgba(255,255,255,1)] shrink-0 ${
              isPro ? "bg-emerald-500 text-white" : "bg-zinc-800 text-white"
            }`}
          >
            {isPro ? <Crown className="h-6 w-6" /> : <Zap className="h-6 w-6" />}
          </div>
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="min-w-0 text-lg sm:text-2xl leading-snug font-black text-black dark:text-white uppercase tracking-tight">
                {isAr ? "الخطة والكوتا الحالية" : "Current Plan & Quota"}
              </h2>
              <span
                className={`text-xs font-black uppercase px-2.5 py-0.5 border-2 border-black dark:border-white shadow-[2px_2px_0px_rgba(0,0,0,1)] dark:shadow-[2px_2px_0px_rgba(255,255,255,1)] ${
                  data?.plan?.is_lifetime
                    ? "bg-purple-600 text-yellow-300"
                    : data?.plan?.is_trial
                    ? "bg-[#FFE600] text-black"
                    : isPro
                    ? "bg-emerald-500 text-white"
                    : "bg-zinc-200 dark:bg-zinc-700 text-zinc-800 dark:text-zinc-100"
                }`}
              >
                {data?.plan?.is_lifetime
                  ? "LIFETIME VIP 👑"
                  : data?.plan?.is_trial
                  ? (isAr ? "تجربة PRO مجانية ⚡" : "PRO TRIAL ⚡")
                  : data?.plan?.id === "chat_only"
                  ? "AI CHAT PRO"
                  : data?.plan?.id === "vip_only"
                  ? "VIP RADAR"
                  : isPro
                  ? "PRO"
                  : isAr
                  ? "مجاني"
                  : "FREE"}
              </span>
              {data?.plan?.is_founding_member && (
                <span className="text-[10px] font-black uppercase px-2 py-0.5 border-2 border-black bg-gradient-to-r from-amber-400 to-[#FFE600] text-black shadow-[2px_2px_0px_rgba(0,0,0,1)] flex items-center gap-1">
                  ⭐ {isAr ? `مؤسس #${data.plan.founding_member_number || ""}` : `FOUNDER #${data.plan.founding_member_number || ""}`}
                </span>
              )}
              {effectiveCollapsed && (
                <span className="border-2 border-black dark:border-white bg-zinc-200 dark:bg-zinc-800 text-zinc-700 dark:text-zinc-300 px-2 py-0.5 text-[10px] font-black uppercase tracking-wider shadow-[1px_1px_0px_rgba(0,0,0,1)]">
                  {isAr ? "مطوية" : "Collapsed"}
                </span>
              )}
            </div>
            {!effectiveCollapsed ? (
              <p className="text-xs font-bold text-zinc-500 dark:text-zinc-400 mt-0.5">
                {data?.plan?.is_lifetime
                  ? isAr
                    ? "عضوية مدى الحياة نشطة للأبد (بدون تجديد أو انتهاء)"
                    : "Permanent lifetime membership (never expires)"
                  : data?.plan?.is_trial
                  ? isAr
                    ? `فترة تجريبية مجانية لـ Pro نشطة حتى ${data?.plan?.current_period_end ? formatDate(data.plan.current_period_end) : "3 أيام"} (كامل ميزات VIP والشات والإسكانر)`
                    : `Active Pro trial until ${data?.plan?.current_period_end ? formatDate(data.plan.current_period_end) : "3 days"} (all VIP features unlocked)`
                  : data?.plan?.id === "chat_only"
                  ? isAr
                    ? "اشتراك الشات الذكي فقط (350 استفساراً + Vision AI + المحفظة والأتمتة، بدون قناة VIP)"
                    : "Active AI Chat Pro subscription (350 queries + Vision AI + automations, excludes VIP channel)"
                  : data?.plan?.id === "vip_only"
                  ? isAr
                    ? "اشتراك رادار تليجرام VIP فقط (قناة التنبيهات اللحظية وإزالة تأخير الموقع)"
                    : "Active VIP Radar subscription (instant Telegram alerts & zero site delay)"
                  : isPro
                  ? isAr
                    ? "اشتراك الباقة الشاملة Pro نشط مع كامل الصلاحيات"
                    : "Active Pro Full Bundle subscription with full access"
                  : isAr
                  ? "خطة مجانية بميزات واستخدام محدد"
                  : "Free plan with limited usage"}
              </p>
            ) : (
              <div className="flex flex-wrap items-center gap-2 text-xs font-bold mt-1 text-zinc-600 dark:text-zinc-400">
                <span>
                  {isAr ? "الكوتا المستهلكة:" : "Quota Used:"}{" "}
                  <b className="font-mono text-black dark:text-white font-black">{chat?.used ?? 0} / {chat?.limit ?? 10}</b> ({chat?.percent ?? 0}%)
                </span>
                <span>•</span>
                <span>
                  {isAr ? "أسهم المحفظة:" : "Portfolio:"}{" "}
                  <b className="font-mono text-black dark:text-white">{portfolio?.used ?? 0} / {portfolio?.limit ?? 10}</b>
                </span>
                {data?.plan?.current_period_end && !data?.plan?.is_lifetime && (
                  <>
                    <span>•</span>
                    <span>{isAr ? "التجديد:" : "Renews:"} <b className="text-black dark:text-white">{formatDate(data.plan.current_period_end)}</b></span>
                  </>
                )}
              </div>
            )}
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2 self-stretch sm:self-auto">
          <button
            onClick={() => fetchQuota(false, false, true)}
            disabled={refreshing}
            title={isAr ? "تحديث الاستخدام" : "Refresh usage"}
            className="h-9 px-3 border-2 border-black dark:border-white bg-white dark:bg-zinc-800 hover:bg-zinc-100 dark:hover:bg-zinc-700 text-black dark:text-white font-black text-xs flex items-center gap-1.5 shadow-[2px_2px_0px_rgba(0,0,0,1)] dark:shadow-[2px_2px_0px_rgba(255,255,255,1)] active:translate-x-[1px] active:translate-y-[1px] active:shadow-none transition-all disabled:opacity-50"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${refreshing ? "animate-spin" : ""}`} />
            {isAr ? "تحديث" : "Refresh"}
          </button>

          {!isPro && data?.plan?.trial_eligible && (
            <button
              type="button"
              onClick={async () => {
                try {
                  const device_fp = await getTrialDeviceFingerprint();
                  const res = await fetch("/api/subscription/trial", {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({ device_fp }),
                  });
                  const body = await res.json();
                  if (res.ok && body?.success) {
                    broadcastEntitlements(true);
                    void fetchQuota(true);
                    triggerTrialSuccessModal({
                      invite_link: body.invite_link,
                      expires_at: body.expires_at,
                      telegram_sent: body.telegram_sent,
                    });
                  } else {
                    notifyTrialActivationError(body, isAr, user?.id);
                  }
                } catch {}
              }}
              className="h-9 px-3.5 border-2 border-black dark:border-white bg-[#FFE600] hover:bg-amber-300 text-black font-black text-xs flex items-center gap-1.5 uppercase tracking-wider shadow-[2px_2px_0px_rgba(0,0,0,1)] active:translate-x-[1px] active:translate-y-[1px] active:shadow-none transition-all cursor-pointer"
            >
              <Zap className="w-3.5 h-3.5 text-black" />
              {isAr ? "جرّب Pro مجاناً (3 أيام) ⚡" : "Try Pro Free (3 Days) ⚡"}
            </button>
          )}
          {!isPro && (
            <Link
              href="/pricing"
              className="h-9 px-3.5 border-2 border-black dark:border-white bg-emerald-500 hover:bg-emerald-600 text-white font-black text-xs flex items-center gap-1.5 uppercase tracking-wider shadow-[2px_2px_0px_rgba(0,0,0,1)] active:translate-x-[1px] active:translate-y-[1px] active:shadow-none transition-all"
              prefetch={false}
            >
              <Crown className="w-3.5 h-3.5" />
              {isAr ? "ترقية إلى Pro" : "Upgrade to Pro"}
              <ArrowRight className="w-3 h-3 rtl:rotate-180" />
            </Link>
          )}

          {!hideCollapseToggle && (
            <button
              type="button"
              onClick={toggleCollapse}
              className={`h-9 px-3 border-2 border-black dark:border-white font-black text-xs uppercase tracking-wider flex items-center gap-1.5 shadow-[2px_2px_0px_rgba(0,0,0,1)] active:translate-x-[1px] active:translate-y-[1px] active:shadow-none transition-all ${
                effectiveCollapsed
                  ? "bg-[#FFE600] text-black hover:bg-amber-300"
                  : "bg-zinc-200 dark:bg-zinc-800 text-black dark:text-white hover:bg-zinc-300 dark:hover:bg-zinc-700"
              }`}
              title={effectiveCollapsed ? (isAr ? "عرض تفاصيل الخطة" : "Expand Plan") : (isAr ? "طي السيكشن" : "Collapse Section")}
            >
              {effectiveCollapsed ? (
                <>
                  <ChevronDown className="w-3.5 h-3.5" />
                  <span>{isAr ? "عرض الخطة" : "Expand"}</span>
                </>
              ) : (
                <>
                  <ChevronUp className="w-3.5 h-3.5" />
                  <span>{isAr ? "طي السيكشن" : "Collapse"}</span>
                </>
              )}
            </button>
          )}
        </div>
      </div>

      {!effectiveCollapsed && (
        <>

      {/* ── Quota Metrics Grid ── */}
      <div className="grid grid-cols-1 md:grid-cols-3 gap-5">
        {/* Metric 1: Chatbot Messages */}
        <div className="p-4 border-2 border-black dark:border-white bg-zinc-50 dark:bg-zinc-800/60 flex flex-col justify-between space-y-3">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2">
              <div className="p-1.5 bg-blue-100 dark:bg-blue-900/40 text-blue-600 dark:text-blue-400 border border-black dark:border-white">
                <MessageSquare className="w-4 h-4" />
              </div>
              <span className="text-xs font-black uppercase text-zinc-700 dark:text-zinc-200">
                {isAr ? "رسائل الشات بوت" : "AI Chatbot"}
              </span>
            </div>
            <span className="text-xs font-bold text-zinc-500 dark:text-zinc-400">
              {chat?.period === "lifetime"
                ? isAr ? "إجمالي (مرة واحدة)" : "Lifetime (One-time)"
                : chat?.period === "daily"
                ? isAr ? "يوميًا" : "Daily"
                : isAr ? "شهريًا" : "Monthly"}
            </span>
          </div>

          <div>
            <div className="flex items-baseline justify-between mb-1.5">
              <span className="text-2xl font-black text-black dark:text-white">
                {chat?.used ?? 0}
                <span className="text-sm font-bold text-zinc-500 dark:text-zinc-400">
                  {" "}/ {chat?.limit ?? 10}
                </span>
              </span>
              <span className="text-xs font-black text-zinc-600 dark:text-zinc-300">
                {chat?.percent ?? 0}%
              </span>
            </div>

            {/* Progress bar */}
            <div className="w-full h-3 border-2 border-black dark:border-white bg-zinc-200 dark:bg-zinc-700 overflow-hidden">
              <div
                className={`h-full transition-all duration-500 ${getProgressColor(
                  chat?.percent ?? 0
                )}`}
                style={{ width: `${Math.min(100, chat?.percent ?? 0)}%` }}
              />
            </div>
          </div>

          <div className="text-[11px] font-bold text-zinc-500 dark:text-zinc-400 flex items-center justify-between">
            <span>{isAr ? "المتبقي:" : "Remaining:"}</span>
            <span className="font-black text-black dark:text-white">
              {chat?.remaining ?? 0} {isAr ? "رسالة" : "msgs"}
            </span>
          </div>
        </div>

        {/* Metric 2: Portfolio Stocks */}
        <div className="p-4 border-2 border-black dark:border-white bg-zinc-50 dark:bg-zinc-800/60 flex flex-col justify-between space-y-3">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2">
              <div className="p-1.5 bg-emerald-100 dark:bg-emerald-900/40 text-emerald-600 dark:text-emerald-400 border border-black dark:border-white">
                <BarChart3 className="w-4 h-4" />
              </div>
              <span className="text-xs font-black uppercase text-zinc-700 dark:text-zinc-200">
                {isAr ? "أسهم المحفظة" : "Portfolio Stocks"}
              </span>
            </div>
            <span className="text-xs font-bold text-zinc-500 dark:text-zinc-400">
              {isAr ? "نشطة" : "Active"}
            </span>
          </div>

          <div>
            <div className="flex items-baseline justify-between mb-1.5">
              <span className="text-2xl font-black text-black dark:text-white">
                {portfolio?.used ?? 0}
                <span className="text-sm font-bold text-zinc-500 dark:text-zinc-400">
                  {" "}/ {portfolio?.limit ?? 5}
                </span>
              </span>
              <span className="text-xs font-black text-zinc-600 dark:text-zinc-300">
                {portfolio?.percent ?? 0}%
              </span>
            </div>

            {/* Progress bar */}
            <div className="w-full h-3 border-2 border-black dark:border-white bg-zinc-200 dark:bg-zinc-700 overflow-hidden">
              <div
                className={`h-full transition-all duration-500 ${getProgressColor(
                  portfolio?.percent ?? 0
                )}`}
                style={{ width: `${Math.min(100, portfolio?.percent ?? 0)}%` }}
              />
            </div>
          </div>

          <div className="text-[11px] font-bold text-zinc-500 dark:text-zinc-400 flex items-center justify-between">
            <span>{isAr ? "السعة الشاغرة:" : "Available slots:"}</span>
            <span className="font-black text-black dark:text-white">
              {portfolio?.remaining ?? 0} {isAr ? "سهم" : "stocks"}
            </span>
          </div>
        </div>

        {/* Metric 3: Signals Speed & Delay */}
        <div className="p-4 border-2 border-black dark:border-white bg-zinc-50 dark:bg-zinc-800/60 flex flex-col justify-between space-y-3">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2">
              <div
                className={`p-1.5 border border-black dark:border-white ${
                  isPro
                    ? "bg-amber-100 dark:bg-amber-900/40 text-amber-600 dark:text-amber-400"
                    : "bg-zinc-200 dark:bg-zinc-700 text-zinc-600 dark:text-zinc-300"
                }`}
              >
                <Zap className="w-4 h-4" />
              </div>
              <span className="text-xs font-black uppercase text-zinc-700 dark:text-zinc-200">
                {isAr ? "سرعة الإشارات" : "Signals Speed"}
              </span>
            </div>
            <span
              className={`text-[10px] font-black uppercase px-2 py-0.5 border ${
                isPro
                  ? "border-emerald-500 bg-emerald-100 dark:bg-emerald-950/60 text-emerald-700 dark:text-emerald-400"
                  : "border-zinc-400 bg-zinc-200 dark:bg-zinc-700 text-zinc-600 dark:text-zinc-300"
              }`}
            >
              {isPro ? (isAr ? "فورية" : "Instant") : isAr ? "متأخرة" : "Delayed"}
            </span>
          </div>

          <div>
            <div className="flex items-center gap-2">
              {isPro ? (
                <div className="flex items-center gap-2 text-emerald-600 dark:text-emerald-400">
                  <CheckCircle2 className="w-5 h-5" />
                  <span className="text-lg font-black text-black dark:text-white">
                    {isAr ? "إشارات يومية فورية" : "Daily instant signals"}
                  </span>
                </div>
              ) : (
                <div className="flex items-center gap-2 text-amber-600 dark:text-amber-400">
                  <Clock className="w-5 h-5 shrink-0" />
                  <span className="text-lg font-black text-black dark:text-white">
                    {isAr
                      ? `تأخير ${signals?.delay_days ?? 15} أيام`
                      : `${signals?.delay_days ?? 15} days delay`}
                  </span>
                </div>
              )}
            </div>
            <p className="text-xs font-bold text-zinc-500 dark:text-zinc-400 mt-1">
              {isPro
                ? isAr
                  ? "تحصل على التوصيات فور خروجها من النماذج"
                  : "Get recommendations the moment models generate them"
                : isAr
                ? "الترقية لـ Pro تزيل التأخير تماماً"
                : "Upgrade to Pro to remove all delay"}
            </p>
          </div>

          <div className="text-[11px] font-bold text-zinc-500 dark:text-zinc-400 flex items-center justify-between">
            <span>{isAr ? "الوصول للتحليلات:" : "Analytics access:"}</span>
            <span className="font-black text-black dark:text-white">
              {isPro ? (isAr ? "كامل ومتقدم" : "Full & Advanced") : isAr ? "أساسي" : "Basic"}
            </span>
          </div>
        </div>
      </div>

      {/* ── Pro / Lifetime Subscription Details Footer ── */}
      {isPro && (
        <div className="mt-5 pt-4 border-t-2 border-emerald-500/30 space-y-2">
          <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 text-xs font-bold text-zinc-600 dark:text-zinc-300">
            <div className="flex items-center gap-2">
              <Calendar className="w-4 h-4 text-emerald-600 dark:text-emerald-400" />
              <span>
                {data?.plan?.is_lifetime ? (
                  <>
                    {isAr ? "صلاحية الحساب:" : "Account Validity:"}{" "}
                    <strong className="text-purple-600 dark:text-purple-400 font-black">
                      {isAr ? "مدى الحياة للأبد (اشتراك دائم) 👑" : "Lifetime Forever (Permanent) 👑"}
                    </strong>
                  </>
                ) : (
                  <>
                    {isAr ? "تاريخ تجديد / انتهاء الاشتراك:" : "Renewal / Expiry date:"}{" "}
                    <strong className="text-black dark:text-white">
                      {formatDate(data?.plan?.current_period_end || null)}
                    </strong>
                  </>
                )}
              </span>
            </div>
            <span className="text-[11px] font-bold text-emerald-600 dark:text-emerald-400 flex items-center gap-1">
              <CheckCircle2 className="w-3.5 h-3.5" />
              {isAr ? "الاشتراك نشط ومفعل" : "Subscription is active"}
            </span>
          </div>

          {!data?.plan?.is_lifetime && data?.plan?.is_founding_member && (
            <div className="border border-amber-400/50 bg-amber-500/10 dark:bg-amber-950/20 p-2.5 rounded-none flex items-center justify-between gap-2 text-[11px] font-bold text-amber-900 dark:text-amber-300">
              <span className="flex items-center gap-1.5">
                <Clock className="w-3.5 h-3.5 text-amber-600 dark:text-amber-400 shrink-0" />
                <span>
                  {isAr 
                    ? "مهلة تجديد المؤسسين: تمنح 14 يوم سماح بعد تاريخ الانتهاء لتجديد اشتراكك بسعر المؤسسين المخفض مدى الحياة قبل تحويل الحساب للسعر الرسمي (150 ج.م)."
                    : "Founding member renewal window: 14 days after expiry to renew at your locked founders rate for life before regular 150 EGP pricing applies."}
                </span>
              </span>
              <Link 
                href="/pricing"
                className="shrink-0 px-2.5 py-1 bg-amber-400 hover:bg-amber-300 text-black font-black text-[10px] border border-black shadow-[1px_1px_0_0_#000] transition-transform active:translate-y-0.5"
                prefetch={false}
              >
                {isAr ? "تجديد الآن" : "Renew Now"}
              </Link>
            </div>
          )}
        </div>
      )}
        </>
      )}
    </div>
  );
}
