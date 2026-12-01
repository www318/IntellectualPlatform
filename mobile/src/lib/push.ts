import Constants from "expo-constants";
import * as Device from "expo-device";
import * as Notifications from "expo-notifications";
import * as SecureStore from "expo-secure-store";
import { Platform } from "react-native";

import type { PushDeviceRegistration } from "@/types";

import { api } from "./api";

/**
 * Push is opt-in and works without any provider credentials.
 *
 * When the build has an EAS project id we register an Expo push token; when it
 * does not, we register the raw APNs/FCM token instead. The server accepts both
 * and only sends through a provider it is explicitly configured for.
 */

const PREF_KEY = "ipx_push_enabled";
const TOKEN_KEY = "ipx_push_token";

const memory: Record<string, string> = {};

async function getValue(key: string): Promise<string | null> {
  try {
    const value = await SecureStore.getItemAsync(key);
    if (value !== null) return value;
  } catch {
    // Web preview: fall back to memory.
  }
  return memory[key] ?? null;
}

async function setValue(key: string, value: string): Promise<void> {
  memory[key] = value;
  try {
    await SecureStore.setItemAsync(key, value);
  } catch {
    // Web preview: keep the in-memory value.
  }
}

async function removeValue(key: string): Promise<void> {
  delete memory[key];
  try {
    await SecureStore.deleteItemAsync(key);
  } catch {
    // ignore
  }
}

export type PushRegistrationResult = { ok: true } | { ok: false; reason: string };

export async function isPushEnabled(): Promise<boolean> {
  return (await getValue(PREF_KEY)) === "true";
}

export async function setPushEnabled(enabled: boolean): Promise<void> {
  if (enabled) await setValue(PREF_KEY, "true");
  else await removeValue(PREF_KEY);
}

function easProjectId(): string | null {
  const extra = Constants.expoConfig?.extra as { eas?: { projectId?: string } } | undefined;
  const fromExtra = extra?.eas?.projectId;
  if (fromExtra) return fromExtra;
  const easConfig = Constants.easConfig as { projectId?: string } | null | undefined;
  return easConfig?.projectId ?? null;
}

export async function registerPush(): Promise<PushRegistrationResult> {
  if (Platform.OS === "web") return { ok: false, reason: "网页版暂不支持推送" };
  if (!Device.isDevice) return { ok: false, reason: "模拟器不支持推送，请在真机上开启" };

  try {
    if (Platform.OS === "android") {
      await Notifications.setNotificationChannelAsync("default", {
        name: "提醒",
        importance: Notifications.AndroidImportance.DEFAULT,
      });
    }

    let permission = await Notifications.getPermissionsAsync();
    if (!permission.granted) {
      permission = await Notifications.requestPermissionsAsync();
    }
    if (!permission.granted) {
      return { ok: false, reason: "未获得通知权限，请在系统设置中允许" };
    }

    const platform = Platform.OS === "ios" ? "ios" : "android";
    const projectId = easProjectId();
    let registration: PushDeviceRegistration;

    if (projectId) {
      const token = await Notifications.getExpoPushTokenAsync({ projectId });
      registration = { token: token.data, platform, provider: "expo" };
    } else {
      const token = await Notifications.getDevicePushTokenAsync();
      registration = {
        token: String(token.data),
        platform,
        provider: platform === "ios" ? "apns" : "fcm",
      };
    }

    await api.registerPushDevice(registration);
    await setValue(TOKEN_KEY, registration.token);
    return { ok: true };
  } catch (error) {
    return {
      ok: false,
      reason: error instanceof Error ? error.message : "推送注册失败，请稍后重试",
    };
  }
}

export async function unregisterPush(): Promise<void> {
  const token = await getValue(TOKEN_KEY);
  if (!token) return;
  try {
    await api.unregisterPushDevice(token);
  } catch {
    // The device row is also scoped to the user; a failed revoke must not block logout.
  }
  await removeValue(TOKEN_KEY);
}

export async function syncPushPreference(enabled: boolean): Promise<PushRegistrationResult> {
  await setPushEnabled(enabled);
  if (!enabled) {
    await unregisterPush();
    return { ok: true };
  }
  return registerPush();
}

/** Foreground presentation: banners and the list, no sound or badge side effects. */
export function configureNotifications(): void {
  if (Platform.OS === "web") return;
  Notifications.setNotificationHandler({
    handleNotification: async () => ({
      shouldShowBanner: true,
      shouldShowList: true,
      shouldPlaySound: false,
      shouldSetBadge: false,
    }),
  });
}

export interface NotificationTarget {
  kind: "approval" | "run";
  id: string;
}

/** Extract the detail route from a notification payload. */
export function notificationTarget(
  response: Notifications.NotificationResponse | null,
): NotificationTarget | null {
  const data = response?.notification.request.content.data as
    | { kind?: unknown; id?: unknown }
    | undefined;
  if (!data) return null;
  if (data.kind !== "approval" && data.kind !== "run") return null;
  if (typeof data.id !== "string" || !data.id) return null;
  return { kind: data.kind, id: data.id };
}
