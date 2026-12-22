// tracewright's firmware simulator worker: one process, one chip, driven over stdin / stdout.
// Each line in is a JSON command, each gets one JSON line back ({"error": text} when it failed).
//   {"op":"load", "chip":..., "lib": folder of the simulator package, ...}   see the chip's module
//   {"op":"run", "s": seconds}            advance virtual time, then report as {"op":"snap"} does
//   {"op":"set", "pins":{name: 0|1|null}, "volts":{name: V}}   null: nothing outside drives the pin
//   {"op":"supply", "avcc":V, "aref":V|null}       the ADC's supply and reference pins
//   {"op":"uart", "name":..., "bytes":[...]}     typed into a serial port, as fast as it can take them
//   {"op":"write", "addr":n, "bytes":[...]}  {"op":"read", "addr":n, "n":n}     data memory
// The simulators are separate MIT-licensed npm packages (avr8js, rp2040js); none of their code is here.
import { createInterface } from 'node:readline';
import { writeSync } from 'node:fs';

const CHIPS = { atmega328p: './avr.mjs', attiny85: './avr.mjs', rp2040: './rp2040.mjs' };
// stdout carries the answers: a simulator package's own messages go to stderr
console.log = console.info = console.debug = console.error;
let chip = null;

const ops = {
  async load(m) {
    if (!CHIPS[m.chip]) throw new Error(`no simulator for ${m.chip}`);
    chip = await (await import(CHIPS[m.chip])).create(m);
    return chip.snapshot();
  },
  run(m) { chip.run(m.s); return chip.snapshot(); },
  snap() { return chip.snapshot(); },
  set(m) { chip.set(m.pins ?? {}, m.volts ?? {}); return {}; },
  supply(m) { chip.supply(m); return {}; },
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
