"use client";

import { useState, useEffect, useCallback } from "react";
import { ComposedChart, Bar, Area, Line, XAxis, YAxis, CartesianGrid, Tooltip as RechartsTooltip, ResponsiveContainer } from "recharts";
import {
    Users as UsersIcon,
    Search,
    RefreshCw,
    Trash2,
    Eye,
    Edit3,
    X,
    Save,
    ChevronLeft,
    ChevronRight,
    Bot,
    Crown,
    MessageSquare,
    Globe,
    Calendar,
    Shield,
    TrendingUp,
    Activity,
    UserPlus,
    BarChart3,
    PieChart,
    CheckCircle2,
    AlertCircle,
    SlidersHorizontal,
    ArrowUpRight,
    DollarSign,
    Clock,
    Target,
    Zap,
    Smartphone,
    Star,
} from "lucide-react";
import { toast } from "sonner";
import { useLanguage } from "@/contexts/LanguageContext";
import styles from "./UsersTab.module.css";
import RevenueDetailsModal from "./RevenueDetailsModal";
import TrialUsersModal, { type TrialUserItem } from "./TrialUsersModal";
import FoundersStatsModal from "./FoundersStatsModal";
import UsersEngagementModal from "./UsersEngagementModal";
import {
    ALL_CHART_LAYERS,
    buildCombinedDailyDataset,
    buildMonthlySubscribersAndRenewals,
    filterByTimeRange,
    type ChartLayerKey,
    type DailySatisfactionPoint,
} from "./user-chart-data";
import type { DailyActiveUsage, DailyChatUsage } from "@/lib/admin/user-analytics";

interface UserRow {
    id: string;
    email: string | null;
    username: string | null;
    display_name: string | null;
    avatar_url: string | null;
    language: string | null;
    telegram_chat_id: string | null;
    whatsapp_number: string | null;
    notification_channel: string | null;
    default_target_pct: number | string | null;
    default_stop_pct: number | string | null;
    custom_ai_rules: string | null;
    created_at: string;
    updated_at: string | null;
    subscription: { plan_id: string; status: string; current_period_end: string | null } | null;
    trial?: { started_at: string; expires_at: string } | null;
    payment_review_status?: "pending_review" | "reviewed" | "rejected" | null;
    bot_subscriptions: { service_type: string; notifications_enabled: boolean }[];
    bot_count: number;
    chat_quota?: {
        plan_type: "pro" | "trial" | "free";
        used: number;
        limit: number;
        remaining: number;
        window_start?: string;
        has_telegram?: boolean;
        has_bonus?: boolean;
    } | null;
}

interface UserDetail {
    profile: Record<string, any>;
    subscription: Record<string, any> | null;
    bot_subscriptions: Record<string, any>[];
    open_positions: Record<string, any>[];
    recent_scans: Record<string, any>[];
    usage?: {
        pageTrackingAvailable?: boolean;
        pageViews: number;
        uniquePages: number;
        topPages: { path: string; views: number; users: number }[];
        chatMessages: number;
        chatSessions: number;
        aiRequests: number;
        topIntents: { intent: string; count: number }[];
        lastActiveAt: string | null;
    };
    payments?: {
        attempts: number;
        successful: number;
        totalPaid: number;
        currency: string;
        recent: Record<string, any>[];
    };
}

interface UserStats {
    totalUsers: number;
    newUsers30Days: number;
    newUsers7Days: number;
    withTelegram: number;
    telegramRate: number;
    languages: Record<string, number>;
    plans: Record<string, number>;
    botServices: Record<string, number>;
    signupGrowth: {
        date: string;
        fullDate?: string;
        count: number;
        proCount?: number;
        totalPro?: number;
        localCount?: number;
        totalLocal?: number;
        gatewayPaidCount?: number;
        cashPaidCount?: number;
        recommendationsCount?: number;
        egx30?: number | null;
    }[];
    dailyActiveUsage: DailyActiveUsage[];
    dailyChatUsage?: DailyChatUsage[];
    dailySatisfaction?: DailySatisfactionPoint[];
    satisfactionSummary?: {
        satisfactionPct: number | null;
        npsAvg: number | null;
        npsCount: number;
        positiveCount: number;
        negativeCount: number;
        implicitFrustrationCount: number;
        totalResponses: number;
        recentComments?: {
            id: string;
            user_label: string;
            feedback_type: string;
            rating: number | null;
            reason: string | null;
            comment: string | null;
            channel: string | null;
            created_at: string;
        }[];
    };
    totalRecommendations?: number;
    currentEgx30?: number | null;
    activeProUsers: number;
    totalLocalCustomers?: number;
    totalGatewayCustomers?: number;
    totalCashCustomers?: number;
    activeTrialUsers?: number;
    totalTrialUsers?: number;
    convertedTrialUsers?: number;
    expiredTrialUsers?: number;
    activeUsers30Days: number;
    activeUsers7Days: number;
    activeUsers30DaysRate: number;
    activeUsers7DaysRate: number;
    chatUsers30Days: number;
    pageUsers30Days: number;
    proActiveUsers30Days: number;
    proChatUsers: number;
    proPageUsers: number;
    proChatOnlyUsers: number;
    proPageOnlyUsers: number;
    proChatRate: number;
    proPageRate: number;
    paidConversionRate: number;
    chatMessages: number;
    chatSessions: number;
    topPages: { path: string; views: number; users: number }[];
    proTopPages: { path: string; views: number; users: number }[];
    activityTelemetryAvailable: boolean;
    engagementDataComplete: boolean;
    chatDataComplete?: boolean;
    totalRevenue: number;
    totalPaidOrders: number;
    pendingOrders: number;
    rejectedOrders: number;
    avgOrderValue: number;
    recentOrders: { user_id: string; amount_egp: number; status: string; provider: string; payment_review_status: string | null; created_at: string }[];
    approvedOrders?: any[];
    trialUsers?: TrialUserItem[];
    portfolioUsers: number;
    totalOpenPositions: number;
    topStocks: { symbol: string; count: number }[];
    dau: number;
    dauRate: number;
    newUsers14Days: number;
    retentionRate: number;
    emailDomains: { domain: string; count: number }[];
}

interface PortfolioSummary {
    totalPortfolioUsers: number;
    totalOpenPositions: number;
    totalPortfolioValue: number;
    latestPriceDate: string | null;
    users: { user_id: string; display_name: string | null; email: string | null; positions_count: number; portfolio_value: number; priced_positions: number }[];
}

const SERVICE_LABELS: Record<string, string> = {
    stock_score: "Stocks Score",
    historical_similarity: "Similarity",
    technical_scanner: "Tech Scanner",
    ai_bot: "AI Bot",
};
const SERVICE_LABELS_AR: Record<string, string> = {
    stock_score: "تقييم الأسهم",
    historical_similarity: "التشابه التاريخي",
    technical_scanner: "الماسح الفني",
    ai_bot: "بوت الذكاء الاصطناعي",
};

function displayPlanName(planId: string, isAr: boolean): string {
    if (!isAr) return planId;
    const normalized = planId.trim().toLowerCase();
    if (normalized === "pro" || normalized.startsWith("pro_")) return "برو";
    if (normalized === "free" || !normalized) return "مجاني";
    return "خطة أخرى";
}

