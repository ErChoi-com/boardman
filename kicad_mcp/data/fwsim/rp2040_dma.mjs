// When the RP2040's DMA channels move their data, in place of rp2040js's timing: there an unpaced channel takes no
// time at all (an endless one never lets go), a PWM slice's request stays set after its first wrap, and the pacing
// timers run at the inverse of their fraction. What a transfer does (addresses, rings, byte swap, chains, interrupts)
// stays rp2040js's. Behaviour from the RP2040 datasheet's DMA chapter, from memory (the page was not reachable), and
// the Pico SDK's hardware_dma: one transfer at most each clk_sys cycle, all channels together; a pacing timer
// requests one every Y / X cycles; a PWM slice requests one at each wrap, and a busy channel counts the requests
// it hasn't served yet.
const PWM_WRAP0 = 24, TIMER0 = 59, PERMANENT = 63, CREDITS_MAX = 63;
const LEVELS = [[0, 23], [36, 36]];             // requests rp2040js raises and drops as a FIFO fills: PIO, SPI, UART, ADC

export function paceDma(rp, note) {
  const { dma, clock } = rp;
  let free = 0;                                 // the bus is taken up to here, in nanoseconds
  const isPwm = q => q >= PWM_WRAP0 && q < PWM_WRAP0 + 8, isTimer = q => q >= TIMER0 && q < PERMANENT;
  const period = q => {                         // of a pacing timer, in nanoseconds; 0: off
    const v = dma[`timer${q - TIMER0}`], x = v >>> 16, y = v & 0xffff;
    return x && y ? Math.max(1, y / x) * 1e9 / rp.clkSys : 0;
  };
  const now = channel => {                      // on the bus's next free cycle
    free = Math.max(free, clock.nanos) + 1e9 / rp.clkSys;
    channel.transferAlarm.schedule(free - clock.nanos);
  };

  for (const ch of dma.channels) {
    ch.credits = 0;
    ch.pending = false;
    const move = ch.transferAlarm.callback, start = ch.start.bind(ch), abort = ch.abort.bind(ch);
    ch.transferAlarm.callback = () => { ch.pending = false; if (isPwm(ch.treqValue)) ch.credits--; dma.moving = ch; ch.failed = false; move(); dma.moving = null; if (ch.failed) ch.abort(); };
    ch.abort = () => { ch.pending = false; abort(); };
    ch.start = () => {
      if (ch.active) return;
      ch.credits = 0;
      ch.pending = false;
      ch.due = 0;
      const q = ch.treqValue;
      start();
      if (!ch.active) return;
      if (!ch.transCount) note(`DMA channel ${ch.index} started with no transfers to make: it stays busy here`);
      if (q !== PERMANENT && !isPwm(q) && !isTimer(q) && !LEVELS.some(([a, z]) => q >= a && q <= z)) {
        note(`DMA channel ${ch.index} waits for request ${q} (I2C or the flash interface), which never comes here`);
      }
    };
    ch.scheduleTransfer = () => {
      const q = ch.treqValue;
      if (ch.pending) return;
      if (isTimer(q)) {
        const p = period(q);
        if (!p) return;                         // goes on when the timer is set
        ch.due = Math.max(clock.nanos, (ch.due || clock.nanos) + p);
        ch.transferAlarm.schedule(ch.due - clock.nanos);
      } else if (q === PERMANENT || (isPwm(q) ? ch.credits > 0 : dma.dreq[q])) now(ch);
      else return;
      ch.pending = true;
    };
  }

  const raise = dma.setDREQ.bind(dma), write = dma.writeUint32.bind(dma);
  dma.setDREQ = q => {
    if (!isPwm(q)) { raise(q); return; }
    for (const ch of dma.channels) if (ch.treqValue === q && ch.active) {
      ch.credits = Math.min(CREDITS_MAX, ch.credits + 1);
      ch.scheduleTransfer();
    }
  };
  dma.writeUint32 = (offset, value) => {
    write(offset, value);
    for (const ch of dma.channels) {
      if (!ch.active) ch.pending = false;       // rp2040js drops the alarm of a channel that is switched off
      else if (offset === 0x420 + 4 * (ch.treqValue - TIMER0)) ch.scheduleTransfer();
    }
  };
}
