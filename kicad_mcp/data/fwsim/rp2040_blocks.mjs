// Parts of RP2040 peripherals that rp2040js leaves out and firmware relies on: resetting one block, joined PIO FIFOs,
// clk_adc, SysTick on the 1 us tick, the oscillator's random bit, the pads' reset value. Reset values and bit positions
// from the Pico SDK's hardware_regs. What stays missing is noted when it is used.
const RESETS = 0x4000c, CLOCKS = 0x40008, XOSC = 0x40024, ROSC = 0x40060;
const EDGES = 0xc, PAD_RESET = 0x56, DORMANT = 0x636f6d61, ADC_CLOCKS = 96;
const NAMES = ['ADC', 'BUSCTRL', 'DMA', 'I2C0', 'I2C1', 'IO_BANK0', 'IO_QSPI', 'JTAG', 'PADS_BANK0', 'PADS_QSPI', 'PIO0', 'PIO1',
  'PLL_SYS', 'PLL_USB', 'PWM', 'RTC', 'SPI0', 'SPI1', 'SYSCFG', 'SYSINFO', 'TBMAN', 'TIMER', 'UART0', 'UART1', 'USBCTRL'];
// blocks whose registers this doesn't put back: said if the firmware had set them before
const KEPT = { DMA: 0x50000, I2C0: 0x40044, I2C1: 0x40048, RTC: 0x4005c, SPI0: 0x4003c, SPI1: 0x40040, TIMER: 0x40054 };

export function completeBlocks(rp, clock, note) {
  resets(rp, note);
  pads(rp);
  adcClock(rp);
  frequencyCounter(rp, clock);
  systick(rp);
  oscillators(rp, note);
  rp.pio.forEach(joinedFifos);
}

function pads(rp) {
  for (const g of rp.gpio) { g.padValue = PAD_RESET; g.ctrl = 0x1f; g.refreshInput(); }
}

function resets(rp, note) {
  const block = rp.peripherals[RESETS], write = block.writeUint32.bind(block), read = block.readUint32.bind(block);
  const used = new Set();
  for (const [name, at] of Object.entries(KEPT)) {
    const p = rp.peripherals[at];
    if (!p) continue;
    const go = p.writeUint32Atomic.bind(p);
    p.writeUint32Atomic = (...a) => { used.add(name); go(...a); };
  }
  let held = 0;
  const all = (p, list) => { for (const [offset, value] of list) p.writeUint32(offset, value); };
  const put = {
    ADC: () => { const { adc } = rp; adc.fifo.reset(); adc.fcs = adc.result = 0; all(adc, [[0, 0], [8, 0], [0x10, 0], [0x18, 0], [0x1c, 0]]); },
    IO_BANK0: () => {
      for (const g of rp.gpio) { g.ctrl = 0x1f; g.irqEnableMask = g.irqForceMask = 0; g.checkForUpdates(); g.updateIRQValue(EDGES); }
      rp.updateIOInterrupt();
    },
    PADS_BANK0: () => { for (const g of rp.gpio) { g.padValue = PAD_RESET; g.checkForUpdates(); g.refreshInput(); } },
    USBCTRL: () => rp.usbCtrl.drop?.(),
    PWM: () => { rp.pwm.writeUint32(0xa8, 0); for (const s of rp.pwm.channels) s.reset(); all(rp.pwm, [[0xa4, 0xff], [0xac, 0]]); },
  };
  for (const i of [0, 1]) {
    put[`UART${i}`] = () => { rp.uart[i].drop(); all(rp.uart[i], [[0x24, 0], [0x28, 0], [0x2c, 0], [0x30, 0x300], [0x34, 0x12], [0x38, 0], [0x48, 0]]); };
    put[`PIO${i}`] = () => {
      const p = rp.pio[i];
      p.writeUint32(0, 0);
      for (let m = 0; m < 4; m++) all(p, [[0xc8 + 24 * m, 0x10000], [0xcc + 24 * m, 0x1f000], [0xd0 + 24 * m, 0xc0000], [0xdc + 24 * m, 0x14000000]]);
      for (let a = 0; a < 32; a++) p.writeUint32(0x48 + 4 * a, 0);
      for (const m of p.machines) { m.txFIFO.reset(); m.rxFIFO.reset(); }
      p.irq = p.fdebug = p.txStall = p.rxStall = 0;
      all(p, [[0x12c, 0], [0x130, 0], [0x138, 0], [0x13c, 0]]);
    };
  }
  block.writeUint32 = (offset, value) => {
    write(offset, value);
    if (offset) return;
    const went = value & ~held;
    held = value & 0x1ffffff;
    NAMES.forEach((name, bit) => {
      if (!(went >> bit & 1)) return;
      if (put[name]) put[name]();
      else if (used.delete(name)) note(`a reset of ${name} alone: its registers keep what they had`);
    });
  };
  block.readUint32 = offset => (offset === 8 ? ~held & 0x1ffffff : read(offset));
}

// one conversion is 96 cycles of clk_adc, whichever clock that is set to
function adcClock(rp) {
  const { adc } = rp, clocks = rp.peripherals[CLOCKS];
  const hz = () => {
    const from = [rp.pllUsb.frequency, rp.pllSys.frequency, rp.roscFreq, rp.xoscFreq][(clocks.adcCtrl >> 5) & 7];
    return from ? from / ((clocks.adcDiv >> 8 & 3) || 4) : 48e6;
  };
  adc.conversionNanos = () => ADC_CLOCKS * 1e9 / hz();
  const wait = adc.multiShotAlarm.schedule.bind(adc.multiShotAlarm);
  adc.multiShotAlarm.schedule = nanos => wait(nanos * 48e6 / hz());        // rp2040js counts it in cycles of 48 MHz
}

