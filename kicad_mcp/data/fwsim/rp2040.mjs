// RP2040 on rp2040js (MIT, https://github.com/wokwi/rp2040js), with a boot ROM of our own (rp2040_rom.mjs).
// rp2040js runs core 0 and most peripherals. Added or replaced here, because it leaves them out or does them
// differently from the chip: pins read back what drives them and what pulls them, the PWM slices, PIO state
// machines on the virtual clock with their divider and delays (its own run on wall time), UART bytes that take
// their time, DMA transfers when their request comes, the ADC in volts with a working round robin, clk_sys as set by the firmware, and a watchdog reset.
// What still isn't modelled is reported when the firmware uses it.
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';
import { PinTrace } from './pins.mjs';
import { completeBlocks } from './rp2040_blocks.mjs';
import { paceDma } from './rp2040_dma.mjs';
import { Slice } from './rp2040_pwm.mjs';
import { UsbPort } from './rp2040_usb.mjs';
import { BootRom, bootable } from './rp2040_rom.mjs';

const FLICKER_HZ = 60;      // a PWM output faster than this is a waveform, not separate events
const EDGES_KEEP = 4000;    // edges reported per run and pin: a fast one doesn't push out the others
const PINS = 30, FLASH = 0x10000000, XIP_REGISTERS = 0x14000000, SRAM = 0x20000000;
const WATCHDOG = 0x40058, SSI = 0x18000, IO_QSPI = 0x40018, IO_BANK0 = 0x40014, QSPI_SS_CTRL = 0x0c;
const FUNCTION = { 1: 'spi', 2: 'uart', 3: 'i2c', 4: 'pwm', 6: 'pio0', 7: 'pio1', 8: 'clock', 9: 'usb' };
const TX_FIFO = 32;
const NOTES_KEEP = 100;
const RAM_END = SRAM + 264 * 1024;
// what the chip has at an address, whether rp2040js does or not: ROM, flash and its controls, RAM and its other
// view, peripherals, SIO, the core's own. Anywhere else an access is a bus error
const SOMETHING = [[0, 0x4000], [0x10000000, 0x16000000], [0x18000000, 0x19000000], [SRAM, RAM_END], [0x21000000, 0x21040000],
  [0x40000000, 0x40070000], [0x50000000, 0x50500000], [0xd0000000, 0xd0001000], [0xe0000000, 0xe0010000]];
// registers rp2040js hasn't got and whose absence changes nothing for the firmware: oscillator, regulator and bus
// settings, the I2C's DMA and hold time, the flash cache's controls
const HARMLESS = /^(ROSC_BASE|VREG_AND_CHIP_RESET_BASE|IO_QSPI_BASE|PSM_BASE|BUSCTRL_BASE|XOSC_BASE|SSI) |^I2C\d .*(0x88|IC_SDA_HOLD)|address: 1400[0-3]0/;
const MISSING = {       // what a peripheral that is only partly there means for the firmware
  RTC_BASE: 'the alarm of the real-time clock: it never fires (the clock itself counts)',
};

class Rp2040 {
  constructor(cfg, lib) {
    this.cfg = cfg; this.lib = lib;
    this.want = 0;                              // virtual seconds asked for
    this.outside = {}; this.pulls = cfg.pulls ?? {}; this.volts = [null, null, null, null];     // null: nobody said
    this.vref = cfg.aref ?? cfg.avcc;
    this.edges = []; this.lost = 0; this.uartOut = {}; this.notes = []; this.faults = []; this.resets = 0; this.noted = new Set();
    this.trace = Array.from({ length: PINS }, (_, i) => new PinTrace(`GPIO${i}`));
    this.listed = Array(2 * PINS).fill(0);      // each pin's steady edges are counted apart from its others
    this.state = Array(PINS).fill(null);        // the pin as last seen: {oe, level, pull, af}
    this.changed = Array(PINS).fill(0);
    this.base = 0;                              // nanoseconds before the last reset
    this.uartIn = { uart0: [], uart1: [] };
    this.build(null);
  }

