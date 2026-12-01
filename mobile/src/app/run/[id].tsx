import { router, useLocalSearchParams } from 'expo-router';
import { useCallback, useEffect, useRef, useState } from 'react';
import { Alert, Platform, Pressable, ScrollView, StyleSheet, Text, TextInput, View } from 'react-native';

import { Badge } from '@/components/badge';
import { MarkdownText } from '@/components/markdown';
import { ScreenHeader } from '@/components/screen-header';
import { StateView } from '@/components/state-view';
import { Radius, Spacing, Type } from '@/constants/theme';
import { useTheme } from '@/hooks/use-theme';
import { api, ApiError } from '@/lib/api';
import {
  eventTypeLabel,
  formatCost,
  formatDuration,
  formatTime,
  formatTokens,
  runStatusLabel,
  runStatusTone,
} from '@/lib/format';
import type { ExecutionRun, RunEventEnvelope } from '@/types';

function eventSummary(event: RunEventEnvelope): string {
  const p = event.payload ?? {};
  if (typeof p.error === 'string' && p.error) return p.error.slice(0, 160);
  if (typeof p.tool === 'string' && p.tool) return p.tool;
  if (typeof p.step_id === 'string' && p.step_id) return p.step_id;
  if (typeof p.summary === 'string' && p.summary) return p.summary;
  if (typeof p.answer === 'string' && p.answer) return p.answer.slice(0, 160);
  return '';
}