// The counter that measures a clock (RP2040 datasheet 2.15.4): one interval of about 1 us x 2^INTERVAL, then DONE and the kHz in 1/32. What
// comes in at a pin counts as no clock.
function frequencyCounter(rp, clock) {
  const c = rp.peripherals[CLOCKS], read = c.readUint32.bind(c), write = c.writeUint32.bind(c);
  const set = { 0x80: 0, 0x84: 0, 0x88: 0x1ffffff, 0x8c: 1, 0x90: 8, 0x94: 0 };
  const from = (list, ctrl, div, on = true) => (on ? list[ctrl >> 5 & 7] ?? 0 : 0) / ((div >>> 8 & 3) || 4);
  const hz = () => {
    const sys = rp.pllSys.frequency, usb = rp.pllUsb.frequency, { roscFreq: ring, xoscFreq: crystal } = rp, aux = [usb, sys, ring, crystal];
    return [0, sys, usb, ring, ring, crystal, 0, 0, c.refFreq, rp.clkSys, c.periFreq, from(aux, c.usbCtrl, c.usbDiv), from(aux, c.adcCtrl, c.adcDiv),
      (aux[c.rtcCtrl >> 5 & 7] ?? 0) / ((c.rtcDiv >>> 8 || 65536) + (c.rtcDiv & 255) / 256)][set[0x94]] ?? 0;
  };
  let status = 0, result = 0;
  const done = clock.createAlarm(() => {
    const khz = hz() / 1e3;
    result = Math.round(khz * 32);
    const slow = khz < set[0x84], fast = khz > set[0x88];
    status = 0x10 | (khz ? slow ? 1 << 20 : fast ? 1 << 24 : 1 : 1 << 28) | (slow || fast ? 1 << 16 : 0);
  });
  c.readUint32 = at => (at in set ? set[at] : at === 0x98 ? status : at === 0x9c ? result : read(at));
  c.writeUint32 = (at, value) => {
    if (!(at in set)) { write(at, value); return; }
    set[at] = value >>> 0;
    if (at !== 0x94) return;
    done.cancel();
    status = value ? 0x100 : 0;
    if (value) done.schedule(980 * 2 ** (set[0x90] & 15));
  };
}

// CSR.CLKSOURCE 0: the watchdog's tick, 1 MHz as the SDK sets it
function systick(rp) {
  const { ppb } = rp, write = ppb.writeUint32.bind(ppb), timer = ppb.systickTimer;
  const set = () => { const hz = ppb.systickClkSource ? rp.clkSys : 1e6; if (timer.frequency !== hz) timer.frequency = hz; };
  const read = ppb.readUint32.bind(ppb), alarm = ppb.systickAlarm;
  let still = false;                    // at 0 with nothing to reload: the counter stays there, and no interrupt comes
  const stop = on => { still = on; alarm.enable = !on; };
  const reached = alarm.callback;
  alarm.callback = () => { if (!ppb.systickReload) stop(true); reached(); };
  ppb.readUint32 = offset => (offset === 0x18 && still ? 0 : read(offset));
  ppb.writeUint32 = (offset, value) => {
    // at 0 the counter only loads: the first interrupt comes one period later
    if (offset === 0x18) {
      stop(!ppb.systickReload);
      if (timer.enable) { ppb.systickCountFlag = false; timer.set(ppb.systickReload); return; }
    }
    if (offset === 0x10 && value & 1 && !timer.enable && !timer.counter) { stop(!ppb.systickReload); timer.set(ppb.systickReload); }
    write(offset, value);
    if (offset === 0x10) { set(); if (still) timer.set(0); }
    if (offset === 0x14 && still && ppb.systickReload) { stop(false); timer.set(timer.enable ? ppb.systickReload : 0); }
  };
  rp.addClockListener(set);
}

function oscillators(rp, note) {
  const rosc = rp.peripherals[ROSC], xosc = rp.peripherals[XOSC];
  let on = true, bits = 0x2545f491;                        // the same sequence each run
  const read = rosc.readUint32.bind(rosc);
  rosc.readUint32 = offset => {
    if (offset === 0x18) return on ? 0x80001000 : 0;     // STATUS: stable, enabled
    if (offset !== 0x1c) return read(offset);
    bits ^= bits << 13; bits ^= bits >>> 17; bits ^= bits << 5;
    return bits >>> 31;
  };
  for (const [p, at] of [[rosc, 0x0c], [xosc, 0x08]]) {
    const write = p.writeUint32.bind(p);
    p.writeUint32 = (offset, value) => {
      if (offset === at && value >>> 0 === DORMANT) note('the dormant state: the chip runs on here, a real one stops until a pin wakes it');
      else write(offset, value);
      if (p === rosc && !offset) on = (value >> 12 & 0xfff) !== 0xd1e;             // CTRL.ENABLE
    };
  }
}

// SHIFTCTRL's FJOIN bits give one FIFO the other's four words
function joinedFifos(pio) {
  const write = pio.writeUint32.bind(pio), Fifo = pio.machines[0].txFIFO.constructor, was = [0, 0, 0, 0];
  pio.writeUint32 = (offset, value) => {
    write(offset, value);
    pio.machines.forEach((m, i) => {
      const join = m.shiftCtrl >>> 30;
      if (join === was[i]) return;
      was[i] = join;
      m.txFIFO = new Fifo(join === 1 ? 8 : join ? 0 : 4);
      m.rxFIFO = new Fifo(join === 2 ? 8 : join ? 0 : 4);
    });
  };
}
