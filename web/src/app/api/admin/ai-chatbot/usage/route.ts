import { NextRequest, NextResponse } from "next/server";
import { requireAdmin } from "@/lib/admin-auth";
import { getSupabaseClient } from "@/lib/supabase/route-data";
import { summarizeUsage } from "@/lib/ai/usage-accounting";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";
export const preferredRegion = "fra1"; // Prevent multi-region cold starts
const PAGE_SIZE = 1000;
const MAX_ROWS = 50000;
const EXCLUDED_ADMIN_IDS = new Set([
    "ba9c27e8-f62d-452f-8a29-dc77fd092207",
    "f3592b1c-ebe1-4fed-ba36-b92a58568df8",
    "77f317e8-1df4-4cca-933b-bf4d3662c047",
]);
const EXCLUDED_ADMIN_TG_IDS = new Set([5149631436]);

/** Independent from the conversation window: includes all retained assistant messages.
 * Bounded pagination with an explicit partial flag, never silently calls a cap a lifetime total.
 */
export async function GET(req: NextRequest) {
    const auth = await requireAdmin(req);
    if (auth instanceof Response) return auth;
    try {
        const supabase = getSupabaseClient();
        const cutoff = new Date().toISOString();
        const groups = new Map<string, ReturnType<typeof summarizeUsage>>();
        let scanned = 0, complete = false;
        while (scanned < MAX_ROWS) {
            const { data, error } = await supabase.from("ai_chat_messages")
                .select("id,user_id,session_id,usage:metadata->usage")
                .eq("role", "assistant").lte("created_at", cutoff)
                .order("id", { ascending: true }).range(scanned, scanned + PAGE_SIZE - 1);
            if (error) throw error;
            const rows = data || [];
            for (const row of rows) {
                const userId = row.user_id || (row.session_id ? `guest_${row.session_id.slice(0, 8)}` : "guest");
                const current = groups.get(userId) || summarizeUsage([]);
                const next = summarizeUsage([{ metadata: { usage: row.usage } }]);
                groups.set(userId, { cost_usd: current.cost_usd + next.cost_usd, messages: current.messages + 1,
                    total_tokens: current.total_tokens + next.total_tokens, unpriced_messages: current.unpriced_messages + next.unpriced_messages });
            }
            scanned += rows.length;
            if (rows.length < PAGE_SIZE) { complete = true; break; }
        }
        // A full final page may still be the entire history: check for one more row.
        if (!complete) {
            const { data, error } = await supabase.from("ai_chat_messages").select("id")
                .eq("role", "assistant").lte("created_at", cutoff).order("id", { ascending: true }).range(scanned, scanned);
            if (error) throw error;
            complete = !data?.length;
        }

        // Satisfaction summary (non-admin customer responses)
        let satisfaction = {
            csatUp: 0,
            csatDown: 0,
            positiveTotal: 0,
            negativeTotal: 0,
            satisfactionPct: null as number | null,
            npsAvg: null as number | null,
            npsCount: 0,
            starDistribution: { "1": 0, "2": 0, "3": 0, "4": 0, "5": 0 } as Record<string, number>,
            implicitFrustrationCount: 0,
            totalResponses: 0,
            recentItems: [] as any[],
        };
        try {
            const [fbRes, profRes] = await Promise.all([
                supabase.from("chat_feedback")
                    .select("id,feedback_type,rating,reason,comment,user_id,telegram_user_id,session_id,channel,user_message,created_at")
                    .order("created_at", { ascending: false })
                    .limit(1000),
                supabase.from("profiles").select("id,display_name,username,telegram_chat_id").limit(2000),
            ]);
            const nameByUid = new Map<string, string>();
            const nameByTg = new Map<string, string>();
            for (const p of profRes.data || []) {
                const label = String(p.display_name || p.username || "").trim();
                if (p.id && label) nameByUid.set(String(p.id), label);
                if (p.telegram_chat_id && label) nameByTg.set(String(p.telegram_chat_id), label);
            }
            const starSum = { total: 0, count: 0 };
            for (const row of fbRes.data || []) {
                if (row.user_id && EXCLUDED_ADMIN_IDS.has(String(row.user_id))) continue;
                if (row.telegram_user_id != null && EXCLUDED_ADMIN_TG_IDS.has(Number(row.telegram_user_id))) continue;

                const ftype = String(row.feedback_type || "");
                const rating = row.rating !== null && row.rating !== undefined ? Number(row.rating) : null;
                satisfaction.totalResponses += 1;
                if (ftype === "csat") {
                    if (rating === 1) {
                        satisfaction.csatUp += 1;
                        satisfaction.positiveTotal += 1;
                    } else if (rating === -1) {
                        satisfaction.csatDown += 1;
                        satisfaction.negativeTotal += 1;
                    }
                } else if (ftype === "nps" && rating !== null && rating >= 1 && rating <= 5) {
                    const rk = String(Math.round(rating));
                    satisfaction.starDistribution[rk] = (satisfaction.starDistribution[rk] || 0) + 1;
                    starSum.total += rating;
                    starSum.count += 1;
                    satisfaction.npsCount += 1;
                    if (rating >= 4) satisfaction.positiveTotal += 1;
                    else satisfaction.negativeTotal += 1;
                } else if (ftype === "implicit_frustration") {
                    satisfaction.implicitFrustrationCount += 1;
                    satisfaction.negativeTotal += 1;
                }

                if (satisfaction.recentItems.length < 20) {
                    const userLabel =
                        (row.user_id ? nameByUid.get(String(row.user_id)) : undefined) ||
                        (row.telegram_user_id != null ? nameByTg.get(String(row.telegram_user_id)) || `TG #${row.telegram_user_id}` : undefined) ||
                        "مستخدم";
                    satisfaction.recentItems.push({
                        id: row.id,
                        user_id: row.user_id || null,
                        telegram_user_id: row.telegram_user_id ?? null,
                        user_label: userLabel,
                        feedback_type: ftype,
                        rating,
                        reason: row.reason || null,
                        comment: row.comment || null,
                        channel: row.channel || null,
                        user_message: row.user_message || null,
                        created_at: row.created_at,
                    });
                }
            }
            const decided = satisfaction.positiveTotal + satisfaction.negativeTotal;
            satisfaction.satisfactionPct = decided > 0 ? Math.round((satisfaction.positiveTotal / decided) * 1000) / 10 : null;
            satisfaction.npsAvg = starSum.count > 0 ? Math.round((starSum.total / starSum.count) * 100) / 100 : null;
        } catch {
            // Keep usage totals resilient if chat_feedback is unavailable in tests
        }

        return NextResponse.json({ users: Object.fromEntries(groups),
            satisfaction,
            complete, scanned_messages: scanned, as_of: cutoff, scope: "retained_assistant_messages" },
            { headers: { "Cache-Control": "private, no-store" } });
    } catch {
        return NextResponse.json({ error: "تعذر تحميل إجماليات الاستهلاك" }, { status: 500 });
    }
}
