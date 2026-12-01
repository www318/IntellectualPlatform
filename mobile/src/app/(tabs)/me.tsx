import Constants from 'expo-constants';
import { router } from 'expo-router';
import { useEffect, useState } from 'react';
import { Alert, Platform, Pressable, ScrollView, StyleSheet, Switch, Text, View } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';

import { StateView } from '@/components/state-view';
import { Radius, Spacing, Type } from '@/constants/theme';
import { useTheme } from '@/hooks/use-theme';
import { API_BASE } from '@/lib/api';
import { useAuth } from '@/lib/auth';
import { isPushEnabled, registerPush, setPushEnabled, unregisterPush } from '@/lib/push';
import { tokenStore } from '@/lib/token-store';

export default function MeScreen() {
  const colors = useTheme();
  const { user, refreshUser, signOut } = useAuth();
  const [tenantSlug, setTenantSlug] = useState('');
  const [profileError, setProfileError] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [pushOn, setPushOn] = useState(false);
  const [pushBusy, setPushBusy] = useState(false);
  const [pushError, setPushError] = useState<string | null>(null);

  useEffect(() => {
    void tokenStore.load().then((session) => setTenantSlug(session?.tenantSlug ?? ''));
    void isPushEnabled().then(setPushOn);
  }, []);

  useEffect(() => {
    if (user) return;
    void reloadProfile();
    // Run once when the profile was not restored at launch.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function reloadProfile() {
    setRefreshing(true);
    setProfileError(null);
    try {
      await refreshUser();
    } catch (error) {
      setProfileError(error instanceof Error ? error.message : '账号信息加载失败');
    } finally {
      setRefreshing(false);
    }
  }

  async function togglePush(next: boolean) {
    if (pushBusy) return;
    setPushBusy(true);
    setPushError(null);
    setPushOn(next);
    if (next) {
      const result = await registerPush();
      if (result.ok) {
        await setPushEnabled(true);
      } else {
        await setPushEnabled(false);
        setPushOn(false);
        setPushError(result.reason);
      }
    } else {
      await unregisterPush();
      await setPushEnabled(false);
    }
    setPushBusy(false);
  }

  function confirmSignOut() {
    const message = '本机登录状态将被清除，需要重新扫码或输入密码。';
    const leave = () => {
      void signOut().then(() => router.replace('/login'));
    };
    if (Platform.OS === 'web') {
      const confirmFn = (globalThis as { confirm?: (text: string) => boolean }).confirm;
      if (confirmFn?.(message)) leave();
      return;
    }
    Alert.alert('退出登录', message, [
      { text: '取消', style: 'cancel' },
      { text: '退出登录', style: 'destructive', onPress: leave },
    ]);
  }

  const version = Constants.expoConfig?.version ?? '1.0.0';

  return (
    <SafeAreaView edges={['top']} style={{ flex: 1, backgroundColor: colors.background }}>
      <ScrollView contentContainerStyle={styles.container}>
        <Text style={[Type.screenTitle, { color: colors.text, marginBottom: Spacing.four }]}>我的</Text>

        {user ? (
          <View style={[styles.card, { backgroundColor: colors.backgroundElement, borderColor: colors.border }]}>
            <Text style={[Type.sectionTitle, { color: colors.text }]}>{user.display_name}</Text>
            <Text style={[Type.secondary, { color: colors.textSecondary, marginTop: Spacing.one }]}>
              {user.email}
            </Text>
            {profileError ? (
              <Text style={[Type.caption, { color: colors.danger, marginTop: Spacing.two }]}>
                {profileError}
              </Text>
            ) : null}
            <Pressable
              onPress={reloadProfile}
              disabled={refreshing}
              style={({ pressed }) => [
                styles.inlineButton,
                { borderColor: colors.border, opacity: pressed || refreshing ? 0.6 : 1 },
              ]}
            >
              <Text style={[Type.caption, { color: colors.text }]}>
                {refreshing ? '刷新中…' : '刷新账号信息'}
              </Text>
            </Pressable>
          </View>
        ) : profileError ? (
          <StateView kind="error" message={profileError} onRetry={reloadProfile} />
        ) : (
          <StateView kind="loading" message="正在加载账号…" />
        )}

        <Text style={[Type.caption, styles.sectionLabel, { color: colors.textSecondary }]}>连接</Text>
        <View style={[styles.card, { backgroundColor: colors.backgroundElement, borderColor: colors.border }]}>
          <Row label="租户" value={tenantSlug || '未记录'} />
          <Row label="服务地址" value={API_BASE} />
          <Row label="版本" value={version} />
        </View>

        <Text style={[Type.caption, styles.sectionLabel, { color: colors.textSecondary }]}>通知</Text>
        <View style={[styles.card, { backgroundColor: colors.backgroundElement, borderColor: colors.border }]}>
          <View style={styles.row}>
            <View style={{ flex: 1 }}>
              <Text style={[Type.body, { color: colors.text }]}>推送通知</Text>
              <Text style={[Type.caption, { color: colors.textSecondary, marginTop: Spacing.half }]}>
                审批到期和任务失败时提醒
              </Text>
            </View>
            <Switch
              value={pushOn}
              onValueChange={(next) => void togglePush(next)}
              disabled={pushBusy}
              trackColor={{ true: colors.tint, false: colors.border }}
            />
          </View>
          {pushError ? (
            <Text style={[Type.caption, { color: colors.danger, marginTop: Spacing.two }]}>
              {pushError}
            </Text>
          ) : null}
        </View>

        <Pressable
          onPress={confirmSignOut}
          style={({ pressed }) => [
            styles.signOut,
            { borderColor: colors.border, opacity: pressed ? 0.6 : 1 },
          ]}
        >
          <Text style={[Type.body, { color: colors.danger }]}>退出登录</Text>
        </Pressable>
      </ScrollView>
    </SafeAreaView>
  );
}

function Row({ label, value }: { label: string; value: string }) {
  const colors = useTheme();
  return (
    <View style={styles.row}>
      <Text style={[Type.secondary, { color: colors.textSecondary }]}>{label}</Text>
      <Text style={[Type.secondary, styles.value, { color: colors.text }]} numberOfLines={1}>
        {value}
      </Text>
    </View>
  );
}

const styles = StyleSheet.create({
  container: { padding: Spacing.four, gap: Spacing.two },
  card: {
    borderWidth: StyleSheet.hairlineWidth,
    borderRadius: Radius.lg,
    padding: Spacing.four,
    gap: Spacing.two,
  },
  sectionLabel: { marginTop: Spacing.four, marginLeft: Spacing.one },
  row: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', gap: Spacing.three },
  value: { flexShrink: 1, textAlign: 'right' },
  inlineButton: {
    alignSelf: 'flex-start',
    borderWidth: 1,
    borderRadius: Radius.sm,
    paddingHorizontal: Spacing.three,
    paddingVertical: Spacing.one,
    marginTop: Spacing.one,
  },
  signOut: {
    marginTop: Spacing.five,
    borderWidth: 1,
    borderRadius: Radius.lg,
    paddingVertical: Spacing.three,
    alignItems: 'center',
  },
});
