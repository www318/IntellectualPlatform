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

import { Dialog } from "./ui/Dialog";

export interface ConfirmOptions {
  title: string;
  body: ReactNode;
  confirmLabel?: string;
  /** null 表示只有确认按钮的信息弹层。 */
  cancelLabel?: string | null;
  tone?: "default" | "danger";
}

export type Confirm = (options: ConfirmOptions) => Promise<boolean>;

interface PendingConfirm extends ConfirmOptions {
  id: number;
  scope: number;
  resolve(ok: boolean): void;
}

interface ConfirmService {
  confirm(options: ConfirmOptions, scope: number): Promise<boolean>;
  cancelScope(scope: number): void;
}

const ConfirmContext = createContext<ConfirmService | null>(null);

let confirmSequence = 0;
let scopeSequence = 0;

/** 应用内确认服务：替代在 WKWebView 下会提前返回 true 的 window.confirm。 */
export function useConfirm(): Confirm {
  const service = useContext(ConfirmContext);
  if (!service) throw new Error("useConfirm 必须在 <ConfirmProvider> 内使用");

  const scopeRef = useRef<number | null>(null);
  if (scopeRef.current === null) scopeRef.current = ++scopeSequence;
  const scope = scopeRef.current;

  // 调用方页面卸载时撤销自己的待确认请求，避免离开页面后仍提交旧动作。
  useEffect(() => () => service.cancelScope(scope), [service, scope]);

  return useCallback((options) => service.confirm(options, scope), [service, scope]);
}

/**
 * 独立于页面路由挂载的确认服务。
 *
 * 弹层由统一 Dialog 承担（焦点管理、Esc、Tab 约束、背景 inert 都在 Dialog 内实现），
 * 这里只保留队列与作用域语义：弹层和 Promise 都由 Provider 持有；页面卸载不会让
 * 调用方悬挂，Provider 自身卸载时也会把当前与排队中的请求统一 resolve 为 false。
 */
export function ConfirmProvider({ children }: { children: ReactNode }) {
  const [current, setCurrent] = useState<PendingConfirm | null>(null);
  const pending = useRef<PendingConfirm[]>([]);

  const showNext = useCallback(() => {
    setCurrent(pending.current[0] ?? null);
  }, []);

  const confirm = useCallback(
    (options: ConfirmOptions, scope: number) =>
      new Promise<boolean>((resolve) => {
        pending.current.push({ ...options, id: ++confirmSequence, scope, resolve });
        showNext();
      }),
    [showNext],
  );

  const cancelScope = useCallback(
    (scope: number) => {
      const cancelled = pending.current.filter((item) => item.scope === scope);
      if (cancelled.length === 0) return;
      const wasCurrent = pending.current[0]?.scope === scope;
      pending.current = pending.current.filter((item) => item.scope !== scope);
      for (const item of cancelled) item.resolve(false);
      if (wasCurrent) showNext();
    },
    [showNext],
  );

  const service = useMemo(() => ({ confirm, cancelScope }), [confirm, cancelScope]);

  const settle = useCallback(
    (ok: boolean) => {
      const [head, ...rest] = pending.current;
      if (!head) return;
      pending.current = rest;
      head.resolve(ok);
      showNext();
    },
    [showNext],
  );

  // Provider 卸载时释放所有调用方，避免页面切换后 Promise 永久悬挂。
  useEffect(
    () => () => {
      const remaining = pending.current;
      pending.current = [];
      for (const item of remaining) item.resolve(false);
    },
    [],
  );

  return (
    <ConfirmContext.Provider value={service}>
      {children}
      <Dialog
        open={current !== null}
        onClose={() => settle(false)}
        title={current?.title ?? ""}
        showClose={false}
        maskClassName="confirm-mask"
        cardClassName="confirm-card"
        footer={
          current ? (
            <>
              {current.cancelLabel === null ? null : (
                <button className="btn small" type="button" onClick={() => settle(false)}>
                  {current.cancelLabel ?? "取消"}
                </button>
              )}
              <button
                className={`btn small${current.tone === "danger" ? " danger" : " primary"}`}
                type="button"
                onClick={() => settle(true)}
              >
                {current.confirmLabel ?? "确定"}
              </button>
            </>
          ) : null
        }
      >
        {current ? <div className="confirm-body">{current.body}</div> : null}
      </Dialog>
    </ConfirmContext.Provider>
  );
}
