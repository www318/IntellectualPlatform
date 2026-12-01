import { useCallback, useMemo } from 'react';
import { Linking, StyleSheet } from 'react-native';
import Markdown from 'react-native-markdown-display';

import { Fonts, Radius, Spacing, Type } from '@/constants/theme';
import type { ThemeColors } from '@/constants/theme';
import { useTheme } from '@/hooks/use-theme';

/**
 * Read-only Markdown for Agent answers.
 *
 * The phone shares the web's typographic hierarchy: headings stay compact,
 * code and quotes get their own surface, and links open in the system browser
 * instead of navigating the app away.
 */
export function MarkdownText({ children }: { children: string }) {
  const colors = useTheme();
  const styles = useMemo(() => markdownStyles(colors), [colors]);
  const openLink = useCallback((url: string) => {
    void Linking.openURL(url).catch(() => undefined);
    return false;
  }, []);

  if (!children.trim()) return null;
  return (
    <Markdown style={styles} onLinkPress={openLink}>
      {children}
    </Markdown>
  );
}

function markdownStyles(colors: ThemeColors) {
  const heading = {
    color: colors.text,
    fontWeight: '600' as const,
    marginTop: Spacing.three,
    marginBottom: Spacing.one,
  };
  return StyleSheet.create({
    body: { backgroundColor: 'transparent' },
    text: { ...Type.body, color: colors.text },
    paragraph: { marginTop: 0, marginBottom: Spacing.two },
    heading1: { ...heading, fontSize: 20, lineHeight: 28 },
    heading2: { ...heading, fontSize: 17, lineHeight: 24 },
    heading3: { ...heading, fontSize: 15, lineHeight: 22 },
    heading4: { ...heading, fontSize: 14 },
    heading5: { ...heading, fontSize: 13 },
    heading6: { ...heading, fontSize: 12, color: colors.textSecondary },
    strong: { fontWeight: '600' },
    em: { fontStyle: 'italic' },
    link: { color: colors.tint },
    blockquote: {
      backgroundColor: colors.backgroundSelected,
      borderLeftWidth: 3,
      borderLeftColor: colors.tint,
      marginLeft: 0,
      marginVertical: Spacing.two,
      paddingHorizontal: Spacing.three,
      paddingVertical: Spacing.two,
      borderRadius: Radius.sm,
    },
    code_inline: {
      fontFamily: Fonts.mono,
      fontSize: 13,
      color: colors.text,
      backgroundColor: colors.backgroundSelected,
      borderWidth: StyleSheet.hairlineWidth,
      borderColor: colors.border,
      borderRadius: Radius.xs,
      paddingHorizontal: 4,
      paddingVertical: 1,
    },
    fence: {
      fontFamily: Fonts.mono,
      fontSize: 13,
      lineHeight: 19,
      color: colors.text,
      backgroundColor: colors.backgroundSelected,
      borderWidth: StyleSheet.hairlineWidth,
      borderColor: colors.border,
      borderRadius: Radius.md,
      padding: Spacing.three,
      marginVertical: Spacing.two,
    },
    code_block: {
      fontFamily: Fonts.mono,
      fontSize: 13,
      lineHeight: 19,
      color: colors.text,
      backgroundColor: colors.backgroundSelected,
      borderWidth: StyleSheet.hairlineWidth,
      borderColor: colors.border,
      borderRadius: Radius.md,
      padding: Spacing.three,
      marginVertical: Spacing.two,
    },
    bullet_list: { marginVertical: Spacing.one },
    ordered_list: { marginVertical: Spacing.one },
    list_item: { marginVertical: 2 },
    hr: {
      backgroundColor: colors.border,
      height: StyleSheet.hairlineWidth,
      marginVertical: Spacing.three,
    },
    table: { borderColor: colors.border, borderWidth: StyleSheet.hairlineWidth },
    th: { padding: Spacing.two, backgroundColor: colors.backgroundSelected },
    td: {
      padding: Spacing.two,
      borderColor: colors.border,
      borderWidth: StyleSheet.hairlineWidth,
    },
  });
}
