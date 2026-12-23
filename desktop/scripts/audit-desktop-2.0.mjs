#!/usr/bin/env node
/**
 * Read-only code-health audit for the IPX Desktop 2.0 baseline.
 *
 * It records facts that the static UI is easy to eyeball but hard to keep
 * honest after a redesign:
 *   - the local module import graph and its largest fan-in/fan-out hubs,
 *   - which routed pages use the shared UI kit / API layer,
 *   - CSS rule duplication, !important use and custom-property redefinitions.
 *
 * Usage (from the repository root):
 *   node desktop/scripts/audit-desktop-2.0.mjs
 *   node desktop/scripts/audit-desktop-2.0.mjs --out build/desktop/qa/...
 *
 * The script intentionally reads source files only. It never writes source.
 */

import fs from "node:fs";
import path from "node:path";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";

const scriptDir = path.dirname(fileURLToPath(import.meta.url));
const desktopDir = path.resolve(scriptDir, "..");
const repoRoot = path.resolve(desktopDir, "..");
const require = createRequire(path.join(desktopDir, "package.json"));
const ts = require(require.resolve("typescript", { paths: [desktopDir] }));
const postcss = require(require.resolve("postcss", { paths: [desktopDir] }));

const args = process.argv.slice(2);
const outArg = args.indexOf("--out");
const outFile = path.resolve(
  repoRoot,
  outArg >= 0 && args[outArg + 1]
    ? args[outArg + 1]
    : "build/desktop/qa/desktop-2.0/p0/code-health.json",
);

const MODULE_EXTS = [".ts", ".tsx"];
const TEST_RE = /(?:\.test|\.spec)\.(?:ts|tsx)$/;

function walk(dir, predicate, result = []) {
  if (!fs.existsSync(dir)) return result;
  for (const entry of fs.readdirSync(dir, { withFileTypes: true }).sort((a, b) => a.name.localeCompare(b.name))) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) walk(full, predicate, result);
    else if (predicate(full)) result.push(full);
  }
  return result;
}

function canonical(file) {
  return path.relative(repoRoot, file).split(path.sep).join("/");
}

function countLines(text) {
  const matches = text.match(/\r?\n/g);
  return matches ? matches.length : 0;
}

const sourceFiles = [
  ...walk(path.join(desktopDir, "src"), (f) => MODULE_EXTS.some((e) => f.endsWith(e)) && !TEST_RE.test(f)),
  ...walk(
    path.join(repoRoot, "packages", "ui-contract", "src"),
    (f) => MODULE_EXTS.some((e) => f.endsWith(e)) && !TEST_RE.test(f),
  ),
].sort();

const fileSet = new Set(sourceFiles);
const modules = new Map();
const unresolved = [];

function resolveImport(fromFile, specifier) {
  if (specifier === "@ipx/ui-contract") {
    return path.join(repoRoot, "packages", "ui-contract", "src", "index.ts");
  }
  if (!specifier.startsWith(".")) return null;
  const base = path.resolve(path.dirname(fromFile), specifier);
  const candidates = [
    base,
    ...MODULE_EXTS.map((e) => base + e),
    ...MODULE_EXTS.map((e) => path.join(base, "index" + e)),
  ];
  return candidates.find((c) => fileSet.has(c)) || null;
}

function walkAst(node, visit) {
  visit(node);
  ts.forEachChild(node, (child) => walkAst(child, visit));
}

