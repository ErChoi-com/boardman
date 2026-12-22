// ATmega328P and ATtiny85 on avr8js (MIT, https://github.com/wokwi/avr8js).
// avr8js runs the instructions and most peripherals. Added here, because it leaves them out or does them
// differently from the chip: pull-ups, sleep modes, a watchdog reset of the peripherals, free-running ADC,
// the fast PWM compare one count late, flag registers that keep the flags not written, the instruction after
// SEI / RETI, and the ATtiny85's Timer1. What still isn't modelled is reported when the firmware uses it.
import { createRequire } from 'node:module';
import { join } from 'node:path';
import { PinTrace } from './pins.mjs';
import { TinyTimer1 } from './attiny_timer1.mjs';

const FLICKER_HZ = 60;      // a timer output faster than this is a waveform, not separate events
const EDGES_KEEP = 4000;    // edges reported per run

const SINGLE = 0, DIFF = 1, FIXED = 2, TEMP = 3;
const single = n => Object.fromEntries([...Array(n).keys()].map(i => [i, { kind: SINGLE, ch: i }]));
const diff = (p, n, gain) => ({ kind: DIFF, p, n, gain });

// register addresses are data-space ones (I/O address + 0x20), as avr-libc's iom328p.h and iotnx5.h give them
const CHIPS = {
  atmega328p: {
    ram: 2048, flash: 32768, eeprom: 1024, ports: { B: 'portBConfig', C: 'portCConfig', D: 'portDConfig' },
    int: { D: [null, null, 'INT0', 'INT1'] },
    MCUCR: 0x55, PUD: 0x10, MCUSR: 0x54, CLKPR: 0x61, WDTCSR: 0x60, wdtVector: 0x0c, GTCCR: 0x43,
    sleep: { reg: 0x53, SE: 1, mode: v => (v >> 1) & 7 },
    adc: { ADMUX: 0x7c, ADCSRA: 0x7a, ADCSRB: 0x7b, muxMask: 15,
           mux: { ...single(8), 8: { kind: TEMP }, 14: { kind: FIXED, v: 1.1 }, 15: { kind: FIXED, v: 0 } },
           ref: v => ['aref', 'avcc', null, 1.1][v >> 6],
           pins: { PC0: 0, PC1: 1, PC2: 2, PC3: 3, PC4: 4, PC5: 5, ADC6: 6, ADC7: 7 } },
    flags: [0x35, 0x36, 0x37],
    // [register, bits that matter, what the firmware asked for that isn't there]
    gaps: [
      [0x50, v => !(v & 0x80), 'the analog comparator (ACSR): it never triggers'],
      [0x57, v => v & 1, 'writing its own flash (SPMCSR): the program memory does not change'],
      [0x66, () => true, 'OSCCAL: the clock does not change with it'],
      [0x64, v => v, 'switching peripherals off (PRR): they keep running'],
      [0x6f, v => v & 0x20, 'timer 1 input capture (ICP1): it never triggers'],
      [0xb6, v => v & 0x20, 'timer 2 on a 32 kHz crystal (AS2): it counts the CPU clock instead, so its times are wrong'],
      [0xb8 + 4, v => v & 4, 'I2C: no part answers on this simulator, every address is refused (NACK)'],
      [0x4c, v => v & 0x40, 'SPI: bytes take their time but no waveform reaches the pins, and what is read is '
        + 'the MISO pin held still'],
      [0xc2, v => v & 0xc0, 'the USART as a synchronous or SPI port (UMSEL): it runs as an asynchronous one'],
    ],
    usart: { name: 'usart0', tx: 'PD1', rx: 'PD0' },
    timers: { timer0Config: {}, timer1Config: {}, timer2Config: {} },
    // compare output -> [pin, control register, shift of its COM bits, name]
    oc: [['PD6', 0x44, 6, 'timer0 A'], ['PD5', 0x44, 4, 'timer0 B'], ['PB1', 0x80, 6, 'timer1 A'],
         ['PB2', 0x80, 4, 'timer1 B'], ['PB3', 0xb0, 6, 'timer2 A'], ['PD3', 0xb0, 4, 'timer2 B']],
    eepromConfig: {},
  },
  attiny85: {
    ram: 512, flash: 8192, eeprom: 512, ports: { B: {
      PIN: 0x36, DDR: 0x37, PORT: 0x38,
      pinChange: { PCIE: 5, PCICR: 0x5b, PCIFR: 0x5a, PCMSK: 0x35, pinChangeInterrupt: 2, mask: 0x3f, offset: 0 },
      externalInterrupts: [null, null, { EICR: 0x55, EIMSK: 0x5b, EIFR: 0x5a, index: 6, iscOffset: 0, interrupt: 1 }],
    } },
    MCUCR: 0x55, PUD: 0x40, MCUSR: 0x54, CLKPR: 0x46, WDTCSR: 0x41, wdtVector: 0x0c, GTCCR: 0x4c,
    sleep: { reg: 0x55, SE: 0x20, mode: v => (v >> 3) & 3 },
    adc: { ADMUX: 0x27, ADCSRA: 0x26, ADCSRB: 0x23, muxMask: 15,
           mux: { ...single(4), 4: diff(2, 2, 1), 5: diff(2, 2, 20), 6: diff(2, 3, 1), 7: diff(2, 3, 20),
                  8: diff(0, 0, 1), 9: diff(0, 0, 20), 10: diff(0, 1, 1), 11: diff(0, 1, 20),
                  12: { kind: FIXED, v: 1.1 }, 13: { kind: FIXED, v: 0 }, 15: { kind: TEMP } },
           ref: v => ({ 0: 'avcc', 1: 'aref', 2: 1.1, 3: null, 4: 'avcc', 5: 'aref', 6: 2.56, 7: 2.56 })[
             (v >> 6) | ((v & 0x10) >> 2)],
           pins: { PB5: 0, PB2: 1, PB4: 2, PB3: 3 },
           config: { ADMUX: 0x27, ADCSRA: 0x26, ADCSRB: 0x23, ADCL: 0x24, ADCH: 0x25, DIDR0: 0x34, adcInterrupt: 8,
                     numChannels: 4, muxInputMask: 15, muxChannels: {}, adcReferences: [0, 1, 2, 3] } },
    flags: [0x58],
    gaps: [
      [0x28, v => !(v & 0x80), 'the analog comparator (ACSR): it never triggers'],
      [0x57, v => v & 1, 'writing its own flash (SPMCSR): the program memory does not change'],
      [0x51, () => true, 'OSCCAL: the clock does not change with it'],
      [0x40, v => v, 'switching peripherals off (PRR): they keep running'],
      [0x2d, v => v & 0x3f, 'the USI (USICR): it neither shifts nor clocks its pins'],
      [0x23, v => v & 0xa0, 'the ADC bipolar or polarity-reversed inputs (BIN, IPR)'],
      [0x43, v => v & 3, 'timer 1 dead time (DTPS1)'], [0x44, v => v, 'timer 1 dead time (DT1B)'],
      [0x45, v => v, 'timer 1 dead time (DT1A)'],
    ],
    timers: { timer0Config: { captureInterrupt: 0, compAInterrupt: 10, compBInterrupt: 11, ovfInterrupt: 5,
      TIFR: 0x58, OCRA: 0x49, OCRB: 0x48, TCNT: 0x52, TCCRA: 0x4a, TCCRB: 0x53, TIMSK: 0x59,
      TOV: 2, OCFA: 16, OCFB: 8, TOIE: 2, OCIEA: 16, OCIEB: 8, compPortA: 0x38, compPinA: 0, compPortB: 0x38,
      compPinB: 1, externalClockPort: 0x38, externalClockPin: 2 } },
    oc: [['PB0', 0x4a, 6, 'timer0 A'], ['PB1', 0x4a, 4, 'timer0 B']],
    timer1: true,
    eepromConfig: { eepromReadyInterrupt: 6, EECR: 0x3c, EEDR: 0x3d, EEARL: 0x3e, EEARH: 0x3f },
  },
};

