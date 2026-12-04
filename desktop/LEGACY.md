# 旧版 TypeScript 桌面界面（已退役）

旧版桌面端使用独立 TypeScript 字符串渲染器。它已不再是可运行入口，也不参与当前构建；旧入口、页面分发器和旧 `views/` 渲染实现已从活动源码中移除。

当前唯一界面入口是：

```text
index.html → src/app/main.tsx → React 19
```

不要恢复旧版入口，也不要在新功能中增加对旧视图渲染器的调用。

## 旧文件与当前共享代码的边界

`src/api.ts`、`src/types.ts`、`src/router.ts`、`src/ui.ts`、`src/workspace.ts`、`src/editor.ts`、`src/terminal.ts`、`src/browser.ts`、`src/im.ts`、`src/pair.ts`、`src/chrome.ts`、`src/modes.ts`、`src/theme.ts`、`src/file-history.ts` 等 `.ts` 文件仍被 React 页面或宿主适配层使用。它们是当前应用的共享基础代码，不属于已退役的 TypeScript 界面，不应因扩展名而被移动或删除。

旧入口 `src/main.tsx` 残留已删除，空目录 `src/views/` 也已移除。`index.html` 只加载 `src/app/main.tsx`；不要再新增任何其他启动入口。