for (const file of sourceFiles) {
  const text = fs.readFileSync(file, "utf8");
  const sf = ts.createSourceFile(
    file,
    text,
    ts.ScriptTarget.Latest,
    true,
    file.endsWith(".tsx") ? ts.ScriptKind.TSX : ts.ScriptKind.TS,
  );
  const id = canonical(file);
  const imports = new Set();
  walkAst(sf, (node) => {
    if (ts.isImportDeclaration(node) && node.moduleSpecifier && ts.isStringLiteral(node.moduleSpecifier)) {
      const resolved = resolveImport(file, node.moduleSpecifier.text);
      if (resolved) imports.add(canonical(resolved));
      else if (node.moduleSpecifier.text.startsWith(".")) unresolved.push({ from: id, specifier: node.moduleSpecifier.text });
    } else if (ts.isExportDeclaration(node) && node.moduleSpecifier && ts.isStringLiteral(node.moduleSpecifier)) {
      const resolved = resolveImport(file, node.moduleSpecifier.text);
      if (resolved) imports.add(canonical(resolved));
      else if (node.moduleSpecifier.text.startsWith(".")) unresolved.push({ from: id, specifier: node.moduleSpecifier.text });
    } else if (ts.isCallExpression(node) && node.expression.kind === ts.SyntaxKind.ImportKeyword) {
      const arg = node.arguments[0];
      if (arg && ts.isStringLiteral(arg)) {
        const resolved = resolveImport(file, arg.text);
        if (resolved) imports.add(canonical(resolved));
      }
    }
  });
  modules.set(id, {
    lines: countLines(text),
    rawButtonTags: (text.match(/<button\b/g) || []).length,
    imports,
  });
}

const fanIn = new Map([...modules.keys()].map((id) => [id, 0]));
for (const module of modules.values()) {
  for (const target of module.imports) fanIn.set(target, (fanIn.get(target) || 0) + 1);
}

function reachable(start) {
  const seen = new Set([start]);
  const queue = [start];
  while (queue.length) {
    for (const next of modules.get(queue.shift()).imports) {
      if (!seen.has(next)) {
        seen.add(next);
        queue.push(next);
      }
    }
  }
  return seen;
}

let index = 0;
const indices = new Map();
const low = new Map();
const onStack = new Set();
const stack = [];
const cycles = [];

function strongConnect(id) {
  indices.set(id, index);
  low.set(id, index);
  index += 1;
  stack.push(id);
  onStack.add(id);
  for (const next of modules.get(id).imports) {
    if (!indices.has(next)) {
      strongConnect(next);
      low.set(id, Math.min(low.get(id), low.get(next)));
    } else if (onStack.has(next)) {
      low.set(id, Math.min(low.get(id), indices.get(next)));
    }
  }
  if (low.get(id) === indices.get(id)) {
    const component = [];
    while (true) {
      const node = stack.pop();
      onStack.delete(node);
      component.push(node);
      if (node === id) break;
    }
    if (component.length > 1) cycles.push(component.sort());
  }
}

for (const id of modules.keys()) if (!indices.has(id)) strongConnect(id);

const dispatchFile = path.join(desktopDir, "src", "app", "dispatch.ts");
const dispatchSource = fs.readFileSync(dispatchFile, "utf8");
const dispatchSf = ts.createSourceFile(
  dispatchFile,
  dispatchSource,
  ts.ScriptTarget.Latest,
  true,
  ts.ScriptKind.TS,
);
const localImports = new Map();
for (const statement of dispatchSf.statements) {
  if (!ts.isImportDeclaration(statement) || !statement.moduleSpecifier || !ts.isStringLiteral(statement.moduleSpecifier)) continue;
  const resolved = resolveImport(dispatchFile, statement.moduleSpecifier.text);
  if (!resolved) continue;
  for (const element of statement.importClause?.namedBindings?.elements || []) {
    localImports.set(element.name.text, canonical(resolved));
  }
}

let registry;
walkAst(dispatchSf, (node) => {
  if (
    ts.isVariableDeclaration(node) &&
    ts.isIdentifier(node.name) &&
    node.name.text === "PAGE_REGISTRY" &&
    node.initializer &&
    ts.isObjectLiteralExpression(node.initializer)
  ) {
    registry = node.initializer;
  }
});
if (!registry) throw new Error("PAGE_REGISTRY object literal not found in dispatch.ts");

