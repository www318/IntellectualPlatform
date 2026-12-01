import { router, useLocalSearchParams } from 'expo-router';
import { useCallback, useEffect, useState } from 'react';
import { ActivityIndicator, Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';

import { Badge } from '@/components/badge';
import { ScreenHeader } from '@/components/screen-header';
import { StateView } from '@/components/state-view';
import { Radius, Spacing, Type } from '@/constants/theme';
import { useTheme } from '@/hooks/use-theme';
import { ApiError, api } from '@/lib/api';
import { approvalStatusLabel, approvalStatusTone, formatTime, type Tone } from '@/lib/format';
import type { ToolApproval } from '@/types';

const RISK_LABEL: Record<string, string> = {
  CRITICAL: '极高',
  HIGH: '高',
  MEDIUM: '中',
  LOW: '低',
};

function riskTone(risk: string): Tone {
  const level = risk.toLowerCase();
  if (level === 'high' || level === 'critical') return 'danger';
  if (level === 'medium' || level === 'low') return 'warning';
  return 'textSecondary';
}

export default function ApprovalScreen() {
  const colors = useTheme();
  const { id, title, subtitle } = useLocalSearchParams<{ id: string; title?: string; subtitle?: string }>();
  const [approval, setApproval] = useState<ToolApproval | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [decideError, setDecideError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setApproval(await api.toolApproval(id));
    } catch (e) {
      if (e instanceof ApiError && e.status === 404) {
        setError('审批已处理或不存在');
      } else {
        setError(e instanceof Error ? e.message : '审批加载失败');
      }
    } finally {
      setLoading(false);
    }
  }, [id]);

  useEffect(() => {
    void load();
  }, [load]);

  async function decide(decision: 'approved' | 'rejected') {
    if (!id || busy) return;
    setBusy(true);
    setDecideError(null);
    try {
      await api.decideToolApproval(id, { decision });
      router.back();
    } catch (e) {
      setDecideError(e instanceof Error ? e.message : '操作失败');
    } finally {
      setBusy(false);
    }
  }

  const toolName = approval?.tool_name ?? title ?? '工具调用';
  const risk = approval?.risk_level ?? null;
  const pending = approval?.status === 'pending';

  return (
    <View style={{ flex: 1, backgroundColor: colors.background }}>
      <ScreenHeader title="审批" />

      {loading && !approval ? (
        <StateView kind="loading" />
      ) : error && !approval ? (
        <StateView kind="error" message={error} onRetry={() => void load()} />
      ) : (
        <ScrollView contentContainerStyle={styles.container}>
          <View style={[styles.hero, { backgroundColor: colors.backgroundElement, borderColor: colors.border }]}>
            <View style={styles.heroHeader}>
              <Text style={[Type.sectionTitle, { color: colors.text }]} numberOfLines={2}>
                {toolName}
              </Text>
              {approval ? (
                <Badge
                  label={approvalStatusLabel(approval.status)}
                  tone={approvalStatusTone(approval.status)}
                />
              ) : null}
            </View>
            <Text style={[Type.secondary, { color: colors.textSecondary }]}>
              {approval?.requested_email ?? subtitle ?? ''}
            </Text>
            <View style={styles.badges}>
              {risk ? <Badge label={`风险 ${RISK_LABEL[risk.toUpperCase()] ?? risk}`} tone={riskTone(risk)} /> : null}
            </View>
          </View>

          {approval ? (
            <View style={[styles.metaCard, { backgroundColor: colors.backgroundElement, borderColor: colors.border }]}>
              <View style={styles.metaRow}>
                <Text style={[Type.secondary, { color: colors.textSecondary }]}>到期时间</Text>
                <Text style={[Type.secondary, { color: colors.text }]}>{formatTime(approval.expires_at)}</Text>
              </View>
              <View style={styles.metaRow}>
                <Text style={[Type.secondary, { color: colors.textSecondary }]}>创建时间</Text>
                <Text style={[Type.secondary, { color: colors.text }]}>{formatTime(approval.created_at)}</Text>
              </View>
              {approval.run_id ? (
                <Pressable
                  onPress={() => router.push({ pathname: '/run/[id]', params: { id: approval.run_id! } })}
                  style={({ pressed }) => [styles.link, { opacity: pressed ? 0.6 : 1 }]}
                >
                  <Text style={[Type.secondary, { color: colors.tint }]}>查看关联运行</Text>
                </Pressable>
              ) : null}
            </View>
          ) : null}

          <Text style={[Type.caption, { color: colors.textSecondary, fontWeight: '600' }]}>参数</Text>
          <View style={[styles.codeBlock, { backgroundColor: colors.backgroundElement, borderColor: colors.border }]}>
            <Text style={[Type.caption, styles.code, { color: colors.text }]}>
              {JSON.stringify(approval?.arguments ?? {}, null, 2)}
            </Text>
          </View>

          {decideError ? (
            <Text style={[Type.secondary, { color: colors.danger }]}>{decideError}</Text>
          ) : null}
          {error ? <Text style={[Type.caption, { color: colors.danger }]}>{error}</Text> : null}
        </ScrollView>
      )}

      {pending ? (
        <View style={[styles.footer, { borderTopColor: colors.border, backgroundColor: colors.background }]}>
          <Pressable
            onPress={() => decide('rejected')}
            disabled={busy}
            style={({ pressed }) => [
              styles.footerButton,
              { borderColor: colors.border, opacity: pressed || busy ? 0.6 : 1 },
            ]}
          >
            {busy ? (
              <ActivityIndicator color={colors.danger} />
            ) : (
              <Text style={[Type.sectionTitle, { color: colors.danger }]}>拒绝</Text>
            )}
          </Pressable>
          <Pressable
            onPress={() => decide('approved')}
            disabled={busy}
            style={({ pressed }) => [
              styles.footerButton,
              {
                backgroundColor: colors.tint,
                borderColor: colors.tint,
                opacity: pressed || busy ? 0.6 : 1,
              },
            ]}
          >
            {busy ? (
              <ActivityIndicator color="#FFFFFF" />
            ) : (
              <Text style={[Type.sectionTitle, { color: '#FFFFFF' }]}>允许</Text>
            )}
          </Pressable>
        </View>
      ) : null}
    </View>
  );
}

const styles = StyleSheet.create({
  container: { padding: Spacing.four, paddingBottom: Spacing.six, gap: Spacing.three },
  hero: {
    borderWidth: StyleSheet.hairlineWidth,
    borderRadius: Radius.lg,
    padding: Spacing.four,
    gap: Spacing.one,
  },
  heroHeader: { flexDirection: 'row', alignItems: 'flex-start', justifyContent: 'space-between', gap: Spacing.two },
  badges: { flexDirection: 'row', gap: Spacing.two, marginTop: Spacing.one },
  metaCard: {
    borderWidth: StyleSheet.hairlineWidth,
    borderRadius: Radius.lg,
    padding: Spacing.four,
    gap: Spacing.two,
  },
  metaRow: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between' },
  link: { alignSelf: 'flex-start', paddingTop: Spacing.one },
  codeBlock: {
    borderWidth: StyleSheet.hairlineWidth,
    borderRadius: Radius.md,
    padding: Spacing.three,
  },
  code: { fontFamily: 'monospace', lineHeight: 18 },
  footer: {
    flexDirection: 'row',
    gap: Spacing.three,
    padding: Spacing.four,
    borderTopWidth: StyleSheet.hairlineWidth,
  },
  footerButton: {
    flex: 1,
    borderWidth: 1,
    borderRadius: Radius.md,
    paddingVertical: Spacing.three,
    alignItems: 'center',
  },
});
