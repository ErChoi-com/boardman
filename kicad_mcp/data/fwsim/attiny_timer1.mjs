// The ATtiny85's Timer1. avr8js has one, but it counts up and down in PWM mode; the chip counts up to OCR1C
// and starts again, so the frequency there is half of the real one. This one also takes the 64 MHz PLL clock.
const TCCR1 = 0x50, GTCCR = 0x4c, TCNT1 = 0x4f, OCR1A = 0x4e, OCR1B = 0x4b, OCR1C = 0x4d, TIFR = 0x58, TIMSK = 0x59,
  PLLCSR = 0x47;
const PLL_HZ = 64e6, PLL_LOW_HZ = 32e6;
const NONE = 0, ENABLE = 1, SET = 2, CLEAR = 3, TOGGLE = 4;     // avr8js PinOverrideMode

export class TinyTimer1 {
  constructor(chip) {
    this.chip = chip;
    const cpu = this.cpu = chip.cpu;
    this.base = 0;              // the (fractional) cycle at which the count was 0
    this.tick = 0;              // cycles per count; 0: stopped
    this.held = 0;              // the count while stopped
    this.ocr = { A: 0, B: 0 };
    this.top = 0xff;
    this.todo = [];
    this.com = { A: 0, B: 0 };
    this.irq = {};
    for (const [k, address, mask] of [['A', 3, 0x40], ['B', 9, 0x20], ['O', 4, 0x04]]) {
      this.irq[k] = { address, flagRegister: TIFR, flagMask: mask, enableRegister: TIMSK, enableMask: mask };
    }
    this.fire = () => this.due();
    const after = (reg, fn) => {
      const prev = cpu.writeHooks[reg];
      cpu.writeHooks[reg] = (v, ...rest) => {
        if (!prev?.(v, ...rest)) cpu.data[reg] = v;
        fn(v);
        return true;
      };
    };
    after(TCCR1, () => this.configure());
    after(PLLCSR, v => { cpu.data[PLLCSR] = (v & 0x86) | (v & 2 ? 1 : 0); this.configure(); });     // locks at once
    after(GTCCR, v => {
      cpu.data[GTCCR] = v & 0xf0;
      this.configure();
      for (const [ch, bit] of [['A', 4], ['B', 8]]) if (v & bit && !this.pwm(ch)) this.output(ch);   // force compare
    });
    for (const reg of [OCR1A, OCR1B, OCR1C]) after(reg, () => { if (!this.anyPwm()) this.latch(); });
    after(TCNT1, v => { this.setCount(v); this.plan(); });
    after(TIMSK, v => { for (const i of Object.values(this.irq)) cpu.updateInterruptEnable(i, v); });
    after(TIFR, v => { for (const i of Object.values(this.irq)) cpu.clearInterruptByFlag(i, v); });
    cpu.readHooks[TCNT1] = () => Math.floor(this.count()) & 0xff;
  }

  pwm(ch) { return ch === 'A' ? this.cpu.data[TCCR1] & 0x40 : this.cpu.data[GTCCR] & 0x40; }

  anyPwm() { return this.pwm('A') || this.pwm('B'); }

  count() { return this.tick ? (this.cpu.cycles - this.base) / this.tick : this.held; }

  setCount(n) { this.held = n; if (this.tick) this.base = this.cpu.cycles - n * this.tick; }

  configure() {
    const { cpu, chip } = this, d = cpu.data, n = this.count(), cs = d[TCCR1] & 15;
    const pll = d[PLLCSR] & 4 ? (d[PLLCSR] & 0x80 ? PLL_LOW_HZ : PLL_HZ) : 0;
    this.tick = cs ? 2 ** (cs - 1) * (pll ? chip.hz / pll : 1) : 0;
    this.setCount(n);
    const com = { A: (d[TCCR1] >> 4) & 3, B: (d[GTCCR] >> 4) & 3 };
    for (const ch of 'AB') {
      const mode = com[ch] * 2 + (this.pwm(ch) ? 1 : 0);
      if (mode === this.com[ch]) continue;
      this.com[ch] = mode;
      this.drive(ch, com[ch] ? ENABLE : NONE);
      if (this.pwm(ch)) this.level(ch, true);
    }
    this.latch();
  }