const viewRows = [];
const primaryPages = new Set();
for (const property of registry.properties) {
  if (!ts.isPropertyAssignment(property)) continue;
  const view = ts.isStringLiteral(property.name) ? property.name.text : property.name.getText(dispatchSf);
  const initializer = property.initializer.getText(dispatchSf);
  const match = initializer.match(/createElement\(\s*([A-Za-z_$][\w$]*)/);
  if (!match) continue;
  const page = localImports.get(match[1]);
  if (!page) continue;
  primaryPages.add(page);
  const reach = reachable(page);
  viewRows.push({
    view,
    page,
    directUiKit: modules.get(page).imports.has("desktop/src/app/ui/index.ts"),
    reachesUiKit: reach.has("desktop/src/app/ui/index.ts"),
    reachesApiModule: [...reach].some((id) => /api/i.test(path.basename(id))),
  });
}

const pageFiles = sourceFiles
  .map(canonical)
  .filter((id) => id.startsWith("desktop/src/app/pages/"));
const pageText = new Map(pageFiles.map((id) => [id, modules.get(id)]));

// --- CSS inventory ---------------------------------------------------------
const cssDir = path.join(desktopDir, "src");
const cssFiles = fs
  .readdirSync(cssDir)
  .filter((f) => f.endsWith(".css"))
  .sort();
let totalRules = 0;
let totalDecls = 0;
let totalImportants = 0;
let totalMedia = 0;
let totalLayer = 0;
let totalKeyframes = 0;
let totalSupports = 0;
const selectorCounts = new Map();
const propDefs = new Map();
const importantByFile = [];
const ruleFiles = [];

for (const name of cssFiles) {
  const text = fs.readFileSync(path.join(cssDir, name), "utf8");
  let tree;
  try {
    tree = postcss.parse(text, { from: name });
  } catch (error) {
    throw new Error(`CSS parse failed for ${name}: ${error.message}`);
  }
  let rules = 0;
  let declarations = 0;
  let important = 0;
  let media = 0;
  let layer = 0;
  let keyframes = 0;
  let supports = 0;
  tree.walkRules((rule) => {
    if (rule.parent && rule.parent.type === "atrule" && rule.parent.name.endsWith("keyframes")) return;
    rules += 1;
    if (rule.parent && rule.parent.type === "atrule" && rule.parent.name === "layer") layer += 1;
    const selector = rule.selector.replace(/\s+/g, " ").trim();
    let parent = rule.parent;
    const conditions = [];
    while (parent && parent.type !== "root") {
      if (parent.type === "atrule") conditions.unshift(`@${parent.name} ${parent.params}`);
      parent = parent.parent;
    }
    const key = `${conditions.join(" / ")} :: ${selector}`;
    if (!selectorCounts.has(key)) selectorCounts.set(key, []);
    selectorCounts.get(key).push({ file: name, line: rule.source.start.line });
    rule.walkDecls((decl) => {
      declarations += 1;
      if (decl.important) important += 1;
      if (/^--/.test(decl.prop)) {
        if (!propDefs.has(decl.prop)) propDefs.set(decl.prop, []);
        propDefs.get(decl.prop).push({ file: name, line: decl.source.start.line, value: decl.value.slice(0, 160) });
      }
    });
  });
  tree.walkAtRules((atRule) => {
    if (atRule.name === "media") media += 1;
    else if (atRule.name === "layer") layer += 1;
    else if (atRule.name === "keyframes") keyframes += 1;
    else if (atRule.name === "supports") supports += 1;
  });
  totalRules += rules;
  totalDecls += declarations;
  totalImportants += important;
  totalMedia += media;
  totalLayer += layer;
  totalKeyframes += keyframes;
  totalSupports += supports;
  importantByFile.push({ file: name, important, rules, declarations });
  ruleFiles.push({ file: name, rules });
}

const duplicateSelectors = [...selectorCounts]
  .filter(([, locations]) => locations.length > 1)
  .sort((a, b) => b[1].length - a[1].length || a[0].localeCompare(b[0]));
const duplicateProps = [...propDefs]
  .filter(([, locations]) => locations.length > 1)
  .sort((a, b) => b[1].length - a[1].length || a[0].localeCompare(b[0]));

const sortedFanIn = [...modules.keys()].sort((a, b) => fanIn.get(b) - fanIn.get(a) || a.localeCompare(b));
const sortedFanOut = [...modules.keys()].sort(
  (a, b) => modules.get(b).imports.size - modules.get(a).imports.size || a.localeCompare(b),
);

const report = {
  schema: "ipx-desktop-2.0-code-health-v1",
  scope: {
    sourceModules: modules.size,
    sourceLines: [...modules.values()].reduce((sum, m) => sum + m.lines, 0),
    edges: [...modules.values()].reduce((sum, m) => sum + m.imports.size, 0),
    pageDirectoryModules: pageFiles.length,
    pageDirectoryLines: pageFiles.reduce((sum, id) => sum + modules.get(id).lines, 0),
    pageDirectoryRawButtons: pageFiles.reduce((sum, id) => sum + modules.get(id).rawButtonTags, 0),
    routedViews: viewRows.length,
    routedPrimaryPages: primaryPages.size,
  },
  importGraph: {
    cycles,
    unresolvedRelativeImports: unresolved,
    topFanIn: sortedFanIn.slice(0, 20).map((id) => ({ module: id, fanIn: fanIn.get(id) })),
    topFanOut: sortedFanOut.slice(0, 20).map((id) => ({ module: id, fanOut: modules.get(id).imports.size })),
    primaryPageDirectUiKit: viewRows.filter((v) => v.directUiKit).length,
    primaryPageReachingUiKit: viewRows.filter((v) => v.reachesUiKit).length,
    primaryPageReachingApiModule: viewRows.filter((v) => v.reachesApiModule).length,
    viewsNotReachingApiModule: viewRows.filter((v) => !v.reachesApiModule).map((v) => ({ view: v.view, page: v.page })),
    viewsNotReachingUiKit: viewRows.filter((v) => !v.reachesUiKit).map((v) => v.view),
    topRawButtonPages: pageFiles
      .map((id) => ({ page: id, buttons: modules.get(id).rawButtonTags }))
      .filter((row) => row.buttons > 0)
      .sort((a, b) => b.buttons - a.buttons)
      .slice(0, 15),
    viewPageMap: viewRows.map(({ view, page }) => ({ view, page })),
  },
  css: {
    files: cssFiles.length,
    totalLines: cssFiles.reduce((sum, f) => sum + countLines(fs.readFileSync(path.join(cssDir, f), "utf8")), 0),
    totalRules,
    totalDeclarations: totalDecls,
    totalImportant: totalImportants,
    mediaQueries: totalMedia,
    layers: totalLayer,
    supports: totalSupports,
    keyframes: totalKeyframes,
    uniqueExactSelectorKeys: selectorCounts.size,
    duplicateSelectorKeys: duplicateSelectors.length,
    duplicateSelectorOccurrences: duplicateSelectors.reduce((sum, [, v]) => sum + v.length, 0),
    duplicateSelectors: duplicateSelectors.map(([selector, locations]) => ({ selector, count: locations.length, locations })),
    customPropertiesDefined: propDefs.size,
    customPropertiesDefinedMultipleTimes: duplicateProps.length,
    duplicateCustomProperties: duplicateProps.map(([prop, locations]) => ({ prop, count: locations.length, locations })),
    importantByFile: importantByFile.filter((r) => r.important > 0).sort((a, b) => b.important - a.important),
    ruleCountByFile: ruleFiles.sort((a, b) => b.rules - a.rules),
  },
};

fs.mkdirSync(path.dirname(outFile), { recursive: true });
fs.writeFileSync(outFile, JSON.stringify(report, null, 2) + "\n");
console.log(
  JSON.stringify(
    {
      wrote: canonical(outFile),
      sourceModules: report.scope.sourceModules,
      routedViews: report.scope.routedViews,
      cycles: report.importGraph.cycles.length,
      primaryPageDirectUiKit: report.importGraph.primaryPageDirectUiKit,
      primaryPageReachingUiKit: report.importGraph.primaryPageReachingUiKit,
      primaryPageReachingApiModule: report.importGraph.primaryPageReachingApiModule,
      cssFiles: report.css.files,
      cssRules: report.css.totalRules,
      duplicateSelectorKeys: report.css.duplicateSelectorKeys,
      important: report.css.totalImportant,
    },
    null,
    2,
  ),
);
