import { StyleSheet, Text, View } from 'react-native';

import { Radius, toneColors, type Tone } from '@/constants/theme';
import { useTheme } from '@/hooks/use-theme';

/** Quiet status chip: soft background, same-hue text and dot. */
export function Badge({ label, tone }: { label: string; tone: Tone }) {
  const colors = useTheme();
  const { fg, bg } = toneColors(colors, tone);
  return (
    <View style={[styles.badge, { backgroundColor: bg }]}>
      <View style={[styles.dot, { backgroundColor: fg }]} />
      <Text style={[styles.text, { color: fg }]} numberOfLines={1}>
        {label}
      </Text>
    </View>
  );
}

const styles = StyleSheet.create({
  badge: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 6,
    borderRadius: Radius.sm,
    paddingHorizontal: 8,
    paddingVertical: 3,
  },
  dot: { width: 6, height: 6, borderRadius: 3 },
  text: { fontSize: 11, fontWeight: '600' },
});