  latch() {
    const d = this.cpu.data;
    this.ocr = { A: d[OCR1A], B: d[OCR1B] };
    this.top = d[TCCR1] & 0x80 || this.anyPwm() ? d[OCR1C] : 0xff;
    this.plan();
  }

  plan() {                      // what is still to come in this pass from 0 to the top
    const n = this.count();
    this.todo = [[this.ocr.A, 'A'], [this.ocr.B, 'B'], [this.top + 1, 'O']]
      .filter(([c, k]) => (k === 'O' ? c >= Math.min(n, this.top + 1) : c >= n && c <= this.top))
      .sort((a, b) => a[0] - b[0]);
    this.arm();
  }

  arm() {
    this.cpu.clearClockEvent(this.fire);
    if (this.tick && this.todo.length) {
      this.cpu.addClockEvent(this.fire, Math.ceil(this.base + this.todo[0][0] * this.tick) - this.cpu.cycles);
    }
  }

  due() {
    const { cpu, chip } = this;
    while (this.tick && this.todo.length && this.base + this.todo[0][0] * this.tick <= cpu.cycles) {
      const [c, k] = this.todo.shift();
      chip.edgeAt = this.base + c * this.tick;          // the exact time, for the pin's trace
      cpu.setInterruptFlag(this.irq[k]);
      if (k === 'O') {
        this.base = chip.edgeAt;
        const d = cpu.data;
        this.ocr = { A: d[OCR1A], B: d[OCR1B] };
        this.top = d[TCCR1] & 0x80 || this.anyPwm() ? d[OCR1C] : 0xff;
        this.todo = [[this.ocr.A, 'A'], [this.ocr.B, 'B'], [this.top + 1, 'O']]
          .filter(([n, w]) => w === 'O' || n <= this.top).sort((a, b) => a[0] - b[0]);
        for (const ch of 'AB') if (this.pwm(ch)) this.level(ch, true);
      } else if (this.pwm(k)) this.level(k, false);
      else this.output(k);
      chip.edgeAt = null;
    }
    this.arm();
  }

  // PWM: before the match (first) or after it. OCR = 0 stays low and OCR = top stays high (COM = 3: the reverse)
  level(ch, first) {
    const com = this.com[ch] >> 1;
    if (!com) return;
    const on = this.ocr[ch] >= this.top || (first && this.ocr[ch] > 0);
    this.drive(ch, on !== (com === 3) ? SET : CLEAR);
  }

  output(ch) {
    const com = this.com[ch] >> 1;
    if (com) this.drive(ch, [NONE, TOGGLE, CLEAR, SET][com]);
  }

  drive(ch, mode) {
    const port = this.chip.ports.B, pin = ch === 'A' ? 1 : 4;
    port.timerOverridePin(pin, mode);
    // PWM with COM = 1 also drives the pin below with the opposite level
    const both = this.pwm(ch) && this.com[ch] >> 1 === 1, inv = pin - 1;
    if (both) port.timerOverridePin(inv, mode === SET ? CLEAR : mode === CLEAR ? SET : mode);
    else if (this[`inv${ch}`]) port.timerOverridePin(inv, NONE);
    this[`inv${ch}`] = both;
  }

  owner(pin) {
    for (const [ch, out] of [['A', 'PB1'], ['B', 'PB4']]) {
      if (pin === out && this.com[ch] >> 1) return `timer1 ${ch}`;
      if (this[`inv${ch}`] && pin === `PB${out[2] - 1}`) return `timer1 ${ch} inverted`;
    }
    return null;
  }

  shift(cycles) { this.base += cycles; }
}
