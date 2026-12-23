"use client";

import { createContext, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import type { Session, User } from "@supabase/supabase-js";
import { safeAuthDestination } from "@/lib/auth-navigation";
import { writeMobileHomeHint } from "@/lib/mobile-home-hint";
import { createSupabaseBrowserClient } from "@/lib/supabase/browser";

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
      else if (nextSession?.user) writeMobileHomeHint(true);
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

  const value = useMemo<AuthContextValue>(
    () => ({
      user,
      session,
      loading,
      signUp: async (email, password, destination) => {
        const next = safeAuthDestination(destination);
        const { data, error } = await supabase.auth.signUp({ email, password, options: {
          emailRedirectTo: `${window.location.origin}/auth/callback?next=${encodeURIComponent(next)}`,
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
