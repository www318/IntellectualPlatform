import { ActivityIndicator, Pressable, StyleSheet, Text, View } from 'react-native';

import { Radius, Spacing, Type } from '@/constants/theme';
import { useTheme } from '@/hooks/use-theme';

export type StateKind = 'loading' | 'error' | 'empty';

/** One visual for loading, failure and empty lists so every screen agrees. */
export function StateView({
  kind,
  message,
  onRetry,
}: {
  kind: StateKind;
  message?: string;
  onRetry?: () => void;
}) {
  const colors = useTheme();

  if (kind === 'loading') {
    return (
      <View style={styles.container}>
        <ActivityIndicator color={colors.tint} />
        <Text style={[Type.secondary, styles.text, { color: colors.textSecondary }]}>
          {message ?? '加载中…'}
        </Text>
      </View>
    );
  }

  return (
    <View style={styles.container}>
      <Text
        style={[
          Type.secondary,
          styles.text,
          { color: kind === 'error' ? colors.danger : colors.textSecondary },
        ]}
      >
        {message ?? (kind === 'error' ? '加载失败' : '暂无内容')}
      </Text>
      {kind === 'error' && onRetry ? (
        <Pressable
          onPress={onRetry}
          style={({ pressed }) => [
            styles.retry,
            { borderColor: colors.border, opacity: pressed ? 0.6 : 1 },
          ]}
        >
          <Text style={[Type.secondary, { color: colors.text }]}>重试</Text>
        </Pressable>
      ) : null}
    </View>
  );
}

const styles = StyleSheet.create({
  container: {
    alignItems: 'center',
    justifyContent: 'center',
    paddingHorizontal: Spacing.four,
    paddingVertical: Spacing.eight,
    gap: Spacing.two,
  },
  text: { textAlign: 'center' },
  retry: {
    marginTop: Spacing.one,
    borderWidth: 1,
    borderRadius: Radius.md,
    paddingHorizontal: Spacing.four,
    paddingVertical: Spacing.two,
  },
});
