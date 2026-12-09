"""
tests/test_frontend_static_safety.py

Permanent frontend static-safety regression gate preventing runtime
`ReferenceError: X is not defined` bugs from passing `vite build` / CI.

Runs a full AST lexical-scope audit (`@babel/parser` + `@babel/traverse`) across
every `frontend/src/**/*.{js,jsx}` file to verify:
1. `no-undef`: Every referenced JS identifier is declared/imported in scope or is a standard ES/browser global.
2. `jsx-no-undef`: Every React component / icon tag (`<Comp />` or `<Namespace.Comp />`) is bound in scope.
3. Local relative imports resolve to existing files in `frontend/src/`.
4. Regression checks for previously fixed bugs (`periodsList`, `setLastUpdated`, `fetchLatestStatus`).
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
FRONTEND_DIR = REPO_ROOT / "frontend"
FRONTEND_SRC = FRONTEND_DIR / "src"

_AST_AUDIT_SCRIPT = r"""
const fs = require("fs");
const path = require("path");
const parser = require("./frontend/node_modules/@babel/parser");
const traverse = require("./frontend/node_modules/@babel/traverse").default;

const BROWSER_GLOBALS = new Set([
  "window", "document", "console", "navigator", "location", "history",
  "localStorage", "sessionStorage", "fetch", "Headers", "Request", "Response",
  "URL", "URLSearchParams", "FormData", "Blob", "File", "FileReader",
  "ClipboardItem", "AbortController", "AbortSignal", "ResizeObserver",
  "IntersectionObserver", "MutationObserver", "Event", "CustomEvent",
  "KeyboardEvent", "MouseEvent", "HTMLElement", "Element", "Node", "Image",
  "setTimeout", "clearTimeout", "setInterval", "clearInterval",
  "requestAnimationFrame", "cancelAnimationFrame", "queueMicrotask",
  "alert", "confirm", "prompt", "atob", "btoa", "structuredClone",
  "encodeURIComponent", "decodeURIComponent", "encodeURI", "decodeURI",
  "parseInt", "parseFloat", "isNaN", "isFinite", "Number", "String", "Boolean",
  "Object", "Array", "Map", "Set", "WeakMap", "WeakSet", "Date", "RegExp",
  "Error", "TypeError", "RangeError", "SyntaxError", "ReferenceError",
  "Math", "JSON", "Promise", "Symbol", "BigInt", "Intl", "Reflect", "Proxy",
  "Uint8Array", "Int32Array", "Float64Array", "ArrayBuffer", "DataView",
  "undefined", "NaN", "Infinity", "globalThis", "self", "process",
  "React", "arguments"
]);

function walk(dir) {
  let out = [];
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) out = out.concat(walk(full));
    else if (/\.(js|jsx)$/.test(entry.name)) out.push(full);
  }
  return out;
}

function resolveLocalImport(fromFile, spec) {
  const base = path.resolve(path.dirname(fromFile), spec);
  const candidates = [
    base,
    base + ".js",
    base + ".jsx",
    base + ".json",
    base + ".css",
    path.join(base, "index.js"),
    path.join(base, "index.jsx"),
  ];
  return candidates.some((c) => fs.existsSync(c));
}

function getJsxMemberRoot(node) {
  let cur = node;
  while (cur && cur.type === "JSXMemberExpression") {
    cur = cur.object;
  }
  return cur && cur.type === "JSXIdentifier" ? cur.name : null;
}

const files = walk(path.join(process.cwd(), "frontend", "src"));
const issues = [];