const SLEEP = 0x9588, SEI = 0x9478, RETI = 0x9518, PUSH = 0x920f, RCALL = 0xd000, CALL = 0x940e, ICALL = 0x9509;
const BAUD = [1200, 2400, 4800, 9600, 14400, 19200, 28800, 31250, 38400, 57600, 76800, 115200, 125000, 230400, 250000,
              460800, 500000, 921600, 1e6, 2e6];

class Avr {
  constructor(cfg) {
    this.cfg = cfg;
    this.spec = CHIPS[cfg.chip];
    this.A = createRequire(import.meta.url)(join(cfg.lib, 'dist/cjs/index.js'));
    this.prog = new Uint16Array(this.spec.flash / 2).fill(0xffff);
    const bytes = new Uint8Array(this.prog.buffer);
    this.eeprom = new this.A.EEPROMMemoryBackend(this.spec.eeprom);
    for (const s of cfg.segments) {
      const data = Buffer.from(s.b64, 'base64');
      const size = s.space === 'eeprom' ? this.spec.eeprom : this.spec.flash;
      if (s.addr + data.length > size) {
        throw new Error(`the firmware does not fit ${cfg.chip}: ${s.space} up to ${s.addr + data.length} of ${size} bytes`);
      }
      if (s.space === 'eeprom') data.forEach((b, i) => this.eeprom.writeMemory(s.addr + i, b));
      else bytes.set(data, s.addr);
    }
    this.outside = {};                      // pin -> 0 / 1 driven from outside; absent: only pulls
    this.volts = {};                        // ADC pin -> volts
    this.pulls = cfg.pulls ?? {};           // pin -> 'up' / 'down': a resistor on the board
    this.uartOut = {};
    this.uartIn = [];
    this.notes = [];
    this.faults = [];
    this.resets = 0;
    const ram = cfg.chip === 'attiny85' ? 0x60 : 0x100;
    this.stackEnd = Math.max(cfg.stack ?? 0, ram);         // where the variables end, or the registers
    this.noted = new Set();
    this.edges = [];                        // [pin, seconds, 1 / 0 driven or null let go]
    this.drives = {};                       // pin -> what it drives now, the same three values
    this.trace = {};
    this.want = 0;                          // seconds asked for so far
    this.t0 = 0;                            // seconds at cycle c0, since the last change of clock
    this.c0 = 0;
    this.build(null);
  }

