import { router, useFocusEffect } from 'expo-router';
import { useCallback, useMemo, useState } from 'react';
import {
  Alert,
  FlatList,
  Platform,
  Pressable,
  RefreshControl,
  ScrollView,
  StyleSheet,
  Text,
  View,
} from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';

import { Badge } from '@/components/badge';
import { ScreenTitle } from '@/components/screen-title';
import { StateView } from '@/components/state-view';
import { Radius, Spacing, Type } from '@/constants/theme';
import { useTheme } from '@/hooks/use-theme';
import { api } from '@/lib/api';
import { formatTime, type Tone } from '@/lib/format';
import type { InboxItem, InboxResponse } from '@/types';

const KIND_META: Record<InboxItem['kind'], { label: string; tone: Tone }> = {
  approval: { label: '待审批', tone: 'warning' },
  question: { label: '待回答', tone: 'tint' },
  failure: { label: '失败', tone: 'danger' },
};

const KIND_ORDER = ['approval', 'question', 'failure'] as const;
type InboxKind = InboxItem['kind'];
type Filter = 'all' | InboxKind;
type SelectableKind = 'approval' | 'failure';
type Notice = { text: string; tone: 'success' | 'warning' | 'danger' };

type Row =
  | { type: 'header'; kind: InboxKind; count: number }
  | { type: 'item'; item: InboxItem };

