// A baked circuit beside the firmware in the same worker, as LiveCircuit.cs is in Renode: every slice it takes the pins as the
// firmware left them, runs the circuit on, and gives the chip its levels, volts and supply.
import { load } from './load.mjs';
import { tryModel } from './runner.mjs';

const SLICE_WORK = 1e8;                       // operations, 5 to 20 ns each: a slice that needs a second has gone wrong

let live = null;

// one request of the worker: start, stop, set, rows of the circuit on this chip's pins, or try a model on its own. While it is
// on, the chip object's own run() goes through the circuit; stop takes that off again
export function answer(chip, m) {
  if (m.do === 'try') return tryModel(m.q);
  if (m.do === 'set') { live.set(m.changes); return {}; }
  if (m.do === 'rows') return live.drain();
  delete chip.run;
  live = null;
  if (m.do === 'stop') return {};
  live = new Live(chip, m);
  if (live.ok) chip.run = s => live.run(s);
  return { ok: live.ok };
}

class Live {
  constructor(chip, q) {
    const run = chip.run.bind(chip);
    Object.assign(this, { chip, runChip: run, slice: q.slice, pins: q.pins.map(p => ({ ...p, level: -1, volts: NaN, pwm: null })), save: q.save,
                          vdd: q.vdd, vdda: q.vdda, io: q.io, vref: q.vref, supply: 0, count: 0, spent: 0, rows: [], left: q.slice });
    this.circuit = load(q.model);
    this.circuit.ResetWork(20 * SLICE_WORK);
    this.ok = this.circuit.Start(q.start);
    for (const b of this.circuit.blocks) b.ResetStats();
    this.outputs();
  }

  now([b, i]) { const k = this.circuit.blocks[b]; return k.leaping ? k.w[i] : k.x[i]; }

  // run the chip for `seconds`, meeting the circuit at every slice's end
  run(seconds) {
    while (seconds > 1e-10) {
      const s = Math.min(this.left, seconds);
      this.runChip(s);
      seconds -= s;
      this.left -= s;
      if (this.left < 1e-10) { this.left = this.slice; this.tick(); }
    }
  }

  tick() {
    const from = performance.now(), c = this.circuit;
    c.ResetWork(SLICE_WORK);
    c.Advance(c.t + this.slice);
    this.inputs();
    for (const [b, i] of this.save) this.rows.push(...c.Take(b, i));
    for (const b of c.blocks) b.ResetStats();
    this.outputs();
    this.count++;
    this.spent += (performance.now() - from) / 1e3;
  }

  inputs() {
    const vdd = this.now(this.vdd), vdda = this.now(this.vdda), { io } = this;
    const lo = io.vil[0] * vdd + io.vil[1], hi = io.vih[0] * vdd + io.vih[1], pins = {}, volts = {};
    if (Math.abs(vdda - this.supply) > 5e-5) { this.supply = vdda; this.chip.supply({ avcc: vdda }); }
    for (const p of this.pins) {
      const v = this.now(p.at);
      if (p.analog) {
        const seen = Math.min(Math.max(v, 0), Math.max(this.vref, vdd));
        if (!(Math.abs(seen - p.volts) <= 5e-5)) volts[p.name] = p.volts = seen;
      }
      if (!p.digital || p.driven) continue;
      const level = v >= hi ? 1 : v <= lo ? 0 : p.level < 0 ? Number(v > (lo + hi) / 2) : p.level;
      if (level !== p.level) pins[p.name] = p.level = level;
    }
    if (Object.keys(pins).length || Object.keys(volts).length) this.chip.set(pins, volts);
  }

  outputs() {
    const at = this.chip.pinStates(), c = this.circuit;
    for (const p of this.pins) {
      const q = at[p.name];
      if (!q) continue;                       // an input of the ADC only
      p.driven = !!q.oe;
      c.SetLevel(p.oe, q.oe ? 1 : 0);
      c.SetLevel(p.pu, !q.oe && q.pull === 'up' ? 1 : 0);
      c.SetLevel(p.pd, !q.oe && q.pull === 'down' ? 1 : 0);
      if (q.hz) {                             // measured on the pin: the same waveform isn't started afresh each slice
        const w = p.pwm, same = w && Math.abs(w[0] / q.hz - 1) < 0.002 && Math.abs(w[1] - q.duty) < 0.0015;
        if (!same) p.pwm = [q.hz, q.duty];
        c.SetPwm(p.drv, ...p.pwm);
      } else { p.pwm = null; c.SetLevel(p.drv, q.oe && q.level ? 1 : 0); }
      if (q.oe) p.level = -1;
    }
  }

  // [input, level] or [input, at, level], from the user
  set(changes) {
    for (const i of new Set(changes.map(c => c[0]))) this.circuit.Cancel(i);
    for (const c of changes) if (c.length === 2) this.circuit.SetLevel(...c); else this.circuit.Later(c[1], c[0], c[2]);
  }

  drain() {
    const out = { n: this.count, spent: this.spent, failed: this.circuit.Failed(),
                  rows: Buffer.from(Float32Array.from(this.rows).buffer).toString('base64') };
    this.rows = []; this.count = 0; this.spent = 0;
    return out;
  }
}