  fault(text, key = text) {     // what the firmware did wrong, not what this simulator lacks; once for each key
    if (!this.noted.has(key)) { this.noted.add(key); this.faults.push(text); }
  }

  stack(pc) {                   // after a push, a call or an interrupt; a frame's OUTs change the pointer byte by byte
    const { SP } = this.cpu;
    if (SP >= this.stackEnd) return;
    this.fault(`the stack has grown into the firmware's variables, which end at 0x${this.stackEnd.toString(16)}: it was at `
      + `0x${SP.toString(16)} with the code at 0x${(pc * 2).toString(16)}`, 'stack');
  }

  note(text) {
    if (!this.noted.has(text)) { this.noted.add(text); this.notes.push(text); }
  }

  // the chip after a power-on, or after a watchdog reset (memory kept, everything else back to its reset value)
  build(old) {
    const { A, spec, cfg } = this;
    const cpu = this.cpu = new A.CPU(this.prog, spec.ram + (cfg.chip === 'attiny85' ? 0x60 - 0x100 : 0));
    if (old) {
      cpu.data.set(old.data.subarray(old.data.length - spec.ram), cpu.data.length - spec.ram);
      cpu.cycles = old.cycles;
    }
    this.asleep = null;
    this.edgeAt = null;
    this.resetting = false;
    this.ports = {};
    for (const [name, c] of Object.entries(spec.ports)) {
      const base = typeof c === 'string' ? A[c] : c;
      const ints = spec.int?.[name];
      this.ports[name] = new A.AVRIOPort(cpu, ints ? { ...base, externalInterrupts: ints.map(i => i && A[i]) } : base);
    }
    this.clock = new A.AVRClock(cpu, cfg.osc_hz, { CLKPR: spec.CLKPR });
    if (cfg.ckdiv8) { this.clock.prescalerValue = 8; cpu.data[spec.CLKPR] = 3; }
    this.setClock();
    this.wdt = new A.AVRWatchdog(cpu, { watchdogInterrupt: spec.wdtVector, MCUSR: spec.MCUSR, WDTCSR: spec.WDTCSR },
                                 this.clock);
    cpu.reset = () => { this.resetting = true; };
    cpu.data[spec.MCUSR] = old ? 0x08 : 0x01;           // WDRF, or PORF
    if (old) { cpu.data[spec.WDTCSR] = 0x08; this.wdt.enabledValue = true; this.wdt.resetWatchdog();
               cpu.addClockEvent(this.wdt.checkWatchdog, this.wdt.watchdogTimeout - cpu.cycles); }
    this.timers = Object.entries(spec.timers).map(([base, c]) => new A.AVRTimer(cpu, { ...A[base], ...c }));
    this.timers.forEach(t => this.fastPwm(t));
    this.timer1 = spec.timer1 ? new TinyTimer1(this) : null;
    this.eep = new A.AVREEPROM(cpu, this.eeprom, { ...A.eepromConfig, ...spec.eepromConfig });
    this.eepromTime();
    if (spec.usart) this.buildSerial();
    this.buildAdc();
    this.hooks();
    for (const p of Object.keys(this.ports)) {
      for (let i = 0; i < 8; i++) {
        const pin = `P${p}${i}`;
        this.trace[pin] ??= new PinTrace(pin);
        this.edge(pin, null);                           // a reset lets go of the pin
      }
      this.ports[p].addListener(() => this.portChanged(p));
      this.refresh(p, cpu.data[this.ports[p].portConfig.DDR], cpu.data[this.ports[p].portConfig.PORT]);
    }
  }