export default function InboxScreen() {
  const colors = useTheme();
  const [data, setData] = useState<InboxResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [filter, setFilter] = useState<Filter>('all');
  const [selectionKind, setSelectionKind] = useState<SelectableKind | null>(null);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<Notice | null>(null);

  const load = useCallback(async () => {
    try {
      const result = await api.inbox(200);
      setData(result);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : '待办加载失败');
    } finally {
      setLoading(false);
    }
  }, []);

  useFocusEffect(
    useCallback(() => {
      setNotice(null);
      void load();
    }, [load]),
  );

  async function refresh() {
    setRefreshing(true);
    try {
      await load();
    } finally {
      setRefreshing(false);
    }
  }

  function clearSelection() {
    setSelectionKind(null);
    setSelected(new Set());
  }

  function chooseFilter(next: Filter) {
    if (next === filter) return;
    clearSelection();
    setNotice(null);
    setFilter(next);
  }

  function enterSelection(item: InboxItem) {
    if (busy) return;
    if (item.kind === 'question') {
      setNotice({ text: '问题需要逐条回答，不能批量处理', tone: 'warning' });
      return;
    }
    if (item.kind === 'approval' && !item.approval_id) return;
    if (item.kind === 'failure' && !item.run_id) return;
    setNotice(null);
    setSelectionKind(item.kind);
    setSelected(new Set([item.id]));
  }

  function onPress(item: InboxItem) {
    if (busy) return;
    if (selectionKind) {
      if (item.kind !== selectionKind) {
        setNotice({ text: '一次只能批量处理同一类待办', tone: 'warning' });
        return;
      }
      setSelected((current) => {
        const next = new Set(current);
        if (next.has(item.id)) next.delete(item.id);
        else next.add(item.id);
        return next;
      });
      return;
    }
    if (item.kind === 'approval' && item.approval_id) {
      router.push({
        pathname: '/approval/[id]',
        params: { id: item.approval_id, title: item.title, subtitle: item.subtitle },
      });
    } else if (item.run_id) {
      router.push({ pathname: '/run/[id]', params: { id: item.run_id } });
    }
  }

  function selectAll() {
    if (!selectionKind) return;
    const items = filter === 'all' ? data?.items ?? [] : (data?.items ?? []).filter((item) => item.kind === filter);
    setSelected(new Set(items.filter((item) => item.kind === selectionKind).map((item) => item.id)));
  }

  function batchReject() {
    const targets = (data?.items ?? []).filter(
      (item) => selected.has(item.id) && item.kind === 'approval' && item.approval_id,
    );
    if (targets.length === 0) return;
    confirmAction({
      title: '批量拒绝审批',
      message: `将拒绝 ${targets.length} 个待审批请求，相关工具不会执行。`,
      confirmLabel: '拒绝',
      destructive: true,
      onConfirm: () => {
        void (async () => {
          setBusy(true);
          setNotice(null);
          let rejected = 0;
          let firstError = '';
          for (const item of targets) {
            try {
              await api.decideToolApproval(item.approval_id as string, {
                decision: 'rejected',
                reason: '移动端批量拒绝',
              });
              rejected += 1;
            } catch (e) {
              if (!firstError) firstError = e instanceof Error ? e.message : '请求失败';
            }
          }
          setBusy(false);
          clearSelection();
          await load();
          const failed = targets.length - rejected;
          setNotice(
            failed === 0
              ? { text: `已拒绝 ${rejected} 项`, tone: 'success' }
              : { text: `已拒绝 ${rejected} 项，${failed} 项失败：${firstError}`, tone: 'warning' },
          );
        })();
      },
    });
  }

  function batchRetry() {
    const targets = (data?.items ?? []).filter(
      (item) => selected.has(item.id) && item.kind === 'failure' && item.run_id,
    );
    if (targets.length === 0) return;
    confirmAction({
      title: '批量重试',
      message: `将重新提交 ${targets.length} 个失败运行。有不确定副作用的运行会被自动拒绝。`,
      confirmLabel: '重试',
      onConfirm: () => {
        void (async () => {
          setBusy(true);
          setNotice(null);
          let submitted = 0;
          let firstError = '';
          for (const item of targets) {
            try {
              await api.retryAgentRun(item.run_id as string);
              submitted += 1;
            } catch (e) {
              if (!firstError) firstError = e instanceof Error ? e.message : '请求失败';
            }
          }
          setBusy(false);
          clearSelection();
          await load();
          const failed = targets.length - submitted;
          setNotice(
            failed === 0
              ? { text: `已重新提交 ${submitted} 个运行`, tone: 'success' }
              : { text: `已提交 ${submitted} 个，${failed} 个失败：${firstError}`, tone: 'warning' },
          );
        })();
      },
    });
  }

  const items = data?.items ?? [];
  const visibleItems = useMemo(
    () => (filter === 'all' ? items : items.filter((item) => item.kind === filter)),
    [items, filter],
  );
  const rows = useMemo<Row[]>(() => {
    if (filter !== 'all') return visibleItems.map((item) => ({ type: 'item', item }));
    const result: Row[] = [];
    for (const kind of KIND_ORDER) {
      const group = visibleItems.filter((item) => item.kind === kind);
      if (group.length === 0) continue;
      result.push({ type: 'header', kind, count: group.length });
      result.push(...group.map((item) => ({ type: 'item' as const, item })));
    }
    return result;
  }, [visibleItems, filter]);

  const counts = data?.counts ?? {};
  const selectedCount = selected.size;
  const meta = data ? `${counts.total ?? data.items.length} 项` : undefined;
  const noticeColor = notice
    ? notice.tone === 'danger'
      ? colors.danger
      : notice.tone === 'warning'
        ? colors.warning
        : colors.success
    : colors.textSecondary;

  return (
    <SafeAreaView edges={['top']} style={{ flex: 1, backgroundColor: colors.background }}>
      <ScreenTitle title="待办" meta={meta} />

      <ScrollView
        horizontal
        showsHorizontalScrollIndicator={false}
        contentContainerStyle={styles.filters}
        style={styles.filterBar}
      >
        <FilterChip label="全部" count={counts.total ?? 0} active={filter === 'all'} onPress={() => chooseFilter('all')} />
        {KIND_ORDER.map((kind) => (
          <FilterChip
            key={kind}
            label={KIND_META[kind].label}
            count={counts[kind] ?? 0}
            active={filter === kind}
            onPress={() => chooseFilter(kind)}
          />
        ))}
      </ScrollView>

      {selectionKind ? (
        <View style={styles.selectionBar}>
          <Text style={[Type.caption, { color: colors.text, fontWeight: '600' }]}>
            已选 {selectedCount} 项
          </Text>
          <View style={styles.selectionActions}>
            <Pressable onPress={selectAll} hitSlop={8} disabled={busy}>
              <Text style={[Type.caption, { color: colors.tint, fontWeight: '600' }]}>全选</Text>
            </Pressable>
            <Pressable onPress={clearSelection} hitSlop={8} disabled={busy}>
              <Text style={[Type.caption, { color: colors.textSecondary, fontWeight: '600' }]}>取消</Text>
            </Pressable>
          </View>
        </View>
      ) : null}

      {notice ? (
        <Text style={[Type.caption, styles.banner, { color: noticeColor }]}>{notice.text}</Text>
      ) : null}
      {error && data ? (
        <Text style={[Type.caption, styles.banner, { color: colors.danger }]}>{error}</Text>
      ) : null}

      {!selectionKind && (counts.approval ?? 0) + (counts.failure ?? 0) > 0 ? (
        <Text style={[Type.caption, styles.hint, { color: colors.textSecondary }]}>
          长按审批或失败项可批量处理
        </Text>
      ) : null}

      {loading && !data ? (
        <StateView kind="loading" />
      ) : error && !data ? (
        <StateView kind="error" message={error} onRetry={() => void load()} />
      ) : (
        <FlatList
          style={{ flex: 1 }}
          data={rows}
          keyExtractor={(row) => (row.type === 'header' ? `header:${row.kind}` : row.item.id)}
          contentContainerStyle={styles.list}
          refreshControl={
            <RefreshControl refreshing={refreshing} onRefresh={refresh} tintColor={colors.textSecondary} />
          }
          ListEmptyComponent={
            <StateView
              kind="empty"
              message={filter === 'all' ? '没有需要你处理的事' : '该分类下没有待办'}
            />
          }
          renderItem={({ item: row }) => {
            if (row.type === 'header') {
              return (
                <Text style={[Type.caption, styles.sectionHeader, { color: colors.textSecondary }]}>
                  {KIND_META[row.kind].label} · {row.count}
                </Text>
              );
            }
            const item = row.item;
            const itemMeta = KIND_META[item.kind];
            const isSelected = selected.has(item.id);
            const selectable = item.kind === 'approval' || item.kind === 'failure';
            return (
              <Pressable
                onPress={() => onPress(item)}
                onLongPress={() => enterSelection(item)}
                delayLongPress={350}
                disabled={busy}
                style={({ pressed }) => [
                  styles.card,
                  {
                    backgroundColor: isSelected ? colors.tintSoft : colors.backgroundElement,
                    borderColor: isSelected ? colors.tint : colors.border,
                    opacity: pressed ? 0.7 : 1,
                  },
                ]}
              >
                <View style={styles.cardHeader}>
                  <Badge label={itemMeta.label} tone={itemMeta.tone} />
                  <View style={styles.cardHeaderRight}>
                    <Text style={[Type.caption, { color: colors.textSecondary }]}>
                      {formatTime(item.created_at)}
                    </Text>
                    {selectionKind && selectable ? (
                      <View
                        style={[
                          styles.check,
                          {
                            borderColor: isSelected ? colors.tint : colors.border,
                            backgroundColor: isSelected ? colors.tint : 'transparent',
                          },
                        ]}
                      >
                        {isSelected ? <Text style={styles.checkMark}>✓</Text> : null}
                      </View>
                    ) : null}
                  </View>
                </View>
                <Text style={[Type.sectionTitle, { color: colors.text }]} numberOfLines={2}>
                  {item.title}
                </Text>
                <Text style={[Type.secondary, { color: colors.textSecondary }]} numberOfLines={2}>
                  {item.subtitle}
                </Text>
              </Pressable>
            );
          }}
        />
      )}

      {selectionKind ? (
        <View style={[styles.actionBar, { backgroundColor: colors.backgroundElement, borderTopColor: colors.border }]}>
          <Text style={[Type.caption, styles.actionHint, { color: colors.textSecondary }]}>
            {selectionKind === 'approval' ? '批准需逐条查看参数，批量仅支持拒绝' : '重试会重新执行所选运行'}
          </Text>
          <Pressable
            onPress={selectionKind === 'approval' ? batchReject : batchRetry}
            disabled={busy || selectedCount === 0}
            style={({ pressed }) => [
              styles.actionButton,
              {
                borderColor: colors.danger,
                backgroundColor: colors.dangerSoft,
                opacity: busy || selectedCount === 0 ? 0.5 : pressed ? 0.7 : 1,
              },
            ]}
          >
            <Text style={[Type.caption, { color: colors.danger, fontWeight: '600' }]}>
              {busy ? '处理中…' : selectionKind === 'approval' ? `批量拒绝 (${selectedCount})` : `批量重试 (${selectedCount})`}
            </Text>
          </Pressable>
        </View>
      ) : null}
    </SafeAreaView>
  );
}