export default function RunDetailScreen() {
  const colors = useTheme();
  const { id } = useLocalSearchParams<{ id: string }>();
  const [run, setRun] = useState<ExecutionRun | null>(null);
  const [runLoading, setRunLoading] = useState(true);
  const [runError, setRunError] = useState<string | null>(null);
  const [events, setEvents] = useState<RunEventEnvelope[]>([]);
  const [status, setStatus] = useState<string | null>(null);
  const [terminal, setTerminal] = useState(false);
  const [eventsError, setEventsError] = useState<string | null>(null);
  const [pollKey, setPollKey] = useState(0);
  const [draft, setDraft] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [answerError, setAnswerError] = useState<string | null>(null);
  const [answered, setAnswered] = useState(false);
  const [actionBusy, setActionBusy] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);

  const scrollRef = useRef<React.ComponentRef<typeof ScrollView>>(null);
  const stickToBottom = useRef(true);

  const loadRun = useCallback(async () => {
    setRunError(null);
    try {
      setRun(await api.executionRun(id));
    } catch (e) {
      setRunError(e instanceof Error ? e.message : '运行详情加载失败');
    } finally {
      setRunLoading(false);
    }
  }, [id]);

  useEffect(() => {
    void loadRun();
  }, [loadRun]);

  useEffect(() => {
    setDraft('');
    setAnswerError(null);
    setAnswered(false);
  }, [id]);

  useEffect(() => {
    let cancelled = false;
    let after = 0;
    let timer: ReturnType<typeof setTimeout>;

    setEvents([]);
    setStatus(null);
    setTerminal(false);
    setEventsError(null);

    async function poll() {
      let result;
      try {
        result = await api.runEvents(id, after);
      } catch (e) {
        if (cancelled) return;
        setEventsError(e instanceof Error ? e.message : '事件加载失败');
        timer = setTimeout(poll, 3000);
        return;
      }
      if (cancelled) return;

      setEvents((prev) => {
        const seen = new Set(prev.map((event) => event.event_id));
        const fresh = result.events.filter((event) => !seen.has(event.event_id));
        return fresh.length ? [...prev, ...fresh] : prev;
      });
      after = result.next_after ?? after;
      setStatus(result.status);
      setTerminal(result.terminal);
      setEventsError(null);

      if (!result.terminal) {
        timer = setTimeout(poll, 2000);
      } else {
        // The event stream stops at the final state; reload the row for answer/cost.
        void loadRun();
      }
    }

    void poll();
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [id, pollKey, loadRun]);

  function retryAll() {
    setRunLoading(true);
    void loadRun();
    setPollKey((value) => value + 1);
  }

  async function cancelRun() {
    if (actionBusy) return;
    setActionBusy(true);
    setActionError(null);
    try {
      await api.cancelAgentRun(id);
      setPollKey((value) => value + 1);
      void loadRun();
    } catch (e) {
      setActionError(e instanceof Error ? e.message : '取消失败');
    } finally {
      setActionBusy(false);
    }
  }

  function confirmCancel() {
    const message = '运行将停止，正在执行的工具不会被中断，但不会再开始新步骤。';
    if (Platform.OS === 'web') {
      const confirmFn = (globalThis as { confirm?: (text: string) => boolean }).confirm;
      if (confirmFn?.(message)) void cancelRun();
      return;
    }
    Alert.alert('取消运行', message, [
      { text: '继续运行', style: 'cancel' },
      { text: '取消运行', style: 'destructive', onPress: () => void cancelRun() },
    ]);
  }

  async function retryRun() {
    if (actionBusy) return;
    setActionBusy(true);
    setActionError(null);
    try {
      await api.retryAgentRun(id);
      setPollKey((value) => value + 1);
      void loadRun();
    } catch (e) {
      setActionError(e instanceof Error ? e.message : '重试失败');
    } finally {
      setActionBusy(false);
    }
  }

  async function submitAnswer() {
    const question = run?.pending_question;
    const value = draft.trim();
    if (!question || !value || submitting) return;
    setSubmitting(true);
    setAnswerError(null);
    try {
      await api.answerAgentQuestion(question.id, value);
      setAnswered(true);
      setDraft('');
      setPollKey((current) => current + 1);
      void loadRun();
    } catch (e) {
      if (e instanceof ApiError && e.status === 409) {
        // 已回答或运行状态已变化：刷新即可，不把重复提交当成错误。
        setAnswered(true);
        setPollKey((current) => current + 1);
        void loadRun();
      } else {
        setAnswerError(e instanceof Error ? e.message : '回答提交失败');
      }
    } finally {
      setSubmitting(false);
    }
  }

  const effectiveStatus = status ?? run?.status;
  const tone = runStatusTone(effectiveStatus);
  const totalTokens = (run?.total_prompt_tokens ?? 0) + (run?.total_completion_tokens ?? 0);
  const duration = formatDuration(run?.started_at, run?.completed_at);
  const canCancel = ['queued', 'running', 'waiting_approval', 'waiting_input', 'dispatch_failed']
    .includes(effectiveStatus ?? '');
  const canRetry = ['failed', 'cancelled'].includes(effectiveStatus ?? '');

  return (
    <View style={{ flex: 1, backgroundColor: colors.background }}>
      <ScreenHeader title="运行进度" />

      {runLoading && !run ? (
        <StateView kind="loading" />
      ) : runError && !run ? (
        <StateView kind="error" message={runError} onRetry={retryAll} />
      ) : (
        <ScrollView
          ref={scrollRef}
          contentContainerStyle={styles.container}
          scrollEventThrottle={16}
          onScroll={(event) => {
            const { layoutMeasurement, contentOffset, contentSize } = event.nativeEvent;
            stickToBottom.current =
              contentSize.height - (contentOffset.y + layoutMeasurement.height) < 80;
          }}
          onContentSizeChange={() => {
            if (stickToBottom.current) {
              scrollRef.current?.scrollToEnd({ animated: true });
            }
          }}
        >
          {run?.question ? (
            <Text style={[Type.sectionTitle, { color: colors.text }]}>{run.question}</Text>
          ) : null}

          <View style={[styles.statusCard, { backgroundColor: colors.backgroundElement, borderColor: colors.border }]}>
            <View style={styles.statusHeader}>
              <Badge label={runStatusLabel(effectiveStatus)} tone={tone} />
              {!terminal ? (
                <Text style={[Type.caption, { color: colors.textSecondary }]}>实时刷新中</Text>
              ) : null}
            </View>
            <View style={styles.metaRow}>
              <Meta label="耗时" value={duration || '—'} />
              <Meta label="Tokens" value={formatTokens(totalTokens)} />
              <Meta label="成本" value={formatCost(run?.total_cost_usd)} />
            </View>
            {effectiveStatus === 'waiting_approval' ? (
              <Pressable
                onPress={() => router.navigate('/')}
                style={({ pressed }) => [
                  styles.inlineAction,
                  { borderColor: colors.border, opacity: pressed ? 0.6 : 1 },
                ]}
              >
                <Text style={[Type.caption, { color: colors.text }]}>去待办处理审批</Text>
              </Pressable>
            ) : null}
          </View>

          {canCancel || canRetry ? (
            <View style={styles.actions}>
              {canCancel ? (
                <Pressable
                  onPress={confirmCancel}
                  disabled={actionBusy}
                  style={({ pressed }) => [
                    styles.actionButton,
                    { borderColor: colors.danger, opacity: actionBusy ? 0.4 : pressed ? 0.6 : 1 },
                  ]}
                >
                  <Text style={[Type.secondary, { color: colors.danger }]}>
                    {actionBusy ? '处理中…' : '取消运行'}
                  </Text>
                </Pressable>
              ) : null}
              {canRetry ? (
                <Pressable
                  onPress={() => void retryRun()}
                  disabled={actionBusy}
                  style={({ pressed }) => [
                    styles.actionButton,
                    {
                      borderColor: colors.tint,
                      backgroundColor: colors.tint,
                      opacity: actionBusy ? 0.4 : pressed ? 0.7 : 1,
                    },
                  ]}
                >
                  <Text style={[Type.secondary, { color: '#FFFFFF' }]}>
                    {actionBusy ? '处理中…' : '重试'}
                  </Text>
                </Pressable>
              ) : null}
            </View>
          ) : null}
          {actionError ? (
            <Text style={[Type.caption, { color: colors.danger }]}>{actionError}</Text>
          ) : null}

          {run?.pending_question && !answered && effectiveStatus === 'waiting_input' ? (
            <View style={[styles.block, { backgroundColor: colors.backgroundElement, borderColor: colors.border }]}>
              <Text style={[Type.caption, { color: colors.textSecondary, fontWeight: '600' }]}>
                Agent 需要你的回答
              </Text>
              <Text style={[Type.body, { color: colors.text, marginTop: Spacing.one }]}>
                {run.pending_question.question}
              </Text>
              {run.pending_question.options.length > 0 ? (
                <View style={styles.options}>
                  {run.pending_question.options.map((option) => (
                    <Pressable
                      key={option}
                      onPress={() => setDraft(option)}
                      style={({ pressed }) => [
                        styles.option,
                        {
                          borderColor: draft === option ? colors.tint : colors.border,
                          opacity: pressed ? 0.6 : 1,
                        },
                      ]}
                    >
                      <Text style={[Type.caption, { color: colors.text }]}>{option}</Text>
                    </Pressable>
                  ))}
                </View>
              ) : null}
              <TextInput
                value={draft}
                onChangeText={setDraft}
                placeholder="输入你的回答…"
                placeholderTextColor={colors.textSecondary}
                multiline
                maxLength={4000}
                editable={!submitting}
                style={[styles.input, { color: colors.text, borderColor: colors.border, backgroundColor: colors.background }]}
              />
              {answerError ? (
                <Text style={[Type.caption, { color: colors.danger }]}>{answerError}</Text>
              ) : null}
              <Pressable
                onPress={submitAnswer}
                disabled={!draft.trim() || submitting}
                style={({ pressed }) => [
                  styles.submit,
                  {
                    backgroundColor: colors.tint,
                    opacity: !draft.trim() || submitting ? 0.4 : pressed ? 0.7 : 1,
                  },
                ]}
              >
                <Text style={[Type.secondary, { color: '#FFFFFF', fontWeight: '600' }]}>
                  {submitting ? '提交中…' : '提交回答'}
                </Text>
              </Pressable>
            </View>
          ) : null}

          {answered && !terminal ? (
            <Text style={[Type.caption, { color: colors.textSecondary }]}>回答已提交，运行继续中…</Text>
          ) : null}

          {runError ? (
            <Text style={[Type.caption, { color: colors.danger }]}>{runError}</Text>
          ) : null}
          {eventsError ? (
            <Text style={[Type.caption, { color: colors.danger }]}>{eventsError}</Text>
          ) : null}

          {run?.answer ? (
            <View style={[styles.block, { backgroundColor: colors.backgroundElement, borderColor: colors.border }]}>
              <Text style={[Type.caption, { color: colors.textSecondary, fontWeight: '600' }]}>结果</Text>
              <View style={{ marginTop: Spacing.one }}>
                <MarkdownText>{run.answer}</MarkdownText>
              </View>
            </View>
          ) : null}

          {run?.error ? (
            <View style={[styles.block, { backgroundColor: colors.dangerSoft, borderColor: colors.border }]}>
              <Text style={[Type.caption, { color: colors.danger, fontWeight: '600' }]}>错误</Text>
              <Text style={[Type.secondary, { color: colors.danger, marginTop: Spacing.one }]}>
                {run.error}
              </Text>
            </View>
          ) : null}

          {events.length > 0 ? (
            <Text style={[Type.caption, { color: colors.textSecondary, fontWeight: '600', marginTop: Spacing.two }]}>
              执行记录
            </Text>
          ) : null}

          {events.length === 0 ? (
            terminal ? (
              <Text style={[Type.secondary, { color: colors.textSecondary }]}>没有事件记录</Text>
            ) : (
              <StateView kind="loading" message="等待事件…" />
            )
          ) : (
            events.map((event) => (
              <View key={event.event_id} style={styles.timeline}>
                <View style={[styles.marker, { backgroundColor: colors.tint }]} />
                <View style={{ flex: 1 }}>
                  <View style={styles.eventHeader}>
                    <Text style={[Type.secondary, { color: colors.text, fontWeight: '600' }]}>
                      {eventTypeLabel(event.event_type)}
                    </Text>
                    <Text style={[Type.caption, { color: colors.textSecondary }]}>
                      {formatTime(event.occurred_at)}
                    </Text>
                  </View>
                  {eventSummary(event) ? (
                    <Text style={[Type.caption, styles.summary, { color: colors.textSecondary }]} numberOfLines={3}>
                      {eventSummary(event)}
                    </Text>
                  ) : null}
                </View>
              </View>
            ))
          )}
        </ScrollView>
      )}
    </View>
  );
}

