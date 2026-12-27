// The device side of the RP2040's USB controller, as a host's packets meet it. rp2040js finishes every buffer 10 us after
// the firmware arms it, whether a host asks or not; here a buffer waits for its IN or OUT packet. Register and bit names,
// and what they do, from the Pico SDK's hardware_regs (usb.h, usb_device_dpram.h).
const BUFFERS = 0x80, MAIN = 0x40, SIE = 0x4c, SOF_RD = 0x48, STATUS = 0x50, SHOULD_HANDLE = 0x5c, ABORT = 0x60, ABORT_DONE = 0x64;
// buffer control, one 16-bit half for each of an endpoint's two buffers
const LENGTH = 0x3ff, AVAILABLE = 1 << 10, STALL = 1 << 11, SELECT = 1 << 12, DATA1 = 1 << 13, LAST = 1 << 14, FULL = 1 << 15;
// endpoint control; SIE_CTRL has the same three for endpoint 0
const ENABLE = 1 << 31, DOUBLE = 1 << 30, EACH = 1 << 29, PAIR = 1 << 28, ISOCHRONOUS = 1;
const WAKE = 1 << 12, PULLUP = 1 << 16, ENABLED = 1, HOST = 2;                          // SIE_CTRL, MAIN_CTRL
const SEQUENCE = 1 << 31, RESET = 1 << 19, COMPLETE = 1 << 18, SETUP = 1 << 17, CONNECTED = 1 << 16, VBUS = 1, LINE = 3 << 2;
const CLEARABLE = 0xff0f0800;               // SIE_STATUS's bits that writing a 1 clears
const J = 1 << 2, SOF = 1 << 17, ABORTED = 1 << 18;                     // INTR

export class UsbPort {
  constructor(rp, note) {
    this.rp = rp; this.ctrl = rp.usbCtrl; this.note = note;
    this.frame = 0;
    this.clear();
    const phy = { 0x7c: 0, 0x80: 0, 0x84: 0 };          // the transceiver's direct control: kept, and the bus doesn't change
    const { ctrl } = this, read = ctrl.readUint32.bind(ctrl), write = ctrl.writeUint32.bind(ctrl);
    ctrl.DPRAMUpdated = (offset, value) => {
      if (offset < BUFFERS || offset >= 0x100 || !(value & SELECT)) return;
      this.second[(offset - BUFFERS) >> 2] = 0;
      rp.usbDPRAMView.setUint32(offset, value & ~SELECT, true);         // done: a later write to the other half isn't one
    };
    ctrl.readUint32 = offset => {
      if (offset === SHOULD_HANDLE) return this.handle.reduce((v, list, i) => v | (list[0] ? 1 << i : 0), 0);
      if (offset === SOF_RD) { ctrl.intRaw &= ~SOF; ctrl.checkInterrupts(); return this.frame; }
      return offset in phy ? phy[offset] : read(offset);
    };
    ctrl.writeUint32 = (offset, value) => {
      if (offset === ABORT) { ctrl.epAbort = value; ctrl.epAbortDone |= value; this.aborted(); return; }
      if (offset === STATUS && !(ctrl.mainCtrl & HOST)) {
        this.status(0, ctrl.rawWriteValue & CLEARABLE);
        if (!(ctrl.sieStatus & COMPLETE)) { ctrl.intRaw &= ~8; ctrl.checkInterrupts(); }
        return;
      }
      if (offset in phy) { phy[offset] = value; return; }
      write(offset, value);
      if (offset === MAIN && value & HOST) this.note('USB host mode: no device is ever plugged into the chip');
      if (offset === SIE && ctrl.rawWriteValue & WAKE) this.note('USB remote wakeup: the bus is never suspended here, so it wakes nothing');
      if (offset === ABORT_DONE) this.aborted();
    };
    // two finished buffers are two events: clearing the bit for the first shows the second at once
    ctrl.buffStatusUpdated = () => {
      this.handle.forEach((list, i) => {
        if (list.length && !(ctrl.buffStatus >>> i & 1)) { list.shift(); if (list.length) ctrl.buffStatus |= 1 << i; }
      });
      ctrl.intRaw = ctrl.buffStatus ? ctrl.intRaw | 0x10 : ctrl.intRaw & ~0x10;
      ctrl.checkInterrupts();
    };
  }

  clear() {
    this.second = Array(32).fill(0);            // the buffer each endpoint uses next, [2 * number + (OUT ? 1 : 0)]
    this.handle = Array.from({ length: 32 }, () => []);     // finished buffers the firmware hasn't seen, in order
  }

  aborted() {
    const { ctrl } = this;
    ctrl.intRaw = ctrl.epAbortDone ? ctrl.intRaw | ABORTED : ctrl.intRaw & ~ABORTED;
    ctrl.checkInterrupts();
  }

