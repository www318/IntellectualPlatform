import * as monaco from "monaco-editor";
import EditorWorker from "monaco-editor/editor/editor.worker?worker";
import CssWorker from "monaco-editor/language/css/css.worker?worker";
import HtmlWorker from "monaco-editor/language/html/html.worker?worker";
import JsonWorker from "monaco-editor/language/json/json.worker?worker";
import TsWorker from "monaco-editor/language/typescript/ts.worker?worker";

type MonacoEnvironment = {
  getWorker?: (workerId: string, label: string) => Worker;
};

(self as unknown as { MonacoEnvironment: MonacoEnvironment }).MonacoEnvironment = {
  getWorker(_workerId: string, label: string) {
    if (label === "json") return new JsonWorker();
    if (label === "css" || label === "scss" || label === "less") return new CssWorker();
    if (label === "html" || label === "handlebars" || label === "razor") return new HtmlWorker();
    if (label === "typescript" || label === "javascript") return new TsWorker();
    return new EditorWorker();
  },
};

const LANGUAGES: Record<string, string> = {
  ts: "typescript",
  tsx: "typescript",
  mts: "typescript",
  cts: "typescript",
  js: "javascript",
  jsx: "javascript",
  mjs: "javascript",
  cjs: "javascript",
  json: "json",
  jsonc: "json",
  md: "markdown",
  markdown: "markdown",
  py: "python",
  rs: "rust",
  go: "go",
  java: "java",
  kt: "kotlin",
  swift: "swift",
  c: "c",
  h: "c",
  cpp: "cpp",
  hpp: "cpp",
  cc: "cpp",
  cs: "csharp",
  rb: "ruby",
  php: "php",
  sh: "shell",
  bash: "shell",
  zsh: "shell",
  sql: "sql",
  html: "html",
  htm: "html",
  vue: "html",
  css: "css",
  scss: "scss",
  less: "less",
  yml: "yaml",
  yaml: "yaml",
  toml: "ini",
  ini: "ini",
  xml: "xml",
  svg: "xml",
  dockerfile: "dockerfile",
  graphql: "graphql",
  lua: "lua",
  r: "r",
  dart: "dart",
};

export function languageOf(path: string): string {
  const name = path.split("/").pop()?.toLowerCase() ?? "";
  if (name === "dockerfile" || name.startsWith("dockerfile.")) return "dockerfile";
  if (name === "makefile") return "makefile";
  const extension = name.includes(".") ? name.split(".").pop() ?? "" : "";
  return LANGUAGES[extension] ?? "plaintext";
}

const OPTIONS: monaco.editor.IStandaloneEditorConstructionOptions = {
  automaticLayout: true,
  fontFamily: '"SFMono-Regular", ui-monospace, Menlo, Consolas, monospace',
  fontSize: 12.5,
  lineHeight: 18,
  minimap: { enabled: false },
  padding: { top: 10, bottom: 12 },
  renderWhitespace: "selection",
  scrollBeyondLastLine: false,
  smoothScrolling: true,
  tabSize: 2,
  wordWrap: "off",
  scrollbar: { verticalScrollbarSize: 8, horizontalScrollbarSize: 8 },
  fixedOverflowWidgets: true,
};

/** Monaco 不读取 CSS 变量，主题要显式跟随 html[data-theme]。 */
function monacoTheme(): "vs" | "vs-dark" {
  return document.documentElement.dataset.theme === "dark" ? "vs-dark" : "vs";
}

new MutationObserver(() => {
  monaco.editor.setTheme(monacoTheme());
}).observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });

let editor: monaco.editor.IStandaloneCodeEditor | null = null;
let diffEditor: monaco.editor.IStandaloneDiffEditor | null = null;
let patchEditor: monaco.editor.IStandaloneCodeEditor | null = null;
let diffModels: monaco.editor.ITextModel[] = [];
let lastViewState: monaco.editor.ICodeEditorViewState | null = null;
let lastViewPath = "";

export interface EditorPosition {
  line: number;
  column: number;
}

type CursorListener = (position: EditorPosition | null) => void;
const cursorListeners = new Set<CursorListener>();

/** 订阅真实光标位置；切换到 Diff / 补丁视图时回调 null，避免状态栏展示过期位置。 */
export function onEditorCursorChange(listener: CursorListener): () => void {
  cursorListeners.add(listener);
  const current = editor?.getPosition();
  listener(current ? { line: current.lineNumber, column: current.column } : null);
  return () => {
    cursorListeners.delete(listener);
  };
}

function emitCursor(position: EditorPosition | null): void {
  for (const listener of cursorListeners) listener(position);
}

export function runFileCommand(host: HTMLElement, command: "selectAll" | "undo" | "redo") {
  const instance = editor;
  const model = instance?.getModel();
  if (!instance || !model || instance.getContainerDomNode() !== host) return;
  instance.focus();
  if (command === "selectAll") instance.setSelection(model.getFullModelRange());
  else instance.trigger("keyboard", command, null);
}