function Meta({ label, value }: { label: string; value: string }) {
  const colors = useTheme();
  return (
    <View style={styles.meta}>
      <Text style={[Type.caption, { color: colors.textSecondary }]}>{label}</Text>
      <Text style={[Type.secondary, { color: colors.text }]}>{value}</Text>
    </View>
  );
}

const styles = StyleSheet.create({
  container: { padding: Spacing.four, paddingBottom: Spacing.six, gap: Spacing.three },
  statusCard: {
    borderWidth: StyleSheet.hairlineWidth,
    borderRadius: Radius.lg,
    padding: Spacing.four,
    gap: Spacing.two,
  },
  statusHeader: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between' },
  metaRow: { flexDirection: 'row', gap: Spacing.five },
  meta: { gap: 2 },
  inlineAction: {
    alignSelf: 'flex-start',
    borderWidth: 1,
    borderRadius: Radius.sm,
    paddingHorizontal: Spacing.three,
    paddingVertical: Spacing.one,
  },
  timeline: { flexDirection: 'row', gap: Spacing.two },
  marker: { width: 8, height: 8, borderRadius: 4, marginTop: 5 },
  eventHeader: { flexDirection: 'row', justifyContent: 'space-between', gap: Spacing.two },
  summary: { marginTop: 2 },
  block: {
    borderWidth: StyleSheet.hairlineWidth,
    borderRadius: Radius.lg,
    padding: Spacing.four,
  },
  options: { flexDirection: 'row', flexWrap: 'wrap', gap: Spacing.two, marginTop: Spacing.two },
  actions: { flexDirection: 'row', gap: Spacing.two, marginTop: Spacing.two },
  actionButton: {
    flex: 1,
    borderWidth: 1,
    borderRadius: Radius.md,
    paddingVertical: Spacing.three,
    alignItems: 'center',
  },
  option: {
    borderWidth: 1,
    borderRadius: Radius.sm,
    paddingHorizontal: Spacing.three,
    paddingVertical: Spacing.one,
  },
  input: {
    borderWidth: 1,
    borderRadius: Radius.md,
    marginTop: Spacing.two,
    minHeight: 88,
    paddingHorizontal: Spacing.three,
    paddingVertical: Spacing.two,
    textAlignVertical: 'top',
  },
  submit: {
    borderRadius: Radius.md,
    marginTop: Spacing.two,
    paddingVertical: Spacing.three,
    alignItems: 'center',
  },
});
