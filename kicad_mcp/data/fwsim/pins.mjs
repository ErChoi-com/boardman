// What a pin did, from its edges: the level now, and the frequency and duty of a steady waveform.
const JITTER = 12;          // clock cycles an edge may be late (the instruction or interrupt entry it waited for)
const WINDOW = 64;          // periods averaged

export class PinTrace {
  constructor(name, level = 0) {
    this.name = name;
    this.level = level;
    this.rise = this.fall = this.last = null;
    this.clear();
  }

  clear() { this.n = 0; this.sumT = 0; this.sumHi = 0; }

  edge(t, level) {
    if (level === this.level) return false;
    this.level = level;
    this.last = t;
    if (!level) { this.fall = t; return true; }
    if (this.rise !== null && this.fall !== null) {
      const T = t - this.rise, hi = this.fall - this.rise;
      if (this.n && (Math.abs(T - this.sumT / this.n) > JITTER || Math.abs(hi - this.sumHi / this.n) > JITTER)) {
        this.clear();       // a new frequency or duty: don't average it with the old one
      }
      if (this.n >= WINDOW) { this.sumT -= this.sumT / this.n; this.sumHi -= this.sumHi / this.n; this.n--; }
      this.n++;
      this.sumT += T;
      this.sumHi += hi;
    }
    this.rise = t;
    return true;
  }

  // the steady waveform on the pin at time t, or null: at least two like periods, and still going
  wave(t) {
    if (this.n < 2) return null;
    const T = this.sumT / this.n;
    return t - this.last < 1.5 * T ? { period: T, duty: this.sumHi / this.n / T } : null;
  }

  // the pin changed owner or direction: what came before says nothing about what comes next
  restart(level) { this.level = level; this.rise = this.fall = this.last = null; this.clear(); }
}
