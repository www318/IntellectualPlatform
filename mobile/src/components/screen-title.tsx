import { StyleSheet, Text, View } from 'react-native';

import { Spacing, Type } from '@/constants/theme';
import { useTheme } from '@/hooks/use-theme';

export function ScreenTitle({ title, meta }: { title: string; meta?: string }) {
  const colors = useTheme();
  return (
    <View style={styles.row}>
      <Text style={[Type.screenTitle, { color: colors.text }]}>{title}</Text>
      {meta ? (
        <Text style={[Type.caption, { color: colors.textSecondary }]}>{meta}</Text>
      ) : null}
    </View>
  );
}

const styles = StyleSheet.create({
  row: {
    flexDirection: 'row',
    alignItems: 'baseline',
    justifyContent: 'space-between',
    paddingHorizontal: Spacing.four,
    paddingTop: Spacing.five,
    paddingBottom: Spacing.three,
  },
});
