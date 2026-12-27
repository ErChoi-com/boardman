// One PWM slice of the RP2040, put in place of rp2040js's: that one never raises an output in phase-correct
// mode, never counts edges on the B pin, and reads the shared EN register as 0. Each edge is a clock alarm at
// its exact time. Behaviour as the RP2040 datasheet's PWM chapter has it, from memory (the page was not
// reachable): an output is high while the counter is below its compare value; TOP and CC written while the
// slice runs take effect at the next wrap; phase-correct counts 0..TOP and back, so its period is 2 (TOP + 1).
const EN = 1, PH_CORRECT = 2, A_INV = 4, B_INV = 8, PH_RET = 0x40, PH_ADV = 0x80;
const FREE = 0, GATED = 1, RISE = 2;

export class Slice {
  constructor(rp, old) {
    this.rp = rp; this.pwm = rp.pwm; this.clock = rp.clock; this.index = old.index;
    this.pinsA = [old.pinA1, old.pinA2].filter(p => p >= 0);
    this.pinsB = [old.pinB1, old.pinB2].filter(p => p >= 0);
    this.alarm = this.clock.createAlarm(() => this.reach());
    const slice = this;
    this.timer = { set frequency(v) { slice.sync(); slice.plan(); } };      // rp2040js: clk_sys changed
    this.reset();
  }

  reset() {
    this.csr = 0; this.div = 0x10; this.cc = 0; this.top = 0xffff;
    this.on = { cc: 0, top: 0xffff };           // what the counter uses: latched at a wrap
    this.p0 = 0; this.n0 = this.clock.nanos;    // position in the period, exact at time n0
    this.rate = 0; this.ticks = 0;
    this.lastB = false;
    this.alarm.cancel();
    this.direction(true);
    this.outputs(0);
  }

  get mode() { return (this.csr >> 4) & 3; }
  get period() { return (this.on.top + 1) * (this.csr & PH_CORRECT ? 2 : 1); }
  get divider() { return ((this.div >> 4) || 256) + (this.div & 15) / 16; }
  get inputB() { return this.pinsB.some(p => (this.rp.gpio[p].functionSelect === 4) && this.rp.gpio[p].inputValue); }
  count(p) { return p > this.on.top ? 2 * this.on.top + 1 - p : p; }

  get en() { return this.csr & EN; }            // the shared EN register's bit
  set en(v) { this.writeRegister(0, v ? this.csr | EN : this.csr & ~EN); }

  // brings p0 / n0 up to now
  sync() {
    const now = this.clock.nanos;
    if (this.rate) this.p0 += (now - this.n0) * this.rate;
    this.n0 = now;
  }

  plan() {
    const { csr, mode } = this;
    const runs = csr & EN && (mode === FREE || (mode === GATED && this.inputB));
    this.rate = runs ? this.rp.clkSys / this.divider / 1e9 : 0;     // counts per nanosecond
    this.alarm.cancel();
    if (!this.rate) return;
    const T = this.period, cc = [this.on.cc & 0xffff, this.on.cc >>> 16];
    const at = csr & PH_CORRECT ? [...cc, ...cc.map(c => T - c), T] : [...cc, T];
    this.next = Math.min(...at.filter(x => x > this.p0 + 1e-6 && x <= T), T);
    this.alarm.schedule(Math.max(0, (this.next - this.p0) / this.rate));
  }

  reach() {
    this.p0 = this.next; this.n0 = this.clock.nanos;
    this.settle();
    this.plan();
  }

  // the counter arrived at p0: a wrap, and the outputs that go with the count
  settle() {
    while (this.p0 >= this.period - 1e-6) {
      this.p0 = Math.max(0, this.p0 - this.period);
      this.latch();
      this.pwm.channelInterrupt(this.index);
    }
    this.outputs(this.count(Math.floor(this.p0 + 1e-6)));
  }

  latch() { this.on = { cc: this.cc, top: this.top }; }

  outputs(count) {
    const { csr, on, pwm } = this;
    const a = (count < (on.cc & 0xffff)) !== !!(csr & A_INV), b = (count < on.cc >>> 16) !== !!(csr & B_INV);
    for (const p of this.pinsA) pwm.gpioSet(p, a);
    for (const p of this.pinsB) pwm.gpioSet(p, b);
  }

  direction(out) { for (const p of this.pinsB) this.pwm.gpioSetDir(p, out); }

  gpioBChanged() {
    const b = this.inputB;
    if (b === this.lastB) return;
    this.lastB = b;
    if (this.mode === GATED) { this.sync(); this.plan(); }
    if (this.mode >= RISE && this.csr & EN && b === (this.mode === RISE) && ++this.ticks >= this.divider) {
      this.ticks -= this.divider;
      this.p0 = Math.floor(this.p0) + 1;
      this.settle();
    }
  }

  readRegister(offset) {
    this.sync();
    switch (offset) {
      case 0: return this.csr;
      case 4: return this.div;
      case 8: return this.count(Math.min(Math.floor(this.p0 + 1e-6), this.period - 1));
      case 12: return this.cc >>> 0;
      default: return this.top;
    }
  }

  writeRegister(offset, value) {
    this.sync();
    switch (offset) {
      case 0:
        if ((value ^ this.csr) & PH_CORRECT) this.p0 = this.count(Math.floor(this.p0));
        this.csr = value & ~(PH_ADV | PH_RET);
        this.direction(this.mode === FREE);
        this.lastB = this.inputB;
        if (value & EN && value & PH_ADV) this.p0 += 1;
        if (value & EN && value & PH_RET) this.p0 = (this.p0 + this.period - 1) % this.period;
        break;
      case 4: this.div = value & 0xfff; break;
      case 8: this.p0 = value & 0xffff; break;
      case 12: this.cc = value >>> 0; break;
      default: this.top = value & 0xffff;
    }
    if (!(this.csr & EN)) this.latch();
    if (this.p0 >= this.period) this.p0 %= this.period;
    this.outputs(this.count(Math.floor(this.p0 + 1e-6)));
    this.plan();
  }
}
