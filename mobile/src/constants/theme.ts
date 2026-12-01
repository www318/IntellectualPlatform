import '@/global.css';

import { Platform } from 'react-native';

/**
 * Mobile mirrors `packages/design-tokens/tokens.css` so the phone, desktop and
 * web share one visual language. Keep this file in sync with the token source.
 */
export const Colors = {
  light: {
    text: '#101828',
    background: '#F5F6F8',
    backgroundElement: '#FFFFFF',
    backgroundSelected: '#EEF4FF',
    textSecondary: '#667085',
    tint: '#2563EB',
    tintSoft: '#EEF4FF',
    success: '#067647',
    successSoft: '#ECFDF3',
    danger: '#B42318',
    dangerSoft: '#FEF3F2',
    warning: '#B54708',
    warningSoft: '#FFFAEB',
    border: '#E4E7EC',
  },
  dark: {
    text: '#F9FAFB',
    background: '#0C111D',
    backgroundElement: '#161B26',
    backgroundSelected: '#1D2939',
    textSecondary: '#98A2B3',
    tint: '#60A5FA',
    tintSoft: '#102A4C',
    success: '#3FB950',
    successSoft: '#0E2A1A',
    danger: '#F97066',
    dangerSoft: '#3A1210',
    warning: '#FDB022',
    warningSoft: '#3A2605',
    border: '#333741',
  },
} as const;

export type ThemeColor = keyof typeof Colors.light & keyof typeof Colors.dark;
export type ThemeColors = { [K in keyof typeof Colors.light]: string };

export type Tone = 'success' | 'danger' | 'warning' | 'tint' | 'textSecondary';

/** Foreground and soft background for a status tone. */
export function toneColors(colors: ThemeColors, tone: Tone): { fg: string; bg: string } {
  switch (tone) {
    case 'success':
      return { fg: colors.success, bg: colors.successSoft };
    case 'danger':
      return { fg: colors.danger, bg: colors.dangerSoft };
    case 'warning':
      return { fg: colors.warning, bg: colors.warningSoft };
    case 'tint':
      return { fg: colors.tint, bg: colors.tintSoft };
    default:
      return { fg: colors.textSecondary, bg: colors.backgroundElement };
  }
}

export const Fonts = Platform.select({
  ios: {
    sans: 'system-ui',
    serif: 'ui-serif',
    rounded: 'ui-rounded',
    mono: 'ui-monospace',
  },
  default: {
    sans: 'normal',
    serif: 'serif',
    rounded: 'normal',
    mono: 'monospace',
  },
  web: {
    sans: 'var(--font-display)',
    serif: 'var(--font-serif)',
    rounded: 'var(--font-rounded)',
    mono: 'var(--font-mono)',
  },
});

export const Spacing = {
  half: 2,
  one: 4,
  two: 8,
  three: 12,
  four: 16,
  five: 20,
  six: 24,
  eight: 32,
  ten: 40,
  twelve: 48,
  sixteen: 64,
} as const;

export const Radius = {
  xs: 4,
  sm: 6,
  md: 8,
  lg: 10,
} as const;

export const Type = {
  screenTitle: { fontSize: 22, fontWeight: '600' as const, letterSpacing: -0.2 },
  sectionTitle: { fontSize: 15, fontWeight: '600' as const },
  body: { fontSize: 15, lineHeight: 22 },
  secondary: { fontSize: 13, lineHeight: 19 },
  caption: { fontSize: 12, lineHeight: 16 },
} as const;

export const BottomTabInset = Platform.select({ ios: 50, android: 80 }) ?? 0;
export const MaxContentWidth = 800;