  fault(text, key = text) {     // what the firmware did wrong, not what this simulator lacks; once for each key
    if (!this.noted.has(key)) { this.noted.add(key); this.faults.push(text); }
  }

  // where the chip takes a HardFault: its default handler never returns, so the core stops here (a watchdog still runs)
  crash(what) {
    const ch = this.rp.dma.moving;
    if (ch) {
      if (ch.failed) return;
      ch.failed = true;
      this.fault(`DMA channel ${ch.index} ${what.replace(/,$/, '')}: the chip stops the channel with a bus error, and so does this`);
      return;
    }
    if (this.stopped) return;
    this.stopped = true;
    this.fault(`the firmware ${what} at 0x${(this.at >>> 0).toString(16)}: the chip takes a HardFault there, and the core stops here`);
  }

  note(text) {
    if (this.noted.size >= NOTES_KEEP) text = 'more than is listed here: the rest of what the firmware used is left out';
    if (!this.noted.has(text)) { this.noted.add(text); this.notes.push(text); }
  }

  now() { return this.base + this.clock.nanos; }

  // ------------------------------------------------------------------ the chip
  build(old) {
    const { RP2040, SimulationClock } = this.lib;
    if (old) this.base += this.clock.nanos;
    const clock = this.clock = new SimulationClock();
    const rp = this.rp = new RP2040(clock);
    rp.logger = { debug() {}, info() {}, warn: (who, m) => this.warned(who, m), error: (who, m) => this.warned(who, m) };
    this.busy = 0;                              // nanoseconds the core still spends in a boot ROM function
    this.stopped = false;                       // the core does nothing more until a reset
    const rom = new BootRom({ rp, wait: s => { this.busy += s * 1e9; }, stop: text => { this.stopped = true; this.note(text); } });
    if (old) rp.flash.set(old.flash);
    else for (const s of this.cfg.segments) {
      const data = Buffer.from(s.b64, 'base64');
      if (s.addr >= FLASH && s.addr + data.length <= FLASH + rp.flash.length) rp.flash.set(data, s.addr - FLASH);
      else throw new Error(`the firmware has a part at 0x${s.addr.toString(16)}, outside the flash: build it to run from flash`);
    }
    if (!bootable(rp.flash)) throw new Error('the firmware has no valid second-stage boot loader at the start of the flash: the chip would not start it');
    if (old) {
      rp.sram.set(old.sram);                    // a watchdog reset leaves RAM and its own scratch registers
      const w = rp.peripherals[WATCHDOG], o = old.peripherals[WATCHDOG];
      w.scratchData.set(o.scratchData);
      w.reason = o.reason;
      if (o.scratchData[4] === 0xb007c0d3) this.note('a watchdog reboot into an address: the chip starts from flash instead');
    }
    rp.core.reset();
    rp.core.PC = FLASH;                         // the second-stage loader, where the boot ROM goes with a valid flash
    rp.core.onBreak = null;
    rp.onBreak = () => {
      const at = rp.core.PC - rp.core.breakRewind;
      if (at < 0x4000 && rom.call(at, rp.core)) return;
      if (at < 0x4000) { this.stopped = true; this.fault(`the firmware jumped into the boot ROM at 0x${at.toString(16)}, where this one has nothing`); return; }
      if (rp.readUint16(at) >>> 8 !== 0xbe) { this.crash('ran something that is no instruction'); return; }       // UDF: not BKPT
      this.stopped = true;
      this.note('the firmware stopped at a breakpoint instruction (the SDK ends there after panic() or exit)');
    };
    const { ppb } = rp, ppbWrite = ppb.writeUint32.bind(ppb);
    ppb.writeUint32 = (offset, value) => {      // SCB AIRCR.SYSRESETREQ
      if (offset === 0xd0c && value >>> 16 === 0x05fa) { if (value & 4) { this.resetting = true; this.why = 'the firmware'; } } else ppbWrite(offset, value);
    };
    const dog = rp.peripherals[WATCHDOG];
    dog.onWatchdogTrigger = () => { this.resetting = true; this.why = 'the watchdog'; dog.alarm.enable = false; };     // it would fire for ever
    rp.addClockListener(() => { for (const t of this.trace) t.restart(t.level); });
    rp.pwm.channels.forEach((c, i) => {
      for (const a of [c.alarmA, c.alarmB, c.alarmBottom]) a.enable = false;
      rp.pwm.channels[i] = new Slice(rp, c);
    });
    rp.pwm.gpioOnInput = pin => {
      for (const s of rp.pwm.channels) if (s.pinsB.includes(pin)) s.gpioBChanged();
    };
    this.buildFaults();
    completeBlocks(rp, clock, text => this.note(text));
    paceDma(rp, text => this.note(text));
    this.buildAdc();
    this.buildPio();
    this.buildSerial();
    this.buildGaps();
    for (let i = 0; i < PINS; i++) {
      rp.gpio[i].addListener(() => this.pinChanged(i));
      this.trace[i].restart(0);
      this.pinChanged(i);
    }
  }

