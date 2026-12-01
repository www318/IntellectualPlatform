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
  lineHeight: 20,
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

let editor: monaco.editor.IStandaloneCodeEditor | null = null;
let diffEditor: monaco.editor.IStandaloneDiffEditor | null = null;
let patchEditor: monaco.editor.IStandaloneCodeEditor | null = null;
let diffModels: monaco.editor.ITextModel[] = [];
let lastViewState: monaco.editor.ICodeEditorViewState | null = null;
let lastViewPath = "";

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
    theme: "vs",
  });
  if (lastViewPath === path && lastViewState) {
    editor.restoreViewState(lastViewState);
  }
  lastViewPath = path;
  editor.onDidChangeModelContent(() => {
    const current = editor?.getValue();
    if (current !== undefined) onChange(current);
  });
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
  diffEditor = monaco.editor.createDiffEditor(host, {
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
  });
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
    theme: "vs",
    readOnly: true,
    wordWrap: "on",
  });
}

export function disposeEditors(): void {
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
