/**
 * Validate old-WebView CSS fallbacks and the recorded compatibility scan.
 * PostCSS inspects source declarations; stored scan hashes bind the evidence to its inputs.
 * Modern dvh rules need ordered vh fallbacks, including guarded variable declarations.
 */
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { createHash } from 'node:crypto';
import postcss from 'postcss';

const frontend = fileURLToPath(new URL('../', import.meta.url));
const evidence = process.env.A1_CSS_EVIDENCE || path.resolve(frontend, '../../../../outputs/operations/compat-oldwebview-20261126/c2-css');
let count = 0, variableCount = 0;
for (const name of fs.readdirSync(path.join(frontend, 'src')).filter(/** Select frontend stylesheet inputs for compatibility inspection. */n => n.endsWith('.css'))) {
  const file = path.join(frontend, 'src', name);
  const root = postcss.parse(fs.readFileSync(file, 'utf8'), { from: file });
  root.walkDecls(/** Verify ordered vh fallbacks and guarded variable rules for each dvh declaration. */d => {
    if (!/\d(?:\.\d+)?dvh\b/.test(d.value)) return;
    count++;
    const previous = d.prev();
    const fallback = d.value.replaceAll('dvh', 'vh');
    const location = `${name}:${d.source.start.line} ${d.prop}`;
    assert.equal(previous?.type, 'decl', `${location}: missing adjacent fallback`);
    assert.equal(previous.prop, d.prop, `${location}: fallback property`);
    assert.equal(previous.value, fallback, `${location}: fallback must replace ALL dvh`);
    assert.equal(!!previous.important, !!d.important, `${location}: priority`);
    // A later same-property vh declaration would override dvh on modern engines.
    for (let next = d.next(); next; next = next.next()) {
      assert.ok(!(next.type === 'decl' && next.prop === d.prop && /\dvh\b/.test(next.value) && !/\ddvh\b/.test(next.value)), `${location}: reversed fallback order`);
    }
    if (!d.value.includes('var(')) return;
    variableCount++;
    // var() postpones validity checks: require an old-engine-only rule as well.
    const guard = d.parent.next();
    let candidate = guard;
    while (candidate?.type === 'comment') candidate = candidate.next();
    assert.equal(candidate?.type, 'atrule', `${location}: var() old-engine guard`);
    assert.equal(candidate.name, 'supports');
    assert.equal(candidate.params, 'not (height:100dvh)');
    const rule = candidate.nodes.find(/** Find the guarded rule for the original selector. */n => n.type === 'rule' && n.selector === d.parent.selector);
    assert.ok(rule?.nodes.some(/** Find the exact old-engine fallback property and value. */n => n.type === 'decl' && n.prop === d.prop && n.value === fallback), `${location}: var() missing guarded fallback`);
  });
}
assert.ok(count > 0, 'must inspect actual dvh declarations');
const scan = JSON.parse(fs.readFileSync(path.join(evidence, 'css-scan.json'), 'utf8'));
assert.ok(scan.features.length >= 24, 'scan inventory is incomplete');
for (const item of scan.features) {
  assert.equal(item.count, item.occurrences.length, `${item.feature}: count mismatch`);
  for (const occurrence of item.occurrences) {
    assert.ok(occurrence.scope === 'third-party' || occurrence.status !== 'unhandled', `${item.feature}: unsupported and unhandled at ${occurrence.file}:${occurrence.line}`);
  }
}
for (const input of scan.inputs) {
  const actual = createHash('sha256').update(fs.readFileSync(input.file)).digest('hex');
  // A scan from different source bytes cannot establish compatibility for this checkout.
  assert.equal(actual, input.sha256, `stale css-scan.json: ${input.file}`);
}
console.log(JSON.stringify({ passed: true, dvhDeclarations: count, variableDeclarations: variableCount, scannedFiles: scan.inputs.length, features: scan.features.length, unhandled: 0 }, null, 2));
