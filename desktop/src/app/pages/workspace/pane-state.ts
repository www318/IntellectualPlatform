import type { TerminalTabState } from "./panels/shared";

/** 浏览器面板只保留显隐状态；标签、地址与内部页数据由浏览器组件自己管理。 */
export interface BrowserState {
  open: boolean;
}

export const BROWSER_IDLE: BrowserState = {
  open: false,
};

export interface TerminalState {
  open: boolean;
  tabs: TerminalTabState[];
  activeId: string | null;
  starting: boolean;
  error: string | null;
}

export const TERMINAL_IDLE: TerminalState = {
  open: false,
  tabs: [],
  activeId: null,
  starting: false,
  error: null,
};
