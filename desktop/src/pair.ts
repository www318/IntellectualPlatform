import { toDataURL } from "qrcode";

import { API_ORIGIN, api } from "./api";

/**
 * 手机扫码登录：已登录的桌面端签发一次性配对码，二维码只展示这一张。
 * 关闭弹窗不会让后台作废，但重新生成或兑换都会立即消费旧码。
 */

const MASK_ID = "pair-mask";
const CODE_ID = "pair-code";
const STATUS_ID = "pair-status";
const EXPIRY_ID = "pair-expiry";
const REFRESH_ID = "pair-refresh";
const WEB_ID = "pair-web";
const CODE_TEXT_ID = "pair-code-text";
const WEB_HINT_ID = "pair-web-hint";
const COPY_ID = "pair-copy-code";

let timer: number | null = null;
let currentCode = "";

function byId<T extends HTMLElement>(id: string): T {
  return document.getElementById(id) as T;
}

export function pairModalOpen(): boolean {
  return byId<HTMLElement>(MASK_ID).classList.contains("open");
}

function setStatus(message: string, tone: "idle" | "error" = "idle"): void {
  const node = byId<HTMLElement>(STATUS_ID);
  node.textContent = message;
  node.dataset.tone = tone;
}

function stopCountdown(): void {
  if (timer !== null) {
    window.clearInterval(timer);
    timer = null;
  }
}

function startCountdown(seconds: number): void {
  stopCountdown();
  const deadline = Date.now() + Math.max(0, seconds) * 1000;
  const render = (): void => {
    const left = Math.max(0, Math.ceil((deadline - Date.now()) / 1000));
    const expiry = byId<HTMLElement>(EXPIRY_ID);
    expiry.textContent = left > 0 ? `二维码剩余 ${left} 秒` : "二维码已过期";
    byId(CODE_ID).classList.toggle("expired", left === 0);
    if (left === 0) stopCountdown();
  };
  render();
  timer = window.setInterval(render, 1000);
}

function clearWebCode(): void {
  currentCode = "";
  byId<HTMLElement>(WEB_ID).hidden = true;
  byId<HTMLElement>(CODE_TEXT_ID).textContent = "";
  byId<HTMLElement>(WEB_HINT_ID).textContent = "";
}

function showWebCode(code: string): void {
  currentCode = code;
  byId<HTMLElement>(CODE_TEXT_ID).textContent = code;
  byId<HTMLElement>(WEB_HINT_ID).textContent =
    `手机浏览器打开 ${API_ORIGIN}/phone，输入上方配对码即可登录。`;
  byId<HTMLElement>(WEB_ID).hidden = false;
}

async function refresh(): Promise<void> {
  const button = byId<HTMLButtonElement>(REFRESH_ID);
  const codeBox = byId<HTMLElement>(CODE_ID);
  button.disabled = true;
  button.textContent = "生成中…";
  codeBox.classList.add("loading");
  clearWebCode();
  setStatus("");
  try {
    const grant = await api.createPairingCode();
    const payload = `ipx://pair?code=${encodeURIComponent(grant.code)}`;
    const dataUrl = await toDataURL(payload, {
      errorCorrectionLevel: "M",
      margin: 1,
      width: 480,
      color: { dark: "#101828", light: "#ffffff" },
    });
    codeBox.innerHTML = `<img src="${dataUrl}" width="240" height="240" alt="手机扫码登录二维码" />`;
    showWebCode(grant.code);
    startCountdown(grant.expires_in);
  } catch (error) {
    codeBox.innerHTML = `<span class="pair-error">二维码生成失败</span>`;
    setStatus(error instanceof Error ? error.message : "无法连接服务，请稍后重试", "error");
    stopCountdown();
    byId<HTMLElement>(EXPIRY_ID).textContent = "";
  } finally {
    codeBox.classList.remove("loading");
    button.disabled = false;
    button.textContent = "刷新二维码";
  }
}

export function openPairModal(): boolean {
  const mask = document.getElementById(MASK_ID);
  if (!mask) return false;
  mask.classList.add("open");
  byId<HTMLButtonElement>("pair-close").focus();
  void refresh();
  return true;
}

export function closePairModal(): void {
  byId<HTMLElement>(MASK_ID).classList.remove("open");
  stopCountdown();
  byId<HTMLElement>(CODE_ID).innerHTML = "";
  clearWebCode();
  setStatus("");
  byId<HTMLElement>(EXPIRY_ID).textContent = "";
}

/**
 * 绑定配对弹窗的按钮。
 *
 * 必须显式调用，不能在模块顶层执行：React 入口里不存在这段静态骨架
 * （`#pair-mask` 等），模块加载时绑定会直接抛 "null is not an object"。
 * 弹窗宿主存在时（经典布局或未来的 React 弹窗）调用一次即可。
 */
export function initPairBindings(): void {
  const copy = document.getElementById(COPY_ID);
  copy?.addEventListener("click", () => {
    if (!currentCode) return;
    navigator.clipboard.writeText(currentCode)
      .then(() => setStatus("配对码已复制"))
      .catch(() => setStatus("复制失败，请手动选择配对码", "error"));
  });

  document.getElementById("pair-close")?.addEventListener("click", closePairModal);
  document.getElementById(REFRESH_ID)?.addEventListener("click", () => void refresh());

  const mask = document.getElementById(MASK_ID);
  mask?.addEventListener("click", (event) => {
    if (event.target === mask) closePairModal();
  });
}