  warned(who, message) {
    if (HARMLESS.test(`${who} ${message}`)) return;
    if (MISSING[who]) { this.note(MISSING[who]); return; }
    const where = /(?:invalid memory|undefined) address: ([0-9a-f]+)$/.exec(message), a = where && parseInt(where[1], 16);
    if (where && !SOMETHING.some(([from, to]) => a >= from && a < to)) this.crash(`used the address 0x${where[1]}, where nothing is,`);
    else if (where) this.note(`the address 0x${where[1]}, where the chip has something and rp2040js nothing`);
    else if (/not implemented yet/.test(message)) this.crash('ran something that is no instruction');
    else if (/^Opcode/.test(message) && this.stopped) return;
    else this.note(`a register rp2040js hasn't got (${who}: ${message.replace(/: 0x-?[0-9a-f]+$/, '')})`);
  }

  // ------------------------------------------------------------------ accesses the chip refuses
  buildFaults() {
    const { rp } = this;
    for (const [size, name] of [[4, 'readUint32'], [2, 'readUint16'], [4, 'writeUint32'], [2, 'writeUint16'], [1, 'writeUint8']]) {
      const go = rp[name].bind(rp), writes = name.startsWith('w'), odd = size - 1;
      rp[name] = (address, value) => {
        if (address & odd) this.crash(`${writes ? 'wrote' : 'read'} ${size} bytes at the odd address 0x${(address >>> 0).toString(16)},`);
        else if (writes && address >>> 0 < 0x4000) this.fault(`the firmware wrote to the boot ROM (0x${(address >>> 0).toString(16)}, a null pointer?): nothing is changed`, 'rom');
        else if (writes && address >>> 0 >= FLASH && address >>> 0 < XIP_REGISTERS) {
          if (size === 4 && !value && address >>> 0 < FLASH + 0x1000000) return 0;           // the SDK's way to drop a cache line
          this.fault(`the firmware wrote to the flash's address 0x${(address >>> 0).toString(16)} as if it were RAM: nothing is changed`, 'xip');
        } else return go(address, value);
        return 0;
      };
    }
  }