  eepromTime() {                // 3.4 ms for an erase and write, whatever the clock (avr8js: a count of cycles)
    if (this.eep) this.eep.config.eraseCycles = this.eep.config.writeCycles = Math.round(0.0017 * this.hz);
  }

  buildSerial() {
    const { A, spec, cpu } = this, u = spec.usart;
    this.usart = new A.AVRUSART(cpu, A.usart0Config, this.clock.frequency);
    this.usart.onByteTransmit = v => {
      if (!this.usart.txEnable) return;
      (this.uartOut[u.name] ??= []).push(v & ((1 << Math.min(this.usart.bitsPerChar, 8)) - 1));
      if (this.usart.bitsPerChar === 9) this.note('9-bit characters on the USART: the ninth bit is lost');
      this.checkBaud();
    };
    this.usart.onRxComplete = () => this.checkBaud();
    // avr8js drops every status flag on a write to UCSRA, and a received byte on a write to UCSRB
    const d = cpu.data, { UCSRA, UCSRB } = A.usart0Config, a = cpu.writeHooks[UCSRA], b = cpu.writeHooks[UCSRB];
    cpu.writeHooks[UCSRA] = (v, ...rest) => {
      const keep = d[UCSRA] & (v & 0x40 ? 0xbc : 0xfc);         // RXC, UDRE, FE, DOR, UPE; TXC goes with a 1
      a(v, ...rest);
      d[UCSRA] |= keep;
      return true;
    };
    cpu.writeHooks[UCSRB] = (v, ...rest) => {
      const full = d[UCSRA] & 0x80;
      b(v, ...rest);
      if (full && v & 0x10) cpu.setInterruptFlag(this.usart.RXC); else if (full) cpu.clearInterrupt(this.usart.RXC);
      return true;
    };
    this.spi = new A.AVRSPI(cpu, A.spiConfig, this.clock.frequency);
    this.spi.onTransfer = () => (cpu.data[this.ports.B.portConfig.PIN] & 0x10 ? 0xff : 0);
    this.twi = new A.AVRTWI(cpu, A.twiConfig, this.clock.frequency);
  }

  checkBaud() {
    const { usart } = this, baud = this.clock.frequency / (usart.multiplier * (usart.UBRR + 1));
    const near = BAUD.reduce((a, b) => (Math.abs(b - baud) < Math.abs(a - baud) ? b : a));
    if (Math.abs(near / baud - 1) > 0.045) {
      this.note(`${this.spec.usart.name} runs at ${Math.round(baud)} baud, near no standard rate: check that the chip's `
        + `clock really is ${this.clock.frequency / 1e6} MHz (sysclk_hz in the firmware's pin file sets it)`);
    }
  }