export function mountEditor(
  host: HTMLElement,
  value: string,
  language: string,
  onChange: (value: string) => void,
  path: string,
): void {
  disposeEditors();
  editor = monaco.editor.create(host, {
    ...OPTIONS,
    value,
    language,
    theme: monacoTheme(),
  });
  if (lastViewPath === path && lastViewState) {
    editor.restoreViewState(lastViewState);
  }
  lastViewPath = path;
  // WKWebView 的系统编辑菜单可能只改变隐藏输入框选区。将文件操作交给 Monaco。
  const instance = editor;
  const handleShortcut = (event: KeyboardEvent) => {
    if (!event.metaKey || event.altKey || event.ctrlKey || event.isComposing ||
        !instance.hasTextFocus()) return;
    const key = event.key.toLowerCase();
    if (key !== "z" && !(key === "a" && !event.shiftKey)) return;
    event.preventDefault();
    event.stopPropagation();
    runFileCommand(host, key === "a" ? "selectAll" : event.shiftKey ? "redo" : "undo");
  };
  host.addEventListener("keydown", handleShortcut, true);
  instance.onDidDispose(() => host.removeEventListener("keydown", handleShortcut, true));
  editor.onDidChangeModelContent(() => {
    const current = editor?.getValue();
    if (current !== undefined) onChange(current);
  });
  const reportPosition = () => {
    const position = editor?.getPosition();
    emitCursor(position ? { line: position.lineNumber, column: position.column } : null);
  };
  editor.onDidChangeCursorPosition(reportPosition);
  reportPosition();
}

/**
 * 读取当前编辑器选区（文本 + 行范围）。
 *
 * 只返回用户真正选中的内容：没有选区时返回 null，不拿整个文件冒充选区；
 * 行号只描述来源，不构成文件真实性证明。
 */
export function readEditorSelection(): { text: string; start: number; end: number } | null {
  if (!editor) return null;
  const selection = editor.getSelection();
  const model = editor.getModel();
  if (!selection || !model || selection.isEmpty()) return null;
  const text = model.getValueInRange(selection);
  if (!text.trim()) return null;
  return {
    text,
    start: selection.startLineNumber,
    end: selection.endLineNumber,
  };
}

export interface DiffStats {
  added: number;
  removed: number;
  hunks: number;
}

export function mountDiff(
  host: HTMLElement,
  original: string,
  modified: string,
  language: string,
  onStats?: (stats: DiffStats) => void,
): void {
  disposeEditors();
  const diffOptions: monaco.editor.IDiffEditorOptions = {
    automaticLayout: true,
    fontFamily: OPTIONS.fontFamily,
    fontSize: OPTIONS.fontSize,
    lineHeight: OPTIONS.lineHeight,
    minimap: { enabled: false },
    padding: { top: 10, bottom: 12 },
    readOnly: true,
    renderSideBySide: true,
    scrollBeyondLastLine: false,
    scrollbar: { verticalScrollbarSize: 8, horizontalScrollbarSize: 8 },
    fixedOverflowWidgets: true,
  };
  // 内联视图下 Monaco 会同时显示原始/修改两列行号，看起来像编号重复；
  // 该选项 0.58 已支持但未写进公开类型，这里补上断言，仅影响内联视图。
  (diffOptions as monaco.editor.IDiffEditorOptions & { hideOriginalLineNumbers?: boolean })
    .hideOriginalLineNumbers = true;
  diffEditor = monaco.editor.createDiffEditor(host, diffOptions);
  diffModels = [
    monaco.editor.createModel(original, language),
    monaco.editor.createModel(modified, language),
  ];
  diffEditor.setModel({ original: diffModels[0], modified: diffModels[1] });

  const report = () => {
    if (!diffEditor || !onStats) return;
    const changes = diffEditor.getLineChanges();
    if (!changes) return;
    let added = 0;
    let removed = 0;
    for (const change of changes) {
      if (change.modifiedEndLineNumber >= change.modifiedStartLineNumber) {
        added += change.modifiedEndLineNumber - change.modifiedStartLineNumber + 1;
      }
      if (change.originalEndLineNumber >= change.originalStartLineNumber) {
        removed += change.originalEndLineNumber - change.originalStartLineNumber + 1;
      }
    }
    onStats({ added, removed, hunks: changes.length });
  };
  diffEditor.onDidUpdateDiff(report);
  report();
}

/** 只读补丁视图：用于展示 stash 的 unified diff 文本。 */
export function mountPatch(host: HTMLElement, value: string): void {
  disposeEditors();
  patchEditor = monaco.editor.create(host, {
    ...OPTIONS,
    value,
    language: "plaintext",
    theme: monacoTheme(),
    readOnly: true,
    wordWrap: "on",
  });
}

export function disposeEditors(): void {
  emitCursor(null);
  if (editor) {
    lastViewState = editor.saveViewState();
    const model = editor.getModel();
    editor.dispose();
    model?.dispose();
    editor = null;
  }
  if (patchEditor) {
    const model = patchEditor.getModel();
    patchEditor.dispose();
    model?.dispose();
    patchEditor = null;
  }
  if (diffEditor) {
    diffEditor.dispose();
    diffEditor = null;
    lastViewState = null;
    lastViewPath = "";
  }
  for (const model of diffModels) model.dispose();
  diffModels = [];
}