export default function UsersTab() {
    const { language } = useLanguage();
    const isAr = language === "ar";
    const markPartial = (value: number | string) =>
        stats && !stats.engagementDataComplete ? `≥ ${value}` : value;
    const [users, setUsers] = useState<UserRow[]>([]);
    const [total, setTotal] = useState(0);
    const [page, setPage] = useState(0);
    const [pageSize] = useState(20);
    const [search, setSearch] = useState("");
    const [planFilter, setPlanFilter] = useState<string>("ALL");
    const [planMenuOpen, setPlanMenuOpen] = useState(false);
    const [loading, setLoading] = useState(true);
    
    // Stats Dashboard State
    const [stats, setStats] = useState<UserStats | null>(null);
    const [statsLoading, setStatsLoading] = useState(false);
    const [analyticsLoaded, setAnalyticsLoaded] = useState(false);
    const [portfolio, setPortfolio] = useState<PortfolioSummary | null>(null);
    const [portfolioLoading, setPortfolioLoading] = useState(false);

    // Clean Multi-Select Tabbed Chart Mode & Range (14d, 30d, 3 months / 90d, 6 months / 180d, or custom date range)
    const [selectedTabs, setSelectedTabs] = useState<ChartLayerKey[]>(["growth"]);
    const [showRevenue, setShowRevenue] = useState(false);
    const hasTab = (key: ChartLayerKey) => selectedTabs.includes(key);
    const isAllTabs = selectedTabs.length === ALL_CHART_LAYERS.length;
    const toggleChartTab = (key: ChartLayerKey) => {
        setShowRevenue(false);
        setSelectedTabs((prev) => {
            if (prev.includes(key)) {
                return prev.length > 1 ? prev.filter((k) => k !== key) : prev;
            }
            return [...prev, key];
        });
    };
    const toggleAllTabs = () => {
        setShowRevenue(false);
        setSelectedTabs((prev) => (prev.length === ALL_CHART_LAYERS.length ? ["growth"] : [...ALL_CHART_LAYERS]));
    };
    const [chartDays, setChartDays] = useState<14 | 30 | 90 | 180>(90);
    const [customStartDate, setCustomStartDate] = useState("");
    const [customEndDate, setCustomEndDate] = useState("");
    const isCustomDateRange = Boolean(customStartDate || customEndDate);
    const [showRevenueModal, setShowRevenueModal] = useState(false);
    const [showTrialModal, setShowTrialModal] = useState(false);
    const [showFoundersModal, setShowFoundersModal] = useState(false);
    const [showEngagementModal, setShowEngagementModal] = useState(false);

    // Modal States
    const [selectedUser, setSelectedUser] = useState<UserDetail | null>(null);
    const [detailLoading, setDetailLoading] = useState(false);
    const [subscriptionActionLoading, setSubscriptionActionLoading] = useState(false);
    const [editingId, setEditingId] = useState<string | null>(null);
    const [editForm, setEditForm] = useState<{
        display_name: string;
        language: string;
        telegram_chat_id: string;
        whatsapp_number: string;
        notification_channel: string | null;
        default_target_pct: string;
        default_stop_pct: string;
        custom_ai_rules: string;
    }>({
        display_name: "",
        language: "",
        telegram_chat_id: "",
        whatsapp_number: "",
        notification_channel: "",
        default_target_pct: "",
        default_stop_pct: "",
        custom_ai_rules: "",
    });

    const fetchUsers = useCallback(async () => {
        setLoading(true);
        try {
            const res = await fetch(`/api/admin/users?page=${page}&page_size=${pageSize}&plan=${planFilter}&search=${encodeURIComponent(search)}`);
            if (!res.ok) throw new Error("User list request failed");
            const data = await res.json();
            setUsers(data.users || []);
            setTotal(data.total || 0);
        } catch (e) {
            toast.error(isAr ? "تعذر تحميل قائمة المستخدمين" : "Failed to load users");
        } finally {
            setLoading(false);
        }
    }, [page, pageSize, search, planFilter, isAr]);

    const fetchStats = useCallback(async () => {
        setStatsLoading(true);
        try {
            const res = await fetch("/api/admin/users/stats");
            if (res.ok) {
                const data = await res.json();
                setStats(data);
            } else {
                toast.error(isAr ? "تعذر تحميل التحليلات" : "Failed to load analytics");
            }
        } catch (e) {
            console.error("Failed to load user stats", e);
            toast.error(isAr ? "تعذر الاتصال لتحميل التحليلات" : "Unable to connect to load analytics");
        } finally {
            setStatsLoading(false);
        }
    }, [isAr]);

    useEffect(() => { 
        fetchUsers();
    }, [fetchUsers]);

    const loadAnalytics = useCallback(async () => {
        setAnalyticsLoaded(true);
        await fetchStats();
    }, [fetchStats]);

    const loadPortfolio = useCallback(async () => {
        setPortfolioLoading(true);
        try {
            const res = await fetch("/api/admin/users/portfolio");
            const data = await res.json();
            if (!res.ok) throw new Error(data.detail || "Portfolio request failed");
            setPortfolio(data);
        } catch (error: any) {
            toast.error(isAr ? "تعذر تحميل محافظ المستخدمين" : (error.message || "Failed to load portfolios"));
        } finally {
            setPortfolioLoading(false);
        }
    }, [isAr]);

    const fetchDetail = async (userId: string) => {
        setDetailLoading(true);
        try {
            const res = await fetch(`/api/admin/users/${userId}`);
            const data = await res.json();
            // Ensure safe structure even if backend returns flat data
            if (data && !data.profile) {
                setSelectedUser({
                    profile: data,
                    subscription: null,
                    bot_subscriptions: [],
                    open_positions: [],
                    recent_scans: [],
                });
            } else {
                setSelectedUser(data);
            }
        } catch (e) {
            toast.error("Failed to load user detail");
        } finally {
            setDetailLoading(false);
        }
    };

    const startEdit = (user: UserRow) => {
        setEditingId(user.id);
        setEditForm({
            display_name: user.display_name || "",
            language: user.language || "en",
            telegram_chat_id: user.telegram_chat_id || "",
            whatsapp_number: user.whatsapp_number || "",
            notification_channel: user.notification_channel || "",
            default_target_pct: user.default_target_pct !== null && user.default_target_pct !== undefined ? String(user.default_target_pct) : "10.00",
            default_stop_pct: user.default_stop_pct !== null && user.default_stop_pct !== undefined ? String(user.default_stop_pct) : "3.50",
            custom_ai_rules: user.custom_ai_rules || "",
        });
    };

    const saveEdit = async () => {
        if (!editingId) return;
        try {
            const payload = {
                ...editForm,
                default_target_pct: editForm.default_target_pct ? parseFloat(editForm.default_target_pct) : 10.00,
                default_stop_pct: editForm.default_stop_pct ? parseFloat(editForm.default_stop_pct) : 3.50,
                custom_ai_rules: editForm.custom_ai_rules || null,
                telegram_chat_id: editForm.telegram_chat_id || null,
                whatsapp_number: editForm.whatsapp_number || null,
                notification_channel: editForm.notification_channel || null,
            };
            const res = await fetch(`/api/admin/users/${editingId}`, {
                method: "PATCH",
                headers: { "content-type": "application/json" },
                body: JSON.stringify(payload),
            });
            if (!res.ok) throw new Error("Update failed");
            toast.success("User updated successfully");
            setEditingId(null);
            fetchUsers();
            if (selectedUser) fetchDetail(editingId);
        } catch (e) {
            toast.error("Failed to update user");
        }
    };

    const deleteUser = async (userId: string) => {
        if (!confirm("Are you sure? This will delete the user and all their data.")) return;
        try {
            const res = await fetch(`/api/admin/users/${userId}`, { method: "DELETE" });
            if (!res.ok) throw new Error("Delete failed");
            toast.success("User deleted");
            setSelectedUser(null);
            fetchUsers();
            if (analyticsLoaded) fetchStats();
        } catch (e) {
            toast.error("Failed to delete user");
        }
    };

    const runSubscriptionAction = async (userId: string, action: "mark_payment_reviewed" | "cancel_subscription") => {
        if (action === "cancel_subscription" && !confirm(isAr ? "إلغاء اشتراك برو وسحب رابط وعضوية قناة VIP لهذا المستخدم؟" : "Cancel this user's Pro subscription and revoke their VIP channel link and membership?")) return;
        setSubscriptionActionLoading(true);
        try {
            const res = await fetch(`/api/admin/users/${userId}/subscription`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ action }) });
            const data = await res.json().catch(() => ({}));
            if (!res.ok) throw new Error(data.detail || "Subscription update failed");
            toast.success(action === "mark_payment_reviewed" ? "تمت مراجعة الدفع" : isAr ? "تم إلغاء برو وسحب رابط VIP" : "Pro cancelled and VIP link revoked");
            fetchUsers();
            if (selectedUser?.profile?.id === userId) fetchDetail(userId);
        } catch (error: any) { toast.error(error.message || "فشل تحديث الاشتراك"); }
        finally { setSubscriptionActionLoading(false); }
    };

    // Cohort filters are applied by the API so pagination and totals stay correct.
    const filteredUsers = users;

    const totalPages = Math.ceil(total / pageSize);
    const combinedDailyData = buildCombinedDailyDataset({
        growth: stats?.signupGrowth || [],
        usage: stats?.dailyActiveUsage || [],
        chatUsage: stats?.dailyChatUsage || [],
        orders: stats?.approvedOrders || [],
        satisfaction: stats?.dailySatisfaction || [],
    });
    const timeFilter = { days: chartDays, startDate: customStartDate, endDate: customEndDate };
    const filteredDailyData = filterByTimeRange(combinedDailyData, timeFilter);
    const chatChartData = filterByTimeRange(stats?.dailyChatUsage || [], timeFilter);
    const defaultCutoffDate = combinedDailyData.slice(-chartDays)[0]?.fullDate;
    const monthlyChartData = buildMonthlySubscribersAndRenewals(stats?.approvedOrders || [], {
        cutoffDate: defaultCutoffDate,
        startDate: customStartDate,
        endDate: customEndDate,
    });
    const isOnlyMonthly = selectedTabs.length === 1 && selectedTabs[0] === "monthly";
    const revenueMode = isOnlyMonthly && showRevenue;
    const grossTotal = monthlyChartData.reduce((sum, row) => sum + row.revenueEgp, 0);
    const formatGross = (amount: number) => amount.toLocaleString("en-US", { maximumFractionDigits: 2 });
    const currency = isAr ? "ج.م" : "EGP";
    const isOnlyChat = selectedTabs.length === 1 && selectedTabs[0] === "chat";
    const chatComplete = stats?.chatDataComplete ?? stats?.engagementDataComplete ?? true;
    const activeChartData = isOnlyChat
        ? chatChartData
        : isOnlyMonthly
        ? monthlyChartData
        : filteredDailyData;
    const totalChatQuestions = activeChartData.reduce((sum, item) => sum + ("questions" in item ? Number(item.questions || 0) : 0), 0);
    const peakChatUsers = activeChartData.reduce((max, item) => Math.max(max, "chatUsers" in item ? Number(item.chatUsers || 0) : 0), 0);
    const totalMonthlyNewSubs = activeChartData.reduce((sum, item) => sum + ("newSubscribers" in item ? Number(item.newSubscribers || 0) : 0), 0);
    const totalMonthlyRenewals = activeChartData.reduce((sum, item) => sum + ("renewals" in item ? Number(item.renewals || 0) : 0), 0);
    const totalPositiveFeedback = activeChartData.reduce((sum, item) => sum + ("positiveFeedback" in item ? Number((item as any).positiveFeedback || 0) : 0), 0);
    const totalNegativeFeedback = activeChartData.reduce((sum, item) => sum + ("negativeFeedback" in item ? Number((item as any).negativeFeedback || 0) : 0), 0);



    return (
        <div dir={isAr ? "rtl" : "ltr"} className="min-w-0 p-3 md:p-6 space-y-6">
            {/* ─── SMART ANALYTICS DASHBOARD ─── */}
            <div className="border-4 border-black dark:border-white bg-white dark:bg-zinc-950 min-w-0 p-3 sm:p-6 shadow-[6px_6px_0px_0px_rgba(0,0,0,1)] dark:shadow-[6px_6px_0px_0px_rgba(255,255,255,1)]">
                <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 mb-6">
                    <h2 className="text-base sm:text-xl font-black uppercase tracking-widest flex items-center gap-2 sm:gap-3">
                        <BarChart3 className="w-6 h-6 text-blue-600 dark:text-blue-400" />
                        {isAr ? "تحليلات المستخدمين والرؤى" : "USER ANALYTICS & INSIGHTS"}
                    </h2>
                    <div className="flex flex-wrap items-center gap-2">
                        <button
                            type="button"
                            onClick={() => setShowFoundersModal(true)}
                            className="h-9 px-3 border-4 border-black dark:border-white bg-amber-300 hover:bg-amber-400 text-black font-black text-xs uppercase tracking-wider flex items-center gap-2 shadow-[2px_2px_0px_rgba(0,0,0,1)] dark:shadow-[2px_2px_0px_rgba(255,255,255,1)] cursor-pointer transition-colors"
                        >
                            <Crown className="w-3.5 h-3.5" />
                            <span>{isAr ? "إحصائيات المدفوعين والاحتفاظ" : "PAID & RETENTION"}</span>
                        </button>
                        <button
                            type="button"
                            onClick={() => setShowEngagementModal(true)}
                            className="h-9 px-3 border-4 border-black dark:border-white bg-sky-300 hover:bg-sky-400 text-black font-black text-xs uppercase tracking-wider flex items-center gap-2 shadow-[2px_2px_0px_rgba(0,0,0,1)] dark:shadow-[2px_2px_0px_rgba(255,255,255,1)] cursor-pointer transition-colors"
                        >
                            <PieChart className="w-3.5 h-3.5" />
                            <span>{isAr ? "اهتمامات الشات والتوصيات (350)" : "INTERESTS & 350 CAP"}</span>
                        </button>
                        <button
                            onClick={() => { loadAnalytics(); fetchUsers(); }}
                            className="h-9 px-3 border-4 border-black dark:border-white bg-zinc-100 dark:bg-zinc-800 font-black text-xs uppercase tracking-wider hover:bg-zinc-200 dark:hover:bg-zinc-700 flex items-center gap-2 shadow-[2px_2px_0px_rgba(0,0,0,1)] dark:shadow-[2px_2px_0px_rgba(255,255,255,1)] cursor-pointer"
                        >
                            <RefreshCw className={`w-3.5 h-3.5 ${statsLoading ? "animate-spin" : ""}`} />
                            {analyticsLoaded ? (isAr ? "تحديث التحليلات" : "REFRESH ANALYTICS") : (isAr ? "تحميل التحليلات" : "LOAD ANALYTICS")}
                        </button>
                    </div>
                </div>

                {!analyticsLoaded ? (
                    <div className="mb-6 border-2 border-dashed border-zinc-400 p-4 text-sm text-zinc-500">
                        {isAr ? "اضغط «تحميل التحليلات» لعرض رسم المستخدمين النشطين والإحصائيات." : "Select “Load analytics” to see daily active users and statistics."}
                    </div>
                ) : <>
                {/* KPI Cards — Revenue · Pro · MAU · Growth */}
                <div className="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-3 xl:grid-cols-6 gap-4 mb-6">
                    <div 
                        onClick={() => setShowRevenueModal(true)}
                        className="border-4 border-black dark:border-white bg-emerald-50 dark:bg-emerald-950/40 p-4 shadow-[4px_4px_0px_rgba(0,0,0,1)] dark:shadow-[4px_4px_0px_rgba(255,255,255,1)] cursor-pointer hover:translate-x-0.5 hover:translate-y-0.5 active:translate-x-1 active:translate-y-1 transition-all group"
                        title={isAr ? "اضغط لعرض تفاصيل الطلبات المؤكدة" : "Click to view confirmed orders details"}
                    >
                        <div className="flex items-center justify-between text-zinc-500 mb-1">
                            <span className="font-black text-[10px] uppercase tracking-wider">{isAr ? "صافي الإيرادات (بعد خصم 4%)" : "Net Revenue (-4% fee)"}</span>
                            <DollarSign className="w-4 h-4 text-emerald-600 dark:text-emerald-400 group-hover:scale-110 transition-transform" />
                        </div>
                        <div className="text-3xl font-black text-black dark:text-white font-mono">
                            {statsLoading ? "..." : `${Number(stats?.totalRevenue || 0).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`}
                        </div>
                        <div className="text-[10px] font-bold text-emerald-600 dark:text-emerald-400 mt-1 flex items-center justify-between">
                            <span className="flex items-center gap-1">
                                <ArrowUpRight className="w-3 h-3" /> {isAr ? `ج.م · ${stats?.totalPaidOrders || 0} طلب مؤكد` : `EGP · ${stats?.totalPaidOrders || 0} paid orders`}
                            </span>
                            <span className="underline group-hover:text-black dark:group-hover:text-white font-black text-[9px] bg-emerald-200 dark:bg-emerald-900 px-1 py-0.5 border border-black dark:border-white">
                                {isAr ? "عرض التفاصيل 🔍" : "View Details 🔍"}
                            </span>
                        </div>
                    </div>

                    <div className="border-4 border-black dark:border-white bg-indigo-50 dark:bg-indigo-950/40 p-4 shadow-[4px_4px_0px_rgba(0,0,0,1)] dark:shadow-[4px_4px_0px_rgba(255,255,255,1)]">
                        <div className="flex items-center justify-between text-zinc-500 mb-1">
                            <span className="font-black text-[10px] uppercase tracking-wider">{isAr ? "مشتركو برو النشطون" : "Active Pro"}</span>
                            <Crown className="w-4 h-4 text-indigo-600 dark:text-indigo-400" />
                        </div>
                        <div className="text-3xl font-black text-black dark:text-white font-mono">
                            {statsLoading ? "..." : stats?.activeProUsers || 0}
                        </div>
                        <div className="text-[10px] font-bold text-indigo-600 dark:text-indigo-400 mt-1">
                            {stats?.paidConversionRate || 0}% {isAr ? "نسبة التحويل" : "conversion rate"}
                        </div>
                    </div>

                    <div
                        onClick={() => setShowTrialModal(true)}
                        className="border-4 border-black dark:border-white bg-amber-50 dark:bg-amber-950/40 p-4 shadow-[4px_4px_0px_rgba(0,0,0,1)] dark:shadow-[4px_4px_0px_rgba(255,255,255,1)] cursor-pointer hover:translate-x-0.5 hover:translate-y-0.5 active:translate-x-1 active:translate-y-1 transition-all group"
                        title={isAr ? "اضغط لعرض المستخدمين التجريبيين وتفاصيلهم في نافذة منبثقة" : "Click to view trial users details in modal"}
                    >
                        <div className="flex items-center justify-between text-zinc-500 mb-1">
                            <span className="font-black text-[10px] uppercase tracking-wider">{isAr ? "تجريبي نشط الآن (Trial)" : "Active Trials"}</span>
                            <Clock className="w-4 h-4 text-amber-600 dark:text-amber-400 group-hover:scale-110 transition-transform" />
                        </div>
                        <div className="text-3xl font-black text-black dark:text-white font-mono">
                            {statsLoading ? "..." : stats?.activeTrialUsers || 0}
                        </div>
                        <div className="text-[10px] font-bold text-amber-700 dark:text-amber-400 mt-1 flex items-center justify-between">
                            <span>
                                {isAr
                                    ? `إجمالي: ${stats?.totalTrialUsers || 0} · اشترك: ${stats?.convertedTrialUsers || 0}`
                                    : `Total: ${stats?.totalTrialUsers || 0} · Paid: ${stats?.convertedTrialUsers || 0}`}
                            </span>
                            <span className="underline font-black text-[9px] bg-amber-200 dark:bg-amber-900 px-1 py-0.5 border border-black dark:border-white">
                                {isAr ? "عرض التفاصيل 🔍" : "View Details 🔍"}
                            </span>
                        </div>
                    </div>

                    <div className="border-4 border-black dark:border-white bg-blue-50 dark:bg-blue-950/40 p-4 shadow-[4px_4px_0px_rgba(0,0,0,1)] dark:shadow-[4px_4px_0px_rgba(255,255,255,1)]">
                        <div className="flex items-center justify-between text-zinc-500 mb-1">
                            <span className="font-black text-[10px] uppercase tracking-wider">{isAr ? "النشطون شهريًا" : "Monthly Active"}</span>
                            <Activity className="w-4 h-4 text-blue-600 dark:text-blue-400" />
                        </div>
                        <div className="text-3xl font-black text-black dark:text-white font-mono">
                            {statsLoading ? "..." : `${stats && !stats.engagementDataComplete ? "≥ " : ""}${stats?.activeUsers30Days || 0}`}
                        </div>
                        <div className="text-[10px] font-bold text-blue-600 dark:text-blue-400 mt-1">
                            {isAr ? `النشطون اليوم: ${stats && !stats.engagementDataComplete ? "≥ " : ""}${stats?.dau || 0} · النشطون شهريًا من الكل: ${stats && !stats.engagementDataComplete ? "≥ " : ""}${stats?.activeUsers30DaysRate || 0}%` : `DAU: ${stats && !stats.engagementDataComplete ? "≥ " : ""}${stats?.dau || 0} · MAU share: ${stats && !stats.engagementDataComplete ? "≥ " : ""}${stats?.activeUsers30DaysRate || 0}%`}
                        </div>
                    </div>

                    <div className="border-4 border-black dark:border-white bg-cyan-50 dark:bg-cyan-950/40 p-4 shadow-[4px_4px_0px_rgba(0,0,0,1)] dark:shadow-[4px_4px_0px_rgba(255,255,255,1)]">
                        <div className="flex items-center justify-between text-zinc-500 mb-1">
                            <span className="font-black text-[10px] uppercase tracking-wider">{isAr ? "النمو (30 يومًا)" : "Growth (30d)"}</span>
                            <UserPlus className="w-4 h-4 text-cyan-600 dark:text-cyan-400" />
                        </div>
                        <div className="text-3xl font-black text-black dark:text-white font-mono">
                            {statsLoading ? "..." : `+${stats?.newUsers30Days || 0}`}
                        </div>
                        <div className="text-[10px] font-bold text-cyan-600 dark:text-cyan-400 mt-1">
                            {isAr ? `متوسط ${stats?.newUsers7Days ? Math.round(stats.newUsers7Days / 7) : 0} يوميًا · الإجمالي: ${stats?.totalUsers || 0}` : `~${stats?.newUsers7Days ? Math.round(stats.newUsers7Days / 7) : 0}/day (7d avg) · Total: ${stats?.totalUsers || 0}`}
                        </div>
                    </div>
                    <div className="border-4 border-black dark:border-white bg-violet-50 dark:bg-violet-950/40 p-4 shadow-[4px_4px_0px_rgba(0,0,0,1)] dark:shadow-[4px_4px_0px_rgba(255,255,255,1)]">
                        <div className="flex items-center justify-between text-zinc-500 mb-1">
                            <span className="font-black text-[10px] uppercase tracking-wider">{isAr ? "إجمالي المستخدمين" : "Total Users"}</span>
                            <UsersIcon className="w-4 h-4 text-violet-600 dark:text-violet-400" />
                        </div>
                        <div className="text-3xl font-black text-black dark:text-white font-mono">
                            {statsLoading ? "..." : (stats?.totalUsers || 0).toLocaleString("en-US")}
                        </div>
                        <div className="text-[10px] font-bold text-violet-600 dark:text-violet-400 mt-1">{isAr ? "إجمالي الحسابات المسجلة" : "Registered accounts"}</div>
                    </div>
                </div>

                {/* Clean Tabbed Analytics Chart (No overlapping clutter) */}
                <div className="border-4 border-black dark:border-white bg-zinc-50 dark:bg-zinc-900 p-4 mb-6 shadow-[4px_4px_0px_rgba(0,0,0,1)] dark:shadow-[4px_4px_0px_rgba(255,255,255,1)]">
                    <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-3 mb-4">
                        <div>
                            <h3 className="font-black text-xs sm:text-sm uppercase tracking-wider flex items-center gap-2 text-black dark:text-white">
                                <Activity className="w-4 h-4 text-blue-500" />
                                {selectedTabs.length > 1
                                    ? (isAr ? `الشارت المجمع (${selectedTabs.length} مؤشرات على نفس الرسم)` : `Combined Overlay Chart (${selectedTabs.length} layers)`)
                                    : hasTab("growth")
                                    ? (isAr ? "النمو والنشاط اليومي" : "Daily Growth & Active Users")
                                    : hasTab("paid")
                                    ? (isAr ? "الاشتراكات المدفوعة (بوابة الدفع مقابل الكاش اليدوي)" : "Paid Subscriptions (Gateway vs Manual Cash)")
                                    : hasTab("monthly")
                                    ? revenueMode ? (isAr ? "إجمالي المدفوعات الشهرية" : "Monthly Gross Payments")
                                        : (isAr ? "المشتركين الجدد والتجديدات شهرياً" : "Monthly Subscribers & Renewals")
                                    : hasTab("chat")
                                    ? (isAr ? "مستخدمو الشات وعدد الأسئلة" : "Daily Chat Users & Questions")
                                    : (isAr ? "التوصيات الصادرة ومؤشر EGX 30" : "Signals Issued & EGX 30 Index")}
                            </h3>
                            <p className="text-[11px] text-zinc-500 font-bold mt-0.5">
                                {selectedTabs.length > 1
                                    ? (isAr ? "اضغط على أي تبويب لإضافته أو إزالته فوق نفس الرسم البياني، أو اضغط «الكل معاً» لعرض كل المؤشرات معاً." : "Click any tab to toggle its layer on this chart, or click All to overlay everything.")
                                    : hasTab("growth")
                                    ? (isAr ? "مقارنة المسجلين الجدد يومياً بالمستخدمين النشطين (مع استبعاد الأدمن). يمكنك تفعيل أكثر من مؤشر معاً." : "Daily new signups vs active users (excluding admins). Toggle multiple tabs to overlay.")
                                    : hasTab("paid")
                                    ? (isAr ? "فصل واضح بدون تكرار: مدفوعات البوابة (EasyKash / Kashier) مقابل الكاش اليدوي (فودافون كاش / إنستاباي / تليجرام)." : "Mutually exclusive paid orders: Payment Gateway vs Manual Cash.")
                                    : hasTab("monthly")
                                    ? revenueMode ? (isAr ? "كل بوابات الدفع والتحصيل اليدوي قبل خصم الرسوم، حسب تاريخ الطلب بتوقيت القاهرة." : "All gateways and manual payments before fees, by order date in Cairo.")
                                        : (isAr ? "تفصيل شهري لعدد المشتركين المدفوعين لأول مرة مقابل عمليات التجديد وإجمالي اشتراكات الشهر." : "Monthly breakdown of first-time paid subscribers vs renewals and total monthly orders.")
                                    : hasTab("chat")
                                    ? (isAr ? "الأعمدة: إجمالي أسئلة المستخدمين يومياً • الخط: عدد مستخدمي الشات الفريدين كل يوم (بتوقيت القاهرة، مع استبعاد الأدمن)." : "Bars: daily user questions • Line: unique daily chat users (Cairo time, admin accounts excluded).")
                                    : hasTab("satisfaction")
                                    ? (isAr ? "الأعمدة الخضراء والحمراء: التقييمات الإيجابية (👍 / ⭐4-5) مقابل السلبية والإحباط (👎 / ⭐1-3 / 🚨) • الخط الذهبي: متوسط النجوم اليومي من 5." : "Green/Red Bars: positive vs negative/frustration feedback • Gold Line: daily star rating average (out of 5).")
                                    : (isAr ? "حجم التوصيات اليومية مقارنة بأداء مؤشر البورصة المصرية EGX 30." : "Daily issued recommendations compared against EGX 30 closing index.")}
                            </p>
                        </div>

                        <div className="flex flex-wrap items-center gap-2">
                            {/* Multi-Select Chart Layer Tabs */}
                            <div className="flex flex-wrap border-2 border-black dark:border-white bg-white dark:bg-zinc-950 p-0.5">
                                <button
                                    type="button"
                                    aria-pressed={isAllTabs}
                                    onClick={toggleAllTabs}
                                    className={`px-2.5 py-1 text-xs font-black transition-colors cursor-pointer flex items-center gap-1 ${
                                        isAllTabs
                                            ? "bg-black text-white dark:bg-white dark:text-black"
                                            : "text-zinc-600 dark:text-zinc-300 hover:bg-zinc-100 dark:hover:bg-zinc-800"
                                    }`}
                                >
                                    <BarChart3 className="w-3.5 h-3.5" />
                                    <span>{isAr ? "الكل معاً" : "All"}</span>
                                </button>
                                <button
                                    type="button"
                                    aria-pressed={hasTab("growth")}
                                    onClick={() => toggleChartTab("growth")}
                                    className={`px-2.5 py-1 text-xs font-black transition-colors cursor-pointer flex items-center gap-1 ${
                                        hasTab("growth")
                                            ? "bg-blue-600 text-white"
                                            : "text-zinc-600 dark:text-zinc-300 hover:bg-zinc-100 dark:hover:bg-zinc-800"
                                    }`}
                                >
                                    <UsersIcon className="w-3.5 h-3.5" />
                                    <span>{isAr ? "النمو والنشاط" : "Growth"}</span>
                                </button>
                                <button
                                    type="button"
                                    aria-pressed={hasTab("paid")}
                                    onClick={() => toggleChartTab("paid")}
                                    className={`px-2.5 py-1 text-xs font-black transition-colors cursor-pointer flex items-center gap-1 ${
                                        hasTab("paid")
                                            ? "bg-amber-500 text-black"
                                            : "text-zinc-600 dark:text-zinc-300 hover:bg-zinc-100 dark:hover:bg-zinc-800"
                                    }`}
                                >
                                    <Crown className="w-3.5 h-3.5" />
                                    <span>
                                        {isAr
                                            ? `المدفوع (${(stats?.totalGatewayCustomers ?? 0) + (stats?.totalCashCustomers ?? 0) || stats?.totalLocalCustomers || 0})`
                                            : `Paid (${(stats?.totalGatewayCustomers ?? 0) + (stats?.totalCashCustomers ?? 0) || stats?.totalLocalCustomers || 0})`}
                                    </span>
                                </button>
                                <button
                                    type="button"
                                    aria-pressed={hasTab("monthly")}
                                    onClick={() => toggleChartTab("monthly")}
                                    className={`px-2.5 py-1 text-xs font-black transition-colors cursor-pointer flex items-center gap-1 ${
                                        hasTab("monthly")
                                            ? "bg-cyan-500 text-black"
                                            : "text-zinc-600 dark:text-zinc-300 hover:bg-zinc-100 dark:hover:bg-zinc-800"
                                    }`}
                                >
                                    <Calendar className="w-3.5 h-3.5" />
                                    <span>{isAr ? "المشتركين والتجديد (شهرياً)" : "Monthly Subs & Renewals"}</span>
                                </button>
                                <button
                                    type="button"
                                    aria-pressed={hasTab("market")}
                                    onClick={() => toggleChartTab("market")}
                                    className={`px-2.5 py-1 text-xs font-black transition-colors cursor-pointer flex items-center gap-1 ${
                                        hasTab("market")
                                            ? "bg-emerald-500 text-black"
                                            : "text-zinc-600 dark:text-zinc-300 hover:bg-zinc-100 dark:hover:bg-zinc-800"
                                    }`}
                                >
                                    <TrendingUp className="w-3.5 h-3.5" />
                                    <span>{isAr ? "السوق والتوصيات" : "Market"}</span>
                                </button>
                                <button
                                    type="button"
                                    aria-pressed={hasTab("chat")}
                                    onClick={() => toggleChartTab("chat")}
                                    className={`px-2.5 py-1 text-xs font-black transition-colors cursor-pointer flex items-center gap-1 ${
                                        hasTab("chat")
                                            ? "bg-violet-600 text-white"
                                            : "text-zinc-600 dark:text-zinc-300 hover:bg-zinc-100 dark:hover:bg-zinc-800"
                                    }`}
                                >
                                    <MessageSquare className="w-3.5 h-3.5" />
                                    <span>{isAr ? "مستخدمو الشات والأسئلة" : "Chat & Questions"}</span>
                                </button>
                                <button
                                    type="button"
                                    aria-pressed={hasTab("satisfaction")}
                                    onClick={() => toggleChartTab("satisfaction")}
                                    className={`px-2.5 py-1 text-xs font-black transition-colors cursor-pointer flex items-center gap-1 ${
                                        hasTab("satisfaction")
                                            ? "bg-rose-600 text-white"
                                            : "text-zinc-600 dark:text-zinc-300 hover:bg-zinc-100 dark:hover:bg-zinc-800"
                                    }`}
                                >
                                    <Star className="w-3.5 h-3.5 fill-amber-300 text-amber-300" />
                                    <span>
                                        {isAr
                                            ? `الرضا والتقييمات${stats?.satisfactionSummary?.npsAvg != null ? ` (⭐${stats.satisfactionSummary.npsAvg})` : ""}`
                                            : `Satisfaction${stats?.satisfactionSummary?.npsAvg != null ? ` (⭐${stats.satisfactionSummary.npsAvg})` : ""}`}
                                    </span>
                                </button>
                            </div>

                            {/* Timeframe Selector */}
                            <div className="flex border-2 border-black dark:border-white bg-white dark:bg-zinc-950 p-0.5">
                                {([14, 30, 90, 180] as const).map((days) => (
                                    <button
                                        key={days}
                                        type="button"
                                        onClick={() => {
                                            setChartDays(days);
                                            setCustomStartDate("");
                                            setCustomEndDate("");
                                        }}
                                        className={`px-2 py-1 text-[11px] font-black cursor-pointer ${
                                            !isCustomDateRange && chartDays === days
                                                ? "bg-black text-white dark:bg-white dark:text-black"
                                                : "text-zinc-600 dark:text-zinc-400 hover:bg-zinc-100 dark:hover:bg-zinc-800"
                                        }`}
                                    >
                                        {days === 180
                                            ? (isAr ? "6 شهور" : "6m")
                                            : days === 90
                                            ? (isAr ? "3 شهور (90 يوم)" : "3m (90d)")
                                            : isAr
                                            ? `${days} يوم`
                                            : `${days}d`}
                                    </button>
                                ))}
                            </div>

                            {/* Custom Date Range Filter (Applies to all chart tabs) */}
                            <div className="flex flex-wrap items-center gap-1 border-2 border-black dark:border-white bg-white dark:bg-zinc-950 px-2 py-0.5 text-[11px] font-black">
                                <span className="text-zinc-500">{isAr ? "من" : "From"}</span>
                                <input
                                    type="date"
                                    aria-label={isAr ? "من تاريخ" : "From date"}
                                    value={customStartDate}
                                    max={customEndDate || undefined}
                                    onChange={(e) => setCustomStartDate(e.target.value)}
                                    className="bg-transparent text-black dark:text-white text-[11px] font-mono outline-none cursor-pointer"
                                />
                                <span className="text-zinc-500">{isAr ? "إلى" : "To"}</span>
                                <input
                                    type="date"
                                    aria-label={isAr ? "إلى تاريخ" : "To date"}
                                    value={customEndDate}
                                    min={customStartDate || undefined}
                                    onChange={(e) => setCustomEndDate(e.target.value)}
                                    className="bg-transparent text-black dark:text-white text-[11px] font-mono outline-none cursor-pointer"
                                />
                                {isCustomDateRange && (
                                    <button
                                        type="button"
                                        onClick={() => {
                                            setCustomStartDate("");
                                            setCustomEndDate("");
                                        }}
                                        aria-label={isAr ? "مسح الفلتر الزمني" : "Clear custom date range"}
                                        title={isAr ? "مسح الفلتر الزمني" : "Clear date range"}
                                        className="ms-1 p-0.5 text-rose-600 hover:bg-rose-100 dark:hover:bg-rose-950 cursor-pointer"
                                    >
                                        <X className="w-3.5 h-3.5" />
                                    </button>
                                )}
                            </div>
                        </div>
                    </div>

                    {/* Clean Legend Strip for the Active Layers */}
                    <div className="flex flex-wrap items-center gap-4 mb-3 px-2 py-1.5 bg-white dark:bg-zinc-950 border border-black/15 dark:border-white/15 text-[11px] font-black">
                        {hasTab("growth") && (
                            <>
                                <span className="flex items-center gap-1.5 text-blue-600 dark:text-blue-400">
                                    <span className="w-3 h-3 bg-blue-500 inline-block" />
                                    {isAr ? "المسجلون الجدد (أعمدة)" : "New Signups (Bars)"}
                                </span>
                                <span className="flex items-center gap-1.5 text-cyan-600 dark:text-cyan-400">
                                    <span className="w-4 h-0.5 bg-cyan-400 inline-block" />
                                    {isAr ? "المستخدمون النشطون يومياً (خط)" : "Daily Active Users (Line)"}
                                </span>
                            </>
                        )}
                        {hasTab("paid") && (
                            <>
                                <span className="flex items-center gap-1.5 text-amber-600 dark:text-amber-400">
                                    <span className="w-3 h-3 bg-amber-400 inline-block" />
                                    {isAr
                                        ? `بوابة الدفع EasyKash / Kashier (${stats?.totalGatewayCustomers ?? 0})`
                                        : `Payment Gateway (${stats?.totalGatewayCustomers ?? 0})`}
                                </span>
                                <span className="flex items-center gap-1.5 text-emerald-600 dark:text-emerald-400">
                                    <span className="w-3 h-3 bg-emerald-500 inline-block" />
                                    {isAr
                                        ? `كاش يدوي فودافون / إنستاباي / تليجرام (${stats?.totalCashCustomers ?? 0})`
                                        : `Manual Cash (${stats?.totalCashCustomers ?? 0})`}
                                </span>
                            </>
                        )}
                        {hasTab("monthly") && (
                            <div className="inline-flex border border-zinc-400 dark:border-zinc-600" role="group" aria-label={isAr ? "عرض الشهر" : "Monthly view"}>
                                {[false, true].map((money) => (
                                    <button
                                        key={String(money)}
                                        type="button"
                                        aria-pressed={money === revenueMode}
                                        onClick={() => {
                                            setSelectedTabs(["monthly"]);
                                            setShowRevenue(money);
                                        }}
                                        className="px-3 py-1.5 font-bold text-zinc-700 dark:text-zinc-200 hover:bg-zinc-500/15 aria-pressed:bg-emerald-400 aria-pressed:text-black dark:aria-pressed:text-black"
                                    >
                                        {money ? (isAr ? "الإيرادات" : "Revenue") : (isAr ? "الاشتراكات" : "Subscriptions")}
                                    </button>
                                ))}
                            </div>
                        )}
                        {revenueMode && (
                            <span className="text-emerald-700 dark:text-emerald-400">
                                {isAr ? "إجمالي الفترة" : "Period total"} <bdi>{formatGross(grossTotal)} {currency}</bdi>
                            </span>
                        )}
                        {hasTab("monthly") && !revenueMode && (
                            <>
                                <span className="flex items-center gap-1.5 text-sky-600 dark:text-sky-400">
                                    <span className="w-3 h-3 bg-sky-500 inline-block" />
                                    {isAr
                                        ? `مشترك مدفوع جديد (${totalMonthlyNewSubs})`
                                        : `New Paid Subscribers (${totalMonthlyNewSubs})`}
                                </span>
                                <span className="flex items-center gap-1.5 text-teal-600 dark:text-teal-400">
                                    <span className="w-3 h-3 bg-teal-500 inline-block" />
                                    {isAr
                                        ? `تجديد اشتراك (${totalMonthlyRenewals})`
                                        : `Renewals (${totalMonthlyRenewals})`}
                                </span>
                                <span className="flex items-center gap-1.5 text-amber-600 dark:text-amber-400">
                                    <span className="w-4 h-0.5 bg-amber-400 inline-block" />
                                    {isAr
                                        ? `${isOnlyMonthly ? "إجمالي المدفوعين بالشهر" : "إجمالي الاشتراكات"} (${totalMonthlyNewSubs + totalMonthlyRenewals})`
                                        : `${isOnlyMonthly ? "Monthly Total" : "Total Paid"} (${totalMonthlyNewSubs + totalMonthlyRenewals})`}
                                </span>
                            </>
                        )}
                        {hasTab("market") && (
                            <>
                                <span className="flex items-center gap-1.5 text-purple-600 dark:text-purple-400">
                                    <span className="w-3 h-3 bg-purple-500 inline-block" />
                                    {isAr
                                        ? `التوصيات الصادرة (${stats?.totalRecommendations ?? 0})`
                                        : `Signals (${stats?.totalRecommendations ?? 0})`}
                                </span>
                                <span className="flex items-center gap-1.5 text-emerald-600 dark:text-emerald-400">
                                    <span className="w-4 h-0.5 bg-emerald-500 inline-block" />
                                    {isAr
                                        ? `مؤشر EGX 30${stats?.currentEgx30 ? ` (${Number(stats.currentEgx30).toLocaleString("en-US")})` : ""}`
                                        : `EGX 30${stats?.currentEgx30 ? ` (${Number(stats.currentEgx30).toLocaleString("en-US")})` : ""}`}
                                </span>
                            </>
                        )}
                        {hasTab("chat") && (
                            <>
                                <span className="flex items-center gap-1.5 text-amber-600 dark:text-amber-400">
                                    <span className="w-3 h-3 bg-amber-400 inline-block" />
                                    {isAr
                                        ? `الأسئلة (${totalChatQuestions.toLocaleString("en-US")})`
                                        : `Questions (${totalChatQuestions.toLocaleString("en-US")})`}
                                </span>
                                <span className="flex items-center gap-1.5 text-violet-600 dark:text-violet-400">
                                    <span className="w-4 h-0.5 bg-violet-500 inline-block" />
                                    {isAr
                                        ? `مستخدمو الشات (الذروة: ${peakChatUsers})`
                                        : `Chat Users (Peak: ${peakChatUsers})`}
                                </span>
                                {!chatComplete && (
                                    <span className="text-[10px] text-amber-600 dark:text-amber-300">
                                        {isAr ? "• بيانات جزئية (حد أدنى)" : "• Partial data (lower bound)"}
                                    </span>
                                )}
                            </>
                        )}
                        {hasTab("satisfaction") && (
                            <>
                                <span className="flex items-center gap-1.5 text-emerald-600 dark:text-emerald-400">
                                    <span className="w-3 h-3 bg-emerald-500 inline-block" />
                                    {isAr
                                        ? `تقييمات إيجابية 👍 / ⭐4-5 (${totalPositiveFeedback})`
                                        : `Positive 👍 / ⭐4-5 (${totalPositiveFeedback})`}
                                </span>
                                <span className="flex items-center gap-1.5 text-rose-600 dark:text-rose-400">
                                    <span className="w-3 h-3 bg-rose-500 inline-block" />
                                    {isAr
                                        ? `سلبي وإحباط 👎 / ⭐1-3 (${totalNegativeFeedback})`
                                        : `Negative & Frustration (${totalNegativeFeedback})`}
                                </span>
                                <span className="flex items-center gap-1.5 text-amber-600 dark:text-amber-400">
                                    <span className="w-4 h-0.5 bg-amber-400 inline-block" />
                                    {isAr
                                        ? `متوسط النجوم ⭐ (${stats?.satisfactionSummary?.npsAvg != null ? `${stats.satisfactionSummary.npsAvg}/5` : "—"})`
                                        : `Avg Stars ⭐ (${stats?.satisfactionSummary?.npsAvg != null ? `${stats.satisfactionSummary.npsAvg}/5` : "—"})`}
                                </span>
                            </>
                        )}
                    </div>

                    {statsLoading ? (
                        <div className="h-64 flex items-center justify-center text-xs font-bold text-zinc-400">Loading chart...</div>
                    ) : activeChartData.length === 0 ? (
                        <div className="h-64 flex items-center justify-center text-xs font-bold text-zinc-500">
                            {isAr ? "لا توجد بيانات في المدة الزمنية المحددة." : "No data in the selected date range."}
                        </div>
                    ) : (
                        <div className="h-64 min-w-0 w-full pt-2" dir="ltr">
                            <ResponsiveContainer width="100%" height={240}>
                                <ComposedChart
                                    data={activeChartData}
                                    margin={{
                                        top: revenueMode ? 24 : 10,
                                        right: hasTab("market") && hasTab("chat") ? 24 : hasTab("market") || hasTab("chat") ? 16 : 12,
                                        left: -12,
                                        bottom: 0,
                                    }}
                                >
                                    <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#52525b" opacity={0.2} />
                                    <XAxis dataKey="date" axisLine={false} tickLine={false} tick={{ fontSize: 10, fill: '#71717a' }} minTickGap={12} />
                                    <YAxis yAxisId="left" axisLine={false} tickLine={false} tick={{ fontSize: 10, fill: isOnlyChat ? '#f59e0b' : '#71717a' }} allowDecimals={false} />
                                    {hasTab("market") && (
                                        <YAxis
                                            yAxisId="egxRight"
                                            orientation="right"
                                            width={36}
                                            axisLine={false}
                                            tickLine={false}
                                            tick={{ fontSize: 10, fill: '#10b981' }}
                                            domain={['dataMin - 1000', 'dataMax + 1000']}
                                            tickFormatter={(v) => `${(v / 1000).toFixed(0)}k`}
                                        />
                                    )}
                                    {hasTab("chat") && (
                                        <YAxis
                                            yAxisId="chatRight"
                                            orientation="right"
                                            width={28}
                                            axisLine={false}
                                            tickLine={false}
                                            allowDecimals={false}
                                            domain={[0, "auto"]}
                                            tick={{ fontSize: 10, fill: '#8b5cf6' }}
                                        />
                                    )}
                                    {hasTab("satisfaction") && (
                                        <YAxis
                                            yAxisId="npsRight"
                                            orientation="right"
                                            width={28}
                                            axisLine={false}
                                            tickLine={false}
                                            domain={[0, 5]}
                                            ticks={[1, 2, 3, 4, 5]}
                                            tick={{ fontSize: 10, fill: '#eab308' }}
                                            tickFormatter={(v) => `${v}★`}
                                        />
                                    )}
                                    <RechartsTooltip
                                        contentStyle={{ backgroundColor: '#000', border: '2px solid #fff', borderRadius: '4px', fontSize: '11px', fontWeight: 'bold' }}
                                        itemStyle={{ color: '#fff' }}
                                        labelStyle={{ color: '#fbbf24', marginBottom: '4px' }}
                                        cursor={{ fill: 'rgba(255,255,255,0.06)' }}
                                        formatter={(value: any, name: any) => {
                                            if (name === "revenueEgp") return [`${formatGross(Number(value))} ${currency}`, isAr ? "إجمالي المدفوعات" : "Gross payments"];
                                            if (name === "activeUsers") return [markPartial(value), isAr ? "المستخدمون النشطون" : "Active Users"];
                                            if (name === "gatewayPaidCount") return [value, isAr ? "اشتراك بوابة الدفع" : "Gateway Paid"];
                                            if (name === "cashPaidCount") return [value, isAr ? "اشتراك كاش يدوي" : "Manual Cash"];
                                            if (name === "newSubscribers") return [value, isAr ? "مشترك مدفوع جديد" : "New Subscribers"];
                                            if (name === "renewals") return [value, isAr ? "تجديد اشتراك" : "Renewals"];
                                            if (name === "totalSubscribers") return [value, isOnlyMonthly ? (isAr ? "إجمالي الشهر" : "Monthly Total") : (isAr ? "إجمالي الاشتراكات" : "Total Paid")];
                                            if (name === "recommendationsCount") return [value, isAr ? "توصيات صادرة" : "Recommendations"];
                                            if (name === "egx30") return [value != null ? `${Number(value).toLocaleString("en-US")} ${isAr ? "نقطة" : "pts"}` : "—", isAr ? "مؤشر EGX 30" : "EGX 30 Index"];
                                            if (name === "questions") return [chatComplete ? value : `≥ ${value}`, isAr ? "عدد الأسئلة" : "Questions"];
                                            if (name === "chatUsers") return [chatComplete ? value : `≥ ${value}`, isAr ? "مستخدمو الشات" : "Chat users"];
                                            if (name === "positiveFeedback") return [value, isAr ? "تقييمات إيجابية (👍 / ⭐4-5)" : "Positive Feedback"];
                                            if (name === "negativeFeedback") return [value, isAr ? "تقييمات سلبية / إحباط (👎 / ⭐1-3)" : "Negative / Frustration"];
                                            if (name === "npsAvg") return [value != null ? `⭐ ${value} / 5` : "—", isAr ? "متوسط تقييم النجوم" : "Avg Star Rating"];
                                            return [value, isAr ? "المسجلون الجدد" : "New Signups"];
                                        }}
                                    />
                                    {hasTab("growth") && (
                                        <Bar yAxisId="left" dataKey="count" name="count" fill="#3b82f6" radius={[3, 3, 0, 0]} maxBarSize={24} isAnimationActive={false} />
                                    )}
                                    {hasTab("growth") && (
                                        <Line yAxisId="left" type="monotone" dataKey="activeUsers" name="activeUsers" stroke="#06b6d4" strokeWidth={3} dot={{ r: 2.5, fill: '#06b6d4' }} connectNulls={false} activeDot={{ r: 5 }} isAnimationActive={false} />
                                    )}
                                    {hasTab("paid") && (
                                        <Bar yAxisId="left" stackId="paid" dataKey="gatewayPaidCount" name="gatewayPaidCount" fill="#f59e0b" radius={[0, 0, 0, 0]} maxBarSize={28} isAnimationActive={false} />
                                    )}
                                    {hasTab("paid") && (
                                        <Bar yAxisId="left" stackId="paid" dataKey="cashPaidCount" name="cashPaidCount" fill="#10b981" radius={[3, 3, 0, 0]} maxBarSize={28} isAnimationActive={false} />
                                    )}
                                    {revenueMode && (
                                        <Bar
                                            yAxisId="left"
                                            dataKey="revenueEgp"
                                            name="revenueEgp"
                                            fill="#10b981"
                                            radius={[4, 4, 0, 0]}
                                            maxBarSize={56}
                                            isAnimationActive={false}
                                            label={{ position: "top", fill: "#059669", fontSize: 11, fontWeight: 700, formatter: (v: unknown) => formatGross(Number(v)) }}
                                        />
                                    )}
                                    {hasTab("monthly") && !revenueMode && (
                                        <Bar yAxisId="left" stackId="monthly" dataKey="newSubscribers" name="newSubscribers" fill="#0ea5e9" radius={[0, 0, 0, 0]} maxBarSize={32} isAnimationActive={false} />
                                    )}
                                    {hasTab("monthly") && !revenueMode && (
                                        <Bar yAxisId="left" stackId="monthly" dataKey="renewals" name="renewals" fill="#14b8a6" radius={[3, 3, 0, 0]} maxBarSize={32} isAnimationActive={false} />
                                    )}
                                    {hasTab("monthly") && !revenueMode && (
                                        <Line yAxisId="left" type="monotone" dataKey="totalSubscribers" name="totalSubscribers" stroke="#f59e0b" strokeWidth={2.5} dot={{ r: 3, fill: '#f59e0b' }} activeDot={{ r: 5 }} isAnimationActive={false} />
                                    )}
                                    {hasTab("market") && (
                                        <Bar yAxisId="left" dataKey="recommendationsCount" name="recommendationsCount" fill="#a855f7" radius={[3, 3, 0, 0]} maxBarSize={24} isAnimationActive={false} />
                                    )}
                                    {hasTab("market") && (
                                        <Line yAxisId="egxRight" type="monotone" dataKey="egx30" name="egx30" stroke="#10b981" strokeWidth={2.5} dot={false} connectNulls={true} activeDot={{ r: 5, fill: '#10b981' }} isAnimationActive={false} />
                                    )}
                                    {hasTab("chat") && (
                                        <Bar yAxisId="left" dataKey="questions" name="questions" fill="#f59e0b" radius={[3, 3, 0, 0]} maxBarSize={24} isAnimationActive={false} />
                                    )}
                                    {hasTab("chat") && (
                                        <Line yAxisId="chatRight" type="linear" dataKey="chatUsers" name="chatUsers" stroke="#8b5cf6" strokeWidth={2.5} dot={false} activeDot={{ r: 4 }} isAnimationActive={false} />
                                    )}
                                    {hasTab("satisfaction") && (
                                        <Bar yAxisId="left" stackId="satisfaction" dataKey="positiveFeedback" name="positiveFeedback" fill="#10b981" radius={[0, 0, 0, 0]} maxBarSize={24} isAnimationActive={false} />
                                    )}
                                    {hasTab("satisfaction") && (
                                        <Bar yAxisId="left" stackId="satisfaction" dataKey="negativeFeedback" name="negativeFeedback" fill="#f43f5e" radius={[3, 3, 0, 0]} maxBarSize={24} isAnimationActive={false} />
                                    )}
                                    {hasTab("satisfaction") && (
                                        <Line yAxisId="npsRight" type="monotone" dataKey="npsAvg" name="npsAvg" stroke="#eab308" strokeWidth={2.5} dot={{ r: 3, fill: '#eab308' }} connectNulls={true} activeDot={{ r: 5 }} isAnimationActive={false} />
                                    )}
                                </ComposedChart>
                            </ResponsiveContainer>
                        </div>
                    )}

                    {/* General User Satisfaction Summary Strip */}
                    {stats?.satisfactionSummary && (
                        <div className="mt-4 pt-3 border-t-2 border-black/15 dark:border-white/15 space-y-2.5" data-testid="users-satisfaction-strip">
                            <div className="grid grid-cols-2 sm:grid-cols-4 gap-2.5">
                                <div className="border-2 border-black dark:border-white bg-white dark:bg-zinc-950 p-2.5">
                                    <div className="text-[10px] font-black text-zinc-500 uppercase">
                                        {isAr ? "نسبة الرضا العام (CSAT)" : "Overall Satisfaction"}
                                    </div>
                                    <div className="text-lg font-black font-mono text-emerald-600 dark:text-emerald-400 mt-0.5">
                                        {stats.satisfactionSummary.satisfactionPct != null ? `${stats.satisfactionSummary.satisfactionPct}%` : "—"}
                                    </div>
                                    <div className="text-[10px] font-bold text-zinc-500">
                                        👍 {stats.satisfactionSummary.positiveCount} · 👎 {stats.satisfactionSummary.negativeCount}
                                    </div>
                                </div>
                                <div className="border-2 border-black dark:border-white bg-white dark:bg-zinc-950 p-2.5">
                                    <div className="text-[10px] font-black text-zinc-500 uppercase">
                                        {isAr ? "متوسط تقييم النجوم (NPS)" : "Avg Star Rating"}
                                    </div>
                                    <div className="text-lg font-black font-mono text-amber-600 dark:text-amber-400 mt-0.5">
                                        {stats.satisfactionSummary.npsAvg != null ? `⭐ ${stats.satisfactionSummary.npsAvg} / 5` : "—"}
                                    </div>
                                    <div className="text-[10px] font-bold text-zinc-500">
                                        {isAr ? `من ${stats.satisfactionSummary.npsCount} تقييم` : `${stats.satisfactionSummary.npsCount} ratings`}
                                    </div>
                                </div>
                                <div className="border-2 border-black dark:border-white bg-white dark:bg-zinc-950 p-2.5">
                                    <div className="text-[10px] font-black text-zinc-500 uppercase">
                                        {isAr ? "تنبيهات الإحباط المرصودة" : "Implicit Frustration"}
                                    </div>
                                    <div className="text-lg font-black font-mono text-rose-600 dark:text-rose-400 mt-0.5">
                                        {stats.satisfactionSummary.implicitFrustrationCount}
                                    </div>
                                    <div className="text-[10px] font-bold text-zinc-500">
                                        {isAr ? `إجمالي التفاعلات: ${stats.satisfactionSummary.totalResponses}` : `Total feedback: ${stats.satisfactionSummary.totalResponses}`}
                                    </div>
                                </div>
                                <div className="border-2 border-black dark:border-white bg-white dark:bg-zinc-950 p-2.5 flex flex-col justify-between">
                                    <div className="text-[10px] font-black text-zinc-500 uppercase">
                                        {isAr ? "عرض على الشارت المجمع" : "Overlay on Chart"}
                                    </div>
                                    <button
                                        type="button"
                                        onClick={() => {
                                            if (!hasTab("satisfaction")) toggleChartTab("satisfaction");
                                        }}
                                        className="mt-1 px-2.5 py-1 border-2 border-black dark:border-white bg-amber-300 hover:bg-amber-400 text-black font-black text-[11px] cursor-pointer transition-colors"
                                    >
                                        {hasTab("satisfaction")
                                            ? (isAr ? "✅ مفعل على الشارت" : "✅ Active on Chart")
                                            : (isAr ? "⭐ إظهار منحنى الرضا" : "⭐ Plot Satisfaction")}
                                    </button>
                                </div>
                            </div>
                        </div>
                    )}
                </div>

                {/* Revenue & Payments + Activity & Engagement */}
                <div className="grid grid-cols-1 lg:grid-cols-2 gap-6 mb-6">
                    {/* Revenue & Payments */}
                    <div className="border-4 border-black dark:border-white bg-zinc-50 dark:bg-zinc-900 p-4">
                        <h3 className="font-black text-xs uppercase tracking-widest flex items-center gap-2 mb-3">
                            <DollarSign className="w-4 h-4 text-emerald-500" /> {isAr ? "الإيرادات والمدفوعات" : "REVENUE & PAYMENTS"}
                        </h3>
                        <div className="grid grid-cols-2 gap-2 mb-3">
                            {[
                                [isAr ? "إجمالي الإيرادات" : "Total Revenue", `${(stats?.totalRevenue || 0).toLocaleString("en-US")} ${isAr ? "ج.م" : "EGP"}`],
                                [isAr ? "الطلبات المدفوعة" : "Paid Orders", stats?.totalPaidOrders || 0],
                                [isAr ? "متوسط الطلب" : "Avg Order", `${stats?.avgOrderValue || 0} ${isAr ? "ج.م" : "EGP"}`],
                                [isAr ? "بانتظار المراجعة" : "Pending Review", stats?.pendingOrders || 0],
                            ].map(([label, value]) => (
                                <div key={String(label)} className="border-2 border-black dark:border-white bg-white dark:bg-zinc-950 p-2">
                                    <div className="text-[9px] font-black text-zinc-500 uppercase">{label}</div>
                                    <div className="font-black font-mono mt-1">{statsLoading ? "..." : value}</div>
                                </div>
                            ))}
                        </div>
                        {stats?.recentOrders?.length ? (
                            <div>
                                <div className="text-[10px] font-black uppercase text-zinc-500 mb-1">{isAr ? "أحدث الطلبات" : "Recent Orders"}</div>
                                <div className="space-y-1">
                                    {stats.recentOrders.slice(0, 6).map((o, i) => (
                                        <div key={i} className="flex items-center justify-between text-[11px] font-mono bg-white dark:bg-zinc-950 px-2 py-1 border border-zinc-200 dark:border-zinc-800">
                                            <span className="font-bold text-black dark:text-white">{o.amount_egp} EGP</span>
                                            <span className={`font-black text-[9px] px-1.5 py-0.5 border ${o.status === "approved" || o.status === "success" ? "bg-green-100 text-green-700 border-green-400" : o.status === "pending" ? "bg-amber-100 text-amber-700 border-amber-400" : "bg-red-100 text-red-700 border-red-400"}`}>
                                                {o.status}
                                            </span>
                                            <span className="text-zinc-400">{new Date(o.created_at).toLocaleDateString()}</span>
                                        </div>
                                    ))}
                                </div>
                            </div>
                        ) : <div className="text-xs font-bold text-zinc-400">{isAr ? "لا توجد طلبات دفع بعد." : "No payment orders yet."}</div>}
                        {stats?.rejectedOrders ? <div className="mt-2 text-[10px] font-black text-red-500">{stats.rejectedOrders} {isAr ? "طلب مرفوض" : "rejected order(s)"}</div> : null}
                    </div>

                    {/* Activity & Engagement */}
                    <div className="border-4 border-black dark:border-white bg-zinc-50 dark:bg-zinc-900 p-4">
                        <h3 className="font-black text-xs uppercase tracking-widest flex items-center gap-2 mb-3">
                            <Zap className="w-4 h-4 text-amber-500" /> {isAr ? "النشاط والتفاعل" : "ACTIVITY & ENGAGEMENT"}
                        </h3>
                        <p className="mb-3 text-[10px] font-bold text-zinc-500">
                            {isAr ? "النشط = مستخدم مسجل فتح صفحة أو أرسل رسالة للشات. الفترات متحركة، واليوم حسب توقيت القاهرة." : "Active means a registered user viewed a page or sent a chat message. MAU/WAU are rolling windows; DAU follows Cairo time."}
                        </p>
                        {stats && !stats.engagementDataComplete && (
                            <div className="mb-3 border-2 border-amber-500 bg-amber-50 dark:bg-amber-950/30 p-2 text-[10px] font-bold text-amber-800 dark:text-amber-200">
                                {isAr ? "تنبيه: تعذر تحميل مصدر واحد للنشاط على الأقل؛ أرقام MAU/WAU/DAU المعروضة جزئية وقد تكون أقل من الحقيقة." : "Warning: at least one activity source could not be loaded; MAU/WAU/DAU are partial and may be understated."}
                            </div>
                        )}
                        <div className="grid grid-cols-1 sm:grid-cols-3 gap-2 mb-3">
                            {[
                                ["MAU", stats?.activeUsers30Days || 0, stats?.activeUsers30DaysRate || 0, isAr ? "آخر 30 يومًا" : "Last 30 days"],
                                ["WAU", stats?.activeUsers7Days || 0, stats?.activeUsers7DaysRate || 0, isAr ? "آخر 7 أيام" : "Last 7 days"],
                                ["DAU", stats?.dau || 0, stats?.dauRate || 0, isAr ? "اليوم — القاهرة" : "Today — Cairo"],
                            ].map(([label, value, rate, sub]) => (
                                <div key={String(label)} className="border-2 border-black dark:border-white bg-white dark:bg-zinc-950 p-2 text-center">
                                    <div className="text-[9px] font-black text-zinc-500 uppercase">{label}</div>
                                    <div className="text-xl font-black font-mono mt-1">{statsLoading ? "..." : `${stats && !stats.engagementDataComplete ? "≥ " : ""}${Number(value).toLocaleString("en-US")}`}</div>
                                    <div className="text-[10px] font-black text-emerald-600 dark:text-emerald-400">{statsLoading ? "..." : `${stats && !stats.engagementDataComplete ? "≥ " : ""}${Number(rate)}%`}</div>
                                    <div className="text-[9px] font-bold text-zinc-400">{String(sub)}</div>
                                </div>
                            ))}
                        </div>
                        <div className="grid grid-cols-2 gap-2 mb-3">
                            {[
                                [isAr ? "مستخدمو الشات (30 يومًا)" : "Chat Users (30d)", markPartial(stats?.chatUsers30Days || 0)],
                                [isAr ? "جلسات الشات" : "Chat Sessions", stats?.chatSessions || 0],
                                [isAr ? "رسائل المستخدمين" : "User Messages", markPartial(stats?.chatMessages || 0)],
                                [isAr ? "نشطون شهريًا من إجمالي المستخدمين" : "Monthly active share of all users", markPartial(`${stats?.activeUsers30DaysRate || 0}%`)],
                            ].map(([label, value]) => (
                                <div key={String(label)} className="border-2 border-black dark:border-white bg-white dark:bg-zinc-950 p-2">
                                    <div className="text-[9px] font-black text-zinc-500 uppercase">{label}</div>
                                    <div className="font-black font-mono mt-1">{statsLoading ? "..." : value}</div>
                                </div>
                            ))}
                        </div>
                        <div className="text-[10px] font-bold text-zinc-500 uppercase tracking-wider">
                            {isAr ? `تيليجرام: ${stats?.withTelegram || 0} (${stats?.telegramRate || 0}%) · اشتراكات الخدمات: ${Object.values(stats?.botServices || {}).reduce((a, b) => a + b, 0)}` : `Telegram: ${stats?.withTelegram || 0} (${stats?.telegramRate || 0}%) · Bot services: ${Object.values(stats?.botServices || {}).reduce((a, b) => a + b, 0)}`}
                        </div>
                    </div>
                </div>

                {/* Portfolio & Top Stocks + Email Demographics */}
                <div className="grid grid-cols-1 lg:grid-cols-2 gap-6 mb-6">
                    {/* Portfolio & Top Stocks */}
                    <div className="border-4 border-black dark:border-white bg-zinc-50 dark:bg-zinc-900 p-4">
                        <h3 className="font-black text-xs uppercase tracking-widest flex items-center gap-2 mb-3">
                            <TrendingUp className="w-4 h-4 text-emerald-500" /> {isAr ? "المحافظ والأسهم الأكثر امتلاكًا" : "PORTFOLIO & TOP STOCKS"}
                            <button onClick={loadPortfolio} disabled={portfolioLoading} className="ml-auto border-2 border-black dark:border-white px-2 py-1 text-[9px] font-black hover:bg-emerald-100 dark:hover:bg-emerald-900/40">
                                {portfolioLoading ? "..." : isAr ? "عرض محافظ المستخدمين" : "VIEW USER PORTFOLIOS"}
                            </button>
                        </h3>
                        <div className="grid grid-cols-2 gap-2 mb-3">
                            <div className="border-2 border-black dark:border-white bg-white dark:bg-zinc-950 p-2">
                                <div className="text-[9px] font-black text-zinc-500 uppercase">{isAr ? "مستخدمو المحافظ" : "Portfolio Users"}</div>
                                <div className="text-xl font-black font-mono mt-1">{statsLoading ? "..." : stats?.portfolioUsers || 0}</div>
                            </div>
                            <div className="border-2 border-black dark:border-white bg-white dark:bg-zinc-950 p-2">
                                <div className="text-[9px] font-black text-zinc-500 uppercase">{isAr ? "المراكز المفتوحة" : "Open Positions"}</div>
                                <div className="text-xl font-black font-mono mt-1">{statsLoading ? "..." : stats?.totalOpenPositions || 0}</div>
                            </div>
                        </div>
                        {stats?.topStocks?.length ? (
                            <div>
                                <div className="text-[10px] font-black uppercase text-zinc-500 mb-1">{isAr ? "الأسهم الأكثر امتلاكًا" : "Most Held Stocks"}</div>
                                <div className="space-y-1">
                                    {stats.topStocks.slice(0, 8).map((s, i) => (
                                        <div key={s.symbol} className="flex items-center justify-between text-[11px] font-mono bg-white dark:bg-zinc-950 px-2 py-1 border border-zinc-200 dark:border-zinc-800">
                                            <span className="font-black text-black dark:text-white">#{i + 1}</span>
                                            <span className="font-bold flex-1 ml-2">{s.symbol}</span>
                                            <span className="font-black px-1.5 py-0.5 bg-emerald-100 dark:bg-emerald-900/40 text-emerald-700 dark:text-emerald-300 border border-emerald-400">{s.count}</span>
                                        </div>
                                    ))}
                                </div>
                            </div>
                        ) : <div className="text-xs font-bold text-zinc-400">{isAr ? "لا توجد مراكز بالمحافظ بعد." : "No portfolio positions yet."}</div>}
                        {portfolio && <div className="mt-4 border-t-2 border-zinc-300 dark:border-zinc-700 pt-3">
                            <div className="grid grid-cols-2 gap-2 mb-3 text-[10px] font-black">
                                <div className="bg-emerald-100 dark:bg-emerald-950/40 p-2">{isAr ? "قيمة المحافظ المسعّرة" : "Priced portfolio value"}<div className="text-base font-mono">{portfolio.totalPortfolioValue.toLocaleString()} {isAr ? "ج.م" : "EGP"}</div></div>
                                <div className="bg-zinc-100 dark:bg-zinc-800 p-2">{isAr ? "آخر تاريخ أسعار" : "Latest price date"}<div className="text-base font-mono">{portfolio.latestPriceDate || "—"}</div></div>
                            </div>
                            <div className="text-[10px] font-black uppercase text-zinc-500 mb-1">{isAr ? "المستخدمون وعدد الأسهم وقيمة المحفظة" : "Users · holdings · portfolio value"}</div>
                            <div className="max-h-64 overflow-auto space-y-1">
                                {portfolio.users.slice(0, 20).map((user) => <div key={user.user_id} className="flex items-center gap-2 text-[11px] border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-950 px-2 py-1.5">
                                    <span className="font-bold flex-1 truncate">{user.display_name || user.email || user.user_id.slice(0, 8)}</span>
                                    <span className="font-mono shrink-0">{user.positions_count} {isAr ? "سهم" : "stocks"}</span>
                                    <span className="font-black font-mono text-emerald-600 dark:text-emerald-400 shrink-0">{user.portfolio_value.toLocaleString()} {isAr ? "ج.م" : "EGP"}</span>
                                </div>)}
                            </div>
                            {portfolio.users.length === 0 && <div className="text-xs font-bold text-zinc-400">{isAr ? "لا توجد محافظ نشطة." : "No active portfolios."}</div>}
                            <div className="text-[9px] text-zinc-500 mt-2">{isAr ? "القيمة = الكمية × آخر سعر إغلاق متاح؛ الأسهم بلا سعر لا تدخل في الإجمالي." : "Value = quantity × latest available close; unpriced holdings are excluded from totals."}</div>
                        </div>}
                    </div>

                    {/* Email Domains & Demographics */}
                    <div className="border-4 border-black dark:border-white bg-zinc-50 dark:bg-zinc-900 p-4">
                        <h3 className="font-black text-xs uppercase tracking-widest flex items-center gap-2 mb-3">
                            <Globe className="w-4 h-4 text-cyan-500" /> {isAr ? "نطاقات البريد وخصائص المستخدمين" : "EMAIL DOMAINS & DEMOGRAPHICS"}
                        </h3>
                        {/* Languages */}
                        <div className="mb-3">
                            <div className="text-[10px] font-black uppercase text-zinc-500 mb-1">{isAr ? "اللغات" : "Languages"}</div>
                            <div className="flex items-center gap-2 font-mono text-xs">
                                <div className="flex-1 bg-white dark:bg-zinc-950 p-2 border-2 border-black dark:border-white flex justify-between">
                                    <span className="font-bold">EN</span>
                                    <span className="font-black">{stats?.languages?.en || 0}</span>
                                </div>
                                <div className="flex-1 bg-white dark:bg-zinc-950 p-2 border-2 border-black dark:border-white flex justify-between">
                                    <span className="font-bold">AR</span>
                                    <span className="font-black">{stats?.languages?.ar || 0}</span>
                                </div>
                            </div>
                        </div>
                        {/* Email Domains */}
                        {stats?.emailDomains?.length ? (
                            <div>
                                <div className="text-[10px] font-black uppercase text-zinc-500 mb-1">{isAr ? "أكثر نطاقات البريد" : "Top Email Domains"}</div>
                                <div className="space-y-1 font-mono text-[11px]">
                                    {stats.emailDomains.map((d) => (
                                        <div key={d.domain} className="flex justify-between items-center bg-white dark:bg-zinc-950 px-2 py-1 border border-zinc-200 dark:border-zinc-800">
                                            <span className="text-zinc-600 dark:text-zinc-300 font-bold">{d.domain}</span>
                                            <span className="font-black px-1.5 py-0.5 bg-cyan-100 dark:bg-cyan-900/40 text-cyan-700 dark:text-cyan-300 border border-cyan-400">{d.count}</span>
                                        </div>
                                    ))}
                                </div>
                            </div>
                        ) : <div className="text-xs font-bold text-zinc-400">{isAr ? "بيانات البريد غير متاحة." : "Email data unavailable."}</div>}
                        {/* Bot Services */}
                        <div className="mt-3">
                            <div className="text-[10px] font-black uppercase text-zinc-500 mb-1">{isAr ? "اشتراكات خدمات البوت" : "Bot Service Subscriptions"}</div>
                            <div className="space-y-1 font-mono text-[11px]">
                                {Object.entries(stats?.botServices || {}).map(([key, count]) => (
                                    <div key={key} className="flex justify-between items-center bg-white dark:bg-zinc-950 px-2 py-1 border border-zinc-200 dark:border-zinc-800">
                                        <span className="text-zinc-600 dark:text-zinc-300 font-bold">{(isAr ? SERVICE_LABELS_AR[key] : SERVICE_LABELS[key]) || key}</span>
                                        <span className="font-black px-1.5 py-0.5 bg-blue-100 dark:bg-blue-900/40 text-blue-700 dark:text-blue-300 border border-blue-400">{count}</span>
                                    </div>
                                ))}
                            </div>
                        </div>
                    </div>
                </div>

                {/* Pro Cohort & Product Usage */}
                <div className="border-4 border-black dark:border-white bg-zinc-50 dark:bg-zinc-900 p-4 mb-2">
                    <div className="flex items-center justify-between gap-3 mb-3">
                        <h3 className="font-black text-xs uppercase tracking-widest flex items-center gap-2">
                            <Crown className="w-4 h-4 text-indigo-500" /> {isAr ? "مشتركو برو واستخدام المنتجات" : "PRO COHORT & PRODUCT USAGE"}
                        </h3>
                        {stats && !stats.activityTelemetryAvailable && <span className="text-[10px] font-black text-amber-600 border-2 border-amber-500 px-2 py-1">{isAr ? "تتبع الصفحات يبدأ بعد إعداد جدول النشاط" : "PAGE TRACKING STARTS AFTER MIGRATION"}</span>}
                    </div>
                    <div className="grid grid-cols-2 lg:grid-cols-4 gap-3 mb-4">
                        {[
                            [isAr ? "مشتركو برو النشطون" : "Active Pro", stats?.activeProUsers || 0, isAr ? "مستخدم" : "users"],
                            [isAr ? "مشتركو برو مستخدمو الشات" : "Pro using chat", markPartial(`${stats?.proChatUsers || 0} (${stats?.proChatRate || 0}%)`), isAr ? "من مشتركي برو النشطين" : "of active Pro"],
                            [isAr ? "مشتركو برو مستخدمو الصفحات" : "Pro using pages", markPartial(`${stats?.proPageUsers || 0} (${stats?.proPageRate || 0}%)`), isAr ? "من المستخدمين المتتبَّعين" : "tracked users"],
                            [isAr ? "التحويل إلى الاشتراك المدفوع" : "Paid conversion", `${stats?.paidConversionRate || 0}%`, isAr ? "من المسجلين إلى برو" : "registered → Pro"],
                        ].map(([label, value, hint]) => (
                            <div key={String(label)} className="border-4 border-black dark:border-white bg-indigo-50 dark:bg-indigo-950/30 p-3">
                                <div className="text-[10px] font-black uppercase tracking-widest text-zinc-500">{label}</div>
                                <div className="text-2xl font-black font-mono mt-1">{statsLoading ? "..." : value}</div>
                                <div className="text-[10px] font-bold text-indigo-600 dark:text-indigo-300 mt-1">{hint}</div>
                            </div>
                        ))}
                    </div>
                    <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
                        <div className="bg-white dark:bg-zinc-950 border-2 border-black dark:border-white p-3">
                            <div className="flex items-center justify-between mb-2">
                                <h4 className="font-black text-[10px] uppercase tracking-widest flex items-center gap-1"><Globe className="w-3 h-3 text-cyan-500" /> {isAr ? "أكثر الصفحات — الجميع" : "TOP PAGES — ALL"}</h4>
                                <span className="text-[10px] font-bold text-zinc-500">{markPartial(stats?.pageUsers30Days || 0)} {isAr ? "مستخدم" : "users"}</span>
                            </div>
                            <div className="space-y-1">
                                {(stats?.topPages || []).slice(0, 5).map((row) => <div key={row.path} className="flex items-center justify-between gap-2 text-[11px] font-mono border-b border-zinc-200 dark:border-zinc-800 pb-1"><span className="font-bold truncate">{row.path}</span><span className="text-zinc-500 shrink-0">{row.users}u · {row.views}v</span></div>)}
                                {!stats?.topPages?.length && <div className="text-[10px] font-bold text-zinc-400">{isAr ? "لا توجد أحداث." : "No events."}</div>}
                            </div>
                        </div>
                        <div className="bg-white dark:bg-zinc-950 border-2 border-black dark:border-white p-3">
                            <div className="flex items-center justify-between mb-2">
                                <h4 className="font-black text-[10px] uppercase tracking-widest flex items-center gap-1"><Crown className="w-3 h-3 text-indigo-500" /> {isAr ? "أكثر الصفحات — برو" : "TOP PAGES — PRO"}</h4>
                                <span className="text-[10px] font-bold text-zinc-500">{isAr ? `الشات فقط: ${stats?.proChatOnlyUsers || 0}` : `Chat-only: ${stats?.proChatOnlyUsers || 0}`}</span>
                            </div>
                            <div className="space-y-1">
                                {(stats?.proTopPages || []).slice(0, 5).map((row) => <div key={row.path} className="flex items-center justify-between gap-2 text-[11px] font-mono border-b border-zinc-200 dark:border-zinc-800 pb-1"><span className="font-bold truncate">{row.path}</span><span className="text-zinc-500 shrink-0">{row.users}u · {row.views}v</span></div>)}
                                {!stats?.proTopPages?.length && <div className="text-[10px] font-bold text-zinc-400">{isAr ? "لا توجد أحداث لمشتركي برو." : "No Pro events."}</div>}
                            </div>
                        </div>
                    </div>
                </div>
                </>}
            </div>

            {/* ─── USER MANAGEMENT TABLE ─── */}
            <div className="border-4 border-black dark:border-white bg-white dark:bg-zinc-950 min-w-0 p-3 sm:p-6 shadow-[6px_6px_0px_0px_rgba(0,0,0,1)] dark:shadow-[6px_6px_0px_0px_rgba(255,255,255,1)]">
                <div className="flex flex-col md:flex-row md:items-center justify-between gap-4 mb-6">
                    <h2 className="text-base sm:text-xl font-black uppercase tracking-widest flex items-center gap-2 sm:gap-3">
                        <UsersIcon className="w-6 h-6" />
                        {isAr ? "قائمة المستخدمين" : "USER DIRECTORY"}
                    </h2>

                    <div className="flex flex-wrap items-center gap-3 min-w-0">
                        {/* Search Bar */}
                        <div className="relative w-full sm:w-auto min-w-0">
                            <Search className={`absolute ${isAr ? "right-3" : "left-3"} top-1/2 -translate-y-1/2 w-4 h-4 text-zinc-400`} />
                            <input
                                type="text"
                                value={search}
                                onChange={(e) => { setSearch(e.target.value); setPage(0); }}
                                placeholder={isAr ? "ابحث باسم المستخدم أو البريد..." : "Search users by name..."}
                                className={`h-10 ${isAr ? "pr-9 pl-4" : "pl-9 pr-4"} w-full sm:w-60 border-4 border-black dark:border-white bg-zinc-50 dark:bg-zinc-900 font-bold text-xs uppercase tracking-wider focus:outline-none focus:ring-2 focus:ring-blue-500`}
                            />
                        </div>

                        {/* Filter Pill Dropdown */}
                         <div className="relative flex items-center border-4 border-black dark:border-white bg-white dark:bg-zinc-900">
                             <SlidersHorizontal className="w-4 h-4 ml-2 text-zinc-400" />
                             <button type="button" onClick={() => setPlanMenuOpen((open) => !open)} className="h-9 min-w-[175px] px-3 flex items-center justify-between gap-3 text-start text-black dark:text-white font-black text-xs uppercase tracking-wider focus:outline-none">
                                 <span>{(isAr ? { ALL: "كل المستخدمين", PRO: "مشتركو برو", TRIAL: "تجريبي نشط الآن", TRIAL_ALL: "كل التجريبي (نشط + منتهي)", FREE: "الخطة المجانية", TELEGRAM: "مرتبطون بتليجرام" } : { ALL: "All Users", PRO: "PRO Plan Only", TRIAL: "Active Trial Now", TRIAL_ALL: "All Trials (Active + Past)", FREE: "Free Plan Only", TELEGRAM: "Telegram Linked" })[planFilter]}</span>
                                 <span className="text-zinc-400">▾</span>
                             </button>
                             {planMenuOpen && <div className="absolute z-50 top-full inset-x-0 mt-1 border-4 border-black dark:border-white bg-white dark:bg-zinc-950 shadow-[4px_4px_0px_rgba(0,0,0,1)] dark:shadow-[4px_4px_0px_rgba(255,255,255,1)]">
                                 {["ALL", "PRO", "TRIAL", "TRIAL_ALL", "FREE", "TELEGRAM"].map((value) => {
                                     const labels: Record<string, string> = isAr ? { ALL: "كل المستخدمين", PRO: "مشتركو برو", TRIAL: "تجريبي نشط الآن", TRIAL_ALL: "كل التجريبي (نشط + منتهي)", FREE: "الخطة المجانية", TELEGRAM: "مرتبطون بتليجرام" } : { ALL: "All Users", PRO: "PRO Plan Only", TRIAL: "Active Trial Now", TRIAL_ALL: "All Trials (Active + Past)", FREE: "Free Plan Only", TELEGRAM: "Telegram Linked" };
                                     return <button key={value} type="button" onClick={() => { setPlanFilter(value); setPage(0); setPlanMenuOpen(false); }} className={`block w-full px-3 py-2 text-start text-xs font-black uppercase tracking-wider ${planFilter === value ? "bg-blue-600 text-white" : "bg-white dark:bg-zinc-950 text-black dark:text-white hover:bg-blue-100 dark:hover:bg-blue-950"}`}>{labels[value]}</button>;
                                 })}
                             </div>}
                         </div>

                        <button
                            onClick={fetchUsers}
                            className="h-10 px-4 border-4 border-black dark:border-white bg-zinc-100 dark:bg-zinc-800 font-black text-xs uppercase tracking-wider hover:bg-zinc-200 dark:hover:bg-zinc-700 flex items-center gap-2 shadow-[2px_2px_0px_rgba(0,0,0,1)] dark:shadow-[2px_2px_0px_rgba(255,255,255,1)]"
                        >
                            <RefreshCw className={`w-4 h-4 ${loading ? "animate-spin" : ""}`} />
                            {isAr ? "تحديث القائمة" : "REFRESH TABLE"}
                        </button>
                    </div>
                </div>

                <div className="text-[10px] font-bold text-zinc-500 uppercase tracking-wider mb-3">
                    {isAr ? `عرض ${filteredUsers.length} من ${total} مستخدم • الصفحة ${page + 1} من ${totalPages || 1}` : `Showing ${filteredUsers.length} of ${total} users • Page ${page + 1} of ${totalPages || 1}`}
                </div>

                {loading && !users.length ? (
                    <div className="flex items-center justify-center h-40 text-zinc-400 font-bold uppercase tracking-widest">
                        <RefreshCw className="w-5 h-5 animate-spin mr-3" />
                        {isAr ? "جارٍ تحميل المستخدمين..." : "Loading user directory..."}
                    </div>
                ) : !filteredUsers.length ? (
                    <div className="flex items-center justify-center h-40 text-zinc-400 font-bold uppercase tracking-widest">
                        {isAr ? "لا يوجد مستخدمون مطابقون" : "No matching users found"}
                    </div>
                ) : (
                    <div className="min-w-0 overflow-x-auto sm:-mx-2">
                        <table className={`${styles.userDirectory} w-full text-xs font-mono`}>
                            <thead>
                                <tr className="border-b-4 border-black dark:border-white bg-zinc-100 dark:bg-zinc-900 text-zinc-900 dark:text-zinc-100">
                                    <th className="px-4 py-3.5 text-start uppercase tracking-widest font-black">{isAr ? "المستخدم" : "User"}</th>
                                    <th className="px-3 py-3.5 text-start uppercase tracking-widest font-black">{isAr ? "خطة الاشتراك" : "Subscription"}</th>
                                    <th className="px-3 py-3.5 text-start uppercase tracking-widest font-black">{isAr ? "رسائل الشات" : "Chat Quota"}</th>
                                                                        <th className="px-3 py-3.5 text-start uppercase tracking-widest font-black">{isAr ? "اللغة" : "Language"}</th>
                                    <th className="px-3 py-3.5 text-start uppercase tracking-widest font-black">{isAr ? "تاريخ التسجيل" : "Joined"}</th>
                                    <th className="px-3 py-3.5 text-start uppercase tracking-widest font-black">{isAr ? "نهاية الاشتراك" : "Sub Expiry"}</th>
                                    <th className="px-3 py-3.5 text-center uppercase tracking-widest font-black">{isAr ? "إجراءات" : "Actions"}</th>
                                </tr>
                            </thead>
                            <tbody>
                                {filteredUsers.map((u) => {
                                    const isUserPro = ["pro", "lifetime", "pro_lifetime", "pro_6m", "pro_1y"].includes(u.subscription?.plan_id || "") && u.subscription?.status === "active";
                                    const isLifetime = u.subscription?.plan_id === "lifetime" || u.subscription?.plan_id === "pro_lifetime";
                                    const trialEnd = u.trial?.expires_at || (u.subscription?.status === "trialing" ? u.subscription?.current_period_end : null);
                                    const hasUsedTrial = Boolean(u.trial || u.subscription?.status === "trialing");
                                    const isTrialActive = !isUserPro && Boolean(trialEnd && new Date(trialEnd).getTime() > Date.now());
                                    const isTrialExpired = !isUserPro && hasUsedTrial && !isTrialActive;
                                    const subEnd = isUserPro ? u.subscription?.current_period_end : trialEnd;
                                    return (
                                        <tr
                                            key={u.id}
                                            className="border-b-2 border-zinc-200 dark:border-zinc-800 hover:bg-blue-50/50 dark:hover:bg-blue-950/20 transition-colors cursor-pointer"
                                            onClick={() => fetchDetail(u.id)}
                                        >
                                            {/* User Info */}
                                            <td data-label={isAr ? "المستخدم" : "User"} className="px-4 py-3">
                                                <div className="flex items-center gap-3">
                                                    {u.avatar_url ? (
                                                        <img src={u.avatar_url} alt={u.display_name || u.username || "User avatar"} className="w-8 h-8 rounded-full border-2 border-black dark:border-white object-cover shrink-0" />
                                                    ) : (
                                                        <div className="w-8 h-8 rounded-full border-2 border-black dark:border-white bg-blue-100 dark:bg-blue-900 flex items-center justify-center font-black text-xs text-blue-700 dark:text-blue-300 shrink-0">
                                                            {(u.display_name || u.username || u.email || "?")[0].toUpperCase()}
                                                        </div>
                                                    )}
                                                    <div className="min-w-0">
                                                        <div className="font-bold text-black dark:text-white text-sm lg:text-xs lg:truncate lg:max-w-[180px] [overflow-wrap:anywhere]">{u.display_name || u.username || "—"}</div>
                                                        <div className="text-[11px] font-semibold text-blue-600 dark:text-blue-400 lg:truncate lg:max-w-[200px] [overflow-wrap:anywhere]">{u.email || u.username || "—"}</div>
                                                        {u.whatsapp_number && (
                                                            <div className="flex items-center gap-1 mt-0.5" onClick={(e) => e.stopPropagation()}>
                                                                <a
                                                                    href={`https://wa.me/20${u.whatsapp_number.replace(/^0/, "")}`}
                                                                    target="_blank"
                                                                    rel="noopener noreferrer"
                                                                    className="inline-flex items-center gap-1 px-1.5 py-0.5 bg-emerald-50 dark:bg-emerald-950/40 text-emerald-700 dark:text-emerald-300 border border-emerald-500 text-[10px] font-mono font-bold hover:bg-emerald-100 transition-colors"
                                                                    title={isAr ? "مراسلة واتساب" : "Chat on WhatsApp"}
                                                                >
                                                                    <Smartphone className="w-2.5 h-2.5" />
                                                                    {u.whatsapp_number}
                                                                </a>
                                                            </div>
                                                        )}
                                                        <div className="text-[9px] text-zinc-400 truncate font-mono">{u.id.slice(0, 10)}...</div>
                                                    </div>
                                                </div>
                                            </td>

                                            {/* Plan & Cancel Action */}
                                            <td data-label={isAr ? "خطة الاشتراك" : "Subscription"} className="px-3 py-3" onClick={(e) => e.stopPropagation()}>
                                                <div className="flex flex-col gap-1.5 items-start">
                                                    {isUserPro ? (
                                                        <div className="flex items-center gap-2">
                                                            <span className={`inline-flex items-center gap-1 px-2 py-0.5 border-2 border-black dark:border-white font-black text-[10px] uppercase tracking-wider ${isLifetime ? 'bg-purple-300 text-purple-950 shadow-[2px_2px_0px_#000]' : 'bg-[#FFE600] text-black shadow-[2px_2px_0px_#000]'}`}>
                                                                <Crown className="w-3 h-3 text-black" />
                                                                {isLifetime ? "LIFETIME" : "PRO"}
                                                            </span>
                                                            <button
                                                                onClick={() => runSubscriptionAction(u.id, "cancel_subscription")}
                                                                disabled={subscriptionActionLoading}
                                                                className="border-2 border-red-500 bg-red-50 hover:bg-red-500 hover:text-white px-2 py-0.5 text-[10px] font-black text-red-700 transition-colors disabled:opacity-50 dark:bg-red-950/30 dark:text-red-300"
                                                                title={isAr ? "إلغاء اشتراك برو لهذا المستخدم" : "Cancel Pro subscription"}
                                                            >
                                                                {isAr ? "إلغاء برو" : "Cancel Pro"}
                                                            </button>
                                                        </div>
                                                    ) : isTrialActive ? (
                                                        <div className="flex items-center gap-1.5 flex-wrap">
                                                            <span className="inline-flex items-center gap-1 px-2 py-0.5 border-2 border-black dark:border-white font-black text-[10px] uppercase tracking-wider bg-amber-300 text-black shadow-[2px_2px_0px_#000]">
                                                                <Clock className="w-3 h-3 text-black" />
                                                                {isAr ? "تجريبي نشط (TRIAL)" : "TRIAL (ACTIVE)"}
                                                            </span>
                                                            <button
                                                                onClick={() => runSubscriptionAction(u.id, "cancel_subscription")}
                                                                disabled={subscriptionActionLoading}
                                                                className="border-2 border-red-500 bg-red-50 hover:bg-red-500 hover:text-white px-2 py-0.5 text-[10px] font-black text-red-700 transition-colors disabled:opacity-50 dark:bg-red-950/30 dark:text-red-300"
                                                                title={isAr ? "إلغاء الفترة التجريبية فوراً وإعادة المستخدم للمجاني" : "Cancel trial and revert to free"}
                                                            >
                                                                {isAr ? "إلغاء التجربة" : "Cancel Trial"}
                                                            </button>
                                                        </div>
                                                    ) : isTrialExpired ? (
                                                        <div className="flex flex-wrap items-center gap-1.5">
                                                            <span className="inline-flex items-center gap-1 px-2 py-0.5 border border-zinc-300 dark:border-zinc-700 font-bold text-[10px] text-zinc-500 dark:text-zinc-400 bg-zinc-100 dark:bg-zinc-800">
                                                                {isAr ? "مجاني" : "Free"}
                                                            </span>
                                                            <span className="inline-flex items-center gap-1 px-1.5 py-0.5 border border-amber-500/60 bg-amber-50 dark:bg-amber-950/30 font-black text-[9px] text-amber-700 dark:text-amber-300">
                                                                {isAr ? "انتهت التجربة" : "Trial Ended"}
                                                            </span>
                                                        </div>
                                                    ) : (
                                                        <span className="inline-flex items-center gap-1 px-2 py-0.5 border border-zinc-300 dark:border-zinc-700 font-bold text-[10px] text-zinc-500 dark:text-zinc-400 bg-zinc-100 dark:bg-zinc-800">
                                                            {isAr ? "مجاني" : "Free"}
                                                        </span>
                                                    )}
                                                    {u.payment_review_status === "pending_review" && (
                                                        <span className="inline-flex items-center gap-1 border border-amber-500 bg-amber-50 px-1.5 py-0.5 text-[9px] font-black text-amber-700 dark:bg-amber-950/30 dark:text-amber-300">
                                                            <AlertCircle className="w-3 h-3" /> {isAr ? "قيد المراجعة" : "Under Review"}
                                                        </span>
                                                    )}
                                                </div>
                                            </td>

                                            {/* Chat Quota / Messages */}
                                            <td data-label={isAr ? "رسائل الشات" : "Chat Quota"} className="px-3 py-3 whitespace-nowrap">
                                                {(() => {
                                                    const q = u.chat_quota;
                                                    if (!q) {
                                                        return <span className="text-zinc-400 font-bold text-xs">—</span>;
                                                    }

                                                    if (q.plan_type === "pro") {
                                                        return (
                                                            <div className="flex flex-col gap-0.5 items-start">
                                                                <span className="inline-flex items-center gap-1.5 px-2 py-0.5 border border-purple-500/80 bg-purple-50 dark:bg-purple-950/40 text-purple-950 dark:text-purple-200 font-black text-[11px] shadow-sm">
                                                                    <MessageSquare className="w-3 h-3 text-purple-600 dark:text-purple-400 shrink-0" />
                                                                    <span>{isAr ? `${q.used} رسالة` : `${q.used} msgs`}</span>
                                                                </span>
                                                                <span className="text-[10px] text-zinc-500 dark:text-zinc-400 font-bold">
                                                                    {isAr ? "منذ آخر تجديد" : "since renewal"}
                                                                </span>
                                                            </div>
                                                        );
                                                    }

                                                    if (q.plan_type === "trial") {
                                                        return (
                                                            <div className="flex flex-col gap-0.5 items-start">
                                                                <span className={`inline-flex items-center gap-1.5 px-2 py-0.5 border font-black text-[11px] shadow-sm ${
                                                                    isTrialActive 
                                                                        ? "border-amber-500 bg-amber-50 dark:bg-amber-950/40 text-amber-900 dark:text-amber-200" 
                                                                        : "border-zinc-300 dark:border-zinc-700 bg-zinc-100 dark:bg-zinc-800 text-zinc-600 dark:text-zinc-300"
                                                                }`}>
                                                                    <MessageSquare className="w-3 h-3 text-amber-600 dark:text-amber-400 shrink-0" />
                                                                    <span>
                                                                        {isAr ? `${q.used} رسالة (تجريبي)` : `${q.used} msgs (trial)`}
                                                                    </span>
                                                                </span>
                                                                <span className="text-[10px] text-amber-700 dark:text-amber-300 font-bold">
                                                                    {isAr ? `فاضل ${q.remaining} من ${q.limit}` : `${q.remaining} of ${q.limit} left`}
                                                                </span>
                                                            </div>
                                                        );
                                                    }

                                                    // Free user
                                                    const isDepleted = q.remaining === 0;
                                                    const isLow = q.remaining > 0 && q.remaining <= 3;
                                                    const badgeColor = isDepleted
                                                        ? "border-red-400 bg-red-50 dark:bg-red-950/40 text-red-700 dark:text-red-300"
                                                        : isLow
                                                        ? "border-amber-400 bg-amber-50 dark:bg-amber-950/40 text-amber-700 dark:text-amber-300"
                                                        : "border-emerald-500/80 bg-emerald-50 dark:bg-emerald-950/40 text-emerald-800 dark:text-emerald-200";

                                                    return (
                                                        <div className="flex flex-col gap-0.5 items-start">
                                                            <span className={`inline-flex items-center gap-1.5 px-2 py-0.5 border font-black text-[11px] shadow-sm ${badgeColor}`}>
                                                                <MessageSquare className="w-3 h-3 shrink-0" />
                                                                <span>
                                                                    {isAr ? `فاضل ${q.remaining} من ${q.limit}` : `${q.remaining} of ${q.limit} left`}
                                                                </span>
                                                            </span>
                                                            <div className="flex items-center gap-1 text-[10px] font-bold">
                                                                {q.limit === 20 ? (
                                                                    <span className="inline-flex items-center gap-0.5 text-blue-600 dark:text-blue-400" title={isAr ? "مفعل البوت وحصل على 10 رسائل إضافية كبونص" : "Bot linked (+10 bonus messages)"}>
                                                                        <Bot className="w-2.5 h-2.5" />
                                                                        {isAr ? "بوت مفعل (20)" : "Bot linked (20)"}
                                                                    </span>
                                                                ) : (
                                                                    <span className="text-zinc-500 dark:text-zinc-400">{isAr ? `استهلك ${q.used}` : `used ${q.used}`}</span>
                                                                )}
                                                            </div>
                                                        </div>
                                                    );
                                                })()}
                                            </td>

                                                                                        {/* Language */}
                                            <td data-label={isAr ? "اللغة" : "Language"} className="px-3 py-3">
                                                <span className="inline-flex items-center gap-1 font-bold text-zinc-600 dark:text-zinc-300">
                                                    <Globe className="w-3 h-3 text-zinc-400 shrink-0" />
                                                    {(u.language || "ar").toUpperCase()}
                                                </span>
                                            </td>

                                            {/* Registration Date (Joined) */}
                                            <td data-label={isAr ? "التسجيل" : "Joined"} className="px-3 py-3 whitespace-nowrap">
                                                <div className="flex items-center gap-1.5 text-zinc-600 dark:text-zinc-300 font-bold">
                                                    <Calendar className="w-3 h-3 text-zinc-400 shrink-0" />
                                                    <span>{new Date(u.created_at).toLocaleDateString(isAr ? "ar-EG" : "en-US")}</span>
                                                </div>
                                                <div className="text-[10px] text-zinc-400 mt-0.5">
                                                    {new Date(u.created_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}
                                                </div>
                                            </td>

                                            {/* Subscription Expiration Date */}
                                            <td data-label={isAr ? "نهاية الاشتراك" : "Sub Expiry"} className="px-3 py-3 whitespace-nowrap">
                                                {isUserPro && isLifetime ? (
                                                    <div>
                                                        <span className="inline-flex items-center gap-1 px-2 py-0.5 border border-purple-500 bg-purple-50 dark:bg-purple-950/40 text-purple-700 dark:text-purple-300 font-bold text-[11px]">
                                                            <Crown className="w-3 h-3 shrink-0 text-yellow-500 fill-yellow-500" />
                                                            {isAr ? "مدى الحياة" : "Lifetime"}
                                                        </span>
                                                        <div className="text-[10px] text-purple-600 dark:text-purple-400 mt-0.5 font-bold">
                                                            {isAr ? "دائم للأبد 👑" : "Forever 👑"}
                                                        </div>
                                                    </div>
                                                ) : isUserPro && subEnd ? (
                                                    <div>
                                                        <span className="inline-flex items-center gap-1 px-2 py-0.5 border border-emerald-500 bg-emerald-50 dark:bg-emerald-950/40 text-emerald-700 dark:text-emerald-300 font-bold text-[11px]">
                                                            <Clock className="w-3 h-3 shrink-0" />
                                                            {new Date(subEnd).toLocaleDateString(isAr ? "ar-EG" : "en-US")}
                                                        </span>
                                                        <div className="text-[10px] text-emerald-600 dark:text-emerald-400 mt-0.5 font-bold">
                                                            {(() => {
                                                                const diffDays = Math.ceil((new Date(subEnd).getTime() - Date.now()) / (1000 * 60 * 60 * 24));
                                                                if (diffDays > 0) return isAr ? `متبقي ${diffDays} يوم` : `${diffDays} days left`;
                                                                return isAr ? "منتهي" : "Expired";
                                                            })()}
                                                        </div>
                                                    </div>
                                                ) : (isTrialActive || isTrialExpired) && subEnd ? (
                                                    <div>
                                                        <span className={`inline-flex items-center gap-1 px-2 py-0.5 border font-bold text-[11px] ${isTrialActive ? "border-amber-500 bg-amber-50 dark:bg-amber-950/40 text-amber-700 dark:text-amber-300" : "border-zinc-300 dark:border-zinc-700 bg-zinc-100 dark:bg-zinc-800 text-zinc-500"}`}>
                                                            <Clock className="w-3 h-3 shrink-0" />
                                                            {new Date(subEnd).toLocaleDateString(isAr ? "ar-EG" : "en-US")}
                                                        </span>
                                                        <div className={`text-[10px] mt-0.5 font-bold ${isTrialActive ? "text-amber-600 dark:text-amber-400" : "text-zinc-400"}`}>
                                                            {(() => {
                                                                const diffHours = Math.ceil((new Date(subEnd).getTime() - Date.now()) / (1000 * 60 * 60));
                                                                if (diffHours > 24) {
                                                                    const diffDays = Math.ceil(diffHours / 24);
                                                                    return isAr ? `متبقي ${diffDays} يوم تجريبي` : `${diffDays}d trial left`;
                                                                }
                                                                if (diffHours > 0) return isAr ? `متبقي ${diffHours} ساعة` : `${diffHours}h left`;
                                                                return isAr ? "انتهت التجربة" : "Trial expired";
                                                            })()}
                                                        </div>
                                                    </div>
                                                ) : isUserPro ? (
                                                    <span className="text-emerald-600 dark:text-emerald-400 font-bold text-[11px]">—</span>
                                                ) : (
                                                    <span className="text-zinc-400 font-bold text-[11px]">—</span>
                                                )}
                                            </td>

                                            {/* Actions */}
                                            <td data-label={isAr ? "إجراءات" : "Actions"} className="px-3 py-3 text-center">
                                                <div className="flex items-center justify-center gap-1.5">
                                                    <button
                                                        onClick={(e) => { e.stopPropagation(); fetchDetail(u.id); }}
                                                        className="p-1.5 border-2 border-black dark:border-white bg-zinc-100 dark:bg-zinc-800 hover:bg-blue-100 dark:hover:bg-blue-900/30 transition-colors shadow-[1px_1px_0px_#000]"
                                                        title={isAr ? "عرض التفاصيل" : "View Detail"}
                                                    >
                                                        <Eye className="w-3.5 h-3.5" />
                                                    </button>
                                                    <button
                                                        onClick={(e) => { e.stopPropagation(); startEdit(u); }}
                                                        className="p-1.5 border-2 border-black dark:border-white bg-zinc-100 dark:bg-zinc-800 hover:bg-yellow-100 dark:hover:bg-yellow-900/30 transition-colors shadow-[1px_1px_0px_#000]"
                                                        title={isAr ? "تعديل المستخدم" : "Edit User"}
                                                    >
                                                        <Edit3 className="w-3.5 h-3.5" />
                                                    </button>
                                                    <button
                                                        onClick={(e) => { e.stopPropagation(); deleteUser(u.id); }}
                                                        className="p-1.5 border-2 border-black dark:border-white bg-zinc-100 dark:bg-zinc-800 hover:bg-red-100 dark:hover:bg-red-900/30 transition-colors shadow-[1px_1px_0px_#000]"
                                                        title={isAr ? "حذف المستخدم" : "Delete User"}
                                                    >
                                                        <Trash2 className="w-3.5 h-3.5 text-red-500" />
                                                    </button>
                                                </div>
                                            </td>
                                        </tr>
                                    );
                                })}
                            </tbody>
                        </table>
                    </div>
                )}

                {totalPages > 1 && (
                    <div className="flex flex-wrap items-center justify-between gap-3 mt-4 pt-4 border-t-2 border-zinc-200 dark:border-zinc-800">
                        <button
                            onClick={() => setPage(Math.max(0, page - 1))}
                            disabled={page === 0}
                            className="h-10 px-3 border-4 border-black dark:border-white bg-white dark:bg-zinc-900 font-black text-xs uppercase tracking-wider disabled:opacity-30 flex items-center gap-1 shadow-[2px_2px_0px_rgba(0,0,0,1)] dark:shadow-[2px_2px_0px_rgba(255,255,255,1)]"
                        >
                            <ChevronLeft className="w-4 h-4" /> {isAr ? "السابق" : "Prev"}
                        </button>
                        <span className="text-xs font-bold font-mono text-zinc-500">
                            {isAr ? `الصفحة ${page + 1} من ${totalPages}` : `Page ${page + 1} of ${totalPages}`}
                        </span>
                        <button
                            onClick={() => setPage(Math.min(totalPages - 1, page + 1))}
                            disabled={page >= totalPages - 1}
                            className="h-10 px-3 border-4 border-black dark:border-white bg-white dark:bg-zinc-900 font-black text-xs uppercase tracking-wider disabled:opacity-30 flex items-center gap-1 shadow-[2px_2px_0px_rgba(0,0,0,1)] dark:shadow-[2px_2px_0px_rgba(255,255,255,1)]"
                        >
                            {isAr ? "التالي" : "Next"} <ChevronRight className="w-4 h-4" />
                        </button>
                    </div>
                )}
            </div>

            {/* ─── EDIT USER MODAL ─── */}
            {editingId && (
                <div className="fixed inset-0 bg-black/60 backdrop-blur-sm flex items-center justify-center z-[99999] p-4">
                    <div className="bg-white dark:bg-zinc-950 border-4 border-black dark:border-white rounded-none shadow-[8px_8px_0px_rgba(0,0,0,1)] dark:shadow-[8px_8px_0px_rgba(255,255,255,1)] w-full max-w-2xl overflow-hidden flex flex-col max-h-[calc(100dvh-2rem)] sm:max-h-[90vh]">
                        <div className="px-4 py-3 border-b-4 border-black dark:border-white bg-yellow-100 dark:bg-yellow-900/20 flex items-center justify-between shrink-0">
                            <span className="font-black text-xs uppercase tracking-widest flex items-center gap-2">
                                <Edit3 className="w-4 h-4" /> EDIT USER CONFIGURATION
                            </span>
                            <button onClick={() => setEditingId(null)} aria-label={isAr ? "إغلاق" : "Close"} className="min-h-10 min-w-10 p-1 hover:bg-zinc-200 dark:hover:bg-zinc-800">
                                <X className="w-4 h-4" />
                            </button>
                        </div>
                        <div className="p-4 space-y-4 overflow-y-auto flex-1">
                            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                                <div>
                                    <label className="text-[10px] font-black uppercase tracking-widest text-zinc-500 mb-1 block">Display Name</label>
                                    <input
                                        type="text"
                                        value={editForm.display_name}
                                        onChange={(e) => setEditForm(f => ({ ...f, display_name: e.target.value }))}
                                        className="w-full h-9 px-3 border-4 border-black dark:border-white bg-zinc-50 dark:bg-zinc-900 font-bold text-xs"
                                    />
                                </div>
                                <div>
                                    <label className="text-[10px] font-black uppercase tracking-widest text-zinc-500 mb-1 block">Language</label>
                                    <select
                                        value={editForm.language}
                                        onChange={(e) => setEditForm(f => ({ ...f, language: e.target.value }))}
                                        className="w-full h-9 px-3 border-4 border-black dark:border-white bg-zinc-50 dark:bg-zinc-900 font-bold text-xs"
                                    >
                                        <option value="en">English (en)</option>
                                        <option value="ar">Arabic (ar)</option>
                                    </select>
                                </div>
                                <div>
                                    <label className="text-[10px] font-black uppercase tracking-widest text-zinc-500 mb-1 block">Telegram Chat ID</label>
                                    <input
                                        type="text"
                                        value={editForm.telegram_chat_id}
                                        onChange={(e) => setEditForm(f => ({ ...f, telegram_chat_id: e.target.value }))}
                                        className="w-full h-9 px-3 border-4 border-black dark:border-white bg-zinc-50 dark:bg-zinc-900 font-bold text-xs font-mono"
                                    />
                                </div>
                                <div>
                                    <label className="text-[10px] font-black uppercase tracking-widest text-zinc-500 mb-1 block">WhatsApp / Mobile</label>
                                    <div className="flex gap-2">
                                        <input
                                            type="text"
                                            value={editForm.whatsapp_number}
                                            onChange={(e) => setEditForm(f => ({ ...f, whatsapp_number: e.target.value }))}
                                            placeholder="01012345678"
                                            className="w-full h-9 px-3 border-4 border-black dark:border-white bg-zinc-50 dark:bg-zinc-900 font-bold text-xs font-mono"
                                        />
                                        {editForm.whatsapp_number && (
                                            <a
                                                href={`https://wa.me/20${editForm.whatsapp_number.replace(/^0/, "")}`}
                                                target="_blank"
                                                rel="noopener noreferrer"
                                                className="h-9 px-3 bg-emerald-500 text-black border-4 border-black dark:border-white font-black text-xs flex items-center justify-center shrink-0 hover:bg-emerald-400"
                                            >
                                                WhatsApp
                                            </a>
                                        )}
                                    </div>
                                </div>
                                <div>
                                    <label className="text-[10px] font-black uppercase tracking-widest text-zinc-500 mb-1 block">Notification Status</label>
                                    <select
                                        value={editForm.notification_channel || ""}
                                        onChange={(e) => setEditForm(f => ({ ...f, notification_channel: e.target.value || null }))}
                                        className="w-full h-9 px-3 border-4 border-black dark:border-white bg-zinc-50 dark:bg-zinc-900 font-bold text-xs"
                                    >
                                        <option value="telegram">Enabled (Telegram)</option>
                                        <option value="">Disabled</option>
                                    </select>
                                </div>
                                <div className="grid grid-cols-2 gap-2">
                                    <div>
                                        <label className="text-[10px] font-black uppercase tracking-widest text-zinc-500 mb-1 block">Target %</label>
                                        <input
                                            type="number"
                                            step="0.01"
                                            value={editForm.default_target_pct}
                                            onChange={(e) => setEditForm(f => ({ ...f, default_target_pct: e.target.value }))}
                                            className="w-full h-9 px-3 border-4 border-black dark:border-white bg-zinc-50 dark:bg-zinc-900 font-bold text-xs font-mono"
                                        />
                                    </div>
                                    <div>
                                        <label className="text-[10px] font-black uppercase tracking-widest text-zinc-500 mb-1 block">Stop %</label>
                                        <input
                                            type="number"
                                            step="0.01"
                                            value={editForm.default_stop_pct}
                                            onChange={(e) => setEditForm(f => ({ ...f, default_stop_pct: e.target.value }))}
                                            className="w-full h-9 px-3 border-4 border-black dark:border-white bg-zinc-50 dark:bg-zinc-900 font-bold text-xs font-mono"
                                        />
                                    </div>
                                </div>
                            </div>
                            <div>
                                <label className="text-[10px] font-black uppercase tracking-widest text-zinc-500 mb-1 block">Custom AI Rules</label>
                                <textarea
                                    value={editForm.custom_ai_rules}
                                    onChange={(e) => setEditForm(f => ({ ...f, custom_ai_rules: e.target.value }))}
                                    rows={3}
                                    className="w-full p-2 border-4 border-black dark:border-white bg-zinc-50 dark:bg-zinc-900 font-bold text-xs"
                                    placeholder="Enter custom guidelines for the bot..."
                                />
                            </div>
                        </div>
                        <div className="px-4 py-3 border-t-4 border-black dark:border-white flex items-center justify-end gap-2 shrink-0">
                            <button onClick={() => setEditingId(null)} className="h-9 px-4 border-4 border-black dark:border-white bg-zinc-100 dark:bg-zinc-800 font-black text-xs uppercase tracking-wider">
                                Cancel
                            </button>
                            <button onClick={saveEdit} className="h-9 px-4 border-4 border-black dark:border-white bg-blue-500 font-black text-xs uppercase tracking-wider text-white flex items-center gap-1">
                                <Save className="w-3.5 h-3.5" /> Save Changes
                            </button>
                        </div>
                    </div>
                </div>
            )}

            {/* ─── FIXED USER DETAIL MODAL ─── */}
            {selectedUser && (
                <div className="fixed inset-0 bg-black/60 backdrop-blur-sm flex items-center justify-center z-[99999] p-4">
                    <div className="bg-white dark:bg-zinc-950 border-4 border-black dark:border-white rounded-none shadow-[8px_8px_0px_rgba(0,0,0,1)] dark:shadow-[8px_8px_0px_rgba(255,255,255,1)] w-full max-w-2xl overflow-hidden max-h-[calc(100dvh-2rem)] sm:max-h-[85vh] flex flex-col">
                        <div className="px-4 py-3 border-b-4 border-black dark:border-white bg-cyan-100 dark:bg-cyan-900/20 flex items-center justify-between shrink-0">
                            <span className="font-black text-xs uppercase tracking-widest flex items-center gap-2">
                                <Shield className="w-4 h-4 text-cyan-600" /> USER DETAILS & PROFILE
                            </span>
                            <button onClick={() => setSelectedUser(null)} aria-label={isAr ? "إغلاق" : "Close"} className="min-h-10 min-w-10 p-1 hover:bg-zinc-200 dark:hover:bg-zinc-800">
                                <X className="w-4 h-4" />
                            </button>
                        </div>

                        {detailLoading ? (
                            <div className="flex items-center justify-center py-20">
                                <RefreshCw className="w-5 h-5 animate-spin text-zinc-400" />
                            </div>
                        ) : (
                            <div className="flex-1 min-h-0 min-w-0 overflow-y-auto p-3 sm:p-4 space-y-4">
                                {/* Profile Info */}
                                <div className="border-4 border-black dark:border-white bg-zinc-50 dark:bg-zinc-900 p-4">
                                    <h3 className="font-black text-[10px] uppercase tracking-widest text-zinc-500 mb-3 flex items-center gap-2">
                                        <UsersIcon className="w-3 h-3 text-blue-500" /> PROFILE METADATA
                                    </h3>
                                    <div className="grid grid-cols-1 md:grid-cols-2 gap-2 text-xs font-mono">
                                        {Object.entries(selectedUser.profile || {}).map(([k, v]) => (
                                            <div key={k} className="min-w-0 flex flex-col sm:flex-row sm:items-center justify-between gap-1 p-1.5 border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-950">
                                                <span className="font-black text-zinc-500 uppercase tracking-wider text-[10px]">{k}:</span>
                                                <span className="min-w-0 text-black dark:text-white font-bold [overflow-wrap:anywhere]">{String(v ?? "—")}</span>
                                            </div>
                                        ))}
                                    </div>
                                </div>

                                {/* Subscription Info */}
                                <div className="border-4 border-black dark:border-white bg-zinc-50 dark:bg-zinc-900 p-4">
                                    <h3 className="font-black text-[10px] uppercase tracking-widest text-zinc-500 mb-3 flex items-center gap-2">
                                        <Crown className="w-3 h-3 text-indigo-500" /> SUBSCRIPTION PLAN
                                    </h3>
                                    {selectedUser.subscription ? (
                                        <>
                                            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 text-xs font-mono [overflow-wrap:anywhere]">
                                            {Object.entries(selectedUser.subscription).map(([k, v]) => (
                                                <div key={k} className="p-1.5 border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-950">
                                                    <span className="font-black text-zinc-500 uppercase text-[10px]">{k}: </span>
                                                    <span className="font-bold">{String(v ?? "—")}</span>
                                                </div>
                                            ))}
                                            </div>
                                            <div className="mt-3 flex flex-wrap gap-2">
                                                {(selectedUser.payments?.recent || []).some((payment: any) => payment.payment_review_status === "pending_review") && <button onClick={() => runSubscriptionAction(selectedUser.profile.id, "mark_payment_reviewed")} disabled={subscriptionActionLoading} className="inline-flex items-center gap-1 border-2 border-emerald-600 bg-emerald-50 px-2 py-1 text-[10px] font-black text-emerald-700 hover:bg-emerald-600 hover:text-white disabled:opacity-50 dark:bg-emerald-950/30 dark:text-emerald-300"><CheckCircle2 className="w-3 h-3" /> تمّت مراجعة الدفع</button>}
                                                {(selectedUser.subscription.status === "active" || selectedUser.subscription.status === "trialing") && <button onClick={() => runSubscriptionAction(selectedUser.profile.id, "cancel_subscription")} disabled={subscriptionActionLoading} className="inline-flex items-center gap-1 border-2 border-red-500 bg-red-50 px-2 py-1 text-[10px] font-black text-red-700 hover:bg-red-500 hover:text-white disabled:opacity-50 dark:bg-red-950/30 dark:text-red-300"><X className="w-3 h-3" /> {isAr ? "إلغاء برو وسحب VIP" : "Cancel Pro and revoke VIP"}</button>}
                                            </div>
                                        </>
                                    ) : (
                                        <div className="text-xs text-zinc-400 font-bold p-2 bg-white dark:bg-zinc-950 border border-zinc-200 dark:border-zinc-800">
                                            No active subscription found (Free Tier Account)
                                        </div>
                                    )}
                                </div>

                                {/* Bot Subscriptions */}
                                <div className="border-4 border-black dark:border-white bg-zinc-50 dark:bg-zinc-900 p-4">
                                    <h3 className="font-black text-[10px] uppercase tracking-widest text-zinc-500 mb-3 flex items-center gap-2">
                                        <Bot className="w-3 h-3 text-amber-500" /> BOT SUBSCRIPTIONS ({(selectedUser.bot_subscriptions || []).length})
                                    </h3>
                                    {(selectedUser.bot_subscriptions || []).length ? (
                                        <div className="space-y-1.5">
                                            {selectedUser.bot_subscriptions.map((b, i) => (
                                                <div key={i} className="flex items-center justify-between text-xs font-mono px-3 py-1.5 border border-zinc-300 dark:border-zinc-700 bg-white dark:bg-zinc-950">
                                                    <span className="font-bold">{(isAr ? SERVICE_LABELS_AR[b.service_type] : SERVICE_LABELS[b.service_type]) || b.service_type}</span>
                                                    <span className={`font-black text-[10px] px-2 py-0.5 border ${b.notifications_enabled ? "bg-green-100 text-green-700 border-green-400" : "bg-zinc-100 text-zinc-500 border-zinc-300"}`}>
                                                        {b.notifications_enabled ? "🔔 ENABLED" : "🔕 DISABLED"}
                                                    </span>
                                                </div>
                                            ))}
                                        </div>
                                    ) : (
                                        <span className="text-xs text-zinc-400 font-bold">No bot notifications subscribed</span>
                                    )}
                                </div>

                                {/* Product Usage & Revenue */}
                                <div className="border-4 border-black dark:border-white bg-indigo-50 dark:bg-indigo-950/30 p-4">
                                    <h3 className="font-black text-[10px] uppercase tracking-widest text-indigo-700 dark:text-indigo-300 mb-3 flex items-center gap-2">
                                        <Activity className="w-3 h-3" /> PRODUCT USAGE & PAYMENT
                                    </h3>
                                    <div className="grid grid-cols-2 md:grid-cols-4 gap-2 text-xs font-mono mb-3">
                                        {[
                                            ["Page views", selectedUser.usage?.pageViews || 0],
                                            ["Chat messages", selectedUser.usage?.chatMessages || 0],
                                            ["AI requests", selectedUser.usage?.aiRequests || 0],
                                            ["Paid total", `${Number(selectedUser.payments?.totalPaid || 0).toFixed(2)} ${selectedUser.payments?.currency || "EGP"}`],
                                        ].map(([label, value]) => <div key={String(label)} className="border-2 border-black dark:border-white bg-white dark:bg-zinc-950 p-2"><div className="text-[9px] font-black text-zinc-500 uppercase">{label}</div><div className="font-black mt-1">{value}</div></div>)}
                                    </div>
                                    <div className="grid grid-cols-1 md:grid-cols-2 gap-3 text-xs font-mono">
                                        <div><div className="text-[10px] font-black text-zinc-500 uppercase mb-1">Most used pages</div>{(selectedUser.usage?.topPages || []).slice(0, 5).map((row) => <div key={row.path} className="flex justify-between border-b border-indigo-200 dark:border-indigo-800 py-1"><span className="truncate mr-2">{row.path}</span><span>{row.views}×</span></div>)}{!selectedUser.usage?.topPages?.length && <span className="text-zinc-400">{selectedUser.usage?.pageTrackingAvailable === false ? "Page tracking is not available yet" : "No page data yet"}</span>}</div>
                                        <div><div className="text-[10px] font-black text-zinc-500 uppercase mb-1">Chat intents</div>{(selectedUser.usage?.topIntents || []).slice(0, 5).map((row) => <div key={row.intent} className="flex justify-between border-b border-indigo-200 dark:border-indigo-800 py-1"><span className="truncate mr-2">{row.intent}</span><span>{row.count}×</span></div>)}{!selectedUser.usage?.topIntents?.length && <span className="text-zinc-400">No AI telemetry yet</span>}</div>
                                    </div>
                                    <div className="text-[10px] font-bold text-indigo-700 dark:text-indigo-300 mt-3">Last active: {selectedUser.usage?.lastActiveAt ? new Date(selectedUser.usage.lastActiveAt).toLocaleString() : "—"} · Payment attempts: {selectedUser.payments?.attempts || 0} · Successful: {selectedUser.payments?.successful || 0}</div>
                                </div>

                                {/* Open Positions */}
                                <div className="border-4 border-black dark:border-white bg-zinc-50 dark:bg-zinc-900 p-4">
                                    <h3 className="font-black text-[10px] uppercase tracking-widest text-zinc-500 mb-3 flex items-center gap-2">
                                        <TrendingUp className="w-3 h-3 text-emerald-500" /> OPEN POSITIONS ({(selectedUser.open_positions || []).length})
                                    </h3>
                                    {(selectedUser.open_positions || []).length ? (
                                        <div className="space-y-1">
                                            {selectedUser.open_positions.map((p, i) => (
                                                <div key={i} className="flex items-center justify-between text-xs font-mono px-2 py-1 border border-zinc-300 dark:border-zinc-700 bg-white dark:bg-zinc-950">
                                                    <span className="font-bold">{p.symbol}.{p.exchange || "EGX"}</span>
                                                    <span className="text-green-600 font-bold">Entry: {p.entry_price}</span>
                                                    <span className="text-zinc-400">{p.status || "OPEN"}</span>
                                                </div>
                                            ))}
                                        </div>
                                    ) : (
                                        <span className="text-xs text-zinc-400 font-bold">No active open positions</span>
                                    )}
                                </div>
                            </div>
                        )}
                    </div>
                </div>
            )}

            {/* Revenue Details Modal */}
            <RevenueDetailsModal
                isOpen={showRevenueModal}
                onClose={() => setShowRevenueModal(false)}
                orders={stats?.approvedOrders || []}
                totalRevenue={stats?.totalRevenue || 0}
                totalPaidOrders={stats?.totalPaidOrders || 0}
                isAr={isAr}
            />

            {/* Trial Users Details Modal */}
            <TrialUsersModal
                isOpen={showTrialModal}
                onClose={() => setShowTrialModal(false)}
                trials={stats?.trialUsers || []}
                activeTrialCount={stats?.activeTrialUsers || 0}
                totalTrialCount={stats?.totalTrialUsers || 0}
                convertedTrialCount={stats?.convertedTrialUsers || 0}
                expiredTrialCount={stats?.expiredTrialUsers || 0}
                onFilterMainTable={(specificUserSearch) => {
                    if (specificUserSearch) {
                        setSearch(specificUserSearch);
                        setPlanFilter("ALL");
                    } else {
                        setPlanFilter("TRIAL");
                    }
                    setPage(0);
                    setShowTrialModal(false);
                }}
                isAr={isAr}
            />

            {/* Paid & Founders Retention Statistics Dialog */}
            <FoundersStatsModal
                isOpen={showFoundersModal}
                onClose={() => setShowFoundersModal(false)}
                onFilterUser={(email) => {
                    setSearch(email);
                    setPlanFilter("ALL");
                    setPage(0);
                    setShowFoundersModal(false);
                }}
                isAr={isAr}
            />

            {/* User Engagement Segments & 350/mo Chat Limit Dialog */}
            <UsersEngagementModal
                isOpen={showEngagementModal}
                onClose={() => setShowEngagementModal(false)}
                onFilterUser={(email) => {
                    setSearch(email);
                    setPlanFilter("ALL");
                    setPage(0);
                    setShowEngagementModal(false);
                }}
                isAr={isAr}
            />
        </div>
    );
}
