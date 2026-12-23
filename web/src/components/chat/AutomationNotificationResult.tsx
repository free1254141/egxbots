"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { useAuth } from "@/contexts/AuthContext";
import { createSupabaseBrowserClient } from "@/lib/supabase/browser";
import { FormattedChatMessage } from "@/components/chat/FormattedChatMessage";

const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const messageKey = /^(?:[1-9][0-9]{0,18}|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})$/i;

type SavedReport = { content: string; title: string; createdAt: string };
type Result = { key: string; report: SavedReport | null };

/** Fetch only an exact saved automation result owned by the authenticated account.
 * The session/message identifiers in the notification are locators, not credentials.
 */
export async function getOwnedAutomationResult(
    client: ReturnType<typeof createSupabaseBrowserClient>,
    owner: string,
    sessionId: string,
    messageId: string,
): Promise<SavedReport | null> {
    if (!uuid.test(owner) || !uuid.test(sessionId) || !messageKey.test(messageId)) return null;
    const { data, error } = await client.from("ai_chat_messages")
        .select("id,session_id,user_id,role,content,created_at,metadata,ai_chat_sessions!inner(id,user_id,title)")
        .eq("id", messageId)
        .eq("session_id", sessionId)
        .eq("user_id", owner)
        .eq("role", "assistant")
        .eq("metadata->>chat_source", "scheduled_automation")
        .eq("ai_chat_sessions.user_id", owner)
        .maybeSingle();
    if (error || !data) return null;
    const row = data as unknown as {
        id: string | number; session_id: string; user_id: string; role: string;
        content: string; created_at: string; metadata?: { chat_source?: string };
        ai_chat_sessions: { id: string; user_id: string; title: string };
    };
    const session = row.ai_chat_sessions;
    if (String(row.id) !== messageId || row.session_id !== sessionId || row.user_id !== owner ||
        row.role !== "assistant" || row.metadata?.chat_source !== "scheduled_automation" ||
        session?.id !== sessionId || session.user_id !== owner ||
        typeof row.content !== "string" || !row.content.trim()) return null;
    return { content: row.content, title: session.title || "استشارة مجدولة", createdAt: row.created_at };
}

export default function AutomationNotificationResult({ sessionId, messageId }: { sessionId: string; messageId: string }) {
    const { user, session, loading } = useAuth();
    const owner = user && !user.is_anonymous && session?.user.id === user.id ? user.id : null;
    const valid = uuid.test(sessionId) && messageKey.test(messageId);
    const resultKey = owner && valid ? `${owner}:${sessionId}:${messageId}` : null;
    const [result, setResult] = useState<Result | null>(null);
    useEffect(() => {
        if (!resultKey || !owner || loading) return;
        let cancelled = false;
        // Do not paint any previous account's or previous link's result while loading.
        void (async () => {
            let report: SavedReport | null = null;
            try {
                report = await getOwnedAutomationResult(createSupabaseBrowserClient(), owner, sessionId, messageId);
            } catch {
                // Missing, inaccessible and failed reads intentionally keep personal details private.
            }
            if (!cancelled) setResult({ key: resultKey, report });
        })();
        return () => { cancelled = true; };
    }, [resultKey, owner, loading, sessionId, messageId]);

    const current = resultKey && result?.key === resultKey ? result : null;
    const loginPath = valid ? `/chat/automation/${sessionId}/${messageId}` : "/chat";

    return (
        <section dir="rtl" className="mx-auto max-w-3xl min-h-[55dvh] space-y-4 py-4">
            <h1 className="text-lg sm:text-xl font-bold">نتيجة الاستشارة المجدولة</h1>
            {loading || (owner && valid && !current) ? (
                <p role="status" className="text-sm">جارٍ فتح النتيجة المحفوظة…</p>
            ) : !owner ? (
                <div className="space-y-3">
                    <p>سجّل الدخول بنفس الحساب الذي تلقى الإشعار لفتح النتيجة.</p>
                    <Link href={`/login?redirect=${encodeURIComponent(loginPath)}`} className="inline-block rounded-lg border px-4 py-2 font-semibold">تسجيل الدخول</Link>
                </div>
            ) : current?.report ? (
                <article className="rounded-xl border border-zinc-200 dark:border-zinc-700 bg-white dark:bg-black p-3 sm:p-5 space-y-3">
                    <header className="space-y-1">
                        <p className="font-semibold">{current.report.title}</p>
                        {current.report.createdAt && !Number.isNaN(Date.parse(current.report.createdAt)) && (
                            <time dateTime={current.report.createdAt} className="block text-sm text-zinc-500">
                                {new Intl.DateTimeFormat("ar-EG", { dateStyle: "medium", timeStyle: "short", timeZone: "Africa/Cairo" }).format(new Date(current.report.createdAt))} (القاهرة)
                            </time>
                        )}
                    </header>
                    <FormattedChatMessage content={current.report.content} role="assistant" showSuggestedButtons={false} enableFeedback={false} />
                </article>
            ) : (
                <p role="status">النتيجة غير متاحة لهذا الحساب أو لم تعد محفوظة.</p>
            )}
            <Link href="/chat" prefetch={false} className="inline-block rounded-lg border px-4 py-2 font-semibold">الرجوع إلى شات ARTORO</Link>
        </section>
    );
}