  // ------------------------------------------------------------------ analog inputs
  buildAdc() {
    const { adc } = this.rp, AINSEL = 12, chip = this;
    adc.onADCRead = ch => {
      adc.currentChannel = ch;
      const v = ch < 4 ? this.pinVolts(ch) : adc.cs & 2 ? 0.706 : 0;    // the temperature sensor at 27 degrees C
      if (ch === 4) this.note('the temperature sensor: always 27 degrees C');
      if (ch > 4) this.note(`ADC input ${ch}, which the chip doesn't have`);
      adc.channelValues[ch] = Math.max(0, Math.min(4095, Math.floor(v / chip.vref * 4096)));
      adc.sampleAlarm.schedule(adc.conversionNanos());
    };
    Object.defineProperty(adc, 'activeChannel', {       // set only after a conversion: the round robin's next input
      get() { return (this.cs >> AINSEL) & 7; },
      set() {
        const mask = (this.cs >> 16) & 31;
        let ch = this.activeChannel;
        for (let i = 0; i < 5; i++) { ch = (ch + 1) % 5; if (mask & (1 << ch)) break; }
        this.cs = (this.cs & ~(7 << AINSEL)) | (ch << AINSEL);
      },
    });
    const write = adc.writeUint32.bind(adc), read = adc.readUint32.bind(adc);
    adc.writeUint32 = (offset, value) => { write(offset, value); if (offset === 0) adc.cs &= ~4; };      // START_ONCE clears itself
    adc.readUint32 = offset => { const v = read(offset); if (offset === 0x0c) adc.checkInterrupts(); return v; };
  }

  // the volts at an ADC pin: the chip's own output, else what the board puts there, else a level or a pull
  pinVolts(ch) {
    const s = this.look(26 + ch);
    return !s.oe && this.volts[ch] !== null ? this.volts[ch] : s.level * this.vref;
  }

  // ------------------------------------------------------------------ PIO, on the virtual clock
  buildPio() {
    const { rp, clock } = this;
    for (const pio of rp.pio) {
      const alarms = [];
      const cycle = m => ((m.clockDivInt || 65536) + m.clockDivFrac / 256) * 1e9 / rp.clkSys;
      const later = (m, i, cycles) => alarms[i].schedule(cycles * cycle(m));
      // `here: jmp x-- here` is passed in one go: counting holds what the counter really is until then
      const counting = [];
      const ahead = (m, i, cycles) => {
        const op = pio.instructions[m.pc], reg = op >>> 13 ? null : { 2: 'x', 4: 'y' }[op >> 5 & 7];
        if (!reg || (op & 31) !== m.pc || m.sidesetCount || m[reg] < 4) { later(m, i, cycles); return; }
        const each = 1 + (op >> 8 & 31), from = m[reg];
        counting[i] = { reg, from, at: clock.nanos + cycles * cycle(m), each: each * cycle(m) };
        m[reg] = 0;
        later(m, i, cycles + from * each);
      };
      const settle = () => counting.forEach((c, i) => {
        if (!c) return;
        const done = clock.nanos < c.at ? 0 : Math.min(c.from, Math.floor((clock.nanos - c.at) / c.each) + 1);
        pio.machines[i][c.reg] = c.from - done;
        alarms[i].schedule(Math.max(0, c.at + done * c.each - clock.nanos));
        counting[i] = null;
      });
      rp.addClockListener(settle);
      pio.machines.forEach((m, i) => {
        alarms[i] = clock.createAlarm(() => {
          counting[i] = null;
          if (!m.enabled || m.waiting) return;
          const before = m.cycles;
          m.step();
          pio.checkChangedPins();
          if (!m.waiting) ahead(m, i, Math.max(1, m.cycles - before));
        });
        const check = m.checkWait.bind(m);
        m.checkWait = () => {                   // a stalled machine goes on when its FIFO, pin or flag changes
          if (m.frozen) return;                 // switched off while it waited: it goes on when it is switched on again
          const was = m.waiting, before = m.cycles;
          check();
          if (was && !m.waiting && m.enabled) later(m, i, Math.max(1, m.cycles - before));
        };
      });
      pio.run = () => {};
      const write = pio.writeUint32.bind(pio);
      pio.writeUint32 = (offset, value) => {
        if (offset < 0x10 || offset >= 0x48) settle();          // not for what goes into a FIFO
        const was = pio.machines.map(m => m.enabled);
        write(offset, value);
        pio.checkChangedPins();
        pio.machines.forEach((m, i) => {
          if (m.enabled || offset === 0xd8 + 24 * i) m.frozen = false;
          else if (was[i]) m.frozen = m.waiting;
          if (m.enabled && !was[i]) { if (m.waiting) m.checkWait(); if (!m.waiting) later(m, i, 1); }
          if (!m.enabled) alarms[i].cancel();
        });
      };
      for (const m of pio.machines) m.clkDivRestart = () => {};          // the divider's phase: it starts with the machine
    }
  }