function FilterChip({
  label,
  count,
  active,
  onPress,
}: {
  label: string;
  count: number;
  active: boolean;
  onPress: () => void;
}) {
  const colors = useTheme();
  return (
    <Pressable
      onPress={onPress}
      style={({ pressed }) => [
        styles.chip,
        {
          backgroundColor: active ? colors.tintSoft : colors.backgroundElement,
          borderColor: active ? colors.tint : colors.border,
          opacity: pressed ? 0.7 : 1,
        },
      ]}
    >
      <Text
        style={[
          Type.caption,
          { color: active ? colors.tint : colors.textSecondary, fontWeight: active ? '600' : '400' },
        ]}
      >
        {label} {count}
      </Text>
    </Pressable>
  );
}

function confirmAction({
  title,
  message,
  confirmLabel,
  destructive = false,
  onConfirm,
}: {
  title: string;
  message: string;
  confirmLabel: string;
  destructive?: boolean;
  onConfirm: () => void;
}) {
  if (Platform.OS === 'web') {
    const confirmFn = (globalThis as { confirm?: (text: string) => boolean }).confirm;
    if (confirmFn?.(`${title}\n\n${message}`)) onConfirm();
    return;
  }
  Alert.alert(title, message, [
    { text: '取消', style: 'cancel' },
    { text: confirmLabel, style: destructive ? 'destructive' : 'default', onPress: onConfirm },
  ]);
}