  buildAdc() {
    const { A, cpu, spec } = this, s = spec.adc;
    const adc = this.adc = new A.AVRADC(cpu, s.config ?? A.adcConfig);
    const done = adc.completeADCRead.bind(adc);
    const finish = v => {
      done(v);
      // free running: the next conversion starts by itself with the channel selected now
      if (cpu.data[s.ADCSRA] & 0x20 && cpu.data[s.ADCSRA] & 0x80 && !(cpu.data[s.ADCSRB] & 7)) {
        cpu.data[s.ADCSRA] |= 0x40;
        adc.converting = true;
        adc.onADCRead();
      }
    };
    adc.onADCRead = () => {
      const m = s.mux[cpu.data[s.ADMUX] & s.muxMask], refName = s.ref(cpu.data[s.ADMUX]);
      let ref = typeof refName === 'string' ? this.cfg[refName] : refName;
      if (ref == null) {
        this.note(refName === 'aref' ? 'the ADC measures against AREF, and no voltage is known on that pin: read as AVCC'
          : 'the ADC reference bits hold a reserved value: read as AVCC');
        ref = this.cfg.avcc;
      }
      if (!m) this.note(`the ADC channel bits hold a reserved value (${cpu.data[s.ADMUX] & s.muxMask}): read as 0`);
      if (m?.kind === TEMP) this.note('the internal temperature sensor reads a fixed 25 C');
      const at = i => this.volts[i] ?? 0;
      const v = !m ? 0 : m.kind === SINGLE ? at(m.ch) : m.kind === DIFF ? m.gain * (at(m.p) - at(m.n))
        : m.kind === FIXED ? m.v : 0.314;
      const code = Math.min(Math.max(Math.floor(v / ref * 1024 + 1e-9), 0), 1023);
      const cb = () => finish(code);
      cb.adc = true;
      cpu.addClockEvent(cb, adc.sampleCycles);
    };
    const start = cpu.writeHooks[s.ADCSRA];
    cpu.writeHooks[s.ADCSRA] = (v, was, ...rest) => {
      if (v & 0x10) { cpu.clearInterrupt(adc.ADC); v &= ~0x10; } else v |= cpu.data[s.ADCSRA] & 0x10;  // ADIF: 1 clears
      if (adc.converting && v & 0x80) v |= 0x40;                       // ADSC stays set until the conversion ends
      if (v & 0x20 && cpu.data[s.ADCSRB] & 7) this.note('the ADC started by a timer, comparator or pin (ADTS): it never starts');
      if (!start(v, was, ...rest)) cpu.data[s.ADCSRA] = v;
      return true;
    };
    const srb = cpu.writeHooks[s.ADCSRB];
    cpu.writeHooks[s.ADCSRB] = (v, ...rest) => {
      if (v & 7 && cpu.data[s.ADCSRA] & 0x20) this.note('the ADC started by a timer, comparator or pin (ADTS): it never starts');
      return srb ? srb(v, ...rest) : undefined;
    };
  }

  // in fast PWM the pin changes at the end of the matching count: high for OCR+1 of TOP+1 counts,
  // and all the time at OCR = TOP (avr8js changes it at the start: OCR counts)
  fastPwm(t) {
    const change = t.updateCompPin.bind(t);
    t.updateCompPin = (com, ch, bottom = false) => {
      if (t.timerMode !== 3 || bottom || com < 2 || !t.divider) return change(com, ch, bottom);
      if (t[`ocr${ch}`] >= t.TOP) return undefined;
      const cb = () => { if (t.timerMode === 3 && t[`comp${ch}`] === com) change(com, ch); };
      cb.owner = t;
      this.cpu.addClockEvent(cb, t.divider - (this.cpu.cycles - t.lastCycle));
      return undefined;
    };
  }

  chain(addr, fn) {
    const prev = this.cpu.writeHooks[addr];
    this.cpu.writeHooks[addr] = (v, old, a, mask) => {
      fn(v, old);
      return prev ? prev(v, old, a, mask) : undefined;
    };
  }

  hooks() {
    const { cpu, spec } = this;
    // interrupt flags: writing 1 clears that flag and leaves the others (avr8js drops them all)
    for (const reg of spec.flags) {
      const prev = cpu.writeHooks[reg];
      cpu.writeHooks[reg] = (v, old, a, mask) => {
        const keep = cpu.data[reg] & ~v;
        prev?.(v, old, a, mask);
        cpu.data[reg] = keep;
        return true;
      };
    }
    if (spec.timer1) {          // GIFR holds both INT0's flag and the pin change flag
      const prev = cpu.writeHooks[0x5a];
      cpu.writeHooks[0x5a] = (v, ...rest) => { this.ports.B.externalInts.forEach(e => e && cpu.clearInterruptByFlag(e, v));
                                               return prev(v, ...rest); };
    }
    for (const [p, port] of Object.entries(this.ports)) {
      const { DDR, PORT, PIN } = port.portConfig, d = cpu.data;
      // the level an input takes is settled before avr8js looks at it, so no pin change is seen that isn't there
      this.chain(DDR, v => this.refresh(p, v, d[PORT]));
      this.chain(PORT, v => this.refresh(p, d[DDR], v));
      const toggle = cpu.writeHooks[PIN];
      cpu.writeHooks[PIN] = (v, old, a, mask) => { this.refresh(p, d[DDR], d[PORT] ^ (v & mask)); return toggle(v, old, a, mask); };
    }
    const mcucr = cpu.writeHooks[spec.MCUCR];
    cpu.writeHooks[spec.MCUCR] = (v, ...rest) => {
      mcucr?.(v, ...rest);
      cpu.data[spec.MCUCR] = v;
      if (spec.sleep.reg !== spec.MCUCR && v & 2) this.note('interrupt vectors in the boot section (IVSEL)');
      for (const p of Object.keys(this.ports)) this.setInputs(p);
      return true;
    };
    this.chain(spec.CLKPR, () => {});
    const clkpr = cpu.writeHooks[spec.CLKPR];
    cpu.writeHooks[spec.CLKPR] = (...a) => { const r = clkpr(...a); this.setClock(); return r; };
    this.chain(spec.GTCCR, v => {
      if (v & (spec.timer1 ? 0x81 : 0x83)) this.note('resetting the timer prescalers (GTCCR): they go on as they were');
    });
    for (const [reg, used, text] of spec.gaps) this.chain(reg, v => { if (used(v)) this.note(text); });
  }