for (const file of files) {
  const rel = path.relative(process.cwd(), file).replace(/\\/g, "/");
  const code = fs.readFileSync(file, "utf8");
  let ast;
  try {
    ast = parser.parse(code, { sourceType: "module", plugins: ["jsx"] });
  } catch (err) {
    issues.push({ file: rel, line: err.loc?.line || 0, kind: "parse-error", name: err.message });
    continue;
  }

  traverse(ast, {
    ImportDeclaration(p) {
      const spec = p.node.source.value;
      if (spec.startsWith("./") || spec.startsWith("../")) {
        if (!resolveLocalImport(file, spec)) {
          issues.push({
            file: rel,
            line: p.node.loc?.start.line || 0,
            kind: "missing-local-import",
            name: spec,
          });
        }
      }
    },
    Identifier(p) {
      if (!p.isReferencedIdentifier()) return;
      const name = p.node.name;
      if (BROWSER_GLOBALS.has(name)) return;
      if (p.parentPath.isUnaryExpression({ operator: "typeof" })) return;
      if (!p.scope.hasBinding(name)) {
        issues.push({
          file: rel,
          line: p.node.loc?.start.line || 0,
          kind: "no-undef",
          name,
        });
      }
    },
    JSXOpeningElement(p) {
      const nameNode = p.node.name;
      if (nameNode.type === "JSXIdentifier") {
        const name = nameNode.name;
        if (/^[A-Z]/.test(name) && !BROWSER_GLOBALS.has(name) && !p.scope.hasBinding(name)) {
          issues.push({
            file: rel,
            line: nameNode.loc?.start.line || 0,
            kind: "jsx-no-undef",
            name,
          });
        }
      } else if (nameNode.type === "JSXMemberExpression") {
        const rootName = getJsxMemberRoot(nameNode);
        if (rootName && !BROWSER_GLOBALS.has(rootName) && !p.scope.hasBinding(rootName)) {
          issues.push({
            file: rel,
            line: nameNode.loc?.start.line || 0,
            kind: "jsx-no-undef",
            name: rootName,
          });
        }
      }
    },
  });
}

console.log(JSON.stringify({ files_scanned: files.length, issues }));
"""


def test_frontend_all_js_jsx_have_zero_undefined_symbols_and_valid_local_imports():
    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("Node.js runtime not available in test environment")

    babel_parser = FRONTEND_DIR / "node_modules" / "@babel" / "parser"
    babel_traverse = FRONTEND_DIR / "node_modules" / "@babel" / "traverse"
    if not (babel_parser.exists() and babel_traverse.exists()):
        pytest.skip("@babel/parser or @babel/traverse not installed under frontend/node_modules")

    proc = subprocess.run(
        [node_bin, "-"],
        input=_AST_AUDIT_SCRIPT,
        text=True,
        capture_output=True,
        cwd=str(REPO_ROOT),
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, f"AST audit script failed:\nSTDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"

    payload = json.loads(proc.stdout.strip())
    assert payload["files_scanned"] >= 30, f"Expected >= 30 frontend source files, got {payload['files_scanned']}"
    issues = payload["issues"]
    if issues:
        formatted = "\n".join(
            f"  - {i['file']}:{i['line']} [{i['kind']}] '{i['name']}'"
            for i in issues
        )
        pytest.fail(f"Found {len(issues)} undefined-symbol / import issue(s) in frontend/src:\n{formatted}")


def test_deterministic_tab_and_recently_refactored_symbols_are_clean():
    det_src = (FRONTEND_SRC / "components" / "DeterministicForecastTable.jsx").read_text(encoding="utf-8")
    app_src = (FRONTEND_SRC / "App.jsx").read_text(encoding="utf-8")
    odm_src = (FRONTEND_SRC / "components" / "OperationalDataManager.jsx").read_text(encoding="utf-8")

    # 1. periodsList must never reappear in DeterministicForecastTable.jsx
    assert "periodsList" not in det_src
    assert "dependentPeriodsList" in det_src
    assert "Array.isArray(dependentPeriodsList)" in det_src

    # 2. Removed/non-existent setter setLastUpdated must not exist in App.jsx
    assert "setLastUpdated" not in app_src

    # 3. Misnamed callback fetchLatestStatus must not exist in OperationalDataManager.jsx
    assert "fetchLatestStatus" not in odm_src
    assert "fetchStatus();" in odm_src
