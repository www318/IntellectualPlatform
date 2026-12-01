import * as Notifications from 'expo-notifications';
import { router, Stack } from 'expo-router';
import { StatusBar } from 'expo-status-bar';
import { useEffect, useRef } from 'react';
import { Platform } from 'react-native';

import { AuthProvider } from '@/lib/auth';
import { configureNotifications, notificationTarget } from '@/lib/push';

/** Routes notification taps to the matching detail screen. */
function NotificationBridge() {
  const handled = useRef<string | null>(null);

  useEffect(() => {
    if (Platform.OS === 'web') return;
    configureNotifications();

    function open(response: Notifications.NotificationResponse | null) {
      const target = notificationTarget(response);
      if (!target) return;
      const key = `${target.kind}:${target.id}`;
      if (handled.current === key) return;
      handled.current = key;
      if (target.kind === 'approval') {
        router.push({ pathname: '/approval/[id]', params: { id: target.id } });
      } else {
        router.push({ pathname: '/run/[id]', params: { id: target.id } });
      }
    }

    const subscription = Notifications.addNotificationResponseReceivedListener(open);
    void Notifications.getLastNotificationResponseAsync().then(open);
    return () => subscription.remove();
  }, []);

  return null;
}

export default function RootLayout() {
  return (
    <AuthProvider>
      <StatusBar style="auto" />
      <NotificationBridge />
      <Stack screenOptions={{ headerShown: false }}>
        <Stack.Screen name="login" />
        <Stack.Screen name="(tabs)" />
        <Stack.Screen name="scan" />
        <Stack.Screen name="pair" />
        <Stack.Screen name="approval/[id]" />
        <Stack.Screen name="run/[id]" />
      </Stack>
    </AuthProvider>
  );
}
