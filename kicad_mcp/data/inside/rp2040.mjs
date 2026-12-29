// What probe.mjs needs to know of an RP2040 in rp2040js (../fwsim/rp2040.mjs has the chip): its blocks, as rp2040js names them, and every
// access of the firmware, taken from the simulator object's own read and write methods. rp2040js names no registers.
const RAM = 0x20000000, BLOCK = 0x4000, SIO = 0xd0000000, USB_RAM = 0x50100000, CORE = 0xe000e000, EXCEPTION = 0xfffffff0;
const WIDTH = { readUint32: 4, readUint16: 2, readUint8: 1, writeUint32: 4, writeUint16: 2, writeUint8: 1 };

export class Inside {
  constructor(chip) { this.chip = chip; }

  describe() {
    const { chip: { rp } } = this, irqs = {}, names = { 15: 'SysTick' };
    const blocks = Object.entries(rp.peripherals).map(([k, p]) => ({ name: p.name.replace(/_BASE$/, '').toLowerCase(), type: p.constructor.name, at: k * 0x1000, size: BLOCK, registers: {} }));
    blocks.push({ name: 'sio', type: rp.sio.constructor.name, at: SIO, size: 0x1000, registers: {}, port: 'gpio' });
    blocks.push({ name: 'usb_ram', type: 'usbDPRAM', at: USB_RAM, size: rp.usbDPRAM.length, registers: {} });
    // a block's interrupts are the numbers that it holds itself: irq, irqA, ...
    for (const [i, p] of Object.values(rp.peripherals).entries()) {
      for (const [k, v] of Object.entries(p)) if (/^irq/i.test(k) && Number.isInteger(v)) (irqs[16 + v] ??= []).push(blocks[i].name);
    }
    return { blocks, irqs, names };
  }

  start(probe) {
    this.probe = probe;
    this.on = false;                            // while an instruction runs: what the bench asks of the memory isn't the firmware's
    this.changed = [];
    const { chip } = this, build = chip.build.bind(chip), moved = chip.pinChanged.bind(chip);
    chip.build = old => { build(old); this.listen(); };        // a new chip after each reset
    chip.pinChanged = i => { moved(i); probe.line(SIO, i, chip.state[i].level); };
    chip.state.forEach((s, i) => s && probe.line(SIO, i, s.level));
    this.listen();
  }

  listen() {
    const { probe, chip: { rp } } = this, { core } = rp, top = RAM + rp.sram.length;
    for (const [name, width] of Object.entries(WIDTH)) {
      const go = rp[name].bind(rp), writes = name.startsWith('w');
      this.go(rp, name, writes ? (at, v) => { const on = this.on; this.on = false; go(at, v); this.on = on; if (on && !rp.dma.moving) this.see(true, at >>> 0, width, v >>> 0, top); }
        : at => { const on = this.on; this.on = false; const v = go(at); this.on = on; if (on && !rp.dma.moving) this.see(false, at >>> 0, width, v >>> 0, top); return v; });
    }
    const execute = core.executeInstruction.bind(core), enter = core.exceptionEntry.bind(core), leave = core.exceptionReturn.bind(core);
    this.go(core, 'executeInstruction', () => { this.pc = core.PC; this.on = true; const n = execute(); this.on = false; return n; });
    this.go(core, 'exceptionEntry', n => { this.on = false; enter(n); this.pc = core.PC; this.on = true; probe.begin(n); });
    this.go(core, 'exceptionReturn', r => { const on = this.on; this.on = false; leave(r); this.on = on; probe.end(); });
  }

  // in place of a method, until stop()
  go(object, name, value) {
    this.changed.push([object, name, Object.hasOwn(object, name) ? object[name] : undefined]);
    object[name] = value;
  }

  see(writes, at, width, value, top) {
    if (at >= RAM && at < top) this.probe.access(writes, this.pc, at, width, value, false);
    else if (at >= 0x40000000 && at < CORE) this.probe.access(writes, this.pc, at, width, value, true);
  }

  stop() {
    delete this.chip.build;
    delete this.chip.pinChanged;
    for (const [object, name, was] of this.changed.reverse()) if (was) object[name] = was; else delete object[name];
  }

  now() { return this.chip.now() / 1e9; }
  sp() { return this.chip.rp.core.registers[13] >>> 0; }
  fp() { return this.chip.rp.core.registers[7] >>> 0; }
  ra() { return this.chip.rp.core.registers[14] >>> 0; }
  back(at) { const { rp } = this.chip; return at >= RAM && at + 3 < RAM + rp.sram.length ? rp.sramView.getUint32(at - RAM, true) : null; }
  kept(at) { return this.back(at); }
  // at the frame of a handler: [the instruction it broke off, the stack pointer there, its return address]: what the processor put aside
  broken(cfa, to) { return to >= EXCEPTION ? [this.back(cfa + 24), cfa + 32, this.back(cfa + 20)] : null; }
}