const styles = StyleSheet.create({
  filterBar: { flexGrow: 0, flexShrink: 0 },
  filters: {
    paddingHorizontal: Spacing.four,
    paddingBottom: Spacing.two,
    gap: Spacing.two,
  },
  chip: {
    borderWidth: StyleSheet.hairlineWidth,
    borderRadius: 999,
    paddingHorizontal: Spacing.three,
    paddingVertical: Spacing.one + 1,
  },
  selectionBar: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    paddingHorizontal: Spacing.four,
    paddingVertical: Spacing.two,
  },
  selectionActions: { flexDirection: 'row', gap: Spacing.four },
  banner: { paddingHorizontal: Spacing.four, marginBottom: Spacing.one },
  hint: { paddingHorizontal: Spacing.four, marginBottom: Spacing.one },
  list: { paddingHorizontal: Spacing.four, paddingBottom: Spacing.six, gap: Spacing.two },
  sectionHeader: {
    fontWeight: '600',
    marginTop: Spacing.two,
    marginBottom: Spacing.half,
  },
  card: {
    borderWidth: StyleSheet.hairlineWidth,
    borderRadius: Radius.lg,
    padding: Spacing.four,
    gap: Spacing.one,
  },
  cardHeader: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    marginBottom: Spacing.half,
  },
  cardHeaderRight: { flexDirection: 'row', alignItems: 'center', gap: Spacing.two },
  check: {
    width: 18,
    height: 18,
    borderRadius: 9,
    borderWidth: 1,
    alignItems: 'center',
    justifyContent: 'center',
  },
  checkMark: { color: '#FFFFFF', fontSize: 11, lineHeight: 14, fontWeight: '600' },
  actionBar: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: Spacing.three,
    paddingHorizontal: Spacing.four,
    paddingVertical: Spacing.three,
    borderTopWidth: StyleSheet.hairlineWidth,
  },
  actionHint: { flex: 1 },
  actionButton: {
    borderWidth: StyleSheet.hairlineWidth,
    borderRadius: Radius.md,
    paddingHorizontal: Spacing.three,
    paddingVertical: Spacing.two,
  },
});
