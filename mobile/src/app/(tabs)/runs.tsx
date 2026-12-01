import { router, useFocusEffect } from 'expo-router';
import { useCallback, useState } from 'react';
import {
  FlatList,
  Pressable,
  RefreshControl,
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
import { formatTime, runStatusLabel, runStatusTone } from '@/lib/format';
import type { AgentRunSummary } from '@/types';

export default function RunsScreen() {
  const colors = useTheme();
  const [runs, setRuns] = useState<AgentRunSummary[] | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);

  const load = useCallback(async () => {
    try {
      setRuns(await api.agentRuns());
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : '运行列表加载失败');
    } finally {
      setLoading(false);
    }
  }, []);

  useFocusEffect(
    useCallback(() => {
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

  return (
    <SafeAreaView edges={['top']} style={{ flex: 1, backgroundColor: colors.background }}>
      <ScreenTitle title="运行" meta={runs ? `${runs.length} 项` : undefined} />

      {loading && !runs ? (
        <StateView kind="loading" />
      ) : error && !runs ? (
        <StateView kind="error" message={error} onRetry={() => void load()} />
      ) : (
        <FlatList
          data={runs ?? []}
          keyExtractor={(item) => item.id}
          contentContainerStyle={styles.list}
          refreshControl={
            <RefreshControl refreshing={refreshing} onRefresh={refresh} tintColor={colors.textSecondary} />
          }
          ListHeaderComponent={
            error ? (
              <Text style={[Type.caption, styles.banner, { color: colors.danger }]}>{error}</Text>
            ) : undefined
          }
          ListEmptyComponent={<StateView kind="empty" message="还没有任务" />}
          renderItem={({ item }) => (
            <Pressable
              onPress={() => router.push({ pathname: '/run/[id]', params: { id: item.id } })}
              style={({ pressed }) => [
                styles.card,
                {
                  backgroundColor: colors.backgroundElement,
                  borderColor: colors.border,
                  opacity: pressed ? 0.7 : 1,
                },
              ]}
            >
              <View style={styles.cardHeader}>
                <Text style={[Type.secondary, { color: colors.textSecondary }]} numberOfLines={1}>
                  {item.knowledge_base_name ?? '知识库'} · {formatTime(item.created_at)}
                </Text>
                <Badge label={runStatusLabel(item.status)} tone={runStatusTone(item.status)} />
              </View>
              <Text style={[Type.sectionTitle, { color: colors.text }]} numberOfLines={2}>
                {item.question}
              </Text>
            </Pressable>
          )}
        />
      )}
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  list: { paddingHorizontal: Spacing.four, paddingBottom: Spacing.six, gap: Spacing.two },
  banner: { marginBottom: Spacing.one },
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
    gap: Spacing.two,
  },
});