  // ------------------------------------------------------------------ serial ports
  buildSerial() {
    const { rp, clock } = this;
    rp.uart.forEach((u, i) => {
      const name = `uart${i}`, queue = [];
      const byteTime = () => {
        const lcr = u.lineCtrlRegister, bits = 1 + (((lcr >> 5) & 3) + 5) + (lcr & 2 ? 1 : 0) + (lcr & 8 ? 2 : 1);
        return bits * 1e9 / (u.baudDivider ? rp.clkPeri / (16 * u.baudDivider) : 115200);
      };
      const sent = clock.createAlarm(() => {
        const b = queue.shift() & (1 << u.wordLength) - 1;
        if (tx()) (this.uartOut[name] ??= []).push(b);
        else this.note(`${name} sends, but no pin is set to its TX: the text goes nowhere`);
        if (u.ctrlRegister & 0x80) u.feedByte(b);                                   // loopback
        if (queue.length) sent.schedule(byteTime());
        u.checkInterrupts();
        level();
      });
      const tx = () => rp.gpio.some((g, p) => g.functionSelect === 2 && p % 4 === 0 && ((p + 4) >> 3 & 1) === i);
      u.drop = () => { sent.cancel(); queue.length = 0; u.rxFIFO.reset(); u.interruptStatus = 0; };
      const depth = () => (u.lineCtrlRegister & 0x10 ? TX_FIFO : 1) + 1;            // and the shift register
      const kept = { 0x34: 0x12, 0x48: 0 };      // FIFO levels (each byte interrupts at once here) and DMA enables
      const level = () => {                      // the requests to the DMA: room to send, something received
        const { tx, rx } = u.dreq, on = kept[0x48];
        if (on & 2 && u.enabled && queue.length < depth()) rp.dma.setDREQ(tx); else rp.dma.clearDREQ(tx);
        if (on & 1 && !u.rxFIFO.empty) rp.dma.setDREQ(rx); else rp.dma.clearDREQ(rx);
      };
      u.onByte = b => {
        if (queue.length >= depth()) { this.note(`${name}: a byte written while the transmit FIFO is full is lost`); return; }
        queue.push(b);
        if (queue.length === 1) { this.checkBaud(name, u); sent.schedule(byteTime()); }
        level();
      };
      Object.defineProperty(u, 'flags', { get: () => (u.rxFIFO.full ? 0x40 : 0) | (u.rxFIFO.empty ? 0x10 : 0)
        | (queue.length >= depth() ? 0x20 : 0) | (queue.length <= 1 ? 0x80 : 0) | (queue.length ? 8 : 0) });
      u.checkInterrupts = () => {               // TX: at most half the FIFO left (the reset level)
        if (queue.length <= (u.lineCtrlRegister & 0x10 ? TX_FIFO / 2 + 1 : 1)) u.interruptStatus |= 0x20;
        else u.interruptStatus &= ~0x20;
        rp.setInterrupt(u.irq, !!(u.interruptStatus & u.interruptMask));
      };
      const read = u.readUint32.bind(u), write = u.writeUint32.bind(u);
      u.readUint32 = offset => {
        const v = kept[offset] ?? read(offset);
        if (offset === 0) level();
        return v;
      };
      u.writeUint32 = (offset, value) => { if (offset in kept) kept[offset] = value; else write(offset, value); level(); };
      const typed = clock.createAlarm(() => {
        const q = this.uartIn[name];
        if (!q.length) return;
        if (!u.rxEnabled || !u.enabled) this.note(`${name}: bytes typed while its receiver is off are lost`);
        else if (u.rxFIFO.full) this.note(`${name}: bytes typed faster than the firmware reads them are lost`);
        else { u.feedByte(q[0] & (1 << u.wordLength) - 1); level(); }
        q.shift();
        if (q.length) typed.schedule(byteTime());
      });
      (this.typeNow ??= {})[name] = () => typed.schedule(byteTime());
      if (this.uartIn[name].length) this.typeNow[name]();
    });
  }

