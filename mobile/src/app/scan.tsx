import { CameraView, useCameraPermissions, type BarcodeScanningResult } from 'expo-camera';
import { router } from 'expo-router';
import { StatusBar } from 'expo-status-bar';
import { useRef, useState } from 'react';
import { ActivityIndicator, Pressable, StyleSheet, Text, View } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';

import { Spacing } from '@/constants/theme';
import { useTheme } from '@/hooks/use-theme';
import { useAuth } from '@/lib/auth';
import { pairingErrorMessage, parsePairingCode } from '@/lib/pairing';

export default function ScanScreen() {
  const colors = useTheme();
  const { signInWithPairingCode } = useAuth();
  const [permission, requestPermission] = useCameraPermissions();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const locked = useRef(false);

  async function onScan(result: BarcodeScanningResult) {
    if (locked.current) return;
    const code = parsePairingCode(result.data);
    if (!code) {
      setError('无法识别该二维码，请在电脑上重新生成');
      return;
    }

    locked.current = true;
    setBusy(true);
    setError(null);
    try {
      await signInWithPairingCode(code);
      router.replace('/(tabs)');
    } catch (e) {
      setError(pairingErrorMessage(e));
      locked.current = false;
      setBusy(false);
    }
  }

  if (!permission) {
    return (
      <SafeAreaView style={[styles.center, { backgroundColor: colors.background }]}>
        <ActivityIndicator color={colors.tint} />
      </SafeAreaView>
    );
  }

  if (!permission.granted) {
    return (
      <SafeAreaView style={[styles.center, { backgroundColor: colors.background }]}>
        <Text style={[styles.permissionTitle, { color: colors.text }]}>需要摄像头权限</Text>
        <Text style={[styles.permissionText, { color: colors.textSecondary }]}>
          IPX 只使用摄像头扫描电脑上的登录二维码，不会拍摄或保存其他内容。
        </Text>
        {permission.canAskAgain ? (
          <Pressable
            onPress={() => void requestPermission()}
            style={({ pressed }) => [
              styles.primaryButton,
              { backgroundColor: colors.tint, opacity: pressed ? 0.7 : 1 },
            ]}
          >
            <Text style={styles.primaryText}>允许使用摄像头</Text>
          </Pressable>
        ) : (
          <Text style={[styles.permissionText, { color: colors.warning }]}>
            请前往系统设置允许 IPX 使用摄像头。
          </Text>
        )}
        <Pressable onPress={() => router.back()} hitSlop={12} style={styles.cancel}>
          <Text style={{ color: colors.textSecondary }}>返回登录</Text>
        </Pressable>
      </SafeAreaView>
    );
  }

  return (
    <View style={styles.screen}>
      <StatusBar style="light" />
      <CameraView
        style={StyleSheet.absoluteFill}
        facing="back"
        barcodeScannerSettings={{ barcodeTypes: ['qr'] }}
        onBarcodeScanned={busy ? undefined : (result) => void onScan(result)}
      />

      <View style={styles.scrim} pointerEvents="none">
        <View style={styles.frame} />
      </View>

      <SafeAreaView style={styles.top} edges={['top']}>
        <Pressable onPress={() => router.back()} hitSlop={12} style={styles.close}>
          <Text style={styles.closeText}>✕</Text>
        </Pressable>
        <Text style={styles.title}>扫码登录</Text>
        <View style={styles.close} />
      </SafeAreaView>

      <SafeAreaView style={styles.bottom} edges={['bottom']}>
        {busy ? (
          <ActivityIndicator color="#fff" />
        ) : (
          <Text style={styles.hint}>将电脑上的二维码放入取景框</Text>
        )}
        {error ? <Text style={styles.error}>{error}</Text> : null}
      </SafeAreaView>
    </View>
  );
}

const styles = StyleSheet.create({
  screen: { flex: 1, backgroundColor: '#000' },
  center: { flex: 1, alignItems: 'center', justifyContent: 'center', padding: Spacing.four },
  permissionTitle: { fontSize: 20, fontWeight: '700' },
  permissionText: {
    marginTop: Spacing.two,
    fontSize: 14,
    lineHeight: 21,
    textAlign: 'center',
  },
  primaryButton: {
    marginTop: Spacing.four,
    borderRadius: 10,
    paddingHorizontal: Spacing.four,
    paddingVertical: Spacing.three,
  },
  primaryText: { color: '#fff', fontSize: 16, fontWeight: '700' },
  cancel: { marginTop: Spacing.three },
  scrim: {
    position: 'absolute',
    top: 0,
    left: 0,
    right: 0,
    bottom: 0,
    alignItems: 'center',
    justifyContent: 'center',
    backgroundColor: 'rgba(0,0,0,0.28)',
  },
  frame: {
    width: 240,
    height: 240,
    borderWidth: 2,
    borderRadius: 12,
    borderColor: 'rgba(255,255,255,0.92)',
  },
  top: {
    position: 'absolute',
    top: 0,
    left: 0,
    right: 0,
    flexDirection: 'row',
    alignItems: 'center',
    paddingHorizontal: Spacing.three,
    paddingVertical: Spacing.two,
  },
  close: {
    width: 44,
    height: 44,
    alignItems: 'center',
    justifyContent: 'center',
  },
  closeText: { color: '#fff', fontSize: 22, fontWeight: '500' },
  title: { flex: 1, textAlign: 'center', color: '#fff', fontSize: 17, fontWeight: '600' },
  bottom: {
    position: 'absolute',
    left: 0,
    right: 0,
    bottom: 0,
    alignItems: 'center',
    paddingHorizontal: Spacing.four,
    paddingBottom: Spacing.four,
    gap: Spacing.two,
  },
  hint: { color: 'rgba(255,255,255,0.86)', fontSize: 14 },
  error: { color: '#FFB4AB', fontSize: 13, textAlign: 'center' },
});
