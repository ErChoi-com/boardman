// boardman's firmware simulator worker: one process, one chip, driven over stdin / stdout.
// Each line in is a JSON command, each gets one JSON line back ({"error": text} when it failed).
//   {"op":"load", "chip":..., "lib": folder of the simulator package, ...}   see the chip's module
//   {"op":"run", "s": seconds}            advance virtual time, then report as {"op":"snap"} does
//   {"op":"set", "pins":{name: 0|1|null}, "volts":{name: V}}   null: nothing outside drives the pin
//   {"op":"supply", "avcc":V, "aref":V|null}       the ADC's supply and reference pins
//   {"op":"uart", "name":..., "bytes":[...]}     typed into a serial port, as fast as it can take them
//   {"op":"usbip", "port":n}  offers the chip's USB device on 127.0.0.1; {"op":"usbip_status"}
//   {"op":"live", ...}  a baked circuit on the pins from now on (../bake/live.mjs); {"op":"live_set", "changes":[...]}; {"op":"live_rows"};
//        {"op":"live_try", "q":...}  a baked circuit on its own (../bake/runner.mjs)
//   {"op":"write", "addr":n, "bytes":[...]}  {"op":"read", "addr":n, "n":n}     data memory
// The simulators are separate MIT-licensed npm packages (avr8js, rp2040js); none of their code is here.
import { createInterface } from 'node:readline';
import { writeSync } from 'node:fs';
import { setImmediate as breathe } from 'node:timers/promises';

const CHIPS = { atmega328p: './avr.mjs', attiny85: './avr.mjs', rp2040: './rp2040.mjs' };
// stdout carries the answers: a simulator package's own messages go to stderr
console.log = console.info = console.debug = console.error;
let chip = null, usbip = null, live = null;
const USB_FRAMES = 1e-3;      // seconds between two looks at the network while a USB device is offered

const ops = {
  async load(m) {
    if (!CHIPS[m.chip]) throw new Error(`no simulator for ${m.chip}`);
    chip = await (await import(CHIPS[m.chip])).create(m);
    return chip.snapshot();
  },
  async run(m) {
    let left = m.s;
    for (; usbip && left > USB_FRAMES; left -= USB_FRAMES) { (live ?? chip).run(USB_FRAMES); await breathe(); }
    (live ?? chip).run(left);
    return chip.snapshot();
  },
  async usbip(m) {
    if (!chip.usb) throw new Error('this chip has no USB');
    if (!usbip) {
      const { UsbIp } = await import('./usbip.mjs'), s = new UsbIp();
      await s.listen(m.port);
      chip.usb(usbip = s);
    }
    return { port: usbip.port };
  },
  usbip_status() { return { status: usbip ? usbip.status() : 'not offered' }; },
  snap() { return chip.snapshot(); },
  set(m) { chip.set(m.pins ?? {}, m.volts ?? {}); return {}; },
  supply(m) { chip.supply(m); return {}; },
  async live(m) {
    live = m.model ? new (await import('../bake/live.mjs')).Live(chip, m) : null;
    return { ok: live?.ok ?? true };
  },
  async live_try(m) { return (await import('../bake/runner.mjs')).tryModel(m.q); },
  live_set(m) { live.set(m.changes); return {}; },
  live_rows() { return live.drain(); },
  uart(m) { chip.uart(m.name, m.bytes); return {}; },
  write(m) { chip.write(m.addr, m.bytes); return {}; },
  read(m) { return { bytes: chip.read(m.addr, m.n) }; },
};

function send(o) {
  const b = Buffer.from(JSON.stringify(o) + '\n');
  for (let i = 0; i < b.length;) {
    try { i += writeSync(1, b, i); } catch (e) { if (e.code !== 'EAGAIN') throw e; }
  }
}

for await (const line of createInterface({ input: process.stdin })) {
  if (!line.trim()) continue;
  try {
    const m = JSON.parse(line);
    if (!ops[m.op]) throw new Error(`unknown command ${m.op}`);
    if (!chip && m.op !== 'load') throw new Error('no firmware loaded');
    send(await ops[m.op](m));
  } catch (e) {
    send({ error: String(e?.message ?? e) });
  }
}
process.exit(0);
