import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { ApiError } from "@ipx/ui-contract";

import type { AuthResult, User } from "../types";
import { client, session, writeTenantSlug } from "./api";

interface AuthValue {
  user: User | null;
  /** false 直到 hydration 完成：避免登录页闪一下又被 me 替换。 */
  ready: boolean;
  error: string | null;
  login(slug: string, email: string, password: string): Promise<void>;
  logout(): Promise<void>;
  /** 重新拉取当前用户资料，用于头像/显示名等资料更新后同步到整个外壳。 */
  refresh(): Promise<void>;
}

const AuthContext = createContext<AuthValue | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [ready, setReady] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const logout = useCallback(async () => {
    await session.clear();
    setUser(null);
  }, []);

  const refresh = useCallback(async () => {
    const me = await client.request<User>("/auth/me");
    setUser(me);
  }, []);

  useEffect(() => {
    client.setUnauthorizedHandler(() => {
      void logout();
    });
    return () => client.setUnauthorizedHandler(null);
  }, [logout]);

  useEffect(() => {
    let cancelled = false;
    void (async () => {
      await session.hydrate();
      if (!session.token()) {
        if (!cancelled) setReady(true);
        return;
      }
      try {
        const me = await client.request<User>("/auth/me");
        if (!cancelled) setUser(me);
      } catch (cause) {
        // A network/server failure must not erase a valid local session. The
        // shared client invokes the unauthorized handler after an unrecoverable
        // 401; keep the token for all other failures and let the shell show the
        // normal connection error state.
        if (cause instanceof ApiError && cause.status === 401) {
          await session.clear();
        } else if (!cancelled) {
          setError(cause instanceof Error ? cause.message : String(cause));
        }
      } finally {
        if (!cancelled) setReady(true);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  const login = useCallback(async (slug: string, email: string, password: string) => {
    setError(null);
    try {
      const result = await client.request<AuthResult>("/auth/login", {
        method: "POST",
        body: { tenant_slug: slug, email, password },
        anonymous: true,
      });
      await session.set(result.access_token, result.refresh_token);
      writeTenantSlug(slug);
      const me = await client.request<User>("/auth/me");
      setUser(me);
    } catch (cause) {
      const message = cause instanceof Error ? cause.message : String(cause);
      setError(message);
      throw cause;
    }
  }, []);

  const value = useMemo<AuthValue>(
    () => ({ user, ready, error, login, logout, refresh }),
    [user, ready, error, login, logout, refresh],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthValue {
  const value = useContext(AuthContext);
  if (!value) throw new Error("useAuth must be used inside <AuthProvider>");
  return value;
}