  // -- time
  now() { return this.t0 + (this.cpu.cycles - this.c0) / this.hz; }

  setClock() {
    const hz = this.clock.frequency;
    if (hz === this.hz) return;
    if (this.hz) { this.t0 = this.now(); this.c0 = this.cpu.cycles; }
    this.hz = hz;
    this.eepromTime();
    Object.values(this.trace).forEach(tr => tr.restart(tr.level));      // periods were counted in the old clock
  }

  // -- pins
  refresh(p, ddr, port) {       // the level each input pin of port p would have with these registers
    const io = this.ports[p], pud = this.cpu.data[this.spec.MCUCR] & this.spec.PUD;
    let v = 0;
    for (let i = 0; i < 8; i++) {
      const pin = `P${p}${i}`, out = this.outside[pin];
      if (out ?? ((port >> i) & 1 && !((ddr >> i) & 1) && !pud ? 1 : this.pulls[pin] === 'up' ? 1 : 0)) v |= 1 << i;
    }
    io.pinValue = v;
  }

  setInputs(p) {
    const io = this.ports[p], { DDR, PORT } = io.portConfig, d = this.cpu.data;
    this.refresh(p, d[DDR], d[PORT]);
    io.updatePinRegister(d[DDR]);
  }

  portChanged(p) {
    const io = this.ports[p], ddr = this.cpu.data[io.portConfig.DDR];
    for (let i = 0; i < 8; i++) this.edge(`P${p}${i}`, (ddr >> i) & 1 ? (io.lastValue >> i) & 1 : null);
  }

  edge(pin, level) {
    if (level === (this.drives[pin] ?? null)) return;
    const at = this.edgeAt ?? this.cpu.cycles, tr = this.trace[pin];
    this.drives[pin] = level;
    tr.edge(at, level ?? 0);
    const w = tr.wave(at);      // a timer's waveform is told by its frequency and duty, not edge by edge
    if (w && this.hz / w.period >= FLICKER_HZ && this.owner(pin)?.startsWith('timer')) return;
    if (this.edges.length < EDGES_KEEP) this.edges.push([pin, this.t0 + (at - this.c0) / this.hz, level]);
    else this.lost = (this.lost ?? 0) + 1;
  }

  owner(pin) {
    const { spec, cpu } = this;
    for (const [q, reg, shift, name] of spec.oc) if (q === pin && (cpu.data[reg] >> shift) & 3) return name;
    const t1 = this.timer1?.owner(pin);
    if (t1) return t1;
    if (this.usart && pin === spec.usart.tx && this.usart.txEnable) return `${spec.usart.name} TX`;
    if (this.usart && pin === spec.usart.rx && this.usart.rxEnable) return `${spec.usart.name} RX`;
    if (this.twi && (pin === 'PC4' || pin === 'PC5') && cpu.data[0xbc] & 4) return pin === 'PC4' ? 'twi SDA' : 'twi SCL';
    if (this.spi && cpu.data[0x4c] & 0x40 && ['PB3', 'PB4', 'PB5'].includes(pin)) {
      return { PB3: 'spi MOSI', PB4: 'spi MISO', PB5: 'spi SCK' }[pin];
    }
    return null;
  }

