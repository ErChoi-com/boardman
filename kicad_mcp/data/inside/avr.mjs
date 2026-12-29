// What probe.mjs needs to know of an ATmega328P or ATtiny85 in avr8js (../fwsim/avr.mjs has the chip): its blocks, as avr8js describes
// their registers, and every access of the firmware, taken from the processor object's own two methods.
const SREG = 0x5f, SP = 0x5d, REGISTERS = 0x20;

export class Inside {
  constructor(chip) { this.chip = chip; }

  // {blocks: [{name, type, at, size, registers: {name: address}}], irqs: {vector: [block]}, names: {vector: name}}
  describe() {
    const { chip } = this, { A, spec } = chip, blocks = [], irqs = {}, names = {};
    const block = (name, config) => {
      const registers = {};
      for (const [k, v] of Object.entries(config)) {
        if (typeof v !== 'number') continue;
        const irq = /^(.*?)_?Interrupt$/i.exec(k);
        if (irq) { if (v) { irqs[v] = [name]; names[v] = [name, irq[1]].filter(x => x !== name && x).join(' ') || name; } }
        else if (/^[A-Z][A-Z0-9]*$/.test(k) && v >= REGISTERS && !/^(TOV|OCF|TOIE|OCIE)/.test(k)) registers[k] = v;
      }
      const at = Math.min(...Object.values(registers));
      if (Number.isFinite(at)) blocks.push({ name, type: 'avr8js', at, size: 0, registers });
    };
    for (const [p, port] of Object.entries(chip.ports)) {
      block(`port${p}`, port.portConfig);
      const c = port.portConfig.pinChange;
      if (c) { irqs[c.pinChangeInterrupt] = [`port${p}`]; names[c.pinChangeInterrupt] = `port${p} pin change`; }
      (port.portConfig.externalInterrupts ?? []).forEach((e, i) => { if (e) { irqs[e.interrupt] = [`port${p}`]; names[e.interrupt] = `INT${e.index ?? i}`; } });
    }
    for (const [base, own] of Object.entries(spec.timers)) block(base.replace('Config', ''), { ...A[base], ...own });
    block('adc', chip.adc.config);
    block('eeprom', chip.eep.config);
    if (chip.usart) { block(spec.usart.name, A.usart0Config); block('spi', A.spiConfig); block('twi', A.twiConfig); }
    return { blocks, irqs, names };
  }

  start(probe) {
    this.probe = probe;
    this.stack = [];                            // the stack pointer inside each handler running, its return address just above it
    this.on = false;                            // while an instruction runs: what the bench asks of the memory isn't the firmware's
    const { chip } = this, { A } = chip, build = chip.build.bind(chip);
    this.A = A;
    this.found = { build: chip.build };         // put back as found and never deleted: V8 runs an object that lost a property much slower
    chip.A = { ...A,
      avrInstruction: cpu => {
        this.pc = cpu.pc * 2;
        this.on = true;
        A.avrInstruction(cpu);
        this.on = false;
        if (this.stack.length && this.sp() > this.stack.at(-1)) { this.stack.pop(); probe.end(); }
      },
      avrInterrupt: (cpu, vector) => { A.avrInterrupt(cpu, vector); this.stack.push(this.sp()); probe.begin(vector); } };
    chip.build = old => { build(old); this.stack = []; this.listen(); };      // a new processor after each reset
    this.listen();
  }

  listen() {
    const { probe, chip: { cpu, ports, spec } } = this, read = cpu.readData.bind(cpu), write = cpu.writeData.bind(cpu), ram = cpu.data.length - spec.ram;
    Object.assign(this.found, { readData: cpu.readData, writeData: cpu.writeData, update: Object.values(ports)[0].updatePinRegister });
    const mine = at => this.on && at >= REGISTERS && (at < SP || at > SREG);
    cpu.readData = at => {
      const v = read(at);
      if (mine(at)) probe.access(false, this.pc, at, 1, v, at < ram);
      return v;
    };
    cpu.writeData = (at, v, mask) => {
      write(at, v, mask);
      if (mine(at)) probe.access(true, this.pc, at, 1, v, at < ram);
    };
    for (const port of Object.values(ports)) {          // every change of a pin, from either side, goes through here
      const { PIN, DDR, PORT } = port.portConfig, at = Math.min(PIN, DDR, PORT), update = port.updatePinRegister.bind(port);
      const look = () => { for (let i = 0; i < 8; i++) probe.line(at, i, (cpu.data[PIN] >> i) & 1); };
      port.updatePinRegister = ddr => { update(ddr); look(); };
      look();
    }
  }

  stop() {
    const { chip, found } = this;
    chip.build = found.build;
    chip.A = this.A;
    chip.cpu.readData = found.readData;
    chip.cpu.writeData = found.writeData;
    for (const port of Object.values(chip.ports)) port.updatePinRegister = found.update;
  }

  now() { return this.chip.now(); }
  sp() { return this.chip.cpu.dataView.getUint16(SP, true); }
  fp() { return this.chip.cpu.dataView.getUint16(28, true); }
  ra() { return null; }                         // always on the stack
  back(at) { const d = this.chip.cpu.data; return ((d[at] << 8) | d[at + 1]) * 2; }
  kept(at) { const d = this.chip.cpu.data; return d[at] | (d[at - 1] << 8); }       // Y, pushed low byte first
  // at the frame of a handler: [the instruction it broke off, the stack pointer there, no return address in a register]
  broken(cfa) { return this.stack.includes(cfa - 2) ? [this.back(cfa - 1), cfa, null] : null; }
}
