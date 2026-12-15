import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { ApiError } from "@ipx/ui-contract";

import type { AuthResult, User } from "../types";
import { client, session, writeTenantSlug } from "./api";

interface AuthValue {
  user: User | null;
  /** false 直到 hydration 完成：避免登录页闪一下又被 me 替换。 */
  ready: boolean;
  error: string | null;
  offlineSession: boolean;
  reconnect(): Promise<void>;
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

  const [offlineSession, setOfflineSession] = useState(false);
  const generation = useRef(0);
  const retrying = useRef(false);

  const logout = useCallback(async () => {
    generation.current++;
    setOfflineSession(false);
    setUser(null);
    await session.clear();
  }, []);

  const refresh = useCallback(async () => {
    const version = generation.current;
    const me = await client.request<User>("/auth/me");
    if (version !== generation.current) return;
    setOfflineSession(false);
    setError(null);
    setUser(me);
  }, []);

  const reconnect = useCallback(async () => {
    if (!offlineSession || retrying.current || !session.token()) return;
    retrying.current = true;
    const version = generation.current;
    try {
      await refresh();
    } catch (cause) {
      if (version !== generation.current) return;
      if (cause instanceof ApiError && cause.status === 401) await logout();
      else setError("仍无法验证身份，已保留本机会话。");
    } finally {
      retrying.current = false;
    }
  }, [offlineSession, refresh, logout]);

  useEffect(() => {
    if (!offlineSession) return;
    const online = () => void reconnect();
    window.addEventListener("online", online);
    return () => window.removeEventListener("online", online);
  }, [offlineSession, reconnect]);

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
          setOfflineSession(true);
          setError("暂时无法验证身份，已保留本机会话。联网后将重新核对。");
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
    const version = ++generation.current;
    setOfflineSession(false);
    setError(null);
    try {
      const result = await client.request<AuthResult>("/auth/login", {
        method: "POST",
        body: { tenant_slug: slug, email, password },
        anonymous: true,
      });
      if (version !== generation.current) return;
      await session.set(result.access_token, result.refresh_token);
      writeTenantSlug(slug);
      const me = await client.request<User>("/auth/me");
      if (version === generation.current) setUser(me);
    } catch (cause) {
      const message = cause instanceof Error ? cause.message : String(cause);
      setError(message);
      throw cause;
    }
  }, []);

  const value = useMemo<AuthValue>(
    () => ({ user, ready, error, login, logout, refresh, offlineSession, reconnect }),
    [user, ready, error, login, logout, refresh, offlineSession, reconnect],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthValue {
  const value = useContext(AuthContext);
  if (!value) throw new Error("useAuth must be used inside <AuthProvider>");
  return value;
}
