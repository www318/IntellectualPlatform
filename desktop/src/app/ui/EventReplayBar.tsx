import { useEffect, useLayoutEffect, useState } from "react";

export type EventReplayState = {
  active: boolean;
  index: number;
  playing: boolean;
  speed: number;
};

export const EVENT_REPLAY_SPEEDS = [1, 2, 4] as const;

export function eventReplayDelay(speed: number): number {
  return Math.max(200, Math.round(900 / Math.max(1, speed)));
}

function createEventReplayState(): EventReplayState {
  return { active: false, index: 0, playing: false, speed: 1 };
}

/**
 * Replay only the events that are already on screen. This is a front-end
 * presentation state; it never re-runs a task or changes server-side data.
 */
export function useEventReplay(total: number, resetKey: string) {
  const [replay, setReplay] = useState<EventReplayState>(createEventReplayState);
  const replayActive = replay.active && total > 0;
  const replayIndex = replayActive ? Math.min(replay.index, total - 1) : 0;

  useLayoutEffect(() => {
    setReplay(createEventReplayState());
  }, [resetKey]);

  useEffect(() => {
    if (!replayActive || !replay.playing) return;
    if (total <= 1) {
      setReplay((current) => (current.playing ? { ...current, playing: false } : current));
      return;
    }
    const timer = window.setInterval(() => {
      setReplay((current) => {
        if (!current.active || !current.playing) return current;
        if (current.index >= total - 1) return { ...current, playing: false };
        return { ...current, index: current.index + 1 };
      });
    }, eventReplayDelay(replay.speed));
    return () => window.clearInterval(timer);
  }, [total, replayActive, replay.playing, replay.speed]);

  function start() {
    if (total === 0) return;
    setReplay({ active: true, index: 0, playing: false, speed: 1 });
  }

  function step(delta: number) {
    setReplay((current) => {
      if (total === 0) return { ...current, active: false, index: 0, playing: false };
      const last = total - 1;
      const at = Math.min(current.index, last);
      return { ...current, index: Math.max(0, Math.min(last, at + delta)), playing: false };
    });
  }

  function togglePlay() {
    setReplay((current) => {
      if (total <= 1) return { ...current, playing: false };
      if (current.playing) return { ...current, playing: false };
      return {
        ...current,
        active: true,
        index: current.index >= total - 1 ? 0 : current.index,
        playing: true,
      };
    });
  }

  function setSpeed(speed: number) {
    setReplay((current) => ({ ...current, speed }));
  }

  function exit() {
    setReplay((current) => ({ ...current, active: false, index: 0, playing: false }));
  }

  return { replay, replayActive, replayIndex, start, step, togglePlay, setSpeed, exit };
}

export function EventReplayBar({
  active,
  index,
  playing,
  speed,
  total,
  hint = "按当前筛选结果，从第一条事件逐步回放；不会改变运行状态。",
  onStart,
  onStep,
  onTogglePlay,
  onSpeedChange,
  onExit,
}: {
  active: boolean;
  index: number;
  playing: boolean;
  speed: number;
  total: number;
  hint?: string;
  onStart: () => void;
  onStep: (delta: number) => void;
  onTogglePlay: () => void;
  onSpeedChange: (speed: number) => void;
  onExit: () => void;
}) {
  if (!active || total === 0) {
    return (
      <div className="agent-event-replay">
        <span className="agent-event-replay-hint">{hint}</span>
        <button className="btn sm" type="button" onClick={onStart} disabled={total === 0}>
          回放事件
        </button>
      </div>
    );
  }
  const position = Math.min(index, total - 1) + 1;
  return (
    <div className="agent-event-replay" role="group" aria-label="事件回放">
      <span className="agent-event-replay-position">
        回放{" "}
        <strong>
          {position} / {total}
        </strong>
      </span>
      <div className="agent-event-replay-controls">
        <button className="btn sm" type="button" onClick={() => onStep(-1)} disabled={position <= 1}>
          上一步
        </button>
        <button className="btn sm primary" type="button" onClick={onTogglePlay} disabled={total <= 1}>
          {playing ? "暂停" : "播放"}
        </button>
        <button
          className="btn sm"
          type="button"
          onClick={() => onStep(1)}
          disabled={position >= total}
        >
          下一步
        </button>
        <span className="agent-event-replay-speed" aria-label="回放速度">
          {EVENT_REPLAY_SPEEDS.map((rate) => (
            <button
              key={rate}
              className={`tab${speed === rate ? " active" : ""}`}
              type="button"
              aria-pressed={speed === rate}
              onClick={() => onSpeedChange(rate)}
            >
              {rate}x
            </button>
          ))}
        </span>
        <button className="btn sm" type="button" onClick={onExit}>
          退出回放
        </button>
      </div>
    </div>
  );
}
