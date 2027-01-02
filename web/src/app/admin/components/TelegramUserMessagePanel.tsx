"use client";

import React, { useState } from "react";
import { Loader2, Send } from "lucide-react";

/**
 * Admin-only custom Telegram message to one linked user.
 * Posts to the same-origin admin proxy, which verifies the founder
 * session and adds the backend admin key server-side; the browser
 * never sees any secret. The idempotency key makes a repeated
 * submit incapable of delivering twice.
 */
export default function TelegramUserMessagePanel() {
    const [userId, setUserId] = useState("");
    const [idempotencyKey, setIdempotencyKey] = useState("");
    const [text, setText] = useState("");
    const [sending, setSending] = useState(false);
    const [result, setResult] = useState<string | null>(null);

    const handleSend = async () => {
        if (sending || !userId.trim() || !text.trim()) return;
        const key =
            idempotencyKey.trim() ||
            `admin-tg-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
        setSending(true);
        setResult(null);
        try {
            const res = await fetch("/api/admin/telegram/send-user-message", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                    user_id: userId.trim(),
                    text,
                    idempotency_key: key,
                }),
            });
            const data = await res.json().catch(() => ({}));
            if (data.status === "sent") {
                setResult(`✅ اتبعتت على تليجرام (رسالة ${data.telegram_message_id})`);
            } else if (data.status === "already_recorded") {
                setResult(`ℹ️ مسجلة قبل كده بنفس مفتاح عدم التكرار (${data.recorded_status || "recorded"})، ما اتبعتتش تاني`);
            } else {
                setResult(`❌ ما اتبعتتش: ${data.status || data.detail || res.status}`);
            }
        } catch (err: any) {
            setResult(`❌ ما اتبعتتش: ${err?.message || "network error"}`);
        } finally {
            setSending(false);
        }
    };

    const inputClass =
        "w-full h-9 rounded-lg border-2 border-black dark:border-zinc-700 bg-white dark:bg-zinc-900 px-3 text-xs text-black dark:text-white placeholder:text-zinc-400 focus:outline-none focus:border-amber-500";

    return (
        <div
            data-testid="telegram-user-message-panel"
            className="mb-4 border-4 border-black dark:border-white bg-white dark:bg-zinc-950 text-black dark:text-white p-3 md:p-4 shadow-[8px_8px_0px_rgba(0,0,0,1)] dark:shadow-[8px_8px_0px_rgba(255,255,255,1)]"
        >
            <h3 className="text-sm font-black mb-1">✈️ رسالة تليجرام مخصصة لعميل واحد</h3>
            <p className="text-[11px] text-zinc-600 dark:text-zinc-400 mb-3">
                بتتبعت من بوت ARTORO لحساب العميل المرتبط بتليجرام. مفتاح عدم التكرار بيمنع الإرسال المزدوج.
            </p>
            <div className="grid gap-2 md:grid-cols-2">
                <input
                    data-testid="tg-user-id"
                    type="text"
                    value={userId}
                    onChange={(e) => setUserId(e.target.value)}
                    placeholder="معرف المستخدم (UUID)"
                    dir="ltr"
                    className={inputClass}
                />
                <input
                    data-testid="tg-idempotency-key"
                    type="text"
                    value={idempotencyKey}
                    onChange={(e) => setIdempotencyKey(e.target.value)}
                    placeholder="مفتاح عدم التكرار (اختياري)"
                    dir="ltr"
                    className={inputClass}
                />
            </div>
            <textarea
                data-testid="tg-text"
                value={text}
                onChange={(e) => setText(e.target.value)}
                placeholder="نص الرسالة…"
                rows={5}
                maxLength={3900}
                className={`${inputClass} h-auto mt-2 py-2 leading-relaxed`}
            />
            <div className="mt-2 flex flex-wrap items-center gap-3">
                <button
                    type="button"
                    data-testid="tg-send"
                    onClick={handleSend}
                    disabled={sending || !userId.trim() || !text.trim()}
                    className="h-9 px-4 bg-amber-400 hover:bg-amber-300 disabled:opacity-50 text-black font-black text-xs rounded-lg border-2 border-black flex items-center gap-1.5 shadow-[2px_2px_0px_#000] active:translate-y-0.5 active:shadow-none transition-all"
                >
                    {sending ? <Loader2 className="w-4 h-4 animate-spin" /> : <Send className="w-4 h-4" />}
                    <span>ابعت على تليجرام</span>
                </button>
                {result && (
                    <span data-testid="tg-result" className="text-xs font-bold">
                        {result}
                    </span>
                )}
            </div>
        </div>
    );
}
