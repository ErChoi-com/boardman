// A baked model's JSON (kicad_mcp/bake) as a running BakedModel.
import { BakedBlock, BakedModel } from './BakedCircuit.mjs';

const REAL = new Set(['cVal', 'cpVal', 'gVal', 'k0', 'ok', 'atol', 'lkTol', 'mem']);
const fill = (o, d) => {
  for (const [k, v] of Object.entries(d)) {
    if (k === 'blocks') continue;
    o[k] = Array.isArray(v) ? (REAL.has(k) ? Float64Array : Int32Array).from(v) : v;
  }
  return o;
};
export function load(d) {
  const m = fill(new BakedModel(), d);
  m.blocks = d.blocks.map(b => fill(new BakedBlock(), b));
  m.Prepare();
  return m;
}
