"use client";

import React, { useState } from "react";
import { Plus, MessageSquare, Trash2, Edit2, Check, X, PanelLeftClose, Sparkles } from "lucide-react";

export interface ChatSession {
    id: string;
    title: string;
    created_at: string;
    updated_at: string;
}

interface ChatSidebarProps {
    sessions: ChatSession[];
    activeSessionId: string | null;
    onSelectSession: (id: string) => void;
    onNewChat: () => void;
    onDeleteSession: (id: string) => void;
    onRenameSession: (id: string, newTitle: string) => void;
    isOpen: boolean;
    onToggle: () => void;
    isExpanded?: boolean;
}

export function ChatSidebar({
    sessions,
    activeSessionId,
    onSelectSession,
    onNewChat,
    onDeleteSession,
    onRenameSession,
    isOpen,
    onToggle,
    isExpanded = false
}: ChatSidebarProps) {
    const [editingId, setEditingId] = useState<string | null>(null);
    const [editTitle, setEditTitle] = useState("");

    const handleStartRename = (session: ChatSession, e: React.MouseEvent) => {
        e.stopPropagation();
        setEditingId(session.id);
        setEditTitle(session.title);
    };

    const handleSaveRename = (id: string, e: React.MouseEvent) => {
        e.stopPropagation();
        if (editTitle.trim()) {
            onRenameSession(id, editTitle.trim());
        }
        setEditingId(null);
    };

    if (!isOpen) return null;

    return (
        <>
            {isOpen && (
                <div
                    onClick={onToggle}
                    className="fixed inset-0 bg-slate-950/55 backdrop-blur-sm z-40 md:hidden"
                    aria-hidden="true"
                />
            )}
            <aside aria-label="سجل المحادثات" className={`
                flex h-full min-h-0 shrink-0 flex-col select-none text-right text-slate-900 transition-all duration-200 dark:text-slate-100
                rounded-none border-0 bg-white shadow-[-18px_0_45px_rgba(2,6,23,0.22)]
                max-md:fixed max-md:inset-y-0 max-md:right-0 max-md:z-50 max-md:w-[290px] max-md:max-w-[88vw] max-md:pt-[env(safe-area-inset-top,0px)] max-md:pb-[env(safe-area-inset-bottom,0px)]
                dark:bg-black
                ${isExpanded
                    ? "md:relative md:w-[260px] md:rounded-none md:border-y-0 md:border-l-0 md:border-r md:border-zinc-200 dark:md:border-white/20 md:bg-white dark:md:bg-black md:shadow-none md:z-auto"
                    : "md:relative md:w-[250px] md:rounded-[22px] md:border md:border-slate-200/80 md:bg-white md:shadow-[0_18px_55px_rgba(2,6,23,0.16)] dark:md:border-white/20 dark:md:bg-black dark:md:shadow-[0_22px_60px_rgba(0,0,0,0.85)] md:z-auto"
                }
            `}>
                {/* Top Header & New Chat Button */}
                <div className="flex shrink-0 items-center justify-between gap-2 border-b border-zinc-200/80 p-3 dark:border-white/20">
                    <button
                        onClick={() => {
                            onNewChat();
                            if (typeof window !== "undefined" && window.innerWidth < 768) {
                                onToggle();
                            }
                        }}
                        className="flex flex-1 items-center justify-center gap-2 rounded-xl bg-gradient-to-r from-amber-400 via-amber-300 to-yellow-300 px-3 py-2.5 text-xs font-black text-zinc-950 border border-amber-500/40 shadow-xs transition hover:brightness-105 active:scale-[0.98]"
                        aria-label="محادثة جديدة"
                    >
                        <Plus className="h-4 w-4 stroke-[2.5]" />
                        <span>محادثة جديدة</span>
                    </button>
                    <button
                        onClick={onToggle}
                        className="grid h-9 w-9 place-items-center rounded-xl border border-zinc-300 bg-white text-zinc-700 shadow-xs transition hover:border-zinc-400 hover:bg-zinc-100 hover:text-zinc-900 active:scale-95 dark:border-white/20 dark:bg-black dark:text-white dark:hover:bg-zinc-900"
                        title="إغلاق سجل المحادثات"
                        aria-label="إغلاق سجل المحادثات"
                    >
                        <PanelLeftClose className="h-[18px] w-[18px]" />
                    </button>
                </div>

                {/* Sub-header title */}
                <div className="flex items-center justify-between border-b border-zinc-200/80 px-4 py-3 text-[11px] font-bold uppercase text-zinc-700 dark:border-white/20 dark:text-zinc-300">
                    <span className="flex items-center gap-1.5">
                        <Sparkles className="h-3.5 w-3.5 text-amber-600 dark:text-sky-400" />
                        سجل المحادثات
                    </span>
                    <span className="rounded-full bg-zinc-100 border border-zinc-300 px-2 py-0.5 font-mono text-[10px] font-bold text-zinc-900 dark:bg-black dark:border-white/20 dark:text-white">
                        {sessions.length}
                    </span>
                </div>

                {/* Sessions List */}
                <div className="custom-scrollbar flex-1 space-y-2 overflow-y-auto p-3">
                    {sessions.length === 0 ? (
                        <div className="my-4 flex flex-col items-center justify-center gap-2 rounded-2xl border border-dashed border-zinc-300 bg-zinc-50/60 p-4 text-center dark:border-white/20 dark:bg-black">
                            <div className="my-1 grid h-10 w-10 place-items-center rounded-xl bg-gradient-to-br from-amber-200 to-sky-200 text-zinc-800 dark:text-slate-900">
                                <MessageSquare className="h-5 w-5" />
                            </div>
                            <span className="font-black text-xs text-zinc-950 dark:text-white">
                                لا توجد محادثات سابقة
                            </span>
                            <p className="text-[10px] text-zinc-600 dark:text-zinc-400 font-semibold leading-relaxed">
                                اضغط على زر "محادثة جديدة" للبدء في استفسار جديد.
                            </p>
                                <button
                                onClick={onNewChat}
                                className="mt-2 rounded-lg bg-gradient-to-r from-amber-400 to-yellow-300 px-3 py-1.5 text-[11px] font-black text-zinc-950 border border-amber-500/40 shadow-xs transition hover:brightness-105 active:scale-[0.98]"
                            >
                                + بدء محادثة
                            </button>
                        </div>
                    ) : (
                        sessions.map((s) => {
                            const isActive = s.id === activeSessionId;
                            const isEditing = editingId === s.id;
                            const isTelegram = (s.title || "").includes("[تليجرام") || (s.title || "").startsWith("📢") || (s.title || "").startsWith("🔒 [بوت");

                            return (
                                <div
                                    key={s.id}
                                    onClick={() => {
                                        onSelectSession(s.id);
                                        if (typeof window !== "undefined" && window.innerWidth < 768) {
                                            onToggle();
                                        }
                                    }}
                                    className={`group flex items-center justify-between rounded-xl border p-2.5 text-xs font-bold transition-all ${
                                        isActive
                                            ? "border-amber-400 bg-amber-50/90 text-zinc-950 shadow-xs dark:border-[#FFE600] dark:bg-[#FFE600]/15 dark:text-white"
                                            : "border-zinc-300 bg-white text-zinc-900 hover:border-zinc-400 hover:bg-zinc-50 dark:border-white/20 dark:bg-black dark:text-zinc-200 dark:hover:bg-zinc-900"
                                    }`}
                                >
                                    <div className="flex items-center gap-2 truncate flex-1 min-w-0">
                                        <MessageSquare className={`h-3.5 w-3.5 flex-shrink-0 ${isActive ? "text-sky-700 dark:text-[#FFE600]" : isTelegram ? "text-sky-500 dark:text-sky-400" : "text-slate-400"}`} />

                                        {isEditing ? (
                                            <input
                                                type="text"
                                                value={editTitle}
                                                onChange={(e) => setEditTitle(e.target.value)}
                                                onKeyDown={(e) => {
                                                    if (e.key === "Enter") {
                                                        handleSaveRename(s.id, e as any);
                                                    } else if (e.key === "Escape") {
                                                        setEditingId(null);
                                                    }
                                                }}
                                                onClick={(e) => e.stopPropagation()}
                                                className="bg-white dark:bg-black text-black dark:text-white border-2 border-black dark:border-white px-1.5 py-0.5 text-xs font-black w-full outline-none shadow-[2px_2px_0_0_#000] dark:shadow-[2px_2px_0_0_#fff]"
                                                autoFocus
                                            />
                                        ) : (
                                            <div className="flex items-center gap-1.5 truncate flex-1 min-w-0">
                                                {isTelegram && (
                                                    <span className="text-[9px] bg-sky-500/15 text-sky-600 dark:text-sky-300 border border-sky-400/30 px-1 py-0.2 rounded font-black shrink-0">
                                                        تليجرام
                                                    </span>
                                                )}
                                                <span className="truncate">{s.title || "محادثة جديدة"}</span>
                                            </div>
                                        )}
                                    </div>

                                    {/* Session Actions */}
                                    <div className="flex items-center gap-1 opacity-90 group-hover:opacity-100 transition-opacity">
                                        {isEditing ? (
                                            <>
                                                <button
                                                    onClick={(e) => handleSaveRename(s.id, e)}
                                                    className="p-1 bg-emerald-400 border border-black text-black shadow-[1px_1px_0_0_#000] hover:bg-emerald-300"
                                                    title="حفظ"
                                                >
                                                    <Check className="w-3.5 h-3.5 stroke-[3]" />
                                                </button>
                                                <button
                                                    onClick={(e) => {
                                                        e.stopPropagation();
                                                        setEditingId(null);
                                                    }}
                                                    className="p-1 bg-white border border-black text-black shadow-[1px_1px_0_0_#000] hover:bg-rose-400"
                                                    title="إلغاء"
                                                >
                                                    <X className="w-3.5 h-3.5 stroke-[3]" />
                                                </button>
                                            </>
                                        ) : (
                                            <>
                                                <button
                                                    onClick={(e) => handleStartRename(s, e)}
                                                    className="p-1 bg-white dark:bg-black border border-black dark:border-white/30 text-black dark:text-white shadow-[1px_1px_0_0_#000] dark:shadow-[1px_1px_0_0_#fff] hover:bg-amber-300 dark:hover:bg-zinc-800 transition-colors"
                                                    title="تعديل الاسم"
                                                >
                                                    <Edit2 className="w-3 h-3 stroke-[2.5]" />
                                                </button>
                                                <button
                                                    onClick={(e) => {
                                                        e.stopPropagation();
                                                        const confirmed =
                                                            typeof window === "undefined" || typeof window.confirm !== "function"
                                                                ? true
                                                                : window.confirm(
                                                                    `إخفاء المحادثة «${s.title || "بدون عنوان"}» من سجلك؟ لن تُحذف نهائياً وتبقى محفوظة للإدارة للمراجعة.`
                                                                );
                                                        if (confirmed) onDeleteSession(s.id);
                                                    }}
                                                    className="p-1 bg-white dark:bg-black border border-black dark:border-white/30 text-black dark:text-white shadow-[1px_1px_0_0_#000] dark:shadow-[1px_1px_0_0_#fff] hover:bg-rose-500 hover:text-white transition-colors"
                                                    title="حذف المحادثة"
                                                >
                                                    <Trash2 className="w-3 h-3 stroke-[2.5]" />
                                                </button>
                                            </>
                                        )}
                                    </div>
                                </div>
                            );
                        })
                    )}
                </div>
            </aside>
        </>
    );
}