  checkBaud(name, u) {
    const baud = rp => rp.clkPeri / (16 * u.baudDivider);
    const hz = baud(this.rp), std = [1200, 2400, 4800, 9600, 19200, 31250, 38400, 57600, 115200, 230400, 460800, 921600, 1e6];
    const near = std.reduce((a, b) => (Math.abs(b - hz) < Math.abs(a - hz) ? b : a));
    if (Math.abs(near / hz - 1) > 0.03) this.note(`${name} at ${Math.round(hz)} baud, not a usual rate: bytes still pass here`);
  }

  // ------------------------------------------------------------------ what isn't there
  buildGaps() {
    const { rp } = this;
    rp.i2c.forEach((b, i) => {
      b.onConnect = () => {
        this.note(`I2C${i}: no part answers on this simulator, every address is refused (NACK)`);
        b.completeConnect(false);
      };
    });
    rp.spi.forEach((s, i) => {
      s.onTransmit = () => {
        this.note(`SPI${i}: no part answers on this simulator, what is read is 0, and no waveform reaches the pins`);
        this.clock.createAlarm(() => s.completeTransmit(0)).schedule(s.dataBits * 1e9 / (s.clockFrequency || rp.clkPeri / 2));
      };
    });
    const { clock } = this, { sio } = rp, write = sio.writeUint32.bind(sio), read = sio.readUint32.bind(sio);
    const core1 = () => this.note('the second core: it never starts, and firmware that starts it waits for its answer for ever');
    sio.writeUint32 = (offset, value) => { if (offset === 0x54 || offset === 0x50) core1(); else write(offset, value); };
    // FIFO_ST: room to write, nothing to read
    sio.readUint32 = offset => (offset === 0x50 ? 2 : offset === 0x58 ? 0 : offset === 8 ? (this.flashSelected() ? 0x3c : 0x3e) : read(offset));     // GPIO_HI_IN: BOOTSEL not pressed
    const io = rp.peripherals[IO_BANK0], set = io.writeUint32.bind(io);
    io.writeUint32 = (offset, value) => {
      set(offset, value);
      const pin = offset >> 3;
      if (offset & 4 && (value & 31) === 8 && [21, 23, 24, 25].includes(pin)) this.note(`a clock put out on GPIO${pin}: the pin shows no waveform`);
    };
    this.buildFlash();
    this.port = new UsbPort(rp, text => this.note(text));
    rp.usbCtrl.drop = () => this.port.drop();
    rp.usbCtrl.onUSBEnabled = () => this.host || this.note('USB: no host is connected, so a USB serial port or device never enumerates '
      + '(bench_open with usbip offers it to a Linux computer)');
    if (this.host) this.host.plugInto(this.port, clock);
  }

  // The flash chip on the QSPI bus, for the commands the SDK sends by hand (its unique ID): the chip select is
  // forced low, and each byte written to the SSI brings one back.
  buildFlash() {
    const { rp } = this, ssi = rp.peripherals[SSI], cs = rp.peripherals[IO_QSPI];
    const write = ssi.writeUint32.bind(ssi), read = ssi.readUint32.bind(ssi), select = cs.writeUint32Atomic.bind(cs);
    let sent = [], back = [], ctrl = 0;
    const low = this.flashSelected = () => ((ctrl >> 8) & 3) === 2;
    const answer = () => {
      if (sent[0] === 5) return 0;                                                   // status: not busy
      if (sent[0] === 0x4b) return sent.length > 5 ? 0xb0 + sent.length - 6 : 0;     // unique ID: b0 b1 .. b7
      if (sent.length === 1) this.note(`the flash command 0x${sent[0].toString(16)} sent by hand: it does nothing`);
      return 0xff;
    };
    cs.writeUint32Atomic = (offset, value, type) => {
      select(offset, value, type);
      if (offset !== QSPI_SS_CTRL) return;
      ctrl = [value, ctrl ^ value, ctrl | value, ctrl & ~value][type] >>> 0;
      sent = []; back = [];
    };
    cs.readUint32 = offset => (offset === QSPI_SS_CTRL ? ctrl : 0);
    ssi.writeUint32 = (offset, value) => {
      if (offset === 0x60 && low()) { sent.push(value & 0xff); back.push(answer()); } else write(offset, value);
    };
    ssi.readUint32 = offset => {
      if (!low()) return read(offset);
      return offset === 0x28 ? 6 | (back.length ? 8 : 0) : offset === 0x24 ? back.length : offset === 0x60 ? back.shift() ?? 0 : read(offset);
    };
  }

