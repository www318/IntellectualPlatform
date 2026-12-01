import { ApiError } from "./api";

/**
 * Parse the payload shown by IPX Desktop.
 *
 * The QR encodes `ipx://pair?code=...`; a raw pairing code is also accepted so
 * the same parser covers codes copied as plain text.
 */
export function parsePairingCode(raw: string): string | null {
  const text = raw.trim();
  if (!text) return null;

  if (text.startsWith("ipx://pair")) {
    const query = text.includes("?") ? text.slice(text.indexOf("?") + 1) : "";
    for (const part of query.split("&")) {
      const [key, value] = part.split("=");
      if (key === "code" && value) {
        try {
          return decodeURIComponent(value);
        } catch {
          return null;
        }
      }
    }
    return null;
  }

  // `<tenant uuid>.<base64url nonce>` — the shape minted by the identity service.
  return /^[0-9a-f-]{36}\.[A-Za-z0-9_-]{20,}$/i.test(text) ? text : null;
}

/** Keep pairing failures in the product's language instead of surfacing API text. */
export function pairingErrorMessage(error: unknown): string {
  if (error instanceof ApiError && error.status === 401) {
    return "二维码已过期或已被使用，请在电脑上刷新后重试";
  }
  if (error instanceof Error && error.message) return error.message;
  return "登录失败，请稍后重试";
}
