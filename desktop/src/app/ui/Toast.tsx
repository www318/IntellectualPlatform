import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { setToastSink } from "../../ui";

export type ToastKind = "info" | "success" | "warn" | "error";

export interface ToastOptions {
  kind?: ToastKind;
  title?: string;
  description?: string;
  /** 自动消失时间；error 默认常驻。 */
  durationMs?: number;
  action?: { label: string; onClick: () => void };
}

interface ToastItem extends ToastOptions {
  id: number;
}

type ToastFn = (options: ToastOptions | string) => string;

const ToastContext = createContext<ToastFn | null>(null);

/** 通知服务：替代 src/ui.ts 里直接操作 #toast-stack 的 DOM 实现。 */
export function useToast(): ToastFn {
  const service = useContext(ToastContext);
  if (!service) throw new Error("useToast 必须在 <ToastProvider> 内使用");
  return service;
}

const KIND_CLASS: Record<ToastKind, string> = {
  info: "info",
  success: "ok",
  warn: "warn",
  error: "error",
};

const MAX_VISIBLE = 4;

/** Toast 容器：挂在应用层，条目最多同时显示 4 条。 */
export function ToastProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<ToastItem[]>([]);
  const sequence = useRef(0);
  const timers = useRef(new Map<number, number>());

  const dismiss = useCallback((id: string) => {
    const numeric = Number(id);
    const timer = timers.current.get(numeric);
    if (timer !== undefined) {
      window.clearTimeout(timer);
      timers.current.delete(numeric);
    }
    setItems((current) => current.filter((item) => item.id !== numeric));
  }, []);

  const clear = useCallback(() => {
    for (const timer of timers.current.values()) window.clearTimeout(timer);
    timers.current.clear();
    setItems([]);
  }, []);

  // 退出登录或会话失效后，常驻的错误提示不应继续覆盖登录页。
  useEffect(() => {
    window.addEventListener("ipx:session-cleared", clear);
    return () => window.removeEventListener("ipx:session-cleared", clear);
  }, [clear]);

  const toast = useCallback<ToastFn>((options) => {
    const normalized: ToastOptions = typeof options === "string" ? { title: options } : options;
    const id = ++sequence.current;
    const kind: ToastKind = normalized.kind ?? "info";
    const durationMs = normalized.durationMs ?? (kind === "error" ? 0 : 5000);

    setItems((current) => [...current, { ...normalized, id, kind }].slice(-MAX_VISIBLE));

    if (durationMs > 0) {
      const timer = window.setTimeout(() => {
        timers.current.delete(id);
        setItems((current) => current.filter((item) => item.id !== id));
      }, durationMs);
      timers.current.set(id, timer);
    }
    return String(id);
  }, []);

  useEffect(() => {
    setToastSink((message, tone) => {
      toast({ kind: tone === "ok" ? "success" : tone, title: message });
    });
    return () => setToastSink(null);
  }, [toast]);

  useEffect(
    () => () => {
      for (const timer of timers.current.values()) window.clearTimeout(timer);
      timers.current.clear();
    },
    [],
  );

  const service = useMemo(() => toast, [toast]);

  return (
    <ToastContext.Provider value={service}>
      {children}
      <div className="toast-stack" aria-live="polite" aria-relevant="additions">
        {items.map((item) => (
          <div
            key={item.id}
            className={`toast ${KIND_CLASS[item.kind ?? "info"]} ui-toast`}
            role={item.kind === "error" ? "alert" : "status"}
          >
            {item.title ? <span className="ui-toast-title">{item.title}</span> : null}
            {item.description ? <span className="ui-toast-desc">{item.description}</span> : null}
            {item.action ? (
              <button
                type="button"
                className="ui-toast-action"
                onClick={() => {
                  item.action?.onClick();
                  dismiss(String(item.id));
                }}
              >
                {item.action.label}
              </button>
            ) : null}
          </div>
        ))}
      </div>
    </ToastContext.Provider>
  );
}