  // -- running
  events() {                    // everything due by now, oldest first
    const { cpu } = this;
    for (let e = cpu.nextClockEvent; e && e.cycles <= cpu.cycles && !this.resetting; e = cpu.nextClockEvent) {
      cpu.nextClockEvent = e.next;
      const cb = e.callback;
      cb();
    }
  }

  interrupt() {
    const { cpu } = this, n = cpu.nextInterrupt;
    if (n < 0 || !cpu.interruptsEnabled) return false;
    const it = cpu.pendingInterrupts[n];
    this.A.avrInterrupt(cpu, it.address);
    if (!it.constant) cpu.clearInterrupt(it);
    return true;
  }

  // may this event happen in the sleep mode the chip is in? (the others wait: their clock is stopped)
  awake(cb) {
    if (this.asleep === 0 || cb === this.wdt.checkWatchdog) return true;
    if (this.timer2Runs() && (cb === this.timers[2].count || cb.owner === this.timers[2])) return true;
    return this.asleep === 1 && !!cb.adc;
  }

  // asleep, timer 2 goes on in ADC noise reduction, and with its own crystal in power-save and extended standby
  timer2Runs() {
    return this.timers.length > 2 && (this.asleep === 1 || ((this.asleep === 3 || this.asleep === 7) && !!(this.cpu.data[0xb6] & 0x20)));
  }

  sleepUntil(end) {             // asleep: on to the next event or `end`; true when an interrupt woke it
    const { cpu } = this;
    if (this.interrupt()) { cpu.cycles += 4; return true; }
    let first = Infinity;
    for (let e = cpu.nextClockEvent; e; e = e.next) if (this.awake(e.callback)) { first = e.cycles; break; }
    const to = Math.max(Math.min(first, end), cpu.cycles), gap = to - cpu.cycles;
    if (this.asleep && gap) {   // stopped clocks: what they were counting ends that much later
      const list = [];
      for (let e = cpu.nextClockEvent; e; e = e.next) list.push(e);
      for (const e of list) if (!this.awake(e.callback)) e.cycles += gap;
      list.sort((a, b) => a.cycles - b.cycles);
      list.forEach((e, i) => { e.next = list[i + 1] ?? null; });
      cpu.nextClockEvent = list[0] ?? null;
      this.timers.forEach((t, i) => { if (!(i === 2 && this.timer2Runs())) t.lastCycle += gap; });
      this.timer1?.shift(gap);
    }
    cpu.cycles = to;
    this.events();
    if (this.resetting) return true;
    if (this.interrupt()) { cpu.cycles += 4; return true; }
    if (first === Infinity && !cpu.interruptsEnabled) this.note('the firmware sleeps with interrupts off: only a reset wakes it');
    return false;
  }

  goToSleep() {
    const { spec, cpu } = this, v = cpu.data[spec.sleep.reg];
    cpu.pc = (cpu.pc + 1) % this.prog.length;
    cpu.cycles++;
    if (!(v & spec.sleep.SE)) return;
    this.asleep = spec.sleep.mode(v);
    if (this.asleep === 1 && cpu.data[spec.adc.ADCSRA] & 0x80 && !this.adc.converting) {
      cpu.writeData(spec.adc.ADCSRA, (cpu.data[spec.adc.ADCSRA] & ~0x10) | 0x40);     // noise reduction starts one
    }
  }

  run(seconds) {
    this.want += seconds;
    const { prog } = this;
    let end = 0, hz = null;
    for (;;) {
      if (hz !== this.hz) { hz = this.hz; end = this.c0 + (this.want - this.t0) * hz - 1e-6; }
      const { cpu } = this;
      if (cpu.cycles >= end) break;
      if (this.asleep !== null) {
        if (this.sleepUntil(Math.ceil(end))) this.asleep = null;
      } else {
        const op = prog[cpu.pc];
        if (op === SLEEP) { this.goToSleep(); this.events(); } else {
          if (op === 0xffff) this.fault(`the firmware ran into empty flash at 0x${(cpu.pc * 2).toString(16)}`, 'empty');
          if (op === 0xcfff && !cpu.interruptsEnabled) this.note('the firmware sits in an endless loop with interrupts off (main returned, or it stopped on purpose)');
          const pc = cpu.pc;
          this.A.avrInstruction(cpu);
          if ((op & 0xfe0f) === PUSH || (op & 0xf000) === RCALL || (op & 0xfe0e) === CALL || op === ICALL) this.stack(pc);
          this.events();
          // the instruction after SEI or RETI always runs before the next interrupt
          if (op !== SEI && op !== RETI && this.interrupt()) { cpu.cycles += 2; this.stack(pc); }
        }
        if (cpu.pc >= prog.length) cpu.pc %= prog.length;
      }
      if (this.resetting) { 
        this.note('the watchdog reset the chip');
        if (++this.resets === 3) this.fault('the watchdog keeps resetting the chip (3 times so far)');
        this.build(cpu);
      }
      if (this.uartIn.length) this.type();
    }
  }

