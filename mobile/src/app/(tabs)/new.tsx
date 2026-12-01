import { router } from 'expo-router';
import { useCallback, useEffect, useState } from 'react';
import {
  ActivityIndicator,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';

import { StateView } from '@/components/state-view';
import { Radius, Spacing, Type } from '@/constants/theme';
import { useTheme } from '@/hooks/use-theme';
import { api } from '@/lib/api';
import type { KnowledgeBase } from '@/types';

export default function NewTaskScreen() {
  const colors = useTheme();
  const [kbs, setKbs] = useState<KnowledgeBase[]>([]);
  const [kbId, setKbId] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [question, setQuestion] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setLoadError(null);
    try {
      const list = await api.knowledgeBases();
      setKbs(list);
      setKbId((current) => current ?? list[0]?.id ?? null);
    } catch (e) {
      setLoadError(e instanceof Error ? e.message : '知识库加载失败');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  async function submit() {
    if (!kbId || !question.trim() || busy) return;
    setBusy(true);
    setError(null);
    try {
      const result = await api.askAgent(kbId, { question: question.trim() });
      router.replace({ pathname: '/run/[id]', params: { id: result.run_id } });
    } catch (e) {
      setError(e instanceof Error ? e.message : '派发失败');
    } finally {
      setBusy(false);
    }
  }

  return (
    <SafeAreaView edges={['top']} style={{ flex: 1, backgroundColor: colors.background }}>
      <ScrollView contentContainerStyle={styles.container} keyboardShouldPersistTaps="handled">
        <Text style={[Type.screenTitle, { color: colors.text }]}>派新任务</Text>
        <Text style={[Type.secondary, { color: colors.textSecondary, marginTop: Spacing.one }]}>
          发一句话，电脑上开一个新会话去做
        </Text>

        <Text style={[Type.sectionTitle, styles.label, { color: colors.text }]}>选择知识库</Text>
        {loading ? (
          <View style={styles.inlineLoading}>
            <ActivityIndicator color={colors.tint} />
            <Text style={[Type.secondary, { color: colors.textSecondary }]}>正在加载知识库…</Text>
          </View>
        ) : loadError ? (
          <StateView kind="error" message={loadError} onRetry={() => void load()} />
        ) : kbs.length === 0 ? (
          <Text style={[Type.secondary, { color: colors.textSecondary }]}>暂无知识库</Text>
        ) : (
          <ScrollView horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={styles.chips}>
            {kbs.map((kb) => {
              const active = kb.id === kbId;
              return (
                <Pressable
                  key={kb.id}
                  onPress={() => setKbId(kb.id)}
                  style={[
                    styles.chip,
                    {
                      backgroundColor: active ? colors.tint : colors.backgroundElement,
                      borderColor: active ? colors.tint : colors.border,
                    },
                  ]}
                >
                  <Text style={{ color: active ? '#FFFFFF' : colors.text, fontSize: 14 }}>
                    {kb.name}
                  </Text>
                </Pressable>
              );
            })}
          </ScrollView>
        )}

        <TextInput
          style={[
            Type.body,
            styles.input,
            { color: colors.text, borderColor: colors.border, backgroundColor: colors.backgroundElement },
          ]}
          placeholder="描述你想让 Agent 做什么…"
          placeholderTextColor={colors.textSecondary}
          multiline
          value={question}
          onChangeText={setQuestion}
          textAlignVertical="top"
        />

        {error ? <Text style={[Type.secondary, { color: colors.danger }]}>{error}</Text> : null}

        <Pressable
          onPress={submit}
          disabled={busy || !kbId || !question.trim()}
          style={({ pressed }) => [
            styles.button,
            {
              backgroundColor: colors.tint,
              opacity: pressed || busy || !kbId || !question.trim() ? 0.5 : 1,
            },
          ]}
        >
          {busy ? (
            <ActivityIndicator color="#FFFFFF" />
          ) : (
            <Text style={[Type.sectionTitle, { color: '#FFFFFF' }]}>派发任务</Text>
          )}
        </Pressable>
      </ScrollView>
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  container: { padding: Spacing.four, gap: Spacing.two, paddingTop: Spacing.five },
  label: { marginTop: Spacing.three },
  inlineLoading: { flexDirection: 'row', alignItems: 'center', gap: Spacing.two, paddingVertical: Spacing.two },
  chips: { gap: Spacing.two, paddingVertical: Spacing.one },
  chip: {
    borderWidth: 1,
    borderRadius: Radius.md,
    paddingHorizontal: Spacing.three,
    paddingVertical: Spacing.two,
  },
  input: {
    borderWidth: 1,
    borderRadius: Radius.md,
    padding: Spacing.three,
    minHeight: 120,
    marginTop: Spacing.two,
  },
  button: {
    borderRadius: Radius.md,
    paddingVertical: Spacing.three,
    alignItems: 'center',
    marginTop: Spacing.two,
  },
});
