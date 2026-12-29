// Runs a baked model on its own, over a list of input changes: the bake tries its models with this.
//   {"model": {...}, "start": [levels], "slice": s, "n": slices, "changes": [[slice, input, level] or [slice, input, hz, duty]],
//    "later": [[seconds, input, level]], "save": [[block, unknown]], "leaps": true, "most": operations, "most_s": wall seconds}
// gives {"rows": [[last, min, max, mean] for each saved one, for each slice], "wall": s, "work", "started", "failed", "blocks": [counts]}
// As a program: a line of JSON in, a line of JSON out.
import { createInterface } from 'node:readline';
import { pathToFileURL } from 'node:url';
import { load } from './load.mjs';

export function tryModel(m) {
  const b = load(m.model), rows = [], changes = [...m.changes].sort((x, y) => x[0] - y[0]);
  if (m.leaps === false) b.leapsAllowed = false;
  b.afresh = true;
  b.ResetWork(m.most ?? 1e300);
  const started = b.Start(m.start);
  let k = 0, bad = !started;
  for (const [t, i, v] of m.later ?? []) b.Later(t, i, v);
  for (const q of b.blocks) q.ResetStats();
  const t0 = performance.now();
  for (let s = 0; s < m.n && !bad && performance.now() - t0 < (m.most_s ?? 60) * 1e3; s++) {
    for (; k < changes.length && changes[k][0] <= s; k++) {
      const [, i, v, d] = changes[k];
      if (d === undefined) b.SetLevel(i, v); else b.SetPwm(i, v, d);
    }
    b.Advance((s + 1) * m.slice);
    rows.push(m.save.map(([q, x]) => Array.from(b.Take(q, x))));
    for (const q of b.blocks) q.ResetStats();
    bad = b.Failed();
  }
  return { rows, work: b.blocks.reduce((s, q) => s + q.work, 0), wall: (performance.now() - t0) / 1e3, started, failed: bad || rows.length < m.n,
           blocks: b.blocks.map(({ steps, refused, evals, leaps, leapErr }) => ({ steps, refused, evals, leaps, leapErr })) };
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  for await (const line of createInterface({ input: process.stdin })) {
    if (!line.trim()) continue;
    let out;
    try { out = tryModel(JSON.parse(line)); } catch (e) { out = { error: String(e?.stack ?? e) }; }
    process.stdout.write(JSON.stringify(out) + '\n');
  }
}
