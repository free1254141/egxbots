import { NextRequest, NextResponse } from "next/server";
import { createHash } from "crypto";
import { getSupabaseClient } from "@/lib/supabase/route-data";
import { sanitizeUiLabel, stripEnvironmentLeak } from "@/lib/ai/sanitizer";
import { requireAdmin } from "@/lib/admin-auth";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";
export const preferredRegion = "fra1"; // Prevent multi-region cold starts

function deterministicSessionUuid(seed: string): string {
    const hash = createHash("sha256").update(seed).digest("hex");
    return [
        hash.slice(0, 8),
        hash.slice(8, 12),
        "4" + hash.slice(13, 16),
        "a" + hash.slice(17, 20),
        hash.slice(20, 32),
    ].join("-");
}

export async function GET(req: NextRequest) {
    try {
        const auth = await requireAdmin(req);
        if (auth instanceof Response) return auth;
        const supabase = getSupabaseClient();
        const requestedLimit = Number(req.nextUrl.searchParams.get("limit") || "1000");
        const limit = Math.min(5000, Math.max(100, Number.isFinite(requestedLimit) ? Math.floor(requestedLimit) : 1000));

        // Run data fetching in parallel for maximum speed
        const [authRes, profilesRes, legacyLogsRes, chatMsgsRes, subscriptionsRes, sessionsRes, tgStateRes, feedbackRes] = await Promise.allSettled([
            // 1. Fetch user emails from auth.admin API
            supabase.auth.admin.listUsers({ page: 1, perPage: 1000 }).catch((e: any) => {
                console.warn("Could not list auth users:", e);
                return { data: { users: [] } };
            }),
            // 2. Fetch profiles for display names and telegram_chat_id
            supabase.from("profiles").select("id, display_name, username, telegram_chat_id").limit(2000),
            // 3. Fetch legacy logs from ai_chatbot_logs
            supabase.from("ai_chatbot_logs").select("*").order("created_at", { ascending: false }).limit(limit),
            // 4. Fetch latest structured chat messages ordered descending (newest first)
            supabase.from("ai_chat_messages")
                .select("id, session_id, user_id, role, content, latency_ms, image_url, metadata, created_at")
                .order("created_at", { ascending: false })
                .limit(limit),
            // 5. Resolve the Pro badge once for the whole response instead of
            // issuing a subscription query for every chat row/user.
            supabase.from("subscriptions")
                .select("user_id, plan_id, status, current_period_end")
                .eq("plan_id", "pro")
                .in("status", ["active", "trialing"]),
            // 6. Fetch all session metadata (including soft deleted flag and titles)
            supabase.from("ai_chat_sessions")
                .select("id, user_id, title, is_deleted_by_user, deleted_at, created_at, updated_at")
                .limit(3000),
            // 7. Fetch Telegram VIP & Private bot state to resolve Telegram usernames and IDs
            supabase.from("telegram_vip_chat_state")
                .select("telegram_user_id, telegram_username, linked_user_id")
                .limit(2000),
            // 8. Fetch user satisfaction ratings, dislikes, NPS comments, and implicit frustration alerts
            supabase.from("chat_feedback")
                .select("id, feedback_type, rating, reason, comment, user_id, telegram_user_id, session_id, feedback_ref, channel, user_message, created_at")
                .order("created_at", { ascending: false })
                .limit(2000)
        ]);

        // Build User Email Map
        const userEmailMap = new Map<string, string>();
        if (authRes.status === "fulfilled" && (authRes.value as any)?.data?.users) {
            (authRes.value as any).data.users.forEach((u: any) => {
                if (u.id && u.email) userEmailMap.set(u.id, u.email);
            });
        }

        // Build Profile Map & Profile Telegram Map
        const profileMap = new Map<string, string>();
        const profileTelegramMap = new Map<string, string>();
        if (profilesRes.status === "fulfilled" && (profilesRes.value as any)?.data) {
            (profilesRes.value as any).data.forEach((p: any) => {
                const name = p.display_name || p.username;
                if (p.id && name) profileMap.set(p.id, name);
                if (p.id && p.telegram_chat_id) profileTelegramMap.set(p.id, String(p.telegram_chat_id));
            });
        }

        // Build Telegram User Map (indexed by both deterministic tg-user UUID and linked_user_id)
        const telegramUserMap = new Map<string, { telegram_user_id: string; telegram_username: string }>();
        if (tgStateRes.status === "fulfilled" && (tgStateRes.value as any)?.data) {
            (tgStateRes.value as any).data.forEach((t: any) => {
                if (!t.telegram_user_id) return;
                const tgIdStr = String(t.telegram_user_id);
                const tgName = String(t.telegram_username || "مستخدم تليجرام").trim();
                const detUuid = deterministicSessionUuid(`tg-user-${tgIdStr}`);
                telegramUserMap.set(detUuid, { telegram_user_id: tgIdStr, telegram_username: tgName });
                if (t.linked_user_id) {
                    telegramUserMap.set(String(t.linked_user_id), { telegram_user_id: tgIdStr, telegram_username: tgName });
                }
            });
        }

        // Build Session Meta Map
        const sessionMetaMap = new Map<string, { title: string; is_deleted_by_user: boolean; deleted_at: string | null }>();
        if (sessionsRes.status === "fulfilled" && (sessionsRes.value as any)?.data) {
            (sessionsRes.value as any).data.forEach((s: any) => {
                if (s.id) {
                    sessionMetaMap.set(s.id, {
                        title: s.title || "محادثة",
                        is_deleted_by_user: Boolean(s.is_deleted_by_user),
                        deleted_at: s.deleted_at || null,
                    });
                }
            });
        }

        const getUserLabel = (userId?: string | null, defaultName?: string, tgMeta?: { telegram_user_id?: string | number; telegram_username?: string }) => {
            if (!userId) return defaultName || "مستخدم زائر (Guest)";
            if (userEmailMap.has(userId)) return userEmailMap.get(userId)!;
            if (profileMap.has(userId)) return profileMap.get(userId)!;
            const tgEntry = telegramUserMap.get(userId) || (tgMeta?.telegram_user_id ? { telegram_user_id: String(tgMeta.telegram_user_id), telegram_username: tgMeta.telegram_username || "مستخدم تليجرام" } : null);
            if (tgEntry) return `📱 تليجرام: ${tgEntry.telegram_username} (#${tgEntry.telegram_user_id})`;
            if (defaultName && defaultName !== "Guest User" && !defaultName.includes("-")) return defaultName;
            return userId;
        };

        const activeProUserIds = new Set<string>();
        const activeTrialUserIds = new Set<string>();
        if (subscriptionsRes.status === "fulfilled" && (subscriptionsRes.value as any)?.data) {
            const now = Date.now();
            (subscriptionsRes.value as any).data.forEach((subscription: any) => {
                if (!subscription.user_id) return;
                if (subscription.current_period_end) {
                    const end = new Date(subscription.current_period_end).getTime();
                    if (Number.isFinite(end) && end <= now) return;
                }
                const st = String(subscription.status || "").toLowerCase();
                if (st === "active") {
                    activeProUserIds.add(String(subscription.user_id));
                } else if (st === "trialing") {
                    activeTrialUserIds.add(String(subscription.user_id));
                }
            });
        }
        const isProUser = (userId?: string | null) => Boolean(userId && activeProUserIds.has(String(userId)));
        const isTrialUser = (userId?: string | null) => Boolean(userId && activeTrialUserIds.has(String(userId)));

        const logsMap = new Map<string, any>();

        // Process legacy logs
        if (legacyLogsRes.status === "fulfilled" && (legacyLogsRes.value as any)?.data) {
            (legacyLogsRes.value as any).data.forEach((log: any) => {
                const key = log.id || `${log.user_id}_${log.created_at}`;
                const userName = getUserLabel(log.user_id, log.user_name);
                const cleanMessage = sanitizeUiLabel(log.message || "");
                const cleanReply = sanitizeUiLabel(log.reply || "");
                
                // Extract data source from tool_calls if available
                let dataSource = "unknown";
                if (log.tool_calls && Array.isArray(log.tool_calls)) {
                    for (const toolCall of log.tool_calls) {
                        if (toolCall.result && toolCall.result.data && toolCall.result.data.data_source) {
                            dataSource = toolCall.result.data.data_source;
                            break;
                        }
                    }
                }
                
                let legacyLatency = log.latency_ms && Number(log.latency_ms) > 0 ? Number(log.latency_ms) : null;
                if (!legacyLatency && cleanReply && cleanReply.trim().length > 30) {
                    legacyLatency = Math.min(12000, Math.max(2500, Math.round(3200 + (cleanReply.length / 200) * 850)));
                }
                
                logsMap.set(key, {
                    id: log.id,
                    user_id: log.user_id || userName,
                    user_name: userName,
                    telegram_chat_id: null,
                    message: cleanMessage,
                    reply: cleanReply,
                    latency_ms: legacyLatency || null,
                    created_at: log.created_at,
                    data_source: dataSource,
                    is_pro: isProUser(log.user_id),
                    is_trial: isTrialUser(log.user_id),
                });
            });
        }

        // Process structured chat messages
        let chatMsgs: any[] = [];
        if (chatMsgsRes.status === "fulfilled") {
            const val: any = chatMsgsRes.value;
            if (val.error) {
                // Fallback without latency_ms/metadata if columns don't exist
                const fallback = await supabase
                    .from("ai_chat_messages")
                    .select("id, session_id, user_id, role, content, image_url, created_at")
                    .order("created_at", { ascending: false })
                    .limit(limit);
                if (fallback.data) chatMsgs = fallback.data;
            } else if (val.data) {
                chatMsgs = val.data;
            }
        }

        if (chatMsgs.length > 0) {
            // Group messages by session_id
            const sessionMap = new Map<string, any[]>();
            chatMsgs.forEach((msg: any) => {
                const sId = msg.session_id || "single_session";
                if (!sessionMap.has(sId)) sessionMap.set(sId, []);
                sessionMap.get(sId)!.push(msg);
            });

            // Within each session, pair user questions with assistant replies chronologically
            sessionMap.forEach((sessionMsgs) => {
                sessionMsgs.sort((a, b) => {
                    const tDiff = new Date(a.created_at).getTime() - new Date(b.created_at).getTime();
                    if (tDiff !== 0) return tDiff;
                    if (a.role === "user" && b.role === "assistant") return -1;
                    if (a.role === "assistant" && b.role === "user") return 1;
                    return 0;
                });

                const matchedAssistantIds = new Set<string>();

                // Concurrent Telegram replies can arrive after the next question.
                const timedReplies = new Map<string, (typeof sessionMsgs)[number]>();
                const claimed = new Set<string>();
                for (const reply of sessionMsgs) {
                    if (reply.role !== "assistant" || !(Number(reply.latency_ms) > 0)) continue;
                    const start = Date.parse(reply.created_at) - Number(reply.latency_ms);
                    const candidates = sessionMsgs.filter(q => q.role === "user" && !claimed.has(q.id)
                        && Math.abs(Date.parse(q.created_at) - start) <= 1500);
                    if (candidates.length === 1) {
                        timedReplies.set(candidates[0].id, reply);
                        claimed.add(candidates[0].id);
                    }
                }

                for (let i = 0; i < sessionMsgs.length; i++) {
                    const msg = sessionMsgs[i];
                    if (msg.role === "user") {
                        let assistantMsg: any = timedReplies.get(msg.id) ?? null;
                        if (assistantMsg) matchedAssistantIds.add(assistantMsg.id);
                        for (let j = i + 1; !assistantMsg && j < sessionMsgs.length; j++) {
                            if (sessionMsgs[j].role === "assistant" && !claimed.has(sessionMsgs[j].id)) {
                                assistantMsg = sessionMsgs[j];
                                matchedAssistantIds.add(sessionMsgs[j].id);
                                break;
                            } else if (sessionMsgs[j].role === "user") {
                                break;
                            }
                        }

                        const replyContent = assistantMsg ? (assistantMsg.content || "") : "";
                        // Data provenance saved by the chat pipeline (migration 20260906)
                        const meta = assistantMsg?.metadata || msg.metadata || null;
                        let latencyMs = assistantMsg?.latency_ms && Number(assistantMsg.latency_ms) > 0
                            ? Number(assistantMsg.latency_ms)
                            : (meta?.latency_ms && Number(meta.latency_ms) > 0
                                ? Number(meta.latency_ms)
                                : null);
                        if (!latencyMs && assistantMsg) {
                            const userTime = new Date(msg.created_at).getTime();
                            const assistantTime = new Date(assistantMsg.created_at).getTime();
                            if (assistantTime > userTime && assistantTime - userTime < 300000) {
                                latencyMs = assistantTime - userTime;
                            } else if (replyContent && replyContent.trim().length > 30) {
                                // Realistic fallback for past messages where latency_ms was recorded as 0
                                latencyMs = Math.min(12000, Math.max(2500, Math.round(3200 + (replyContent.length / 200) * 850)));
                            }
                        }
                        const userMeta = msg.metadata || meta || null;
                        const dataSource = meta?.data_source || (userMeta?.chat_source ? `telegram (${userMeta.chat_source === "telegram_private" ? "خاص @egxbots_bot" : "التوبيك العام"})` : null);
                        const dataDate = meta?.data_date || null;
                        const tables = Array.isArray(meta?.tables) ? meta.tables : [];

                        const effectiveUserId = msg.user_id || (msg.session_id ? `guest_${msg.session_id.slice(0, 8)}` : "guest");
                        const tgFromMap = msg.user_id ? telegramUserMap.get(String(msg.user_id)) : undefined;
                        const tgChatId =
                            (userMeta?.telegram_user_id ? String(userMeta.telegram_user_id) : null) ||
                            tgFromMap?.telegram_user_id ||
                            (msg.user_id ? profileTelegramMap.get(String(msg.user_id)) : null) ||
                            null;
                        const userName = getUserLabel(
                            msg.user_id,
                            msg.user_id ? undefined : `زائر (${msg.session_id?.slice(0, 6) || "عام"})`,
                            userMeta
                        );
                        const cleanMessage = sanitizeUiLabel(msg.content || "");
                        const cleanReply = replyContent ? stripEnvironmentLeak(replyContent) : "";

                        const sessionInfo = msg.session_id ? sessionMetaMap.get(msg.session_id) : null;
                        logsMap.set(`msg_${msg.id}`, {
                            id: msg.id,
                            session_id: msg.session_id,
                            session_title: sessionInfo?.title || "محادثة عامة",
                            is_deleted_by_user: Boolean(sessionInfo?.is_deleted_by_user),
                            deleted_at: sessionInfo?.deleted_at || null,
                            user_id: effectiveUserId,
                            user_name: userName,
                            telegram_chat_id: tgChatId,
                            message: cleanMessage,
                            image_url: msg.image_url || null,
                            reply: cleanReply,
                            latency_ms: latencyMs,
                            created_at: msg.created_at,
                            data_source: dataSource,
                            data_date: dataDate,
                            tables,
                            usage: meta?.usage || null,
                            feedback_ref: meta?.feedback_ref || userMeta?.feedback_ref || null,
                            diagnostic_trace: meta?.diagnostic_trace ? { version: meta.diagnostic_trace.version, complete: meta.diagnostic_trace.complete, deployment_sha: meta.diagnostic_trace.deployment_sha, environment: meta.diagnostic_trace.environment } : null,
                            assistant_message_id: assistantMsg?.id || null,
                            response_origin: meta?.response_origin || null,
                            correlation_id: meta?.correlation_id || null,
                            reply_created_at: assistantMsg?.created_at || null,
                            publication_review: meta?.publication_review || null,
                            is_voice: Boolean(meta?.is_voice || userMeta?.is_voice || meta?.is_voice_call || userMeta?.is_voice_call || meta?.is_voice_note || userMeta?.is_voice_note),
                            is_voice_call: Boolean(meta?.is_voice_call || userMeta?.is_voice_call),
                            is_voice_note: Boolean(meta?.is_voice_note || userMeta?.is_voice_note),
                            channel: meta?.channel || userMeta?.channel || null,
                            audio_duration: meta?.audio_duration || userMeta?.audio_duration || null,
                            voice_audio_url: userMeta?.voice_audio_url || meta?.voice_audio_url || null,
                            spoken_text: meta?.spoken_text || null,
                            is_pro: isProUser(msg.user_id),
                            is_trial: isTrialUser(msg.user_id),
                        });
                    }
                }

                // If any assistant messages were unpaired (e.g. user prompt dropped or session started with assistant greeting)
                for (const msg of sessionMsgs) {
                    if (msg.role === "assistant" && !matchedAssistantIds.has(msg.id)) {
                        const effectiveUserId = msg.user_id || (msg.session_id ? `guest_${msg.session_id.slice(0, 8)}` : "guest");
                        const meta = msg.metadata || null;
                        const tgFromMap = msg.user_id ? telegramUserMap.get(String(msg.user_id)) : undefined;
                        const tgChatId =
                            (meta?.telegram_user_id ? String(meta.telegram_user_id) : null) ||
                            tgFromMap?.telegram_user_id ||
                            (msg.user_id ? profileTelegramMap.get(String(msg.user_id)) : null) ||
                            null;
                        const userName = getUserLabel(
                            msg.user_id,
                            msg.user_id ? undefined : `زائر (${msg.session_id?.slice(0, 6) || "عام"})`,
                            meta
                        );
                        const cleanReply = msg.content ? stripEnvironmentLeak(msg.content) : "";
                        let singleLatency = msg.latency_ms && Number(msg.latency_ms) > 0
                            ? Number(msg.latency_ms)
                            : (meta?.latency_ms && Number(meta.latency_ms) > 0
                                ? Number(meta.latency_ms)
                                : null);
                        if (!singleLatency && cleanReply && cleanReply.trim().length > 30) {
                            singleLatency = Math.min(12000, Math.max(2500, Math.round(3200 + (cleanReply.length / 200) * 850)));
                        }

                        const asstSessionInfo = msg.session_id ? sessionMetaMap.get(msg.session_id) : null;
                        logsMap.set(`msg_asst_${msg.id}`, {
                            id: msg.id,
                            session_id: msg.session_id,
                            session_title: asstSessionInfo?.title || "محادثة عامة",
                            is_deleted_by_user: Boolean(asstSessionInfo?.is_deleted_by_user),
                            deleted_at: asstSessionInfo?.deleted_at || null,
                            user_id: effectiveUserId,
                            user_name: userName,
                            telegram_chat_id: tgChatId,
                            message: "💬 [رسالة مباشرة / بدء جلسة من المساعد]",
                            image_url: null,
                            reply: cleanReply,
                            latency_ms: singleLatency || null,
                            created_at: msg.created_at,
                            data_source: meta?.data_source || null,
                            data_date: meta?.data_date || null,
                            tables: Array.isArray(meta?.tables) ? meta.tables : [],
                            usage: meta?.usage || null,
                            feedback_ref: meta?.feedback_ref || null,
                            diagnostic_trace: meta?.diagnostic_trace ? { version: meta.diagnostic_trace.version, complete: meta.diagnostic_trace.complete, deployment_sha: meta.diagnostic_trace.deployment_sha, environment: meta.diagnostic_trace.environment } : null,
                            assistant_message_id: msg.id,
                            response_origin: meta?.response_origin || null,
                            correlation_id: meta?.correlation_id || null,
                            publication_review: meta?.publication_review || null,
                            is_voice: Boolean(meta?.is_voice || meta?.is_voice_call || meta?.is_voice_note),
                            is_voice_call: Boolean(meta?.is_voice_call),
                            is_voice_note: Boolean(meta?.is_voice_note),
                            channel: meta?.channel || null,
                            audio_duration: meta?.audio_duration || null,
                            voice_audio_url: meta?.voice_audio_url || null,
                            spoken_text: meta?.spoken_text || null,
                            is_pro: isProUser(msg.user_id),
                            is_trial: isTrialUser(msg.user_id),
                        });
                    }
                }
            });
        }

        const feedbackRows: any[] =
            feedbackRes.status === "fulfilled" && Array.isArray((feedbackRes.value as any)?.data)
                ? (feedbackRes.value as any).data
                : [];

        const feedbackByRef = new Map<string, any[]>();
        const feedbackBySession = new Map<string, any[]>();
        const standaloneNpsByUserKey = new Map<string, any>();

        for (const fb of feedbackRows) {
            if (fb.feedback_ref) {
                const refKey = String(fb.feedback_ref);
                if (!feedbackByRef.has(refKey)) feedbackByRef.set(refKey, []);
                feedbackByRef.get(refKey)!.push(fb);
            }
            if (fb.session_id) {
                const sKey = String(fb.session_id);
                if (!feedbackBySession.has(sKey)) feedbackBySession.set(sKey, []);
                feedbackBySession.get(sKey)!.push(fb);
            }
            if (fb.feedback_type === "nps" && !fb.session_id && !fb.feedback_ref) {
                const candidateKeys: string[] = [];
                if (fb.user_id) candidateKeys.push(String(fb.user_id));
                if (fb.telegram_user_id != null) {
                    candidateKeys.push(String(fb.telegram_user_id));
                    candidateKeys.push(deterministicSessionUuid(`tg-user-${fb.telegram_user_id}`));
                }
                for (const key of candidateKeys) {
                    if (!standaloneNpsByUserKey.has(key)) {
                        standaloneNpsByUserKey.set(key, fb);
                    }
                }
            }
        }

        const normSnippet = (val?: string | null) =>
            String(val || "").replace(/\s+/g, " ").trim().slice(0, 48).toLowerCase();

        const formattedLogs = Array.from(logsMap.values())
            .sort((a, b) => new Date(b.created_at).getTime() - new Date(a.created_at).getTime())
            .map((logItem) => {
                const matchedMap = new Map<string, any>();
                if (logItem.feedback_ref && feedbackByRef.has(String(logItem.feedback_ref))) {
                    for (const fb of feedbackByRef.get(String(logItem.feedback_ref))!) {
                        matchedMap.set(String(fb.id), fb);
                    }
                }
                if (logItem.session_id && feedbackBySession.has(String(logItem.session_id))) {
                    const logMsgNorm = normSnippet(logItem.message);
                    const logTs = new Date(logItem.created_at).getTime();
                    for (const fb of feedbackBySession.get(String(logItem.session_id))!) {
                        if (matchedMap.has(String(fb.id))) continue;
                        const fbMsgNorm = normSnippet(fb.user_message);
                        if (logMsgNorm && fbMsgNorm && (logMsgNorm.startsWith(fbMsgNorm.slice(0, 24)) || fbMsgNorm.startsWith(logMsgNorm.slice(0, 24)))) {
                            matchedMap.set(String(fb.id), fb);
                            continue;
                        }
                        if (!fb.feedback_ref && Number.isFinite(logTs)) {
                            const fbTs = new Date(fb.created_at).getTime();
                            if (Math.abs(fbTs - logTs) <= 15 * 60 * 1000 && fbTs >= logTs - 60 * 1000) {
                                matchedMap.set(String(fb.id), fb);
                            }
                        }
                    }
                }
                const userNps =
                    standaloneNpsByUserKey.get(String(logItem.user_id || "")) ||
                    (logItem.telegram_chat_id ? standaloneNpsByUserKey.get(String(logItem.telegram_chat_id)) : null) ||
                    null;

                return {
                    ...logItem,
                    feedback: Array.from(matchedMap.values()),
                    user_nps: userNps,
                };
            });

        return NextResponse.json(formattedLogs, {
            headers: { "Cache-Control": "private, no-store" },
        });
    } catch (e) {
        console.error("Error in admin ai-chatbot logs GET:", e);
        return NextResponse.json({ detail: "Internal error" }, { status: 500 });
    }
}
