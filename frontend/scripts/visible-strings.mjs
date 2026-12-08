// The strings a user can see in the app's source: JSX text, string literals
// inside JSX expressions, and the aria-*, title, placeholder, alt and label
// attributes. Printed as JSON lines {file, line, text} for the production gate
// (scripts/production_gate.py). Tests, stories and the dev pages are skipped.
import { readFileSync, readdirSync, statSync } from "node:fs";
import { join, relative } from "node:path";
import ts from "typescript";

const ROOT = new URL("..", import.meta.url).pathname;
const SRC = join(ROOT, "src");
const ATTRS = /^(aria-[a-z]+|title|placeholder|alt|label|description)$/;

function* files(dir) {
  for (const name of readdirSync(dir)) {
    const p = join(dir, name);
    if (statSync(p).isDirectory()) {
      if (name === "__tests__") continue;
      yield* files(p);
    } else if (/\.tsx$/.test(name) && !/\.test\.tsx$/.test(name)) yield p;
  }
}

const out = [];
for (const file of files(SRC)) {
  const text = readFileSync(file, "utf8");
  const sf = ts.createSourceFile(
    file,
    text,
    ts.ScriptTarget.Latest,
    true,
    ts.ScriptKind.TSX,
  );
  const emit = (node, value) => {
    const s = value.replace(/\s+/g, " ").trim();
    if (!s) return;
    const { line } = sf.getLineAndCharacterOfPosition(node.getStart(sf));
    out.push({ file: relative(ROOT, file), line: line + 1, text: s });
  };
  const literalStrings = (expr) => {
    if (!expr) return;
    if (ts.isStringLiteral(expr) || ts.isNoSubstitutionTemplateLiteral(expr))
      emit(expr, expr.text);
    else if (ts.isTemplateExpression(expr)) {
      emit(
        expr,
        [expr.head.text, ...expr.templateSpans.map((s) => s.literal.text)].join(
          " … ",
        ),
      );
    } else if (ts.isConditionalExpression(expr)) {
      literalStrings(expr.whenTrue);
      literalStrings(expr.whenFalse);
    } else if (ts.isBinaryExpression(expr)) {
      literalStrings(expr.left);
      literalStrings(expr.right);
    } else if (ts.isParenthesizedExpression(expr))
      literalStrings(expr.expression);
  };
  const visit = (node) => {
    if (ts.isJsxText(node)) emit(node, node.getText(sf));
    else if (
      ts.isJsxExpression(node) &&
      node.parent &&
      (ts.isJsxElement(node.parent) || ts.isJsxFragment(node.parent))
    ) {
      literalStrings(node.expression);
    } else if (ts.isJsxAttribute(node) && ATTRS.test(node.name.getText(sf))) {
      const init = node.initializer;
      if (init && ts.isStringLiteral(init)) emit(init, init.text);
      else if (init && ts.isJsxExpression(init))
        literalStrings(init.expression);
    }
    ts.forEachChild(node, visit);
  };
  visit(sf);
}
for (const o of out) console.log(JSON.stringify(o));