  // ------------------------------------------------------------------ pins
  owner(i) {
    const f = this.rp.gpio[i].functionSelect;
    if (f === 2) return `uart${((i + 4) >> 3) & 1} ${['TX', 'RX', 'CTS', 'RTS'][i & 3]}`;
    if (f === 4) return `pwm${(i >> 1) & 7} ${i & 1 ? 'B' : 'A'}`;
    return FUNCTION[f] ?? null;
  }

  // the level a pin has: what drives it, else what is outside, else the chip's own pulls, else the board's
  look(i) {
    const g = this.rp.gpio[i], af = this.owner(i), name = `GPIO${i}`;
    let oe = g.outputEnable && !g.outputDisable, level = g.outputValue ? 1 : 0;
    if (af?.endsWith(' TX')) { oe = true; level = 1; }          // an idle line: the bytes come as text
    const pull = oe ? null : g.pullupEnabled && !g.pulldownEnabled ? 'up' : g.pulldownEnabled && !g.pullupEnabled ? 'down'
      : g.pullupEnabled ? 'keep' : null;
    if (!oe) {
      const board = this.pulls[name];
      level = this.outside[name] ?? (board ? Number(board === 'up') : pull === 'keep' ? this.trace[i].level : Number(pull === 'up'));
    }
    return { oe, level, pull, af };
  }

  pinChanged(i) {
    const g = this.rp.gpio[i], was = this.state[i], s = this.state[i] = this.look(i);
    if (g.rawInputValue !== !!s.level) g.setInputValue(!!s.level);
    if (was && was.oe === s.oe && was.level === s.level && was.af === s.af) return;
    const tr = this.trace[i], t = this.now();
    if (!was || was.oe !== s.oe || was.af !== s.af) tr.restart(s.level);
    else tr.edge(t * this.rp.clkSys / 1e9, s.level);
    this.changed[i] = t;
    // a waveform is told by its frequency and duty; what PIO sends may be data that looks like one for a while
    const w = s.oe && tr.wave(t * this.rp.clkSys / 1e9), wave = w && this.rp.clkSys / w.period >= FLICKER_HZ;
    if (wave && s.af?.startsWith('pwm')) return;
    if (++this.listed[wave ? i + PINS : i] <= EDGES_KEEP) this.edges.push([`GPIO${i}`, t / 1e9, s.oe ? s.level : null]);
    else if (!wave) this.lost++;                // a steady waveform's own edges can go unlisted: hz and duty tell it
  }

  // ------------------------------------------------------------------ commands
  run(seconds) {
    this.want += seconds;
    const target = Math.round(this.want * 1e9);
    for (;;) {
      const { clock, rp } = this, end = target - this.base;
      if (clock.nanos >= end) break;
      if (this.busy > 0 || this.stopped) {
        const step = Math.min(this.stopped ? Infinity : this.busy, end - clock.nanos);
        this.busy -= step;
        clock.tick(step);
      } else if (rp.core.waiting) {
        const next = clock.nextAlarm ? clock.nextAlarm.nanos : Infinity;
        clock.tick(Math.max(0, Math.min(next, end) - clock.nanos));
      } else {
        const pc = this.at = rp.core.PC;
        if (pc >= 0x4000 && (pc < FLASH || (pc >= 0x16000000 && pc < SRAM) || (pc >= RAM_END && (pc < 0x21000000 || pc >= 0x21040000)))) {
          this.crash('jumped to an address with no code,');
          continue;
        }
        clock.tick(rp.core.executeInstruction() * 1e9 / rp.clkSys);
      }
      if (this.resetting) { this.resetting = false; 
        this.note(`${this.why} reset the chip`);
        if (++this.resets === 3) this.note(`the firmware was reset 3 times so far, by ${this.why}: is it meant to?`);
         this.build(rp); }
    }
  }

