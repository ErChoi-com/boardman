// What probe.mjs needs to know of an RP2040 in rp2040js (../fwsim/rp2040.mjs has the chip): its blocks, as rp2040js names them, and every
// access of the firmware, taken from the simulator object's own read and write methods. rp2040js names no registers.
const RAM = 0x20000000, BLOCK = 0x4000, SIO = 0xd0000000, USB_RAM = 0x50100000, CORE = 0xe000e000, EXCEPTION = 0xfffffff0;
const WIDTH = { readUint32: 4, readUint16: 2, readUint8: 1, writeUint32: 4, writeUint16: 2, writeUint8: 1 };
const CORE_WAYS = ['executeInstruction', 'exceptionEntry', 'exceptionReturn'];

export class Inside {
  constructor(chip) { this.chip = chip; }

  describe() {
    const { chip: { rp, lib: { IRQ } } } = this, irqs = {}, names = { 15: 'SysTick' };
    const blocks = Object.entries(rp.peripherals).map(([k, p]) => ({ name: p.name.replace(/_BASE$/, '').toLowerCase(), type: p.constructor.name, at: k * 0x1000, size: BLOCK, registers: {} }));
    blocks.push({ name: 'sio', type: rp.sio.constructor.name, at: SIO, size: 0x1000, registers: {}, port: 'gpio' });
    blocks.push({ name: 'usb_ram', type: 'usbDPRAM', at: USB_RAM, size: rp.usbDPRAM.length, registers: {} });
    // an interrupt is called like its block: TIMER_0, IO_BANK0, USBCTRL (usbctrl_regs)
    for (const [name, n] of Object.entries(IRQ).filter(([, n]) => Number.isInteger(n))) {
      const low = name.toLowerCase(), own = blocks.map(b => b.name).filter(b => low.startsWith(b) || b.startsWith(low));
      irqs[16 + n] = own;
      names[16 + n] = name;
    }
    return { blocks, irqs, names, from: { io_bank0: ['sio'] } };          // the pins' levels, which sio has, make its interrupt
  }

  start(probe) {
    this.probe = probe;
    this.on = false;                            // while an instruction runs: what the bench asks of the memory isn't the firmware's
    this.changed = new Map();
    const { chip } = this, build = chip.build.bind(chip), moved = chip.pinChanged.bind(chip);
    this.go(chip, 'build', old => { build(old); this.listen(); });        // a new chip after each reset
    this.go(chip, 'pinChanged', i => { moved(i); probe.line(SIO, i, chip.state[i].level); });
    chip.state.forEach((s, i) => s && probe.line(SIO, i, s.level));
    this.listen();
  }

  listen() {
    this.leave([...Object.keys(WIDTH), ...CORE_WAYS]);      // of the chip before a reset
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

  // In place of a method, until stop(): of its class, as there is one chip here. Set on the object itself and deleted again, it left V8 running
  // that object ten times slower.
  go(own, name, value) {
    const object = Object.hasOwn(own, name) ? own : Object.getPrototypeOf(own);
    this.changed.set(name, [object, object[name]]);
    object[name] = value;
  }

  see(writes, at, width, value, top) {
    if (at >= RAM && at < top) this.probe.access(writes, this.pc, at, width, value, false);
    else if (at >= 0x40000000 && at < CORE) this.probe.access(writes, this.pc, at, width, value, true);
  }

  stop() {
    this.leave(this.changed.keys());
  }

  leave(names) {
    for (const name of [...names]) {
      const [object, was] = this.changed.get(name) ?? [];
      if (object) object[name] = was;
      this.changed.delete(name);
    }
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