  // a reset of the block through RESETS
  drop() {
    const { ctrl } = this;
    this.clear();
    for (const r of ['addrEndp', 'mainCtrl', 'intRaw', 'intEnable', 'intForce', 'sieStatus', 'buffStatus', 'sieCtrl', 'usbPwr', 'epAbort',
      'epAbortDone', 'epStallArm', 'epStatusStallNak']) ctrl[r] = 0;
    ctrl.checkInterrupts();
  }

  // ------------------------------------------------------------------ what a host does
  get attached() {
    const { ctrl } = this;
    return !!(ctrl.mainCtrl & ENABLED && !(ctrl.mainCtrl & HOST) && ctrl.sieCtrl & PULLUP);
  }

  status(set, clear = 0) { const { ctrl } = this; ctrl.sieStatus = (ctrl.sieStatus & ~clear) | set; ctrl.sieStatusUpdated(); }
  plug() { this.status(VBUS | J, LINE); }
  unplug() { this.status(0, CONNECTED | LINE); }
  reset() { this.status(RESET, LINE | CONNECTED); }        // the line is at SE0 until resetDone
  resetDone() { this.status(J | CONNECTED, LINE); }

  startOfFrame() {
    this.frame = (this.frame + 1) & 0x7ff;
    this.ctrl.intRaw |= SOF;
    this.ctrl.checkInterrupts();
  }

  setup(address, packet) {
    if (!this.answers(address)) return 'none';
    const { ctrl } = this;
    this.rp.usbDPRAM.set(packet, 0);
    ctrl.epStallArm = 0;                        // the controller clears it (EP_STALL_ARM)
    this.status(SETUP);
    return 'ack';
  }

  // the host asks for data: {is: 'ack', data, data1} or {is: 'nak' | 'stall' | 'none'}
  in(address, ep) {
    const b = this.buffer(address, ep, false);
    if (b.is) return b;
    if (!(b.half & FULL)) return { is: 'nak' };
    const n = b.half & LENGTH, data = Array.from(this.rp.usbDPRAM.slice(b.at, b.at + n));
    this.finish(b, b.half & ~(AVAILABLE | FULL));
    return { is: 'ack', data, data1: !!(b.half & DATA1) };
  }

  out(address, ep, data, data1) {
    const b = this.buffer(address, ep, true);
    if (b.is) return b.is;
    if (b.half & FULL) return 'nak';
    if (!!(b.half & DATA1) !== data1) { this.status(SEQUENCE); return 'ack'; }       // a packet it already has
    const n = Math.min(data.length, b.half & LENGTH);
    if (n < data.length) this.note(`a USB packet of ${data.length} bytes for endpoint ${ep}, whose buffer takes ${n}: the rest is lost`);
    this.rp.usbDPRAM.set(data.slice(0, n), b.at);
    this.finish(b, (b.half & ~(AVAILABLE | LENGTH)) | FULL | n);
    return 'ack';
  }

  answers(address) { return this.attached && (this.ctrl.addrEndp & 0x7f) === address; }

  buffer(address, ep, out) {
    if (!this.answers(address)) return { is: 'none' };
    const { ctrl } = this, view = this.rp.usbDPRAMView, i = 2 * ep + (out ? 1 : 0), reg = BUFFERS + 4 * i;
    const control = ep ? view.getUint32(4 * i, true) : ctrl.sieCtrl;
    if (ep && !(control & ENABLE)) return { is: 'none' };
    if (ep && (control >> 26 & 3) === ISOCHRONOUS) { this.note(`USB endpoint ${ep} is isochronous: it never moves data here`); return { is: 'none' }; }
    if (ctrl.epAbort >>> i & 1) return { is: 'nak' };
    const both = view.getUint32(reg, true);
    if (both & STALL && (ep || ctrl.epStallArm >> (out ? 1 : 0) & 1)) return { is: 'stall' };
    const two = !!(control & DOUBLE), k = two ? this.second[i] : 0, half = both >>> 16 * k & 0xffff;
    if (!(half & AVAILABLE)) return { is: 'nak' };
    const base = ep ? control & 0xffc0 : 0x100;
    return { i, k, two, control, reg, half, at: base + 64 * k };
  }

  finish({ i, k, two, control, reg, half }, now) {
    const { ctrl } = this;
    this.rp.usbDPRAMView.setUint16(reg + 2 * k, now, true);
    if (two) this.second[i] = 1 - k;
    if (control & EACH || (control & PAIR && (k || !two))) { this.handle[i].push(k); ctrl.buffStatus |= 1 << i; ctrl.buffStatusUpdated(); }
    if (half & LAST) { ctrl.sieStatus |= COMPLETE; ctrl.intRaw |= 8; ctrl.checkInterrupts(); }
  }
}
