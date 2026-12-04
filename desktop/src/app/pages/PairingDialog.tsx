import { useCallback, useEffect, useState } from "react";
import { toDataURL } from "qrcode";

import type { PairingCodeGrant } from "../../types";
import { API_ORIGIN, client } from "../api";
import { Button } from "../ui/Button";
import { Dialog } from "../ui/Dialog";

/**
 * 手机扫码登录弹层。
 *
 * 取代旧的 `src/pair.ts`：旧实现依赖经典布局的静态 DOM 骨架（`#pair-mask` 等），
 * 在 React 布局里根本没有这些节点，因此入口只能退化成 toast 提示。
 * 现在用统一 Dialog 承载，配对码通过统一 API 客户端申请。
 */
export function PairingDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  const [grant, setGrant] = useState<PairingCodeGrant | null>(null);
  const [qr, setQr] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [remaining, setRemaining] = useState(0);

  const refresh = useCallback(async () => {
    setBusy(true);
    setError(null);
    try {
      const created = await client.request<PairingCodeGrant>("/auth/pairing-codes", { method: "POST" });
      const payload = `ipx://pair?code=${encodeURIComponent(created.code)}`;
      // 二维码颜色取当前主题的 token，避免在组件里写死色值。
      const styles = getComputedStyle(document.documentElement);
      const dark = styles.getPropertyValue("--ipx-ink").trim() || "#101828";
      const light = styles.getPropertyValue("--ipx-surface").trim() || "#ffffff";
      const dataUrl = await toDataURL(payload, {
        errorCorrectionLevel: "M",
        margin: 1,
        width: 480,
        color: { dark, light },
      });
      setGrant(created);
      setQr(dataUrl);
      setRemaining(created.expires_in);
    } catch (cause) {
      setGrant(null);
      setQr("");
      setError(cause instanceof Error ? cause.message : "无法连接服务，请稍后重试");
    } finally {
      setBusy(false);
    }
  }, []);

  useEffect(() => {
    if (open) void refresh();
  }, [open, refresh]);

  useEffect(() => {
    if (!open || remaining <= 0) return;
    const timer = window.setInterval(() => setRemaining((value) => Math.max(0, value - 1)), 1000);
    return () => window.clearInterval(timer);
  }, [open, remaining]);

  const copyCode = useCallback(() => {
    if (!grant) return;
    void navigator.clipboard
      .writeText(grant.code)
      .then(() => setError(null))
      .catch(() => setError("复制失败，请手动选择配对码"));
  }, [grant]);

  return (
    <Dialog
      open={open}
      onClose={onClose}
      title="手机扫码登录"
      footer={
        <>
          <Button size="sm" onClick={() => void refresh()} loading={busy}>
            刷新二维码
          </Button>
          <Button size="sm" onClick={copyCode} disabled={!grant}>
            复制配对码
          </Button>
          <Button size="sm" variant="primary" onClick={onClose}>
            关闭
          </Button>
        </>
      }
    >
      {error ? <p className="ui-error">{error}</p> : null}
      {qr ? (
        <div className="ui-pairing">
          <img src={qr} width="240" height="240" alt="手机扫码登录二维码" />
          <div className="ui-pairing-meta">
            <strong>{grant?.code}</strong>
            <span className="ui-hint">
              {remaining > 0 ? `二维码剩余 ${remaining} 秒` : "二维码已过期"}
            </span>
            <span className="ui-hint">手机浏览器打开 {API_ORIGIN}/phone，输入上方配对码即可登录。</span>
          </div>
        </div>
      ) : (
        <p className="ui-hint">{busy ? "正在生成二维码…" : "尚未生成二维码"}</p>
      )}
    </Dialog>
  );
}
