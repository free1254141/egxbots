"use client";

import { createContext, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import type { Session, User } from "@supabase/supabase-js";
import { safeAuthDestination } from "@/lib/auth-navigation";
import {
  attributionMetadata,
  attributionSentKey,
  captureAttributionFromLocation,
  normalizeAttributionMarket,
  readAttribution,
  resolveSignupAttribution,
  signupUserMetadata,
  MARKET_STORAGE_KEY,
} from "@/lib/attribution";
import { hfAuthFetch } from "@/lib/hf-browser-client";
import { MARKET_CHANGE_EVENT } from "@/contexts/MarketContext";
import { writeMobileHomeHint } from "@/lib/mobile-home-hint";
import { createSupabaseBrowserClient } from "@/lib/supabase/browser";

/**
 * Report a once-per-account attribution event (signup market/UTM, or the
 * first explicit market choice). The server dedupes per user+event, so the
 * local flag is only a request saver; it is set solely after a confirmed
 * response, letting a later login retry if the backend is not updated yet.
 */
const attributionInFlight = new Set<string>();

async function reportAttributionOnce(
  kind: "signup_attribution" | "market_first_choice",
  session: Session,
  metadata: Record<string, string>,
): Promise<void> {
  const userId = session.user?.id;
  if (!userId || typeof window === "undefined") return;
  const sentKey = attributionSentKey(userId, kind);
  try {
    if (window.localStorage.getItem(sentKey)) return;
  } catch {
    // Storage unavailable: server-side dedupe still applies.
  }
  const flightKey = `${kind}:${userId}`;
  if (attributionInFlight.has(flightKey)) return;
  attributionInFlight.add(flightKey);
  try {
    const res = await hfAuthFetch(
      "/api/analytics/events",
      {
        method: "POST",
        headers: {
          "content-type": "application/json",
          Authorization: `Bearer ${session.access_token}`,
        },
        body: JSON.stringify({
          event_name: kind,
          path: window.location.pathname || "/",
          metadata,
        }),
        keepalive: true,
      },
      { requireToken: true },
    );
    if (res.ok) {
      try {
        window.localStorage.setItem(sentKey, new Date().toISOString());
      } catch {}
    }
  } catch {
    // Best-effort telemetry; retried on a later login.
  } finally {
    attributionInFlight.delete(flightKey);
  }
}

function reportSignupAttribution(session: Session | null): void {
  if (!session?.user) return;
  captureAttributionFromLocation();
  let storedMarket: string | null = null;
  try {
    storedMarket = window.localStorage.getItem(MARKET_STORAGE_KEY);
  } catch {}
  const resolved = resolveSignupAttribution(readAttribution(), storedMarket);
  void reportAttributionOnce(
    "signup_attribution",
    session,
    attributionMetadata(resolved, session.user.created_at),
  );
}

type AuthContextValue = {
  user: User | null;
  session: Session | null;
  loading: boolean;
  signUp: (email: string, password: string, destination?: string) => Promise<{ user: User | null, hasSession: boolean, error: string | null }>;
  signIn: (email: string, password: string) => Promise<{ user: User | null, error: string | null }>;
  signInWithGoogle: (destination?: string) => Promise<{ error: string | null }>;
  signOut: () => Promise<void>;
};

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [session, setSession] = useState<Session | null>(null);
  const [loading, setLoading] = useState(true);

  const supabase = useMemo(() => createSupabaseBrowserClient(), []);

  useEffect(() => {
    let mounted = true;
    // Auth events can arrive before the initial getSession promise resolves.
    // Do not let a stale initial snapshot overwrite a newer sign-in/sign-out event.
    let authEventReceived = false;

    supabase.auth
      .getSession()
      .then(({ data, error }) => {
        if (!mounted || authEventReceived) return;
        if (error) {
          setUser(null);
          setSession(null);
        } else {
          setSession(data.session);
          setUser(data.session?.user ?? null);
          writeMobileHomeHint(Boolean(data.session?.user));
          reportSignupAttribution(data.session);
        }
      })
      .catch((error) => {
        if (!mounted || authEventReceived) return;
        console.error("Failed to restore Supabase session:", error);
        setUser(null);
        setSession(null);
      })
      .finally(() => {
        if (mounted) setLoading(false);
      });

    const { data: sub } = supabase.auth.onAuthStateChange((event, nextSession) => {
      if (!mounted) return;
      authEventReceived = true;
      if (event === "SIGNED_OUT") writeMobileHomeHint(false);
      else if (nextSession?.user) {
        writeMobileHomeHint(true);
        if (event === "SIGNED_IN") reportSignupAttribution(nextSession);
      }
      setSession(nextSession);
      const nextUser = nextSession?.user ?? null;
      setUser((currentUser) => {
        // Credential rotation must not look like an identity change. Keeping
        // the same User object prevents every user-dependent provider/effect
        // from refetching after TOKEN_REFRESHED.
        if (
          event === "TOKEN_REFRESHED" &&
          currentUser &&
          nextUser &&
          currentUser.id === nextUser.id
        ) {
          return currentUser;
        }
        return nextUser;
      });
      setLoading(false);
    });

    return () => {
      mounted = false;
      sub.subscription.unsubscribe();
    };
  }, [supabase]);

  // First explicit market choice by a signed-in user (URL-driven switches do
  // not count). For accounts created before this shipped it is the first
  // *recorded* choice; account_created_at in the metadata marks that.
  const sessionRef = useRef<Session | null>(null);
  sessionRef.current = session;
  useEffect(() => {
    const onMarketChange = (e: Event) => {
      const detail = (e as CustomEvent<{ market?: string; source?: string }>).detail;
      if (detail?.source !== "user") return;
      const market = normalizeAttributionMarket(detail?.market);
      const current = sessionRef.current;
      if (!market || !current?.user) return;
      void reportAttributionOnce("market_first_choice", current, {
        market,
        account_created_at: (current.user.created_at || "").slice(0, 10),
      });
    };
    window.addEventListener(MARKET_CHANGE_EVENT, onMarketChange);
    return () => window.removeEventListener(MARKET_CHANGE_EVENT, onMarketChange);
  }, []);

  const value = useMemo<AuthContextValue>(
    () => ({
      user,
      session,
      loading,
      signUp: async (email, password, destination) => {
        const next = safeAuthDestination(destination);
        captureAttributionFromLocation();
        let storedMarket: string | null = null;
        try {
          storedMarket = window.localStorage.getItem(MARKET_STORAGE_KEY);
        } catch {}
        const attribution = signupUserMetadata(
          resolveSignupAttribution(readAttribution(), storedMarket),
        );
        const { data, error } = await supabase.auth.signUp({ email, password, options: {
          emailRedirectTo: `${window.location.origin}/auth/callback?next=${encodeURIComponent(next)}`,
          data: attribution,
        } });
        return { user: data?.user ?? null, hasSession: Boolean(data?.session), error: error?.message ?? null };
      },
      signIn: async (email, password) => {
        const { data, error } = await supabase.auth.signInWithPassword({ email, password });
        return { user: data?.user ?? null, error: error?.message ?? null };
      },
      signInWithGoogle: async (destination) => {
        const { error } = await supabase.auth.signInWithOAuth({
          provider: "google",
          options: {
            redirectTo: `${window.location.origin}/auth/callback?next=${encodeURIComponent(safeAuthDestination(destination))}`,
            // Force an interactive Google flow instead of relying on a stale
            // provider session. Google supports space-delimited prompt values.
            queryParams: {
              prompt: "consent select_account",
            },
          },
        });
        return { error: error?.message ?? null };
      },
      signOut: async () => {
        if (typeof window !== "undefined") {
          try {
            window.localStorage.removeItem("egx_pro_active");
            window.localStorage.removeItem("egx_chat_pro_active");
            writeMobileHomeHint(false);
          } catch {}
          // NativePushLink revokes only this installation, even on a slow sign-out.
          window.dispatchEvent(new Event("artoro-local-signout"));
        }
        try {
          const { error } = await supabase.auth.signOut({ scope: "local" });
          if (error) throw error;
        } catch (error) {
          window.dispatchEvent(new Event("artoro-signout-failed"));
          throw error;
        }
      },
    }),
    [supabase, user, session, loading]
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used within an AuthProvider");
  return ctx;
}
