import * as SecureStore from "expo-secure-store";

/**
 * Persist the session tokens in the platform keychain/keystore.
 *
 * SecureStore is unavailable in the web preview, so every method falls back to
 * an in-memory value. That keeps the app usable in `expo start --web` while the
 * native builds get real encrypted storage.
 */

const TOKEN_KEY = "ipx_access_token";
const REFRESH_KEY = "ipx_refresh_token";
const SLUG_KEY = "ipx_tenant_slug";

const memory: Record<string, string> = {};

async function set(key: string, value: string): Promise<void> {
  memory[key] = value;
  try {
    await SecureStore.setItemAsync(key, value);
  } catch {
    // Web preview: keep the in-memory value.
  }
}

async function get(key: string): Promise<string | null> {
  try {
    const value = await SecureStore.getItemAsync(key);
    if (value) return value;
  } catch {
    // fall through to memory
  }
  return memory[key] ?? null;
}

async function remove(key: string): Promise<void> {
  delete memory[key];
  try {
    await SecureStore.deleteItemAsync(key);
  } catch {
    // ignore
  }
}

export interface StoredSession {
  token: string;
  refreshToken?: string;
  tenantSlug?: string;
}

export const tokenStore = {
  async save(session: StoredSession): Promise<void> {
    await set(TOKEN_KEY, session.token);
    if (session.refreshToken) await set(REFRESH_KEY, session.refreshToken);
    if (session.tenantSlug) await set(SLUG_KEY, session.tenantSlug);
  },
  async load(): Promise<StoredSession | null> {
    const token = await get(TOKEN_KEY);
    if (!token) return null;
    const refreshToken = (await get(REFRESH_KEY)) ?? undefined;
    const tenantSlug = (await get(SLUG_KEY)) ?? undefined;
    return { token, refreshToken, tenantSlug };
  },
  async clear(): Promise<void> {
    await remove(TOKEN_KEY);
    await remove(REFRESH_KEY);
    await remove(SLUG_KEY);
  },
};