  // a USB/IP server takes the host's place (usbip.mjs)
  usb(host) { this.host = host; host.plugInto(this.port, this.clock); }

  supply(m) { this.vref = m.aref ?? m.avcc; }

  set(pins, volts) {
    for (const [pin, v] of Object.entries(pins)) {
      const i = this.pin(pin);
      if (v === null) delete this.outside[pin]; else this.outside[pin] = v ? 1 : 0;
      this.pinChanged(i);
    }
    for (const [pin, v] of Object.entries(volts)) {
      const i = this.pin(pin) - 26;
      if (i < 0) throw new Error(`${pin} has no ADC input on rp2040`);
      this.volts[i] = v;
    }
  }

  pin(name) {
    const m = /^GPIO(\d+)$/.exec(name);
    if (!m || Number(m[1]) >= PINS) throw new Error(`rp2040 has no pin ${name}`);
    return Number(m[1]);
  }

  uart(name, bytes) {
    if (!this.uartIn[name]) throw new Error(`rp2040 has no serial port ${name}`);
    const idle = !this.uartIn[name].length;
    this.uartIn[name].push(...bytes);
    if (idle) this.typeNow[name]();
  }

  write(addr, bytes) { bytes.forEach((b, i) => this.rp.writeUint8(this.ram(addr + i), b)); }
  read(addr, n) { return Array.from({ length: n }, (_, i) => this.rp.readUint8(this.ram(addr + i, true))); }

  ram(a, reading) {
    if (a >= SRAM && a < SRAM + this.rp.sram.length) return a;
    if (reading && a >= FLASH && a < FLASH + this.rp.flash.length) return a;
    throw new Error(`0x${a.toString(16)} is not in the RAM${reading ? ' or flash' : ''}`);
  }

  pinStates() {
    const pins = {}, hz = this.rp.clkSys, at = this.now() * hz / 1e9;
    for (const name of this.cfg.pins) {
      const i = this.pin(name), s = this.state[i] = this.look(i), tr = this.trace[i];
      const q = pins[name] = { oe: s.oe ? 1 : 0, level: s.level, pull: s.pull === 'keep' ? null : s.pull };
      if (s.af) q.af = s.af;
      q.since = this.changed[i] / 1e9;
      const w = s.oe && tr.wave(at);
      if (w) { q.hz = hz / w.period; q.duty = w.duty; }
    }
    return pins;
  }

  snapshot() {
    const pins = this.pinStates(), hz = this.rp.clkSys;
    if (this.lost) this.note('more pin changes in one step than are listed: LED times and decoded data can have gaps');
    const out = { t: this.now() / 1e9, hz, pins, edges: this.edges, uart: this.uartOut, notes: this.notes, faults: this.faults };
    this.edges = []; this.uartOut = {}; this.notes = []; this.faults = []; this.lost = 0; this.listed.fill(0);
    return out;
  }
}

export async function create(cfg) {
  const esm = join(cfg.lib, 'dist', 'esm');
  const load = f => import(pathToFileURL(join(esm, f)).href);
  const [{ RP2040 }, { SimulationClock }, { IRQ }] = await Promise.all([load('rp2040.js'), load(join('clock', 'simulation-clock.js')), load('irq.js')]);
  return new Rp2040(cfg, { RP2040, SimulationClock, IRQ });
}