  // -- outside
  supply(m) {
    if (m.avcc !== undefined) this.cfg.avcc = m.avcc;
    if (m.aref !== undefined) this.cfg.aref = m.aref;
  }

  set(pins, volts) {
    for (const [pin, v] of Object.entries(pins)) {
      if (!this.ports[pin[1]]) throw new Error(`${this.cfg.chip} has no pin ${pin}`);
      if (v === null) delete this.outside[pin]; else this.outside[pin] = v ? 1 : 0;
    }
    for (const p of new Set(Object.keys(pins).map(q => q[1]))) this.setInputs(p);
    for (const [pin, v] of Object.entries(volts)) {
      const ch = this.spec.adc.pins[pin];
      if (ch === undefined) throw new Error(`${pin} has no ADC input on ${this.cfg.chip}`);
      this.volts[ch] = v;
    }
    this.events();
  }

  uart(name, bytes) {
    if (!this.usart || name !== this.spec.usart.name) throw new Error(`${this.cfg.chip} has no serial port ${name}`);
    this.uartIn.push(...bytes);
  }

  type() {                      // the next typed byte, once the firmware has read the last one
    if (!this.usart || this.usart.rxBusy || !this.usart.rxEnable || this.cpu.data[0xc0] & 0x80) return;
    if (this.usart.writeByte(this.uartIn[0]) !== false) this.uartIn.shift();
  }

  write(addr, bytes) {
    if (addr < 0x20 || addr + bytes.length > this.cpu.data.length) throw new Error(`no data memory at 0x${addr.toString(16)}`);
    bytes.forEach((b, i) => this.cpu.writeData(addr + i, b));       // as the CPU would: a register does what it does
    this.events();
  }

  read(addr, n) {
    if (addr < 0 || addr + n > this.cpu.data.length) throw new Error(`no data memory at 0x${addr.toString(16)}`);
    // as the CPU would, but for the UART's data register: looking at it must not take the byte from the firmware
    return Array.from({ length: n }, (_, i) => (this.usart && addr + i === 0xc6 ? this.usart.rxByte : this.cpu.readData(addr + i)));
  }

  snapshot() {
    const { cpu } = this, pud = cpu.data[this.spec.MCUCR] & this.spec.PUD, pins = {};
    for (const pin of this.cfg.pins) {
      const io = this.ports[pin[1]], i = Number(pin.slice(2));
      if (!io || Number.isNaN(i)) continue;             // ADC6, ADC7: analog only
      const { DDR, PORT, PIN } = io.portConfig, tr = this.trace[pin], bit = r => (cpu.data[r] >> i) & 1;
      const af = this.owner(pin), q = pins[pin] = { oe: bit(DDR), level: bit(PIN), pull: null };
      if (!q.oe && bit(PORT) && !pud) q.pull = 'up';
      if (af) q.af = af;
      if (af?.endsWith(' TX')) { q.oe = 1; q.level = 1; q.pull = null; }        // an idle line: the bytes come as text
      if (af?.endsWith(' RX')) q.oe = 0;
      if (af?.startsWith('twi')) q.oe = 0;
      if (tr.last !== null) q.since = this.t0 + (tr.last - this.c0) / this.hz;
      const w = q.oe && tr.wave(cpu.cycles);
      if (w) { q.hz = this.hz / w.period; q.duty = w.duty; }
    }
    if (this.lost) this.note('more pin changes in one step than are listed: LED times and decoded data can have gaps');
    const out = { t: this.now(), hz: this.hz, pins, edges: this.edges, uart: this.uartOut, notes: this.notes, faults: this.faults };
    if (this.asleep !== null) out.asleep = this.asleep;
    this.edges = []; this.uartOut = {}; this.notes = []; this.faults = []; this.lost = 0;
    return out;
  }
}

export const create = cfg => new Avr(cfg);
