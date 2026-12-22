// The RP2040's USB device controller packet by packet, with this script as the firmware (register writes, no code runs) and as the host.
// Arguments: rp2040js's folder, rp2040_usb.mjs. Prints one JSON object of what was seen.
import { dirname, join } from 'node:path';
import { pathToFileURL } from 'node:url';
const load = f => import(pathToFileURL(f).href);
const { RP2040 } = await load(join(process.argv[2], 'dist/esm/rp2040.js'));
const { UsbPort } = await load(process.argv[3]);
const rp = new RP2040(), notes = [], port = new UsbPort(rp, t => notes.push(t)), seen = {};
const RAM = 0x50100000, REG = 0x50110000, SET = 0x2000, CLEAR = 0x3000;
const w = (a, v) => rp.writeUint32(a, v >>> 0), r = a => rp.readUint32(a) >>> 0;
const AVAILABLE = 0x400, SELECT = 0x1000, DATA1 = 0x2000, LAST = 0x4000, FULL = 0x8000, STALL = 0x800;
const IN2 = RAM + 0x90, OUT2 = RAM + 0x94;                              // buffer control of endpoint 2
const done = () => { const v = [r(REG + 0x58), r(REG + 0x5c)]; w(REG + 0x58 + CLEAR, v[0]); return v; };

seen.off = port.attached;
w(REG + 0x40, 1); w(REG + 0x4c + SET, 1 << 16 | 1 << 29);
seen.on = port.attached;
port.reset();
seen.reset = [r(REG + 0x50) >>> 19 & 1, r(REG + 0x50) >>> 2 & 3];
w(REG + 0x50 + CLEAR, 1 << 19); port.resetDone();
seen.afterReset = [r(REG + 0x50) >>> 19 & 1, r(REG + 0x50) >>> 2 & 3];
w(REG, 9);
seen.address = [port.setup(3, [1, 2, 3, 4, 5, 6, 7, 8]), port.setup(9, [1, 2, 3, 4, 5, 6, 7, 8]), r(RAM), r(REG + 0x50) >>> 17 & 1];
seen.closed = port.in(9, 2).is;
w(RAM + 0x10, 1 << 31 | 1 << 30 | 1 << 29 | 2 << 26 | 0x200);           // endpoint 2 IN, two buffers, each an interrupt
w(RAM + 0x14, 1 << 31 | 1 << 30 | 1 << 29 | 2 << 26 | 0x300);           // OUT
seen.idle = [port.in(9, 2).is, port.out(9, 2, [1], false)];
// both IN buffers go out in order, and are two events
rp.usbDPRAM.set([10, 11], 0x200); rp.usbDPRAM.set([20], 0x240);
w(IN2, (LAST | FULL | AVAILABLE | DATA1 | 1) << 16 | SELECT | FULL | AVAILABLE | 2);
seen.in = [port.in(9, 2), port.in(9, 2), port.in(9, 2)];
seen.inEvents = [done(), done(), done()];
seen.inLeft = r(IN2) & (AVAILABLE << 16 | FULL << 16 | AVAILABLE | FULL);
// both OUT buffers; a repeated packet is acknowledged and not stored
w(OUT2, (AVAILABLE | DATA1 | 64) << 16 | SELECT | AVAILABLE | 64);
seen.out = [port.out(9, 2, [1, 2, 3], false), port.out(9, 2, [1, 2, 3], false), r(REG + 0x50) >>> 31, port.out(9, 2, [4], true), port.out(9, 2, [5], false)];
seen.outEvents = [done(), done()];
seen.outData = [Array.from(rp.usbDPRAM.slice(0x300, 0x303)), rp.usbDPRAM[0x340], r(OUT2) & 0x3ff, r(OUT2) >>> 16 & 0x3ff];
// the next single one is buffer 0 again
w(IN2, SELECT | FULL | AVAILABLE | 1);
seen.first = port.in(9, 2).data;                                        // and the other one is next, unless SELECT says 0
w(IN2, SELECT | FULL | AVAILABLE | 1);
w(REG + 0x60 + SET, 1 << 4);                                            // revoked: NAK, though the buffer is there
seen.abort = [port.in(9, 2).is, r(REG + 0x64), r(REG + 0x8c) >>> 18 & 1];
w(REG + 0x60 + CLEAR, 1 << 4); w(REG + 0x64 + CLEAR, 1 << 4);
seen.again = [port.in(9, 2).data, r(REG + 0x8c) >>> 18 & 1];
// a stall on endpoint 0 needs its arm bit, which the next SETUP clears
w(RAM + 0x80, STALL); const unarmed = port.in(9, 0).is; w(REG + 0x68, 1); const armed = port.in(9, 0).is;
port.setup(9, [0, 0, 0, 0, 0, 0, 0, 0]);
w(IN2, STALL);
seen.stall = [unarmed, armed, port.in(9, 0).is, port.in(9, 2).is];
port.startOfFrame(); port.startOfFrame();
seen.sof = [r(REG + 0x8c) >>> 17 & 1, r(REG + 0x48), r(REG + 0x8c) >>> 17 & 1];
w(REG + 0x4c + SET, 1 << 12);                                          // remote wakeup
port.drop();
seen.dropped = [port.attached, r(REG + 0x4c), r(REG + 0x8c)];
seen.notes = notes;
// a device that takes nothing: given up after the 5 s of USB 2.0 9.2.6.1
const { UsbIp } = await load(join(dirname(process.argv[3]), 'usbip.mjs')), deaf = new UsbIp();
let tick;
deaf.plugInto({ attached: true, plug() {}, reset() {}, resetDone() {}, startOfFrame() {}, setup: () => 'nak' }, { createAlarm: f => { tick = f; return { schedule() {} }; } });
for (let i = 0; i < 5000 * 8; i++) tick();
seen.deaf = [deaf.status()];
for (let i = 0; i < 200 * 8; i++) tick();
seen.deaf.push(deaf.status());
console.log(JSON.stringify(seen));
