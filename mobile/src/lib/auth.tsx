import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";

import type { AuthResult, User } from "@/types";

import { api, onUnauthorized } from "./api";
import { isPushEnabled, registerPush, unregisterPush } from "./push";
import { tokenStore } from "./token-store";

interface AuthState {
  token: string | null;
  user: User | null;
  loading: boolean;
  signIn: (email: string, password: string, tenantSlug: string) => Promise<void>;
  signInWithPairingCode: (code: string) => Promise<void>;
  signOut: () => Promise<void>;
  refreshUser: () => Promise<void>;
}

const AuthContext = createContext<AuthState | null>(null);

function fromSessionUser(user: AuthResult["user"] | null | undefined): User | null {
  if (!user) return null;
  return {
    id: user.id,
    tenant_id: user.tenant_id,
    email: user.email,
    display_name: user.name ?? user.email,
  };
}

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [token, setToken] = useState<string | null>(null);
  const [user, setUser] = useState<User | null>(null);
  const [loading, setLoading] = useState(true);

  const clearLocalSession = useCallback(() => {
    void tokenStore.clear();
    setToken(null);
    setUser(null);
  }, []);

  useEffect(() => {
    let active = true;
    (async () => {
      const stored = await tokenStore.load();
      if (!active) return;
      if (!stored) {
        setLoading(false);
        return;
      }
      setToken(stored.token);
      setLoading(false);
      // Recover the profile in the background; a network failure keeps the
      // session and the "我的" screen offers a retry.
      try {
        const profile = await api.me();
        if (active) setUser(profile);
      } catch {
        // handled by the unauthorized hook when the session is really invalid
      }
    })();
    return () => {
      active = false;
    };
  }, []);

  const refreshUser = useCallback(async () => {
    setUser(await api.me());
  }, []);

  const signOut = useCallback(async () => {
    const stored = await tokenStore.load();
    try {
      await api.logout(stored?.refreshToken);
    } catch {
      // Revocation is best effort; the local session is always cleared.
    }
    await unregisterPush();
    await tokenStore.clear();
    setToken(null);
    setUser(null);
  }, []);

  useEffect(() => {
    onUnauthorized(clearLocalSession);
    return () => onUnauthorized(null);
  }, [clearLocalSession]);

  const applySession = useCallback(async (result: AuthResult, tenantSlug?: string) => {
    await tokenStore.save({
      token: result.access_token,
      refreshToken: result.refresh_token,
      tenantSlug: result.tenant_slug ?? tenantSlug,
    });
    setToken(result.access_token);
    setUser(fromSessionUser(result.user ?? null));

    // Complete the profile (roles, display name) without blocking sign-in.
    void api.me().then(setUser).catch(() => {});

    if (await isPushEnabled()) void registerPush();
  }, []);

  const signIn = useCallback(
    async (email: string, password: string, tenantSlug: string) => {
      const result = await api.login({ email, password, tenant_slug: tenantSlug });
      await applySession(result, tenantSlug);
    },
    [applySession],
  );

  const signInWithPairingCode = useCallback(
    async (code: string) => {
      await applySession(await api.redeemPairingCode(code));
    },
    [applySession],
  );

  const value = useMemo(
    () => ({ token, user, loading, signIn, signInWithPairingCode, signOut, refreshUser }),
    [token, user, loading, signIn, signInWithPairingCode, signOut, refreshUser],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthState {
  const context = useContext(AuthContext);
  if (!context) throw new Error("useAuth must be used within an AuthProvider");
  return context;
}
