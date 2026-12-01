import { router, useLocalSearchParams } from 'expo-router';
import { useEffect, useRef, useState } from 'react';
import { ActivityIndicator, Pressable, StyleSheet, Text } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';

import { Spacing } from '@/constants/theme';
import { useTheme } from '@/hooks/use-theme';
import { useAuth } from '@/lib/auth';
import { pairingErrorMessage, parsePairingCode } from '@/lib/pairing';

/**
 * Deep link entry for `ipx://pair?code=...`. The in-app scanner uses the same
 * redeem call; this route covers links opened by the system camera app.
 */
export default function PairScreen() {
  const colors = useTheme();
  const { signInWithPairingCode } = useAuth();
  const params = useLocalSearchParams<{ code?: string | string[] }>();
  const raw = Array.isArray(params.code) ? params.code[0] : params.code;
  const code = raw ? parsePairingCode(raw) : null;
  const [redeemError, setRedeemError] = useState<string | null>(null);
  const started = useRef(false);

  useEffect(() => {
    if (!code || started.current) return;
    started.current = true;

    signInWithPairingCode(code)
      .then(() => router.replace('/(tabs)'))
      .catch((e: unknown) => setRedeemError(pairingErrorMessage(e)));
  }, [code, signInWithPairingCode]);

  const error = code ? redeemError : '登录链接无效或已过期，请重新扫码';

  return (
    <SafeAreaView style={[styles.center, { backgroundColor: colors.background }]}>
      {error ? (
        <>
          <Text style={[styles.error, { color: colors.danger }]}>{error}</Text>
          <Pressable
            onPress={() => router.replace('/login')}
            style={({ pressed }) => [
              styles.button,
              { borderColor: colors.border, opacity: pressed ? 0.7 : 1 },
            ]}
          >
            <Text style={{ color: colors.text }}>返回登录</Text>
          </Pressable>
        </>
      ) : (
        <>
          <ActivityIndicator color={colors.tint} />
          <Text style={[styles.hint, { color: colors.textSecondary }]}>正在登录…</Text>
        </>
      )}
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  center: { flex: 1, alignItems: 'center', justifyContent: 'center', padding: Spacing.four },
  error: { fontSize: 15, lineHeight: 22, textAlign: 'center' },
  hint: { marginTop: Spacing.two, fontSize: 14 },
  button: {
    marginTop: Spacing.four,
    borderWidth: 1,
    borderRadius: 10,
    paddingHorizontal: Spacing.four,
    paddingVertical: Spacing.three,
  },
});
